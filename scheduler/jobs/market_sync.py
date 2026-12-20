"""
行情与日线定时同步任务（预留标准接线，默认手动/按需启用）
"""

from __future__ import annotations

from typing import Any, Dict

from scheduler.registry import JobRegistry


def register(registry: JobRegistry) -> None:
    @registry.job(
        "watchlist_daily_bars_refresh",
        trigger="cron",
        hour=15,
        minute=20,
        queue="low",
        timeout_seconds=600,
        max_retries=2,
        trading_calendar="XSHG",
        description="收盘后刷新自选池股票的近 30 日日线缓存，保证 MA20/BOLL 与看板指标准确",
    )
    async def _refresh(payload: Dict[str, Any]) -> Dict[str, Any]:
        from app.core.database import get_mongo_db
        from app.services.market_data.daily_bars import fetch_daily_bars

        db = get_mongo_db()
        codes = await db["watchlists"].distinct("code")
        if not codes:
            return {"refreshed": 0}
        bars = await fetch_daily_bars(list(codes), limit=30)
        return {"refreshed": len(bars)}
