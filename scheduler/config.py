"""
调度系统配置（环境变量优先，零额外依赖）
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _get_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _get_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class SchedulerConfig:
    timezone: str = field(default_factory=lambda: os.getenv("SCHEDULER_TIMEZONE", "Asia/Shanghai"))

    # Leader 选举
    leader_key: str = "scheduler:leader"
    leader_ttl_ms: int = field(default_factory=lambda: _get_int("SCHEDULER_LEADER_TTL_MS", 30_000))
    leader_renew_seconds: float = field(default_factory=lambda: _get_float("SCHEDULER_LEADER_RENEW_SECONDS", 10.0))

    # 队列键名
    ready_queue_prefix: str = "scheduler:queue:ready"
    processing_queue: str = "scheduler:queue:processing"
    delayed_queue: str = "scheduler:queue:delayed"
    dlq_queue: str = "scheduler:queue:dlq"
    idempotency_prefix: str = "scheduler:idem"
    lease_prefix: str = "scheduler:lease"
    worker_heartbeat_prefix: str = "scheduler:worker"

    # Worker 执行参数
    default_queue: str = "default"
    queues: tuple = ("high", "default", "low")
    max_concurrent_tasks: int = field(default_factory=lambda: _get_int("SCHEDULER_WORKER_CONCURRENCY", 4))
    sync_process_pool_size: int = field(default_factory=lambda: _get_int("SCHEDULER_SYNC_POOL_SIZE", 2))
    visibility_timeout_seconds: int = field(default_factory=lambda: _get_int("SCHEDULER_VISIBILITY_TIMEOUT", 300))
    poll_interval_seconds: float = field(default_factory=lambda: _get_float("SCHEDULER_POLL_INTERVAL", 0.5))
    delayed_scan_interval_seconds: float = field(default_factory=lambda: _get_float("SCHEDULER_DELAYED_SCAN_INTERVAL", 2.0))
    reaper_interval_seconds: float = field(default_factory=lambda: _get_float("SCHEDULER_REAPER_INTERVAL", 30.0))
    worker_heartbeat_ttl_seconds: int = field(default_factory=lambda: _get_int("SCHEDULER_WORKER_HEARTBEAT_TTL", 30))
    shutdown_grace_seconds: float = field(default_factory=lambda: _get_float("SCHEDULER_SHUTDOWN_GRACE", 30.0))

    # 重试与幂等
    max_retries: int = field(default_factory=lambda: _get_int("SCHEDULER_MAX_RETRIES", 3))
    retry_backoff_seconds: float = field(default_factory=lambda: _get_float("SCHEDULER_RETRY_BACKOFF", 2.0))
    idempotency_ttl_seconds: int = field(default_factory=lambda: _get_int("SCHEDULER_IDEMPOTENCY_TTL", 86_400))

    # MongoDB 集合
    job_runs_collection: str = "job_runs"
    scheduled_jobs_collection: str = "scheduled_jobs"


scheduler_config = SchedulerConfig()
