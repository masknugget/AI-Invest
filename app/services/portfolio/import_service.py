"""
持仓导入服务：批量校验成本/股数，幂等 upsert 持仓，并联动加入自选「持仓」分组
"""

from __future__ import annotations

import logging

from app.core.database import get_mongo_db
from app.models.portfolio import PortfolioImportRequest, PortfolioImportResponse
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.watchlist.service import ensure_watchlist_indexes, lookup_stock_meta
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

PORTFOLIOS_COLLECTION = "portfolios"


async def ensure_portfolio_indexes() -> None:
    db = get_mongo_db()
    await db[PORTFOLIOS_COLLECTION].create_index([("user_id", 1), ("code", 1)], unique=True)


async def import_positions(user_id: str, payload: PortfolioImportRequest) -> PortfolioImportResponse:
    db = get_mongo_db()
    await ensure_portfolio_indexes()
    await ensure_watchlist_indexes()

    imported = 0
    skipped: list[str] = []
    now = now_tz()

    for item in payload.positions:
        raw_code = (item.code or "").strip()
        try:
            norm = normalize_stock_code(raw_code)
        except ValueError as exc:
            skipped.append(f"{raw_code or '(空代码)'}: {exc}")
            continue

        if item.cost <= 0:
            skipped.append(f"{norm.full_code}: 成本价必须大于 0")
            continue
        if item.shares <= 0:
            skipped.append(f"{norm.full_code}: 持仓股数必须大于 0")
            continue

        meta = await lookup_stock_meta(norm)
        await db[PORTFOLIOS_COLLECTION].update_one(
            {"user_id": user_id, "code": norm.full_code},
            {
                "$set": {
                    "symbol": norm.symbol,
                    "market": norm.market,
                    "name": meta["name"],
                    "cost": float(item.cost),
                    "shares": int(item.shares),
                    "updated_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )

        # 若尚未加入自选，则自动加入「持仓」分组；已在自选中的保留原分组与备注
        existing_watch = await db["watchlists"].find_one({"user_id": user_id, "code": norm.full_code}, {"_id": 1})
        if existing_watch is None:
            await db["watchlists"].update_one(
                {"user_id": user_id, "code": norm.full_code},
                {
                    "$set": {
                        "symbol": norm.symbol,
                        "market": norm.market,
                        "name": meta["name"],
                        "updated_at": now,
                    },
                    "$setOnInsert": {
                        "group": "持仓",
                        "remark": None,
                        "created_at": now,
                    },
                },
                upsert=True,
            )
        imported += 1

    return PortfolioImportResponse(imported=imported, skipped=skipped)
