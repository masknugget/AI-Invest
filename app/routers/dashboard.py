"""
智能看板路由（/api/v1/dashboard/*）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.models.dashboard import (
    DashboardConfig,
    DashboardHotResponse,
    DashboardMarketsResponse,
    DashboardMovesResponse,
    DashboardSectorsResponse,
    DashboardSentimentResponse,
    MarketType,
)
from app.routers.auth_db import get_current_user
from app.services.dashboard.config_service import dashboard_config_service
from app.services.dashboard.precompute_service import load_card

router = APIRouter()


@router.get("/dashboard/config", response_model=DashboardConfig, summary="读取看板卡片配置")
async def get_dashboard_config(user: dict = Depends(get_current_user)) -> DashboardConfig:
    return await dashboard_config_service.get_config(user["id"])


@router.put("/dashboard/config", response_model=DashboardConfig, summary="保存看板卡片配置")
async def save_dashboard_config(
    payload: DashboardConfig,
    user: dict = Depends(get_current_user),
) -> DashboardConfig:
    return await dashboard_config_service.save_config(user["id"], payload)


@router.get("/dashboard/markets", response_model=DashboardMarketsResponse, summary="市场页签指数卡片")
async def get_dashboard_markets(
    market: MarketType = Query(..., description="市场：cn / hk / us"),
    user: dict = Depends(get_current_user),
) -> DashboardMarketsResponse:
    return await load_card(market, "markets", user["id"])


@router.get("/dashboard/sectors", response_model=DashboardSectorsResponse, summary="板块表现")
async def get_dashboard_sectors(
    market: MarketType = Query(..., description="市场：cn / hk / us"),
    user: dict = Depends(get_current_user),
) -> DashboardSectorsResponse:
    return await load_card(market, "sectors", user["id"])


@router.get("/dashboard/sentiment", response_model=DashboardSentimentResponse, summary="市场情绪雷达（六维评分）")
async def get_dashboard_sentiment(
    market: MarketType = Query(..., description="市场：cn / hk / us"),
    user: dict = Depends(get_current_user),
) -> DashboardSentimentResponse:
    return await load_card(market, "sentiment", user["id"])


@router.get("/dashboard/moves", response_model=DashboardMovesResponse, summary="盘中异动监控")
async def get_dashboard_moves(
    market: MarketType = Query(..., description="市场：cn / hk / us"),
    user: dict = Depends(get_current_user),
) -> DashboardMovesResponse:
    return await load_card(market, "moves", user["id"])


@router.get("/dashboard/hot", response_model=DashboardHotResponse, summary="热门股票热度榜")
async def get_dashboard_hot(
    market: MarketType = Query(..., description="市场：cn / hk / us"),
    user: dict = Depends(get_current_user),
) -> DashboardHotResponse:
    return await load_card(market, "hot", user["id"])
