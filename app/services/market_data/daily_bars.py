"""
共享日线行情加载与技术指标计算（MA20 偏离 / BOLL 位置）

复用 tradingagents/utils/indicators.py 纯函数计算指标；
兼容 stock_db.stock_daily_technical（trade_date 为 datetime，数值为 Decimal128）
与 tradingagents.stock_daily_quotes（trade_date 为 YYYY-MM-DD 字符串）。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pandas as pd
from bson.decimal128 import Decimal128

from app.core.database import get_mongo_client
from app.services.market_data.symbol_utils import normalize_stock_code
from tradingagents.utils.indicators import IndicatorSpec, compute_many

logger = logging.getLogger(__name__)


def to_float(value: Any) -> Optional[float]:
    """安全转换 MongoDB 数值（含 Decimal128 / NaN / 空字符串）"""
    if value is None or value == "":
        return None
    if isinstance(value, Decimal128):
        value = value.to_decimal()
    try:
        result = float(value)
        return result if result == result else None
    except (TypeError, ValueError):
        return None


def _candidate_symbols(full_codes: Iterable[str]) -> Dict[str, str]:
    """构造数据库 symbol 候选 -> 标准 full_code 的映射"""
    mapping: Dict[str, str] = {}
    for raw in full_codes:
        try:
            norm = normalize_stock_code(raw)
        except ValueError:
            continue
        for cand in {norm.full_code, norm.symbol, norm.full_code.replace(".SH", ".SS")}:
            mapping[cand] = norm.full_code
    return mapping


def _records_to_frame(records: List[Dict[str, Any]]) -> Optional[pd.DataFrame]:
    if not records:
        return None
    rows = []
    for rec in records:
        close = to_float(rec.get("close"))
        if close is None or close <= 0:
            continue
        pct = to_float(rec.get("pct_chg"))
        rows.append(
            {
                "trade_date": rec.get("trade_date"),
                "open": to_float(rec.get("open")),
                "high": to_float(rec.get("high")),
                "low": to_float(rec.get("low")),
                "close": close,
                "volume": to_float(rec.get("volume") if rec.get("volume") is not None else rec.get("vol")),
                "amount": to_float(rec.get("amount")),
                "pct_chg": pct,
            }
        )
    if not rows:
        return None
    df = pd.DataFrame(rows)
    # trade_date 统一转字符串便于跨集合归并排序
    df["trade_date"] = df["trade_date"].astype(str).str.slice(0, 10)
    df = df.sort_values("trade_date").drop_duplicates(subset=["trade_date"], keep="last").reset_index(drop=True)
    return df


async def fetch_daily_bars(full_codes: List[str], limit: int = 60) -> Dict[str, pd.DataFrame]:
    """
    批量读取最近 limit 根日线，返回 {full_code: DataFrame(按日期升序)}。
    只读查询，不触发外部网络请求；无日线数据的股票不出现在返回字典中。
    """
    if not full_codes:
        return {}
    try:
        client = get_mongo_client()
    except RuntimeError:
        return {}

    cand_map = _candidate_symbols(full_codes)
    if not cand_map:
        return {}
    candidates = list(cand_map.keys())
    per_symbol_limit = max(1, int(limit))

    result: Dict[str, List[Dict[str, Any]]] = {}
    counts: Dict[str, int] = {}

    # 1. stock_db.stock_daily_technical（datetime trade_date，原生倒序排序）
    try:
        tech_col = client["stock_db"]["stock_daily_technical"]
        cursor = (
            tech_col.find(
                {"symbol": {"$in": candidates}},
                {"_id": 0, "symbol": 1, "trade_date": 1, "open": 1, "high": 1, "low": 1, "close": 1, "vol": 1, "amount": 1, "pct_chg": 1},
            )
            .sort("trade_date", -1)
            .limit(len(candidates) * per_symbol_limit)
        )
        async for doc in cursor:
            full_code = cand_map.get(str(doc.get("symbol")))
            if not full_code:
                continue
            if counts.get(full_code, 0) >= per_symbol_limit:
                continue
            result.setdefault(full_code, []).append(doc)
            counts[full_code] = counts.get(full_code, 0) + 1
    except Exception as exc:
        logger.debug("读取 stock_daily_technical 失败: %s", exc)

    # 2. tradingagents.stock_daily_quotes（字符串 trade_date）
    try:
        db = client["tradingagents"]
        if "stock_daily_quotes" in await db.list_collection_names():
            dq_col = db["stock_daily_quotes"]
            cursor = dq_col.find(
                {"$or": [{"full_symbol": {"$in": candidates}}, {"symbol": {"$in": candidates}}, {"code": {"$in": candidates}}]},
                {"_id": 0, "symbol": 1, "code": 1, "full_symbol": 1, "trade_date": 1, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1, "amount": 1, "pct_chg": 1},
            ).sort("trade_date", -1)
            async for doc in cursor:
                key = str(doc.get("full_symbol") or doc.get("symbol") or doc.get("code"))
                full_code = cand_map.get(key)
                if not full_code:
                    continue
                if counts.get(full_code, 0) >= per_symbol_limit:
                    continue
                result.setdefault(full_code, []).append(doc)
                counts[full_code] = counts.get(full_code, 0) + 1
    except Exception as exc:
        logger.debug("读取 stock_daily_quotes 失败: %s", exc)

    frames: Dict[str, pd.DataFrame] = {}
    for full_code, records in result.items():
        df = _records_to_frame(records)
        if df is not None and not df.empty:
            frames[full_code] = df.tail(per_symbol_limit).reset_index(drop=True)
    return frames


def compute_ma_boll(df: pd.DataFrame, price: Optional[float] = None) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    """
    使用共享指标库计算最新 MA20 与 BOLL(20, 2)。
    返回 (ma20, boll_mid, boll_upper, boll_lower)；数据不足时返回 (None, None, None, None)。
    """
    if df is None or df.empty or "close" not in df.columns:
        return None, None, None, None
    work = df[["close"]].copy()
    out = compute_many(
        work,
        [
            IndicatorSpec(name="ma", params={"n": 20}),
            IndicatorSpec(name="boll", params={"n": 20, "k": 2.0}),
        ],
    )
    last = out.iloc[-1]
    ma20 = to_float(last.get("ma20"))
    mid = to_float(last.get("boll_mid"))
    upper = to_float(last.get("boll_upper"))
    lower = to_float(last.get("boll_lower"))
    return ma20, mid, upper, lower


def classify_boll_position(price: float, upper: Optional[float], mid: Optional[float], lower: Optional[float]) -> Optional[str]:
    """根据现价在布林带中的相对位置给出中文标签"""
    if upper is None or lower is None or upper <= lower or price <= 0:
        return None
    ratio = (price - lower) / (upper - lower)
    if ratio >= 1.0:
        return "突破上轨"
    if ratio >= 0.85:
        return "上轨附近"
    if mid is not None:
        if ratio >= 0.55:
            return "中轨上方"
        if ratio >= 0.45:
            return "中轨附近"
    if ratio >= 0.15:
        return "偏向下轨"
    if ratio >= 0.0:
        return "下轨附近"
    return "跌破下轨"


def compute_watch_indicators(price: Optional[float], df: Optional[pd.DataFrame]) -> Tuple[Optional[str], Optional[str]]:
    """计算自选列表的 dist_ma20（如 -2.8%）与 boll_position（如下轨附近）"""
    ma20, mid, upper, lower = compute_ma_boll(df, price)
    current = price if price is not None and price > 0 else (to_float(df.iloc[-1]["close"]) if df is not None and not df.empty else None)
    if current is None:
        return None, None
    dist_ma20 = f"{(current - ma20) / ma20 * 100:+.1f}%" if ma20 and ma20 > 0 else None
    boll_pos = classify_boll_position(current, upper, mid, lower)
    return dist_ma20, boll_pos
