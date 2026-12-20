"""
自选池基础服务：幂等添加、移除，并双向同步旧版 users.favorite_stocks 偏好
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from bson import ObjectId

from app.core.database import get_mongo_db
from app.core.v1_response import bad_request
from app.models.watchlist import WatchlistAddRequest, WatchlistAddResponse
from app.services.market_data.symbol_utils import NormalizedSymbol, build_db_code_filter, normalize_stock_code
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

WATCHLISTS_COLLECTION = "watchlists"
DEFAULT_GROUP = "默认"
DEFAULT_GROUPS = ["持仓", "行业观察", "题材跟踪"]

_MARKET_LABELS = {"CN": "A股", "HK": "港股", "US": "美股"}


async def ensure_watchlist_indexes() -> None:
    db = get_mongo_db()
    await db[WATCHLISTS_COLLECTION].create_index([("user_id", 1), ("code", 1)], unique=True)
    await db[WATCHLISTS_COLLECTION].create_index([("user_id", 1), ("group", 1)])


async def resolve_user_filter(user_id: str) -> Dict[str, Any]:
    """构造 users 集合查询条件（兼容 ObjectId 主键与 username）"""
    if ObjectId.is_valid(user_id):
        return {"$or": [{"_id": ObjectId(user_id)}, {"username": user_id}]}
    return {"username": user_id}


async def lookup_stock_meta(norm: NormalizedSymbol) -> Dict[str, Any]:
    """从本地基础信息/行情集合查询股票名称与行业"""
    db = get_mongo_db()
    code_filter = build_db_code_filter(norm)
    basic = await db["stock_basic_info"].find_one(code_filter, {"name": 1, "industry": 1})
    quote = None
    if basic is None:
        quote = await db["market_quotes"].find_one(code_filter, {"name": 1})
    name = str((basic or {}).get("name") or (quote or {}).get("name") or norm.symbol)
    return {"name": name, "industry": (basic or {}).get("industry")}


async def get_legacy_favorites(user_id: str) -> List[Dict[str, Any]]:
    db = get_mongo_db()
    user_doc = await db["users"].find_one(await resolve_user_filter(user_id), {"favorite_stocks": 1})
    return list((user_doc or {}).get("favorite_stocks") or [])


async def add_watchlist(user_id: str, payload: WatchlistAddRequest) -> WatchlistAddResponse:
    """幂等添加自选：重复添加返回 already_exists=True，并同步 users.favorite_stocks"""
    try:
        norm = normalize_stock_code(payload.code)
    except ValueError as exc:
        raise bad_request(str(exc)) from exc

    db = get_mongo_db()
    await ensure_watchlist_indexes()
    group = (payload.group or "").strip() or None
    remark = (payload.remark or "").strip() or None

    meta = await lookup_stock_meta(norm)
    now = now_tz()

    existing = await db[WATCHLISTS_COLLECTION].find_one({"user_id": user_id, "code": norm.full_code})
    legacy_favs = await get_legacy_favorites(user_id)
    legacy_hit = any(
        str(f.get("stock_code")) in {norm.symbol, norm.full_code} for f in legacy_favs if f.get("stock_code")
    )

    if existing is not None:
        updates: Dict[str, Any] = {"updated_at": now}
        if group is not None:
            updates["group"] = group
        if remark is not None:
            updates["remark"] = remark
        await db[WATCHLISTS_COLLECTION].update_one({"_id": existing["_id"]}, {"$set": updates})
        already_exists = True
    else:
        already_exists = legacy_hit
        await db[WATCHLISTS_COLLECTION].insert_one(
            {
                "user_id": user_id,
                "code": norm.full_code,
                "symbol": norm.symbol,
                "market": norm.market,
                "name": meta["name"],
                "group": group or DEFAULT_GROUP,
                "remark": remark,
                "created_at": now,
                "updated_at": now,
            }
        )

    # 同步旧版 users.favorite_stocks（结构严格对齐 FavoriteStock 模型，不改变集合文档结构）
    if not legacy_hit:
        fav_entry = {
            "stock_code": norm.symbol,
            "stock_name": meta["name"],
            "market": _MARKET_LABELS.get(norm.market, "A股"),
            "added_at": now,
            "tags": [group] if group else [],
            "notes": remark or "",
            "alert_price_high": None,
            "alert_price_low": None,
        }
        await db["users"].update_one(await resolve_user_filter(user_id), {"$push": {"favorite_stocks": fav_entry}})

    message = "已在自选中，已同步本机偏好" if already_exists else "已加入自选，已同步本机偏好"
    return WatchlistAddResponse(added=not already_exists, already_exists=already_exists, message=message)


async def remove_watchlist(user_id: str, code: str) -> None:
    """移除自选（不影响历史报告），同步移除 users.favorite_stocks 中对应项"""
    try:
        norm = normalize_stock_code(code)
    except ValueError as exc:
        raise bad_request(str(exc)) from exc

    db = get_mongo_db()
    candidates = [norm.full_code, norm.symbol]
    await db[WATCHLISTS_COLLECTION].delete_many({"user_id": user_id, "code": {"$in": candidates}})
    await db["users"].update_one(
        await resolve_user_filter(user_id),
        {"$pull": {"favorite_stocks": {"stock_code": {"$in": candidates}}}},
    )
