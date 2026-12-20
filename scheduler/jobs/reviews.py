"""
盘后复盘（15:35）与隔夜复盘（06:30）定时预生成任务
"""

from __future__ import annotations

from typing import Any, Dict

from scheduler.registry import JobRegistry


def register(registry: JobRegistry) -> None:
    @registry.job(
        "daily_review_pregenerate",
        trigger="cron",
        hour=15,
        minute=35,
        queue="low",
        timeout_seconds=300,
        trading_calendar="XSHG",
        description="A股收盘后为活跃用户预生成盘后四栏复盘",
    )
    async def _daily(payload: Dict[str, Any]) -> Dict[str, Any]:
        from app.worker.review_scheduler import pregenerate_daily_reviews

        await pregenerate_daily_reviews()
        return {"status": "ok"}

    @registry.job(
        "overnight_review_pregenerate",
        trigger="cron",
        hour=6,
        minute=30,
        queue="low",
        timeout_seconds=600,
        description="盘前为美/港/A股活跃用户预生成隔夜四栏复盘",
    )
    async def _overnight(payload: Dict[str, Any]) -> Dict[str, Any]:
        from app.worker.review_scheduler import pregenerate_overnight_reviews

        await pregenerate_overnight_reviews()
        return {"status": "ok"}
