"""
板块表现服务：按行业/ETF 口径聚合涨跌与成分股异动
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List

from app.core.database import get_mongo_db
from app.models.dashboard import DashboardSectorsResponse, SectorItem
from app.services.dashboard.snapshot import load_market_quotes
from app.services.market_data.daily_bars import to_float
from app.services.market_data.symbol_utils import normalize_stock_code


async def _load_industry_rows(market: str) -> List[Dict[str, Any]]:
    db = get_mongo_db()
    if market == "cn" and "stock_screening_view" in await db.list_collection_names():
        rows = await db["stock_screening_view"].find(
            {},
            {"_id": 0, "code": 1, "name": 1, "industry": 1, "pct_chg": 1, "close": 1, "amount": 1},
        ).to_list(length=10000)
        if rows:
            return rows

    # 回退：stock_basic_info + market_quotes
    quotes = await load_market_quotes(market)
    basic_map: Dict[str, Dict[str, Any]] = {}
    async for b in db["stock_basic_info"].find({}, {"_id": 0, "code": 1, "full_symbol": 1, "name": 1, "industry": 1}):
        for key in (b.get("full_symbol"), b.get("code")):
            if key:
                basic_map[str(key)] = b

    rows: List[Dict[str, Any]] = []
    for q in quotes:
        code = str(q.get("code") or q.get("symbol") or "")
        basic = basic_map.get(str(q.get("full_symbol"))) or basic_map.get(code) or {}
        rows.append(
            {
                "code": code,
                "name": q.get("name") or basic.get("name") or code,
                "industry": basic.get("industry"),
                "pct_chg": q.get("pct_chg") if q.get("pct_chg") is not None else q.get("change_percent"),
                "close": q.get("current_price") or q.get("close"),
                "amount": q.get("amount"),
            }
        )
    return rows


async def get_sector_performance(market: str, user_id: str) -> DashboardSectorsResponse:
    rows = await _load_industry_rows(market.lower())
    buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in rows:
        industry = str(row.get("industry") or "").strip()
        pct = to_float(row.get("pct_chg"))
        if not industry or pct is None:
            continue
        buckets[industry].append(row)

    sectors: List[SectorItem] = []
    for industry, members in buckets.items():
        if len(members) < 2:
            continue
        avg_pct = sum(float(m["pct_chg"]) for m in members) / len(members)
        ranked = sorted(members, key=lambda m: float(m["pct_chg"]), reverse=True)
        movers: List[str] = []
        for m in ranked[:2]:
            try:
                display_code = normalize_stock_code(str(m.get("code") or "")).full_code
            except ValueError:
                display_code = str(m.get("code") or "")
            mname = str(m.get("name") or display_code)
            if mname == display_code or not mname:
                label = display_code
            else:
                label = f"{mname} {display_code}" if market != "cn" else mname
            movers.append(f"{label} {float(m['pct_chg']):+.1f}%")
        sectors.append(
            SectorItem(
                name=industry,
                change_pct=round(avg_pct / 100.0, 6),
                top_movers=movers,
            )
        )

    sectors.sort(key=lambda s: s.change_pct, reverse=True)
    strongest = f"{sectors[0].name} {sectors[0].change_pct * 100:+.2f}%" if sectors else ""
    weakest = f"{sectors[-1].name} {sectors[-1].change_pct * 100:+.2f}%" if sectors else ""
    return DashboardSectorsResponse(strongest=strongest, weakest=weakest, sectors=sectors)
