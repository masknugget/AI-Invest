"""
盘中预警扫描后台任务

复用 APScheduler AsyncIOScheduler，每 60 秒执行一轮 scan_alerts（异常静默记录，不影响主服务）。
"""

from __future__ import annotations

import logging
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.services.alerts.engine import scan_alerts

logger = logging.getLogger(__name__)

_scheduler: Optional[AsyncIOScheduler] = None


async def run_alert_scan_once() -> int:
    """手动/定时执行一轮扫描，返回推送条数"""
    try:
        delivered = await scan_alerts()
        if delivered:
            logger.info("🔔 预警扫描完成，本轮推送 %d 条", len(delivered))
        return len(delivered)
    except Exception as exc:
        logger.warning("预警扫描异常: %s", exc)
        return 0


def start_alert_scanner(interval_seconds: int = 60) -> Optional[AsyncIOScheduler]:
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    try:
        _scheduler = AsyncIOScheduler()
        _scheduler.add_job(
            run_alert_scan_once,
            trigger="interval",
            seconds=max(15, int(interval_seconds)),
            id="v1_alert_scanner",
            name="v1 盘中预警扫描",
            replace_existing=True,
        )
        _scheduler.start()
        logger.info("✅ v1 预警扫描器已启动（每 %ds）", interval_seconds)
        return _scheduler
    except Exception as exc:
        logger.warning("启动预警扫描器失败: %s", exc)
        _scheduler = None
        return None


def stop_alert_scanner() -> None:
    global _scheduler
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
        except Exception:
            pass
        _scheduler = None
