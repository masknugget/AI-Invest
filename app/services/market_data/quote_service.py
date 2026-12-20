"""
行情快照服务：批量快照与个股详情头部快照
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from bson import ObjectId

from app.core.database import get_mongo_client, get_mongo_db
from app.core.v1_response import data_unavailable, not_found
from app.models.stock import BatchQuoteResponse, StockQuote, StockQuoteDetail
from app.services.connectors.metrics import record_connector_call
from app.services.market_data.symbol_utils import (
    CN_TZ,
    US_TZ,
    NormalizedSymbol,
    build_db_code_filter,
    format_market_cap,
    normalize_stock_code,
    parse_datetime,
)
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

TOTAL_REPORT_SECTIONS = 10  # 完整报告 + 九大专项


def _to_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        result = float(value)
        return result if result == result else None  # 过滤 NaN
    except (TypeError, ValueError):
        return None


async def _find_quote_doc(db, norm: NormalizedSymbol) -> Optional[Dict[str, Any]]:
    return await db["market_quotes"].find_one(build_db_code_filter(norm))


async def _find_basic_doc(db, norm: NormalizedSymbol) -> Optional[Dict[str, Any]]:
    return await db["stock_basic_info"].find_one(build_db_code_filter(norm))


async def get_batch_quotes(codes: str, user_id: str) -> BatchQuoteResponse:
    raw_codes = [c.strip() for c in (codes or "").split(",") if c.strip()]
    if not raw_codes:
        raise data_unavailable("未提供有效的股票代码，无法获取行情快照。")
    if len(raw_codes) > 100:
        raw_codes = raw_codes[:100]

    db = get_mongo_db()
    symbols = set()
    full_codes = set()
    normalized_map: Dict[str, NormalizedSymbol] = {}
    for raw in raw_codes:
        try:
            norm = normalize_stock_code(raw)
            normalized_map[norm.full_code] = norm
            symbols.add(norm.symbol)
            full_codes.add(norm.full_code)
        except ValueError:
            logger.warning("忽略无法识别的股票代码: %s", raw)

    if not normalized_map:
        raise data_unavailable("股票代码格式均无效，无法获取行情快照。")

    cursor = db["market_quotes"].find(
        {"$or": [{"code": {"$in": list(symbols)}}, {"symbol": {"$in": list(symbols)}}, {"full_symbol": {"$in": list(full_codes)}}]}
    )
    docs = await cursor.to_list(length=len(normalized_map) * 2)

    by_symbol: Dict[str, Dict[str, Any]] = {}
    for doc in docs:
        for key in (doc.get("full_symbol"), doc.get("code"), doc.get("symbol")):
            if key:
                by_symbol[str(key)] = doc

    # 部分行情源的 name 字段为空或等于代码，从 stock_basic_info 批量补全真实简称
    basic_names: Dict[str, str] = {}
    async for basic_doc in db["stock_basic_info"].find(
        {"$or": [{"code": {"$in": list(symbols)}}, {"full_symbol": {"$in": list(full_codes)}}]},
        {"_id": 0, "code": 1, "symbol": 1, "full_symbol": 1, "name": 1},
    ):
        bname = basic_doc.get("name")
        if bname:
            for key in (basic_doc.get("full_symbol"), basic_doc.get("code"), basic_doc.get("symbol")):
                if key:
                    basic_names[str(key)] = str(bname)

    quotes: List[StockQuote] = []
    latest_dt: Optional[datetime] = None
    has_us = False
    has_cn_hk = False

    for full_code, norm in normalized_map.items():
        doc = by_symbol.get(norm.full_code) or by_symbol.get(norm.symbol)
        if not doc:
            continue
        price = _to_float(doc.get("current_price") or doc.get("price") or doc.get("close"))
        if price is None:
            continue
        pct_chg = _to_float(doc.get("pct_chg") if doc.get("pct_chg") is not None else doc.get("change_percent"))
        # 数据库存储为百分数（如 -1.06），契约统一输出小数（如 -0.0106）
        change_pct = round(pct_chg / 100.0, 6) if pct_chg is not None else 0.0
        raw_name = doc.get("name")
        if raw_name and str(raw_name) not in {norm.symbol, norm.full_code}:
            name = str(raw_name)
        else:
            name = basic_names.get(norm.full_code) or basic_names.get(norm.symbol) or norm.symbol
        quotes.append(StockQuote(code=norm.full_code, name=name, price=price, change_pct=change_pct))

        dt = parse_datetime(doc.get("updated_at") or doc.get("last_sync") or doc.get("trade_date"), norm.timezone)
        if dt and (latest_dt is None or dt > latest_dt):
            latest_dt = dt
        if norm.market == "US":
            has_us = True
        else:
            has_cn_hk = True

    if not quotes:
        await record_connector_call(user_id, "ashare_mcp", False, 0.0)
        raise data_unavailable("未查询到所请求股票的行情数据，请确认代码有效或检查行情连接器配置。")

    await record_connector_call(user_id, "ashare_mcp", True, 5.0)
    tz_name = CN_TZ if has_cn_hk else US_TZ
    data_time = (latest_dt or now_tz()).astimezone(ZoneInfo(tz_name)).isoformat()
    return BatchQuoteResponse(data_time=data_time, timezone=tz_name, quotes=quotes)


async def _calc_week52_range(norm: NormalizedSymbol) -> Optional[str]:
    """从本地日线集合计算近 52 周最高/最低区间"""
    try:
        client = get_mongo_client()
    except RuntimeError:
        return None
    since = (now_tz() - timedelta(days=370)).strftime("%Y-%m-%d")
    symbol_candidates = [norm.symbol, norm.full_code, norm.full_code.replace(".SH", ".SS")]

    for db_name, col_name in (("tradingagents", "stock_daily_quotes"), ("stock_db", "stock_daily_technical")):
        try:
            col = client[db_name][col_name]
            pipeline = [
                {
                    "$match": {
                        "$or": [{"symbol": {"$in": symbol_candidates}}, {"code": {"$in": symbol_candidates}}],
                        "trade_date": {"$gte": since},
                    }
                },
                {
                    "$group": {
                        "_id": None,
                        "high52": {"$max": "$high"},
                        "low52": {"$min": "$low"},
                    }
                },
            ]
            rows = await col.aggregate(pipeline).to_list(length=1)
            if rows:
                high = _to_float(rows[0].get("high52"))
                low = _to_float(rows[0].get("low52"))
                if high is not None and low is not None and high > 0 and low > 0:
                    return f"{low:.2f} – {high:.2f}"
        except Exception as exc:
            logger.debug("计算 52 周区间失败 (%s): %s", col_name, exc)
    return None


async def get_stock_quote_detail(code: str, user_id: str) -> StockQuoteDetail:
    try:
        norm = normalize_stock_code(code)
    except ValueError as exc:
        raise not_found(str(exc)) from exc

    db = get_mongo_db()
    basic = await _find_basic_doc(db, norm)
    quote = await _find_quote_doc(db, norm)
    if basic is None and quote is None:
        raise not_found(f"股票 {code} 不存在")

    name = str((basic or {}).get("name") or (quote or {}).get("name") or norm.symbol)
    price = _to_float((quote or {}).get("current_price") or (quote or {}).get("price") or (quote or {}).get("close"))
    if price is None:
        await record_connector_call(user_id, "ashare_mcp", False, 0.0)
        raise data_unavailable(f"{name} 行情数据暂缺，请检查行情连接器或稍后重试。")

    await record_connector_call(user_id, "ashare_mcp", True, 8.0)
    change = _to_float((quote or {}).get("change")) or 0.0
    pct_chg = _to_float((quote or {}).get("pct_chg") if (quote or {}).get("pct_chg") is not None else (quote or {}).get("change_percent"))
    change_pct = round(pct_chg / 100.0, 6) if pct_chg is not None else 0.0

    pe_ttm = _to_float((quote or {}).get("pe_ttm") or (quote or {}).get("pe") or (basic or {}).get("pe"))
    pb = _to_float((quote or {}).get("pb") or (basic or {}).get("pb"))
    total_mv = _to_float((quote or {}).get("total_mv") or (basic or {}).get("total_mv"))
    week52_range = await _calc_week52_range(norm)

    # 已生成报告计数（兼容旧 analysis_reports 与新 v1_reports）
    report_filter = {
        "$or": [
            {"stock_symbol": {"$in": [norm.symbol, norm.full_code]}},
            {"code": {"$in": [norm.symbol, norm.full_code]}},
        ]
    }
    reports_generated = await db["analysis_reports"].count_documents(report_filter)
    if "v1_reports" in await db.list_collection_names():
        reports_generated += await db["v1_reports"].count_documents({"user_id": user_id, **report_filter})
    reports_generated = min(TOTAL_REPORT_SECTIONS, reports_generated)

    # 是否在自选中（兼容旧 users.favorite_stocks 与新 watchlists 集合）
    user_doc = None
    if ObjectId.is_valid(user_id):
        user_doc = await db["users"].find_one({"_id": ObjectId(user_id)}, {"favorite_stocks": 1})
    if user_doc is None:
        user_doc = await db["users"].find_one({"username": user_id}, {"favorite_stocks": 1})
    favorite_codes = {
        str(f.get("stock_code")) for f in (user_doc or {}).get("favorite_stocks", []) if f.get("stock_code")
    }
    in_watchlist = norm.symbol in favorite_codes or norm.full_code in favorite_codes
    if not in_watchlist and "watchlists" in await db.list_collection_names():
        in_watchlist = (
            await db["watchlists"].count_documents({"user_id": user_id, "code": norm.full_code}) > 0
        )

    dt = parse_datetime((quote or {}).get("updated_at") or (quote or {}).get("trade_date"), norm.timezone) or now_tz()
    return StockQuoteDetail(
        code=norm.full_code,
        name=name,
        price=price,
        change=round(change, 4),
        change_pct=change_pct,
        pe_ttm=pe_ttm,
        pb=pb,
        market_cap=format_market_cap(total_mv),
        week52_range=week52_range,
        reports_generated=reports_generated,
        reports_total=TOTAL_REPORT_SECTIONS,
        in_watchlist=in_watchlist,
        data_time=dt.astimezone(ZoneInfo(norm.timezone)).isoformat(),
        timezone=norm.timezone,
    )
