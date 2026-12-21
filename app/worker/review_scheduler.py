"""
复盘定时预生成任务（盘后 15:35 生成盘后复盘；盘前 06:30 生成隔夜复盘）

agent 化改造后的成本控制：
- 只预生成「活跃用户」：近 N 日有预警触发 ∪ 有非空自选（其余用户首访按需现算，读即算即存语义不变）
- 分批 asyncio.gather 并发（REVIEW_PREGEN_BATCH，默认 4，与 worker max_concurrent_tasks 对齐）；
  LLM 并发另由 review_agent 模块级 Semaphore 限制（REVIEW_LLM_CONCURRENCY，默认 6）
- deadline 护栏：超时提前收尾，剩余用户转按需现算，避免 job 被 worker timeout 强杀
- 单用户失败仅记日志继续，handler 永不冒泡业务异常（防 retry→DLQ 告警风暴）
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from bson import ObjectId

from app.core.database import get_mongo_db
from app.services.alerts.rule_service import ALERT_TRIGGERS_COLLECTION
from app.services.review.daily_service import get_daily_review
from app.services.review.overnight_service import get_overnight_review
from app.services.watchlist.service import WATCHLISTS_COLLECTION
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

_scheduler: Optional[AsyncIOScheduler] = None

PREGEN_BATCH = int(os.getenv("REVIEW_PREGEN_BATCH", "4"))
DAILY_DEADLINE_S = float(os.getenv("REVIEW_PREGEN_DEADLINE_DAILY", "1400"))
OVERNIGHT_DEADLINE_S = float(os.getenv("REVIEW_PREGEN_DEADLINE_OVERNIGHT", "2800"))
# 运维成本杠杆：收窄为 cn 可把隔夜 LLM 成本从 6 次/活跃用户压到 2 次，其余市场首访按需现算
OVERNIGHT_MARKETS: tuple = tuple(
    m.strip() for m in os.getenv("REVIEW_OVERNIGHT_PREGEN_MARKETS", "cn,hk,us").split(",") if m.strip()
)


async def _pregen_user_ids(trigger_since: str) -> List[str]:
    """
    活跃用户 = 近 N 日有触发 ∪ 有非空自选，再按 users.is_active 过滤。

    只返回 ObjectId 形态的 user_id（与 API 侧 user["id"] 口径一致，保证预生成缓存能被命中）；
    username 形态的历史 id 跳过（按需现算路径的 resolve_user_filter 仍兼容）。
    """
    db = get_mongo_db()
    triggered: set = set()
    try:
        triggered = {
            str(u)
            for u in await db[ALERT_TRIGGERS_COLLECTION].distinct("user_id", {"trigger_date": {"$gte": trigger_since}})
        }
    except Exception as exc:
        logger.debug("读取触发用户失败: %s", exc)
    watchers: set = set()
    try:
        watchers = {str(u) for u in await db[WATCHLISTS_COLLECTION].distinct("user_id", {})}
    except Exception as exc:
        logger.debug("读取自选用户失败: %s", exc)

    oids = [ObjectId(uid) for uid in (triggered | watchers) if ObjectId.is_valid(uid)]
    if not oids:
        return []
    users = await db["users"].find({"is_active": {"$ne": False}, "_id": {"$in": oids}}, {"_id": 1}).to_list(length=1000)
    return [str(u["_id"]) for u in users]


async def _safe_gen(coro_fn: Callable[..., Awaitable[Any]], *args: Any) -> Optional[Any]:
    try:
        return await coro_fn(*args)
    except Exception as exc:
        logger.debug("复盘预生成失败 %s %s: %s", getattr(coro_fn, "__name__", coro_fn), args[:1], exc)
        return None


async def _pregen_batched(
    uids: List[str], gen_one: Callable[[str], Awaitable[Any]], deadline_s: float
) -> Dict[str, Any]:
    """分批并发预生成；返回 job_runs 摘要（pregenerated/failed/skipped）"""
    started = time.monotonic()
    done = failed = skipped = 0
    for i in range(0, len(uids), PREGEN_BATCH):
        if time.monotonic() - started > deadline_s:
            skipped = len(uids) - i
            logger.warning("复盘预生成超预算 %.0fs，剩余 %d 用户转按需现算", deadline_s, skipped)
            break
        results = await asyncio.gather(*[gen_one(uid) for uid in uids[i : i + PREGEN_BATCH]])
        done += sum(1 for r in results if r is not None)
        failed += sum(1 for r in results if r is None)
    return {"status": "ok", "total": len(uids), "pregenerated": done, "failed": failed, "skipped": skipped}


async def pregenerate_daily_reviews() -> Dict[str, Any]:
    uids = await _pregen_user_ids(now_tz().strftime("%Y-%m-%d"))
    return await _pregen_batched(uids, lambda uid: _safe_gen(get_daily_review, uid), DAILY_DEADLINE_S)


async def _pregen_overnight_user(uid: str) -> Optional[Dict[str, Any]]:
    """单用户顺序跑各市场（避免 市场×批次 放大 LLM 并发峰值）"""
    generated: Dict[str, str] = {}
    for market in OVERNIGHT_MARKETS:
        try:
            review = await get_overnight_review(uid, market)
            generated[market] = review.title
        except Exception as exc:
            logger.debug("隔夜复盘预生成失败 user=%s market=%s: %s", uid, market, exc)
    return generated or None


async def pregenerate_overnight_reviews() -> Dict[str, Any]:
    # 06:30 运行时「今日」触发必为空，活跃口径取近 3 日
    since = (now_tz() - timedelta(days=3)).strftime("%Y-%m-%d")
    uids = await _pregen_user_ids(since)
    return await _pregen_batched(uids, _pregen_overnight_user, OVERNIGHT_DEADLINE_S)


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
