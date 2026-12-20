"""
报告 PDF 导出服务：复用 app/utils/report_exporter.py，异步生成并提供鉴权下载
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from app.core.database import get_mongo_db
from app.core.v1_response import V1Error, data_unavailable, not_found
from app.models.report import ReportExportResponse, ReportResponse
from app.services.reports.service import get_report
from app.utils.report_exporter import report_exporter
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

REPORT_EXPORTS_COLLECTION = "report_exports"
# 导出目录放在项目根目录 data/exports（已 gitignore，且不在 app/ 下避免触发 uvicorn --reload）
EXPORT_DIR = Path(__file__).resolve().parents[3] / "data" / "exports"


async def ensure_export_indexes() -> None:
    db = get_mongo_db()
    await db[REPORT_EXPORTS_COLLECTION].create_index("export_id", unique=True)
    await db[REPORT_EXPORTS_COLLECTION].create_index([("user_id", 1), ("created_at", -1)])


def _render_pdf_sync(report: ReportResponse, output_path: Path) -> None:
    """在线程池中调用现有 ReportExporter 生成 PDF"""
    report_doc: Dict[str, Any] = {
        "stock_symbol": report.code,
        "analysis_date": report.generated_at,
        "analysts": ["TradingAgents 多智能体"],
        "research_depth": 1,
        "summary": report.conclusion,
        "reports": {report.section: report.body_markdown},
    }
    pdf_bytes = report_exporter.generate_pdf_report(report_doc)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(pdf_bytes)


async def _run_export(export_id: str, report: ReportResponse) -> None:
    db = get_mongo_db()
    output_path = EXPORT_DIR / f"{export_id}.pdf"
    try:
        await asyncio.to_thread(_render_pdf_sync, report, output_path)
        await db[REPORT_EXPORTS_COLLECTION].update_one(
            {"export_id": export_id},
            {
                "$set": {
                    "status": "done",
                    "file_path": str(output_path),
                    "download_url": f"/api/v1/reports/exports/{export_id}/download",
                    "completed_at": now_tz(),
                }
            },
        )
    except Exception as exc:
        logger.warning("报告 %s 导出 PDF 失败: %s", report.report_id, exc)
        await db[REPORT_EXPORTS_COLLECTION].update_one(
            {"export_id": export_id},
            {"$set": {"status": "failed", "error": str(exc), "completed_at": now_tz()}},
        )


async def request_export(report_id: str, user_id: str, mode: str = "plain") -> ReportExportResponse:
    """创建导出任务；若 PDF 引擎可用则同步完成，否则转入后台处理"""
    report = await get_report(report_id, user_id, mode=mode)
    db = get_mongo_db()
    await ensure_export_indexes()

    export_id = f"exp_{uuid.uuid4().hex[:12]}"
    await db[REPORT_EXPORTS_COLLECTION].insert_one(
        {
            "export_id": export_id,
            "report_id": report_id,
            "user_id": user_id,
            "mode": mode,
            "status": "processing",
            "created_at": now_tz(),
        }
    )

    if report_exporter.pdfkit_available:
        await _run_export(export_id, report)
        doc = await db[REPORT_EXPORTS_COLLECTION].find_one({"export_id": export_id})
        if doc and doc.get("status") == "done":
            return ReportExportResponse(export_id=export_id, status="done", download_url=doc.get("download_url"))

    # PDF 引擎不可用或需后台生成时，返回 processing；优先投递独立调度进程池，无 Worker 时进程内降级
    if not report_exporter.pdfkit_available:
        if not await _try_dispatch_pdf_export(export_id, report_id, user_id, mode):
            asyncio.create_task(_run_export(export_id, report))
    return ReportExportResponse(export_id=export_id, status="processing", download_url=None)


async def _try_dispatch_pdf_export(export_id: str, report_id: str, user_id: str, mode: str) -> bool:
    try:
        from scheduler.dispatcher import JobDispatcher
        from scheduler.jobs import register_all_jobs
        from scheduler.registry import job_registry

        if not job_registry.list_specs():
            register_all_jobs(job_registry)
        dispatcher = JobDispatcher(registry=job_registry)
        if await dispatcher.has_live_worker():
            return bool(
                await dispatcher.dispatch(
                    "report_pdf_export",
                    {"export_id": export_id, "report_id": report_id, "user_id": user_id, "mode": mode},
                    idempotency_key=f"report_pdf_export:{export_id}",
                )
            )
    except Exception as exc:
        logger.debug("PDF 导出投递调度队列失败，降级进程内执行: %s", exc)
    return False


async def get_export_file(export_id: str, user_id: str) -> Tuple[Path, str]:
    """校验导出任务归属并返回 (文件路径, 下载文件名)"""
    db = get_mongo_db()
    doc = await db[REPORT_EXPORTS_COLLECTION].find_one({"export_id": export_id})
    if doc is None or str(doc.get("user_id")) != str(user_id):
        raise not_found("导出任务不存在")

    status = doc.get("status")
    if status == "failed":
        raise data_unavailable(f"PDF 导出失败：{doc.get('error') or 'PDF 引擎不可用'}", guide=None)
    if status != "done":
        raise V1Error(status_code=409, code="EXPORT_PROCESSING", message="报告正在导出中，请稍后重试", guide=None)

    file_path = Path(doc.get("file_path") or "")
    if not file_path.is_file():
        raise not_found("导出文件已过期或被清理")

    filename = f"{doc.get('report_id', 'report')}_{doc.get('mode', 'pro')}.pdf"
    return file_path, filename
