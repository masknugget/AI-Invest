"""
自选分组管理：新建 / 重命名 / 排序 / 删除（单文档原子更新 + 组内股票归属联动）
"""

from __future__ import annotations

from typing import Dict, List

from app.core.database import get_mongo_db
from app.core.v1_response import bad_request
from app.models.watchlist import WatchlistGroupItem, WatchlistGroupsUpdateRequest, WatchlistGroupsUpdateResponse
from app.services.watchlist.service import DEFAULT_GROUP, DEFAULT_GROUPS, WATCHLISTS_COLLECTION
from app.utils.timezone import now_tz

WATCHLIST_GROUPS_COLLECTION = "watchlist_groups"


async def get_groups(user_id: str) -> List[WatchlistGroupItem]:
    """读取用户分组；未保存过时返回默认分组与自选池中已出现的分组"""
    db = get_mongo_db()
    doc = await db[WATCHLIST_GROUPS_COLLECTION].find_one({"user_id": user_id})
    if doc and isinstance(doc.get("groups"), list):
        items = [WatchlistGroupItem(**g) for g in doc["groups"] if isinstance(g, dict) and g.get("name")]
        return sorted(items, key=lambda x: x.order)

    names = list(DEFAULT_GROUPS)
    async for row in db[WATCHLISTS_COLLECTION].find({"user_id": user_id}, {"group": 1}):
        g = (row.get("group") or "").strip()
        if g and g != DEFAULT_GROUP and g not in names:
            names.append(g)
    return [WatchlistGroupItem(name=name, order=idx) for idx, name in enumerate(names)]


async def save_groups(user_id: str, payload: WatchlistGroupsUpdateRequest) -> WatchlistGroupsUpdateResponse:
    """
    保存分组列表（单文档原子 upsert）。
    - 同名同位置视为排序；
    - 同一排序位置旧名换新名视为重命名，联动更新自选股票的分组；
    - 被移除分组下的股票自动归入「默认」分组，避免数据丢失。
    """
    names = [g.name for g in payload.groups]
    if len(set(names)) != len(names):
        raise bad_request("分组名称不能重复")
    if DEFAULT_GROUP in names:
        raise bad_request(f"「{DEFAULT_GROUP}」为系统保留分组，无需手动创建")

    ordered = sorted(enumerate(payload.groups), key=lambda pair: (pair[1].order, pair[0]))
    normalized = [
        WatchlistGroupItem(name=item.name, order=pos)
        for pos, (_, item) in enumerate(ordered)
    ]

    db = get_mongo_db()
    await db[WATCHLIST_GROUPS_COLLECTION].create_index("user_id", unique=True)
    old_doc = await db[WATCHLIST_GROUPS_COLLECTION].find_one({"user_id": user_id})
    if old_doc and isinstance(old_doc.get("groups"), list):
        old_groups = list(old_doc["groups"])
    else:
        # 首次保存分组时，以当前默认分组 + 自选池已有分组作为基线，支持直接重命名已有分组
        old_groups = [g.model_dump() for g in await get_groups(user_id)]
    old_by_order: Dict[int, str] = {
        int(g.get("order", idx)): str(g.get("name")) for idx, g in enumerate(old_groups) if g.get("name")
    }
    old_names = set(old_by_order.values())
    new_names = set(names)

    renamed: Dict[str, str] = {}
    for item in normalized:
        prev_name = old_by_order.get(item.order)
        if prev_name and prev_name != item.name and prev_name not in new_names and item.name not in old_names:
            renamed[prev_name] = item.name

    for old_name, new_name in renamed.items():
        await db[WATCHLISTS_COLLECTION].update_many(
            {"user_id": user_id, "group": old_name},
            {"$set": {"group": new_name, "updated_at": now_tz()}},
        )

    removed = old_names - new_names - set(renamed.keys())
    if removed:
        await db[WATCHLISTS_COLLECTION].update_many(
            {"user_id": user_id, "group": {"$in": list(removed)}},
            {"$set": {"group": DEFAULT_GROUP, "updated_at": now_tz()}},
        )

    await db[WATCHLIST_GROUPS_COLLECTION].update_one(
        {"user_id": user_id},
        {
            "$set": {"groups": [g.model_dump() for g in normalized], "updated_at": now_tz()},
            "$setOnInsert": {"created_at": now_tz()},
        },
        upsert=True,
    )
    return WatchlistGroupsUpdateResponse(saved=True, groups=normalized)
