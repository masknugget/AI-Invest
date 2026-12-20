"""
分享卡片传播漏斗统计（分享 → 打开 → 新增安装，按 ISO 周聚合）
"""

from __future__ import annotations

from app.core.database import get_mongo_db
from app.models.share import ShareEventCreate, ShareEventType, ShareStatsResponse
from app.utils.timezone import now_tz

SHARE_EVENTS_COLLECTION = "share_events"


async def record_share_event(user_id: str, payload: ShareEventCreate, owner_id: str = "") -> None:
    db = get_mongo_db()
    now = now_tz()
    await db[SHARE_EVENTS_COLLECTION].create_index([("user_id", 1), ("week", 1), ("event_type", 1)])
    await db[SHARE_EVENTS_COLLECTION].insert_one(
        {
            "event_type": payload.event_type,
            "user_id": user_id,
            "owner_id": owner_id or user_id,
            "target_type": payload.target_type,
            "target_id": payload.target_id,
            "week": now.strftime("%G-W%V"),
            "created_at": now,
        }
    )


async def get_share_stats(user_id: str) -> ShareStatsResponse:
    db = get_mongo_db()
    week = now_tz().strftime("%G-W%V")
    counts = {"shared": 0, "opened": 0, "installed": 0}
    if SHARE_EVENTS_COLLECTION in await db.list_collection_names():
        async for doc in db[SHARE_EVENTS_COLLECTION].find({"owner_id": user_id, "week": week}):
            et = doc.get("event_type")
            if et in counts:
                counts[et] += 1
    return ShareStatsResponse(shared=counts["shared"], opened=counts["opened"], installed=counts["installed"], week=week)
