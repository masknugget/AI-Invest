"""
报告中心路由（/api/v1/reports*）

注意：不改动旧版未挂载的 app/routers/reports.py。
静态路径 /reports/exports/{exportId}/download 先于 /reports/{reportId} 注册。
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from fastapi.responses import FileResponse

from app.models.analysis_task import AnalysisTaskResponse
from app.models.report import (
    FinancialChecksResponse,
    ReportExportRequest,
    ReportExportResponse,
    ReportResponse,
)
from app.routers.auth_db import get_current_user
from app.services.reports.export_service import get_export_file, request_export
from app.services.reports.service import get_report, get_report_checks, regenerate_report

router = APIRouter()


@router.get("/reports/exports/{exportId}/download", summary="下载已导出的报告 PDF")
async def download_exported_report(
    exportId: str,
    user: dict = Depends(get_current_user),
) -> FileResponse:
    file_path, filename = await get_export_file(exportId, user["id"])
    return FileResponse(path=str(file_path), media_type="application/pdf", filename=filename)


@router.get("/reports/{reportId}", response_model=ReportResponse, summary="读取报告（白话版 / 专业版）")
async def read_report(
    reportId: str,
    mode: str = "plain",
    user: dict = Depends(get_current_user),
) -> ReportResponse:
    if mode not in {"plain", "pro"}:
        from app.core.v1_response import bad_request

        raise bad_request("mode 仅支持 plain 或 pro")
    return await get_report(reportId, user["id"], mode=mode)


@router.post("/reports/{reportId}/export", response_model=ReportExportResponse, summary="导出 PDF")
async def export_report_pdf(
    reportId: str,
    payload: ReportExportRequest = Body(default=ReportExportRequest()),
    user: dict = Depends(get_current_user),
) -> ReportExportResponse:
    return await request_export(reportId, user["id"], mode=payload.mode)


@router.post("/reports/{reportId}/regenerate", response_model=AnalysisTaskResponse, status_code=202, summary="重新生成报告")
async def regenerate_report_task(
    reportId: str,
    user: dict = Depends(get_current_user),
) -> AnalysisTaskResponse:
    return await regenerate_report(reportId, user["id"])


@router.get("/reports/{reportId}/checks", response_model=FinancialChecksResponse, summary="财务异常自检（规则引擎）")
async def get_report_financial_checks(
    reportId: str,
    user: dict = Depends(get_current_user),
) -> FinancialChecksResponse:
    return await get_report_checks(reportId, user["id"])
