"""
股票搜索与个股行情/财报路由（/api/v1/stocks*）
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.models.analysis_task import AnalysisTaskCreateRequest, AnalysisTaskResponse
from app.models.report import SectionId, StockReportStatusResponse
from app.models.stock import FundamentalsResponse, StockQuoteDetail, StockSearchResponse
from app.services.analysis.task_orchestrator import create_task
from app.routers.auth_db import get_current_user
from app.services.market_data.fundamentals_service import get_fundamentals
from app.services.market_data.quote_service import get_stock_quote_detail
from app.services.market_data.search_service import search_stocks
from app.services.reports.status_service import get_stock_reports_status

router = APIRouter()


@router.get("/stocks/search", response_model=StockSearchResponse, summary="股票搜索（代码 / 拼音 / 简称）")
async def search_stock(
    q: str = Query(..., min_length=1, description="搜索词，如「茅台」「mt」「600519」"),
    limit: int = Query(default=10, ge=1, le=20),
    user: dict = Depends(get_current_user),
) -> StockSearchResponse:
    return await search_stocks(q, limit)


@router.get("/stocks/{code}/quote", response_model=StockQuoteDetail, summary="单股行情与估值快照")
async def get_stock_quote(
    code: str,
    user: dict = Depends(get_current_user),
) -> StockQuoteDetail:
    return await get_stock_quote_detail(code, user["id"])


@router.get("/stocks/{code}/fundamentals", response_model=FundamentalsResponse, summary="财务原始数据（报告数字回溯）")
async def get_stock_fundamentals(
    code: str,
    source: str = Query(default="f10", pattern="^(f10|ifind)$"),
    indicators: Optional[str] = Query(default=None, description="逗号分隔指标码"),
    periods: Optional[str] = Query(default=None, description="逗号分隔报告期年份"),
    user: dict = Depends(get_current_user),
) -> FundamentalsResponse:
    return await get_fundamentals(code, user["id"], source=source, indicators=indicators, periods=periods)


@router.get("/stocks/{code}/reports/status", response_model=StockReportStatusResponse, summary="个股报告生成状态汇总")
async def get_stock_report_status(
    code: str,
    user: dict = Depends(get_current_user),
) -> StockReportStatusResponse:
    return await get_stock_reports_status(code, user["id"])


@router.post(
    "/stocks/{code}/sections/{sectionId}/generate",
    response_model=AnalysisTaskResponse,
    status_code=202,
    summary="单项专项生成（九宫格生成按钮）",
)
async def generate_stock_section(
    code: str,
    sectionId: SectionId,
    user: dict = Depends(get_current_user),
) -> AnalysisTaskResponse:
    payload = AnalysisTaskCreateRequest(code=code, sections=[sectionId])
    return await create_task(user["id"], payload, kind="section")
