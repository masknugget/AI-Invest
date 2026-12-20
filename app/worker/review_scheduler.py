"""
复盘定时预生成任务（盘后 15:35 生成盘后复盘；盘前 06:30 / 08:30 生成隔夜复盘）
"""

from __future__ import annotations

import logging
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.core.database import get_mongo_db
from app.services.review.daily_service import get_daily_review
from app.services.review.overnight_service import get_overnight_review
from app.services.watchlist.service import WATCHLISTS_COLLECTION

logger = logging.getLogger(__name__)

_scheduler: Optional[AsyncIOScheduler] = None


async def _active_user_ids() -> list[str]:
    db = get_mongo_db()
    users = await db["users"].find({"is_active": {"$ne": False}}, {"_id": 1}).to_list(length=1000)
    return [str(u["_id"]) for u in users]


async def pregenerate_daily_reviews() -> None:
    for uid in await _active_user_ids():
        try:
            await get_daily_review(uid)
        except Exception as exc:
            logger.debug("预生成用户 %s 盘后复盘失败: %s", uid, exc)


async def pregenerate_overnight_reviews() -> None:
    for uid in await _active_user_ids():
        for market in ("us", "hk", "cn"):
            try:
                await get_overnight_review(uid, market)
            except Exception:
                continue


def start_review_scheduler() -> Optional[AsyncIOScheduler]:
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    try:
        _scheduler = AsyncIOScheduler()
        _scheduler.add_job(pregenerate_daily_reviews, trigger="cron", hour=15, minute=35, id="v1_daily_review", replace_existing=True)
        _scheduler.add_job(pregenerate_overnight_reviews, trigger="cron", hour=6, minute=30, id="v1_overnight_review", replace_existing=True)
        _scheduler.start()
        return _scheduler
    except Exception as exc:
        logger.warning("启动复盘调度器失败: %s", exc)
        _scheduler = None
        return None
