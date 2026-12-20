"""
通知设置路由（/api/v1/notification/settings）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.models.notification_setting import NotificationSettings
from app.routers.auth_db import get_current_user
from app.services.notifications.settings_service import notification_settings_service

router = APIRouter()


@router.get("/notification/settings", response_model=NotificationSettings, summary="读取通知设置")
async def get_notification_settings(user: dict = Depends(get_current_user)) -> NotificationSettings:
    return await notification_settings_service.get_settings(user["id"])


@router.put("/notification/settings", response_model=NotificationSettings, summary="保存通知设置")
async def save_notification_settings(
    payload: NotificationSettings,
    user: dict = Depends(get_current_user),
) -> NotificationSettings:
    return await notification_settings_service.save_settings(user["id"], payload)
