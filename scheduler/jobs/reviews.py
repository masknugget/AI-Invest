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
        timeout_seconds=1800,  # agent 化后每活跃用户约 3 次 LLM 调用，批 4 并发；内部 deadline 1400s 先收尾
        trading_calendar="XSHG",
        description="A股收盘后为活跃用户（当日有触发∪有自选）预生成 AI 盘后复盘",
    )
    async def _daily(payload: Dict[str, Any]) -> Dict[str, Any]:
        from app.worker.review_scheduler import pregenerate_daily_reviews

        return await pregenerate_daily_reviews()

    @registry.job(
        "overnight_review_pregenerate",
        trigger="cron",
        hour=6,
        minute=30,
        queue="low",
        timeout_seconds=3600,  # 每活跃用户每市场约 2 次 LLM 调用；内部 deadline 2800s 先收尾
        description="盘前为美/港/A股活跃用户（近3日有触发∪有自选）预生成 AI 隔夜复盘",
    )
    async def _overnight(payload: Dict[str, Any]) -> Dict[str, Any]:
        from app.worker.review_scheduler import pregenerate_overnight_reviews

        return await pregenerate_overnight_reviews()
