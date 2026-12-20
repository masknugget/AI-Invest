"""
Redis Leader 选举与分布式锁（防止多实例部署重复触发定时任务）

仅使用 SET NX PX / GET / PEXPIRE / DELETE 基础命令，兼容 Redis 5+ 与内存测试替身。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Optional

from app.core.database import get_redis_client
from scheduler.config import SchedulerConfig, scheduler_config

logger = logging.getLogger(__name__)


class RedisLeaderElector:
    """单 Leader 选举：只有持锁者才运行 APScheduler 定时触发"""

    def __init__(self, config: SchedulerConfig = scheduler_config, instance_id: Optional[str] = None) -> None:
        self.config = config
        self.token = instance_id or f"sched_{uuid.uuid4().hex}"
        self._redis = None
        self._renew_task: Optional[asyncio.Task] = None
        self._stopped = asyncio.Event()

    @property
    def is_leader(self) -> bool:
        return self._renew_task is not None and not self._renew_task.done() and not self._stopped.is_set()

    async def try_acquire(self) -> bool:
        try:
            self._redis = get_redis_client()
            ok = await self._redis.set(
                self.config.leader_key,
                self.token,
                nx=True,
                px=self.config.leader_ttl_ms,
            )
            if ok:
                self._stopped.clear()
                self._renew_task = asyncio.create_task(self._renew_loop())
                logger.info("✅ 当选调度 Leader: %s", self.token)
                return True
            return False
        except Exception as exc:
            logger.warning("Redis Leader 选举不可用（单实例内存模式）: %s", exc)
            self._stopped.clear()
            return True

    async def _renew_loop(self) -> None:
        try:
            while not self._stopped.is_set():
                await asyncio.sleep(self.config.leader_renew_seconds)
                try:
                    current = await self._redis.get(self.config.leader_key)
                    if current == self.token:
                        await self._redis.pexpire(self.config.leader_key, self.config.leader_ttl_ms)
                    else:
                        logger.warning("调度 Leader 锁已丢失: %s", self.token)
                        break
                except Exception as exc:
                    logger.debug("续约 Leader 锁失败: %s", exc)
        except asyncio.CancelledError:
            pass

    async def release(self) -> None:
        self._stopped.set()
        if self._renew_task is not None:
            self._renew_task.cancel()
            try:
                await self._renew_task
            except asyncio.CancelledError:
                pass
            self._renew_task = None
        if self._redis is not None:
            try:
                current = await self._redis.get(self.config.leader_key)
                if current == self.token:
                    await self._redis.delete(self.config.leader_key)
            except Exception:
                pass


class DistributedLock:
    """短临界区分布式锁（如防止同一分钟任务重入）"""

    def __init__(self, key: str, ttl_ms: int = 60_000) -> None:
        self.key = key
        self.ttl_ms = ttl_ms
        self.token = uuid.uuid4().hex
        self._redis = None
        self.acquired = False

    async def __aenter__(self) -> "DistributedLock":
        try:
            self._redis = get_redis_client()
            self.acquired = bool(await self._redis.set(self.key, self.token, nx=True, px=self.ttl_ms))
        except Exception:
            # Redis 不可用时降级为进程内可执行
            self.acquired = True
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self.acquired and self._redis is not None:
            try:
                if await self._redis.get(self.key) == self.token:
                    await self._redis.delete(self.key)
            except Exception:
                pass
