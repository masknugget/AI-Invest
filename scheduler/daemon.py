"""
调度控制面守护进程（SchedulerDaemon）

- 通过 Redis Leader 选举保证多实例部署时只有一个实例触发定时任务
- 每个触发窗口附带幂等键（如 alert_scan:29295 / daily_review:202612201535），主备切换也不重复投递
- 支持从 MongoDB scheduled_jobs 集合热加载启停与 cron 覆盖配置
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.core.database import get_mongo_db
from scheduler.config import SchedulerConfig, scheduler_config
from scheduler.dispatcher import JobDispatcher
from scheduler.leader import RedisLeaderElector
from scheduler.registry import JobRegistry, JobSpec, job_registry

logger = logging.getLogger(__name__)


class SchedulerDaemon:
    def __init__(self, config: SchedulerConfig = scheduler_config, registry: JobRegistry = job_registry) -> None:
        self.config = config
        self.registry = registry
        self.dispatcher = JobDispatcher(config, registry)
        self.elector = RedisLeaderElector(config)
        self._stop_event = asyncio.Event()
        self._scheduler: Optional[AsyncIOScheduler] = None
        self._reload_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        get_mongo_db()
        await self.registry.apply_db_overrides(get_mongo_db(), self.config.scheduled_jobs_collection)
        self._stop_event.clear()
        logger.info("🕹️ 调度控制面已启动，等待 Leader 选举...")

        try:
            while not self._stop_event.is_set():
                if not self.elector.is_leader:
                    acquired = await self.elector.try_acquire()
                    if acquired:
                        self._start_apscheduler()
                await asyncio.sleep(2.0)
        except asyncio.CancelledError:
            pass
        finally:
            await self.stop()

    async def stop(self) -> None:
        self._stop_event.set()
        if self._reload_task is not None:
            self._reload_task.cancel()
            self._reload_task = None
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
        await self.elector.release()
        logger.info("🛑 调度控制面已停止")

    def _window_idempotency_key(self, spec: JobSpec) -> str:
        now = time.time()
        if spec.trigger == "interval" and spec.interval_seconds:
            bucket = int(now // max(1, spec.interval_seconds))
            return f"{spec.name}:interval:{bucket}"
        return f"{spec.name}:cron:{time.strftime('%Y%m%d%H%M', time.gmtime(now + 8 * 3600))}"

    async def _fire(self, spec: JobSpec) -> None:
        try:
            await self.dispatcher.dispatch(
                spec.name,
                {},
                idempotency_key=self._window_idempotency_key(spec),
                queue=spec.queue,
            )
        except Exception as exc:
            logger.warning("定时投递任务 %s 失败: %s", spec.name, exc)

    def _start_apscheduler(self) -> None:
        if self._scheduler is not None:
            return
        sched = AsyncIOScheduler(timezone=self.config.timezone)
        count = 0
        for spec in self.registry.list_specs():
            if spec.trigger == "cron":
                sched.add_job(
                    self._fire,
                    trigger=CronTrigger(timezone=self.config.timezone, **spec.cron_kwargs),
                    args=[spec],
                    id=f"cron:{spec.name}",
                    name=spec.description or spec.name,
                    replace_existing=True,
                    max_instances=1,
                    coalesce=True,
                )
                count += 1
            elif spec.trigger == "interval" and spec.interval_seconds:
                sched.add_job(
                    self._fire,
                    trigger=IntervalTrigger(seconds=spec.interval_seconds, timezone=self.config.timezone),
                    args=[spec],
                    id=f"interval:{spec.name}",
                    name=spec.description or spec.name,
                    replace_existing=True,
                    max_instances=1,
                    coalesce=True,
                )
                count += 1
        sched.start()
        self._scheduler = sched
        self._reload_task = asyncio.create_task(self._periodic_reload())
        logger.info("⏰ APScheduler 已在 Leader 节点启动，共注册 %d 个定时任务", count)

    async def _periodic_reload(self) -> None:
        """每 5 分钟检查一次 DB 调度配置变更（若 Leader 变更由外层循环自动接管）"""
        try:
            while not self._stop_event.is_set():
                await asyncio.sleep(300)
                await self.registry.apply_db_overrides(get_mongo_db(), self.config.scheduled_jobs_collection)
        except asyncio.CancelledError:
            pass
