"""
券商通道条件单路由（/api/v1/orders）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.models.order import OrderCreateRequest, OrderCreateResponse
from app.routers.auth_db import get_current_user
from app.services.orders.service import submit_order

router = APIRouter()


@router.post("/orders", response_model=OrderCreateResponse, status_code=202, summary="提交券商通道条件单（首单人工确认）")
async def create_broker_order(
    payload: OrderCreateRequest,
    user: dict = Depends(get_current_user),
) -> OrderCreateResponse:
    return await submit_order(user["id"], payload)
