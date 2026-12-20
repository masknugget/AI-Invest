"""
热门股票热度榜服务：优先读取批处理推荐结果，否则按成交额/换手/量比计算综合热度，带 60s 缓存
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Tuple

from app.core.database import get_mongo_client, get_mongo_db
from app.models.dashboard import DashboardHotResponse, HotItem
from app.services.dashboard.snapshot import load_market_quotes
from app.services.market_data.daily_bars import to_float

_HOT_CACHE_TTL = 60.0
_hot_cache: Dict[str, Tuple[float, DashboardHotResponse]] = {}

_MARKET_SOURCES = {
    "cn": "本地行情库 · 成交额/换手/量比综合热度",
    "hk": "港股行情库 · 活跃度综合热度",
    "us": "美股行情库 · 中概与活跃股综合热度",
}


def _percentile_ranks(values: List[float]) -> List[float]:
    if not values:
        return []
    ordered = sorted(values)
    n = len(ordered)
    if n == 1:
        return [100.0]
    ranks = []
    for v in values:
        # 二分查找排名
        import bisect

        ranks.append(bisect.bisect_left(ordered, v) / (n - 1) * 100.0)
    return ranks


async def _load_recommended_hot(market: str) -> List[HotItem]:
    """若存在推荐批处理结果，则结合最新行情生成热度榜"""
    if market != "cn":
        return []
    try:
        client = get_mongo_client()
        rec_db = client["recommendations"]
        if "daily_stock_recommendations" not in await rec_db.list_collection_names():
            return []
        recs = await rec_db["daily_stock_recommendations"].find({}).sort("overall_score", -1).limit(20).to_list(length=20)
        if not recs:
            return []
        db = get_mongo_db()
        symbols = [str(r.get("symbol") or r.get("code") or "") for r in recs]
        quotes = await db["market_quotes"].find({"code": {"$in": symbols}}).to_list(length=50)
        qmap = {str(q.get("code")): q for q in quotes}
        items: List[HotItem] = []
        for r in recs:
            sym = str(r.get("symbol") or r.get("code") or "")
            q = qmap.get(sym, {})
            pct = to_float(q.get("pct_chg"))
            if pct is None:
                continue
            items.append(
                HotItem(
                    name=str(q.get("name") or r.get("name") or sym),
                    change_pct=round(pct / 100.0, 6),
                    code=sym,
                    heat_score=to_float(r.get("overall_score")),
                )
            )
        return items
    except Exception:
        return []


async def get_hot_stocks(market: str, user_id: str) -> DashboardHotResponse:
    market = market.lower()
    now = time.monotonic()
    cached = _hot_cache.get(market)
    if cached and now - cached[0] < _HOT_CACHE_TTL:
        return cached[1]

    recommended = await _load_recommended_hot(market)
    if recommended:
        result = DashboardHotResponse(source="每日推荐批处理 + 本地实时行情", items=recommended)
        _hot_cache[market] = (now, result)
        return result

    quotes = await load_market_quotes(market)
    valid = [q for q in quotes if to_float(q.get("pct_chg") if q.get("pct_chg") is not None else q.get("change_percent")) is not None]
    if not valid:
        result = DashboardHotResponse(source=_MARKET_SOURCES.get(market, "本地行情库"), items=[])
        _hot_cache[market] = (now, result)
        return result

    amounts = [to_float(q.get("amount")) or 0.0 for q in valid]
    turnovers = [to_float(q.get("turnover_rate")) or 0.0 for q in valid]
    amount_ranks = _percentile_ranks(amounts)
    turnover_ranks = _percentile_ranks(turnovers)

    scored: List[HotItem] = []
    for idx, q in enumerate(valid):
        pct = to_float(q.get("pct_chg") if q.get("pct_chg") is not None else q.get("change_percent")) or 0.0
        vr = to_float(q.get("volume_ratio")) or 1.0
        heat = (
            0.40 * amount_ranks[idx]
            + 0.25 * turnover_ranks[idx]
            + 0.20 * min(vr / 5.0, 1.0) * 100.0
            + 0.15 * min(abs(pct) / 10.0, 1.0) * 100.0
        )
        code = str(q.get("full_symbol") or q.get("code") or q.get("symbol") or "")
        name = str(q.get("name") or code)
        if market == "us" and name == str(q.get("code") or ""):
            name = f"{name} {code}"
        scored.append(
            HotItem(
                name=name,
                change_pct=round(pct / 100.0, 6),
                code=code,
                heat_score=round(heat, 1),
            )
        )

    scored.sort(key=lambda x: x.heat_score or 0.0, reverse=True)
    result = DashboardHotResponse(source=_MARKET_SOURCES.get(market, "本地行情库"), items=scored[:20])
    _hot_cache[market] = (now, result)
    return result


def clear_hot_cache() -> None:
    _hot_cache.clear()
