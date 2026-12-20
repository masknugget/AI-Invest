"""
分析任务队列与 PDF 导出异步执行任务
"""

from __future__ import annotations

from typing import Any, Dict

from scheduler.registry import JobRegistry


def register(registry: JobRegistry) -> None:
    @registry.job(
        "analysis_task_run",
        trigger="queue",
        queue="default",
        timeout_seconds=1800,
        max_retries=0,
        description="执行 v1 分析任务（完整报告复用 SimpleAnalysisService，专项走 section_generator）",
    )
    async def _run_analysis(payload: Dict[str, Any]) -> Dict[str, Any]:
        from app.services.analysis.task_orchestrator import run_task

        task_id = str(payload["task_id"])
        await run_task(task_id)
        return {"task_id": task_id}

    @registry.job(
        "report_pdf_export",
        trigger="queue",
        queue="low",
        timeout_seconds=180,
        max_retries=0,
        run_in_process=True,  # pdfkit/wkhtmltopdf 为同步阻塞子进程，放入独立进程池执行
        description="在独立进程池中生成报告 PDF 并更新 report_exports",
    )
    async def _export_pdf(payload: Dict[str, Any]) -> Dict[str, Any]:
        from app.services.reports.export_service import _run_export
        from app.services.reports.service import get_report

        export_id = str(payload["export_id"])
        report = await get_report(str(payload["report_id"]), str(payload["user_id"]), mode=str(payload.get("mode", "pro")))
        await _run_export(export_id, report)
        return {"export_id": export_id}
