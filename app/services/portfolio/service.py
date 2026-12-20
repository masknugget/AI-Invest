"""
持仓查询服务：按当前 JWT 用户隔离，聚合最新行情计算实时盈亏
"""

from __future__ import annotations

from typing import Any, Dict, List

from app.core.database import get_mongo_db
from app.models.portfolio import PortfolioPosition, PortfolioResponse
from app.services.market_data.daily_bars import to_float
from app.services.market_data.symbol_utils import build_db_code_filter, normalize_stock_code
from app.services.portfolio.import_service import PORTFOLIOS_COLLECTION
from app.services.watchlist.service import resolve_user_filter


async def _load_positions(user_id: str) -> List[Dict[str, Any]]:
    db = get_mongo_db()
    docs = await db[PORTFOLIOS_COLLECTION].find({"user_id": user_id}).to_list(length=500)
    if docs:
        return docs

    # 只读兼容旧版组合诊断持仓记录（若包含成本与股数）
    if "p_advisor_portfolio_codes" in await db.list_collection_names():
        legacy = await db["p_advisor_portfolio_codes"].find_one(
            await resolve_user_filter(user_id), sort=[("date_time", -1)]
        )
        if legacy and isinstance(legacy.get("data"), list):
            return [row for row in legacy["data"] if isinstance(row, dict) and row.get("code")]
    return []


async def get_portfolio(user_id: str) -> PortfolioResponse:
    db = get_mongo_db()
    docs = await _load_positions(user_id)
    if not docs:
        return PortfolioResponse(positions=[])

    norms = {}
    for doc in docs:
        try:
            norm = normalize_stock_code(str(doc.get("code")))
            norms[norm.full_code] = (norm, doc)
        except ValueError:
            continue

    if not norms:
        return PortfolioResponse(positions=[])

    # 批量拉取行情快照
    symbols = [n.symbol for n, _ in norms.values()]
    full_codes = list(norms.keys())
    quote_map: Dict[str, Dict[str, Any]] = {}
    cursor = db["market_quotes"].find(
        {"$or": [{"code": {"$in": symbols}}, {"symbol": {"$in": symbols}}, {"full_symbol": {"$in": full_codes}}]}
    )
    async for q in cursor:
        for key in (q.get("full_symbol"), q.get("code"), q.get("symbol")):
            if key:
                quote_map[str(key)] = q

    positions: List[PortfolioPosition] = []
    for full_code, (norm, doc) in norms.items():
        cost = to_float(doc.get("cost"))
        shares_raw = to_float(doc.get("shares"))
        if cost is None or cost <= 0 or shares_raw is None or shares_raw <= 0:
            continue
        shares = int(shares_raw)
        quote = quote_map.get(norm.full_code) or quote_map.get(norm.symbol) or {}
        price = to_float(quote.get("current_price") or quote.get("price") or quote.get("close"))
        name = doc.get("name") or quote.get("name") or norm.symbol
        market_value = round(price * shares, 2) if price is not None else None
        # 契约示例 pnl_pct=5.3 表示 +5.3%
        pnl_pct = round((price - cost) / cost * 100.0, 2) if price is not None else None
        positions.append(
            PortfolioPosition(
                code=norm.full_code,
                name=str(name),
                cost=cost,
                shares=shares,
                price=price,
                market_value=market_value,
                pnl_pct=pnl_pct,
            )
        )

    return PortfolioResponse(positions=positions)
