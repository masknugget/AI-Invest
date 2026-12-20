"""
自选池路由（/api/v1/watchlist*）
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Response

from app.models.watchlist import (
    WatchlistAddRequest,
    WatchlistAddResponse,
    WatchlistGroupsUpdateRequest,
    WatchlistGroupsUpdateResponse,
    WatchlistListResponse,
)
from app.routers.auth_db import get_current_user
from app.services.watchlist.groups import save_groups
from app.services.watchlist.query_service import get_watchlist
from app.services.watchlist.service import add_watchlist, remove_watchlist

router = APIRouter()


@router.get("/watchlist", response_model=WatchlistListResponse, summary="自选列表（含分组过滤与报告状态列）")
async def list_watchlist(
    group: Optional[str] = Query(default=None, description="分组过滤，如 持仓 / 行业观察"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    user: dict = Depends(get_current_user),
) -> WatchlistListResponse:
    return await get_watchlist(user["id"], group=group, page=page, page_size=page_size)


@router.post("/watchlist", response_model=WatchlistAddResponse, summary="添加自选（幂等）")
async def create_watchlist_item(
    payload: WatchlistAddRequest,
    user: dict = Depends(get_current_user),
) -> WatchlistAddResponse:
    return await add_watchlist(user["id"], payload)


# 静态路径 /watchlist/groups 先于动态路径 /watchlist/{code} 注册
@router.put("/watchlist/groups", response_model=WatchlistGroupsUpdateResponse, summary="管理分组（重命名 / 排序 / 新建 / 删除）")
async def update_watchlist_groups(
    payload: WatchlistGroupsUpdateRequest,
    user: dict = Depends(get_current_user),
) -> WatchlistGroupsUpdateResponse:
    return await save_groups(user["id"], payload)


@router.delete("/watchlist/{code}", status_code=204, summary="移除自选")
async def delete_watchlist_item(
    code: str,
    user: dict = Depends(get_current_user),
) -> Response:
    await remove_watchlist(user["id"], code)
    return Response(status_code=204)
