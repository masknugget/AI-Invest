"""
通知设置服务（合并推送 / 静默时段 / 智能降噪 / 每日摘要）
"""

from __future__ import annotations

from app.core.database import get_mongo_db
from app.models.notification_setting import NotificationSettings
from app.utils.timezone import now_tz

NOTIFICATION_SETTINGS_COLLECTION = "notification_settings"


class NotificationSettingsService:
    """用户通知设置读写"""

    async def ensure_indexes(self) -> None:
        db = get_mongo_db()
        await db[NOTIFICATION_SETTINGS_COLLECTION].create_index("user_id", unique=True)

    async def get_settings(self, user_id: str) -> NotificationSettings:
        db = get_mongo_db()
        doc = await db[NOTIFICATION_SETTINGS_COLLECTION].find_one({"user_id": user_id})
        if not doc:
            return NotificationSettings()
        return NotificationSettings(
            merge_push=bool(doc.get("merge_push", True)),
            quiet_hours=str(doc.get("quiet_hours", "12:30-15:00")),
            smart_denoise=bool(doc.get("smart_denoise", True)),
            daily_digest=bool(doc.get("daily_digest", False)),
        )

    async def save_settings(self, user_id: str, settings: NotificationSettings) -> NotificationSettings:
        db = get_mongo_db()
        await self.ensure_indexes()
        await db[NOTIFICATION_SETTINGS_COLLECTION].update_one(
            {"user_id": user_id},
            {
                "$set": {
                    "merge_push": settings.merge_push,
                    "quiet_hours": settings.quiet_hours,
                    "smart_denoise": settings.smart_denoise,
                    "daily_digest": settings.daily_digest,
                    "updated_at": now_tz(),
                },
                "$setOnInsert": {"created_at": now_tz()},
            },
            upsert=True,
        )
        return settings


notification_settings_service = NotificationSettingsService()
