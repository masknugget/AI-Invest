"""
任务执行留痕（job_runs）、指数退避重试与死信队列（DLQ）
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, Optional

from tenacity import RetryCallState, wait_exponential

from app.core.database import get_mongo_db, get_redis_client
from app.core.v1_response import V1Error
from app.utils.timezone import now_tz
from scheduler.config import SchedulerConfig, scheduler_config
from scheduler.dispatcher import JobDispatcher, JobEnvelope
from scheduler.registry import JobSpec

logger = logging.getLogger(__name__)

_NON_RETRYABLE_STATUS = {400, 401, 403, 404, 409, 422}


class JobRunLogger:
    def __init__(self, config: SchedulerConfig = scheduler_config) -> None:
        self.config = config

    async def ensure_indexes(self) -> None:
        db = get_mongo_db()
        await db[self.config.job_runs_collection].create_index([("job_name", 1), ("started_at", -1)])
        await db[self.config.job_runs_collection].create_index("task_id")
        await db[self.config.job_runs_collection].create_index([("status", 1), ("started_at", -1)])

    async def start(self, task: JobEnvelope) -> str:
        db = get_mongo_db()
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        await db[self.config.job_runs_collection].insert_one(
            {
                "run_id": run_id,
                "task_id": task.task_id,
                "job_name": task.job_name,
                "queue": task.queue,
                "attempt": task.attempt,
                "idempotency_key": task.idempotency_key,
                "trace_id": task.trace_id,
                "status": "running",
                "payload": task.payload,
                "started_at": now_tz(),
            }
        )
        return run_id

    async def finish(
        self,
        run_id: str,
        status: str,
        cost_ms: int,
        *,
        result: Optional[Any] = None,
        error: Optional[str] = None,
    ) -> None:
        db = get_mongo_db()
        summary: Optional[str] = None
        if result is not None:
            text = str(result)
            summary = text[:500]
        await db[self.config.job_runs_collection].update_one(
            {"run_id": run_id},
            {
                "$set": {
                    "status": status,
                    "cost_ms": int(cost_ms),
                    "result_summary": summary,
                    "error": error,
                    "completed_at": now_tz(),
                }
            },
        )


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, V1Error) and exc.status_code in _NON_RETRYABLE_STATUS:
        return False
    return True


def compute_backoff_seconds(attempt: int, config: SchedulerConfig = scheduler_config) -> float:
    """使用 Tenacity 指数退避策略计算第 attempt 次失败后的重试延迟（秒）"""
    waiter = wait_exponential(multiplier=config.retry_backoff_seconds, min=config.retry_backoff_seconds, max=60.0)
    state = RetryCallState(retry_object=None, fn=None, args=(), kwargs={})
    state.attempt_number = max(1, attempt + 1)
    return float(waiter(state))


async def handle_task_failure(
    task: JobEnvelope,
    spec: JobSpec,
    exc: BaseException,
    dispatcher: JobDispatcher,
) -> str:
    """处理失败任务：可重试则延迟重新入队，否则写入 DLQ 并告警。返回最终状态字符串"""
    config = dispatcher.config
    redis = get_redis_client()
    err_text = f"{type(exc).__name__}: {exc}"[:1000]

    if is_retryable(exc) and task.attempt < spec.max_retries:
        delay = compute_backoff_seconds(task.attempt, config)
        await dispatcher.dispatch(
            task.job_name,
            task.payload,
            delay_seconds=delay,
            queue=task.queue,
            trace_id=task.trace_id,
            attempt=task.attempt + 1,
        )
        logger.warning(
            "🔁 任务 %s (%s) 第 %d 次失败，%.1fs 后重试: %s",
            task.job_name, task.task_id, task.attempt + 1, delay, err_text,
        )
        return "retrying"

    failed_record = task.to_json()
    await redis.lpush(config.dlq_queue, failed_record)
    logger.error("💀 任务进入死信队列: %s (%s) - %s", task.job_name, task.task_id, err_text)

    try:
        from app.models.notification import NotificationCreate
        from app.services.notifications_service import get_notifications_service

        await get_notifications_service().create_and_publish(
            NotificationCreate(
                user_id=str(task.payload.get("user_id") or "admin"),
                type="system",
                title=f"调度任务失败：{task.job_name}",
                content=f"任务 {task.task_id} 已达最大重试次数或不可重试：{err_text}",
                source="scheduler",
                severity="error",
                metadata={"task_id": task.task_id, "job_name": task.job_name},
            )
        )
    except Exception as notify_exc:
        logger.debug("发送死信站内告警失败: %s", notify_exc)

    return "dead_letter"
