"""
本周复盘条目服务（报告详情页「加入本周复盘」）
"""

from __future__ import annotations

from app.core.database import get_mongo_db
from app.models.review import WeeklyItemCreate, WeeklyItemResponse
from app.services.reports.service import get_report
from app.utils.timezone import now_tz

WEEKLY_ITEMS_COLLECTION = "weekly_review_items"


async def add_weekly_item(user_id: str, payload: WeeklyItemCreate) -> WeeklyItemResponse:
    # 校验报告存在且归属当前用户
    report = await get_report(payload.report_id, user_id, mode="pro")
    now = now_tz()
    week = now.strftime("%G-W%V")

    db = get_mongo_db()
    await db[WEEKLY_ITEMS_COLLECTION].create_index([("user_id", 1), ("week", 1), ("report_id", 1)], unique=True)
    await db[WEEKLY_ITEMS_COLLECTION].update_one(
        {"user_id": user_id, "week": week, "report_id": payload.report_id},
        {
            "$set": {
                "code": report.code,
                "section": report.section,
                "conclusion": report.conclusion,
                "note": payload.note,
                "updated_at": now,
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )
    return WeeklyItemResponse(added=True, report_id=payload.report_id, week=week, message="已加入本周复盘")
