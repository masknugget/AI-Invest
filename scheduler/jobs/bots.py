"""
模拟盘 Bot 日频撮合与熔断巡检任务
"""

from __future__ import annotations

from typing import Any, Dict

from scheduler.registry import JobRegistry


def register(registry: JobRegistry) -> None:
    @registry.job(
        "bot_daily_run",
        trigger="cron",
        hour=15,
        minute=10,
        queue="default",
        timeout_seconds=600,
        trading_calendar="XSHG",
        description="A股交易日收盘后执行模拟盘 Bot 日频 Bar 级撮合与风控熔断",
    )
    async def _run(payload: Dict[str, Any]) -> Dict[str, Any]:
        from app.services.bots.engine import run_all_active_bots

        count = await run_all_active_bots()
        return {"executed_bots": count}

    @registry.job(
        "bot_single_run",
        trigger="queue",
        queue="high",
        timeout_seconds=120,
        description="手动触发指定 Bot 单日模拟撮合（幂等）",
    )
    async def _run_one(payload: Dict[str, Any]) -> Dict[str, Any]:
        from app.services.bots.engine import run_bot_daily

        return await run_bot_daily(str(payload["bot_id"]), trade_date=payload.get("trade_date"))
