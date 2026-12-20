"""
批量行情快照路由（/api/v1/quotes*）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.models.stock import BatchQuoteResponse
from app.routers.auth_db import get_current_user
from app.services.market_data.quote_service import get_batch_quotes

router = APIRouter()


@router.get("/quotes/batch", response_model=BatchQuoteResponse, summary="批量行情快照（自选列表首屏）")
async def batch_quotes(
    codes: str = Query(..., description="逗号分隔代码，如 600519.SH,00700.HK"),
    user: dict = Depends(get_current_user),
) -> BatchQuoteResponse:
    return await get_batch_quotes(codes, user["id"])
