"""
盘中预警扫描与静默/摘要补发任务
"""

from __future__ import annotations

from typing import Any, Dict

from scheduler.registry import JobRegistry


def register(registry: JobRegistry) -> None:
    @registry.job(
        "alert_scan",
        trigger="interval",
        seconds=60,
        queue="high",
        timeout_seconds=55,
        max_retries=1,
        description="每 60s 扫描全量生效预警规则，写流水并按合并/静默/摘要规则推送",
    )
    async def _scan(payload: Dict[str, Any]) -> Dict[str, Any]:
        from app.services.alerts.engine import scan_alerts

        user_id = payload.get("user_id")
        delivered = await scan_alerts(user_id=str(user_id) if user_id else None)
        return {"delivered": len(delivered)}
