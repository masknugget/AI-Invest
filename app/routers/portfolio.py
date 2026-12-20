"""
持仓路由（/api/v1/watchlist/import 与 /api/v1/portfolio）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.models.portfolio import PortfolioImportRequest, PortfolioImportResponse, PortfolioResponse
from app.routers.auth_db import get_current_user
from app.services.portfolio.import_service import import_positions
from app.services.portfolio.service import get_portfolio

router = APIRouter()


@router.post("/watchlist/import", response_model=PortfolioImportResponse, summary="导入持仓")
async def import_portfolio_positions(
    payload: PortfolioImportRequest,
    user: dict = Depends(get_current_user),
) -> PortfolioImportResponse:
    return await import_positions(user["id"], payload)


@router.get("/portfolio", response_model=PortfolioResponse, summary="持仓与成本（实时盈亏）")
async def list_portfolio_positions(
    user: dict = Depends(get_current_user),
) -> PortfolioResponse:
    return await get_portfolio(user["id"])
