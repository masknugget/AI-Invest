"""
复盘日报路由（/api/v1/review/*）
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.models.dashboard import MarketType
from app.models.review import DailyReview, WeeklyItemCreate, WeeklyItemResponse
from app.routers.auth_db import get_current_user
from app.services.review.daily_service import get_daily_review
from app.services.review.overnight_service import get_overnight_review
from app.services.review.weekly_service import add_weekly_item

router = APIRouter()


@router.get("/review/daily", response_model=DailyReview, summary="AI 盘后预警复盘（收盘自动生成）")
async def get_daily_review_endpoint(
    date: Optional[date] = Query(default=None, description="复盘日期 YYYY-MM-DD，缺省今日"),
    user: dict = Depends(get_current_user),
) -> DailyReview:
    return await get_daily_review(user["id"], target_date=date)


@router.get("/review/overnight", response_model=DailyReview, summary="AI 隔夜复盘（归因 / 主线 / 资金 / 观察）")
async def get_overnight_review_endpoint(
    market: MarketType = Query(..., description="市场：us / hk / cn"),
    user: dict = Depends(get_current_user),
) -> DailyReview:
    return await get_overnight_review(user["id"], market=market)


@router.post("/review/weekly/items", response_model=WeeklyItemResponse, status_code=201, summary="加入本周复盘")
async def add_weekly_review_item(
    payload: WeeklyItemCreate,
    user: dict = Depends(get_current_user),
) -> WeeklyItemResponse:
    return await add_weekly_item(user["id"], payload)
