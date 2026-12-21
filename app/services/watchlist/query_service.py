"""
自选列表聚合查询：分组分页 + 行情 + MA20/BOLL + 成本盈亏 + 预警数 + 报告状态
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

from app.core.database import get_mongo_db
from app.models.watchlist import WatchItem, WatchlistListResponse
from app.services.market_data.daily_bars import compute_watch_indicators, fetch_daily_bars, to_float
from app.services.market_data.symbol_utils import NormalizedSymbol, normalize_stock_code
from app.services.portfolio.import_service import PORTFOLIOS_COLLECTION
from app.services.reports.status_service import get_reports_status_map
from app.services.watchlist.groups import get_groups
from app.services.watchlist.service import (
    DEFAULT_GROUP,
    WATCHLISTS_COLLECTION,
    ensure_watchlist_indexes,
    get_legacy_favorites,
)
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)


async def _merge_legacy_favorites(user_id: str, docs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """将旧版 users.favorite_stocks 中尚未迁入 watchlists 的股票合并进来"""
    existing = {str(d.get("code")) for d in docs}
    legacy = await get_legacy_favorites(user_id)
    if not legacy:
        return docs

    db = get_mongo_db()
    now = now_tz()
    for fav in legacy:
        raw = str(fav.get("stock_code") or "")
        if not raw:
            continue
        try:
            norm = normalize_stock_code(raw)
        except ValueError:
            continue
        if norm.full_code in existing:
            continue
        tags = fav.get("tags") or []
        group = str(tags[0]) if tags else DEFAULT_GROUP
        doc = {
            "user_id": user_id,
            "code": norm.full_code,
            "symbol": norm.symbol,
            "market": norm.market,
            "name": fav.get("stock_name") or norm.symbol,
            "group": group,
            "remark": fav.get("notes") or None,
            "created_at": fav.get("added_at") or now,
            "updated_at": now,
            "_legacy_alert": bool(fav.get("alert_price_high") is not None or fav.get("alert_price_low") is not None),
        }
        docs.append(doc)
        existing.add(norm.full_code)
    return docs


async def _count_active_alerts(user_id: str, full_codes: List[str]) -> Dict[str, int]:
    """统计「生效中」预警规则数（对齐预警中心口径：排除已暂停与已过期；expires_at 缺失/None 视为长期有效）"""
    counts = {c: 0 for c in full_codes}
    try:
        db = get_mongo_db()
        if "alert_rules" in await db.list_collection_names():
            now = now_tz()
            cursor = db["alert_rules"].find(
                {
                    "user_id": user_id,
                    "code": {"$in": full_codes},
                    "enabled": True,
                    "$or": [{"expires_at": None}, {"expires_at": {"$gt": now}}],
                },
                {"code": 1},
            )
            async for row in cursor:
                code = str(row.get("code"))
                if code in counts:
                    counts[code] += 1
    except Exception as exc:
        logger.debug("统计预警规则数失败: %s", exc)
    return counts


def _format_turnover(value: Optional[float]) -> Optional[str]:
    if value is None or value < 0:
        return None
    text = f"{value:.1f}" if value >= 1 else f"{value:.2f}"
    return f"{text.rstrip('0').rstrip('.') or '0'}%"


async def get_watchlist(
    user_id: str,
    group: Optional[str] = None,
    page: int = 1,
    page_size: int = 10,
) -> WatchlistListResponse:
    db = get_mongo_db()
    await ensure_watchlist_indexes()
    page = max(1, int(page))
    page_size = max(1, min(100, int(page_size)))

    docs = await db[WATCHLISTS_COLLECTION].find({"user_id": user_id}).to_list(length=1000)
    docs = await _merge_legacy_favorites(user_id, docs)

    # 规范化代码并成对保留 (doc, norm)，剔除脏数据，保证 total、分页窗口与聚合行情一一对应（防止 zip 错位）
    pairs: List[Tuple[Dict[str, Any], NormalizedSymbol]] = []
    for d in docs:
        raw_code = str(d.get("code") or "").strip()
        try:
            pairs.append((d, normalize_stock_code(raw_code)))
        except ValueError:
            logger.warning("自选列表跳过非法代码记录: user_id=%s code=%r", user_id, d.get("code"))

    group_name = (group or "").strip()
    if group_name and group_name != "全部":
        pairs = [pair for pair in pairs if (pair[0].get("group") or DEFAULT_GROUP) == group_name]

    pairs.sort(key=lambda pair: pair[0].get("created_at") or now_tz(), reverse=True)
    total = len(pairs)
    start = (page - 1) * page_size
    page_pairs = pairs[start : start + page_size]
    groups = await get_groups(user_id)

    if not page_pairs:
        return WatchlistListResponse(total=total, items=[], groups=groups, page=page, page_size=page_size)

    page_docs = [pair[0] for pair in page_pairs]
    norms = [pair[1] for pair in page_pairs]

    full_codes = [n.full_code for n in norms]
    symbols = [n.symbol for n in norms]

    # 1. 批量行情
    quote_map: Dict[str, Dict[str, Any]] = {}
    async for q in db["market_quotes"].find(
        {"$or": [{"code": {"$in": symbols}}, {"symbol": {"$in": symbols}}, {"full_symbol": {"$in": full_codes}}]}
    ):
        for key in (q.get("full_symbol"), q.get("code"), q.get("symbol")):
            if key:
                quote_map[str(key)] = q

    # 2. 批量日线指标（MA20 / BOLL）
    bars_map = await fetch_daily_bars(full_codes, limit=30)

    # 3. 批量持仓成本
    position_map: Dict[str, Dict[str, Any]] = {}
    async for p in db[PORTFOLIOS_COLLECTION].find({"user_id": user_id, "code": {"$in": full_codes}}):
        position_map[str(p.get("code"))] = p

    # 4. 批量预警数与报告状态
    alert_counts = await _count_active_alerts(user_id, full_codes)
    status_map = await get_reports_status_map(user_id, norms)

    items: List[WatchItem] = []
    for doc, norm in zip(page_docs, norms):
        quote = quote_map.get(norm.full_code) or quote_map.get(norm.symbol) or {}
        price = to_float(quote.get("current_price") or quote.get("price") or quote.get("close"))
        raw_pct = to_float(quote.get("pct_chg") if quote.get("pct_chg") is not None else quote.get("change_percent"))
        change_pct = round(raw_pct / 100.0, 6) if raw_pct is not None else None
        turnover = _format_turnover(to_float(quote.get("turnover_rate")))

        dist_ma20, boll_position = compute_watch_indicators(price, bars_map.get(norm.full_code))

        pos = position_map.get(norm.full_code)
        cost = to_float(pos.get("cost")) if pos else None
        pnl_pct = round((price - cost) / cost * 100.0, 2) if (price is not None and cost and cost > 0) else None

        alerts = alert_counts.get(norm.full_code, 0) + (1 if doc.get("_legacy_alert") else 0)
        st = status_map.get(norm.full_code)
        if st is None or st.generated == 0:
            reports_status = "未生成"
        elif st.full_report.status == "已生成":
            reports_status = f"已生成 {st.generated}/10 份"
        else:
            sec_count = sum(1 for s in st.sections if s.status == "已生成")
            reports_status = f"已生成 {sec_count}/9 份"

        raw_name = quote.get("name")
        name = str(doc.get("name") or raw_name or norm.symbol)
        if raw_name and str(raw_name) not in {norm.symbol, norm.full_code}:
            name = str(doc.get("name") or raw_name)

        items.append(
            WatchItem(
                code=norm.full_code,
                name=name,
                price=price,
                change_pct=change_pct,
                turnover=turnover,
                dist_ma20=dist_ma20,
                boll_position=boll_position,
                cost=cost,
                pnl_pct=pnl_pct,
                remark=doc.get("remark"),
                alerts=alerts,
                reports_status=reports_status,
            )
        )

    return WatchlistListResponse(total=total, items=items, groups=groups, page=page, page_size=page_size)
