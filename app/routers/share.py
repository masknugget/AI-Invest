"""
分享传播统计路由（/api/v1/share/*）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.models.share import ShareEventCreate, ShareStatsResponse
from app.routers.auth_db import get_current_user
from app.services.share.stats_service import get_share_stats, record_share_event

router = APIRouter()


@router.get("/share/stats", response_model=ShareStatsResponse, summary="分享卡片传播统计（本周漏斗）")
async def get_share_funnel_stats(user: dict = Depends(get_current_user)) -> ShareStatsResponse:
    return await get_share_stats(user["id"])


@router.post("/share/events", summary="记录分享/打开/安装漏斗事件埋点")
async def create_share_event(
    payload: ShareEventCreate,
    user: dict = Depends(get_current_user),
) -> dict:
    await record_share_event(user["id"], payload)
    return {"recorded": True}
