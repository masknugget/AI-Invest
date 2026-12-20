"""
模拟盘 Bot 日频调度器（每交易日收盘后 15:10 执行一轮模拟撮合与熔断巡检）
"""

from __future__ import annotations

import logging
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.services.bots.engine import run_all_active_bots

logger = logging.getLogger(__name__)

_scheduler: Optional[AsyncIOScheduler] = None


def start_bot_runner() -> Optional[AsyncIOScheduler]:
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    try:
        _scheduler = AsyncIOScheduler()
        _scheduler.add_job(run_all_active_bots, trigger="cron", hour=15, minute=10, id="v1_bot_runner", replace_existing=True)
        _scheduler.start()
        logger.info("✅ 模拟盘 Bot 日频调度器已启动（15:10）")
        return _scheduler
    except Exception as exc:
        logger.warning("启动模拟盘 Bot 调度器失败: %s", exc)
        _scheduler = None
        return None


def stop_bot_runner() -> None:
    global _scheduler
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
        except Exception:
            pass
        _scheduler = None
