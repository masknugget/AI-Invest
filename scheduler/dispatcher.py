"""
任务投递器（JobDispatcher）

- 统一生成 JobEnvelope 并投递到 Redis 可靠队列（立即队列 List / 延迟队列 ZSET）
- 支持幂等键去重（SET NX EX），防止定时窗口或 API 重试导致重复入队
- 提供存活 Worker 探测：无 Worker 时调用方可选择进程内降级执行，避免任务积压
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Optional

from app.core.database import get_redis_client
from scheduler.config import SchedulerConfig, scheduler_config
from scheduler.registry import JobRegistry, job_registry

logger = logging.getLogger(__name__)


@dataclass
class JobEnvelope:
    task_id: str
    job_name: str
    payload: Dict[str, Any] = field(default_factory=dict)
    queue: str = "default"
    attempt: int = 0
    idempotency_key: Optional[str] = None
    trace_id: Optional[str] = None
    enqueued_at: float = field(default_factory=time.time)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_json(cls, raw: str) -> "JobEnvelope":
        data = json.loads(raw)
        return cls(**data)


class JobDispatcher:
    def __init__(self, config: SchedulerConfig = scheduler_config, registry: JobRegistry = job_registry) -> None:
        self.config = config
        self.registry = registry

    def ready_key(self, queue: Optional[str] = None) -> str:
        return f"{self.config.ready_queue_prefix}:{queue or self.config.default_queue}"

    async def has_live_worker(self) -> bool:
        try:
            redis = get_redis_client()
            async for _ in redis.scan_iter(f"{self.config.worker_heartbeat_prefix}:*"):
                return True
        except Exception:
            pass
        return False

    async def dispatch(
        self,
        job_name: str,
        payload: Optional[Dict[str, Any]] = None,
        *,
        idempotency_key: Optional[str] = None,
        delay_seconds: float = 0.0,
        queue: Optional[str] = None,
        trace_id: Optional[str] = None,
        attempt: int = 0,
    ) -> Optional[str]:
        """投递任务；若命中幂等键则返回 None（表示已存在，未重复入队）"""
        spec = self.registry.get(job_name)
        if spec is None:
            raise ValueError(f"未注册的任务: {job_name}")

        redis = get_redis_client()
        task_id = f"job_{uuid.uuid4().hex[:12]}"

        if idempotency_key:
            ok = await redis.set(
                f"{self.config.idempotency_prefix}:{idempotency_key}",
                task_id,
                nx=True,
                ex=self.config.idempotency_ttl_seconds,
            )
            if not ok:
                logger.info("⏭️ 任务幂等去重，跳过重复投递: %s (%s)", job_name, idempotency_key)
                return None

        envelope = JobEnvelope(
            task_id=task_id,
            job_name=job_name,
            payload=dict(payload or {}),
            queue=queue or spec.queue,
            attempt=attempt,
            idempotency_key=idempotency_key,
            trace_id=trace_id,
        )
        raw = envelope.to_json()

        if delay_seconds > 0:
            await redis.zadd(self.config.delayed_queue, {raw: time.time() + delay_seconds})
        else:
            await redis.lpush(self.ready_key(envelope.queue), raw)

        logger.info("📥 任务已投递: %s -> %s (queue=%s, attempt=%d)", job_name, task_id, envelope.queue, attempt)
        return task_id
