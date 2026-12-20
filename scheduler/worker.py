"""
调度执行 Worker

- 按优先级（high > default > low）通过 RPOPLPUSH 原子拉取任务到 processing 队列
- 租约（lease）超时自动回收崩溃 Worker 的在途任务
- 异步任务直接协程执行；同步阻塞任务（run_in_process=True）放入独立进程池，避免阻塞事件循环
- 优雅停机：停止拉新任务，等待在途任务完成或超时退出
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import json
import logging
import time
import uuid
from typing import Any, Dict, Optional, Set

from app.core.database import get_mongo_db, get_redis_client
from scheduler.calendar import is_trading_day
from scheduler.config import SchedulerConfig, scheduler_config
from scheduler.dispatcher import JobDispatcher, JobEnvelope
from scheduler.registry import JobRegistry, job_registry
from scheduler.retry import JobRunLogger, handle_task_failure

logger = logging.getLogger(__name__)


def _lease_key(raw: str) -> str:
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    return f"scheduler:lease:{digest}"


def _sync_process_entry(job_name: str, payload: Dict[str, Any]) -> Any:
    """子进程入口（必须为模块顶层函数以支持 Windows spawn）"""
    from scheduler.jobs import register_all_jobs
    from scheduler.registry import job_registry

    if not job_registry.list_specs():
        register_all_jobs(job_registry)
    spec = job_registry.get(job_name)
    if spec is None:
        raise ValueError(f"子进程未找到任务: {job_name}")
    return asyncio.run(spec.handler(payload))


class SchedulerWorker:
    def __init__(
        self,
        config: SchedulerConfig = scheduler_config,
        registry: JobRegistry = job_registry,
        worker_id: Optional[str] = None,
    ) -> None:
        self.config = config
        self.registry = registry
        self.worker_id = worker_id or f"worker_{uuid.uuid4().hex[:8]}"
        self.dispatcher = JobDispatcher(config, registry)
        self.run_logger = JobRunLogger(config)
        self._stop_event = asyncio.Event()
        self._background_tasks: Set[asyncio.Task] = set()
        self._inflight: Set[asyncio.Task] = set()
        self._process_pool: Optional[concurrent.futures.ProcessPoolExecutor] = None

    async def start(self) -> None:
        get_mongo_db()
        get_redis_client()
        await self.run_logger.ensure_indexes()
        self._stop_event.clear()

        for coro in (self._heartbeat_loop(), self._delayed_mover_loop(), self._reaper_loop(), self._consume_loop()):
            task = asyncio.create_task(coro)
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

        logger.info("🚀 调度 Worker 已启动: %s (并发=%d)", self.worker_id, self.config.max_concurrent_tasks)
        try:
            await self._stop_event.wait()
        finally:
            await self._shutdown()

    async def stop(self) -> None:
        logger.info("🛑 正在停止调度 Worker: %s", self.worker_id)
        self._stop_event.set()

    async def _shutdown(self) -> None:
        for t in list(self._background_tasks):
            t.cancel()
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)

        if self._inflight:
            logger.info("等待 %d 个在途任务完成（最多 %.1fs）...", len(self._inflight), self.config.shutdown_grace_seconds)
            done, pending = await asyncio.wait(self._inflight, timeout=self.config.shutdown_grace_seconds)
            for t in pending:
                t.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

        if self._process_pool is not None:
            self._process_pool.shutdown(wait=False, cancel_futures=True)
            self._process_pool = None
        logger.info("✅ 调度 Worker 已退出: %s", self.worker_id)

    async def _heartbeat_loop(self) -> None:
        redis = get_redis_client()
        key = f"{self.config.worker_heartbeat_prefix}:{self.worker_id}"
        try:
            while not self._stop_event.is_set():
                await redis.setex(
                    key,
                    self.config.worker_heartbeat_ttl_seconds,
                    json.dumps({"worker_id": self.worker_id, "inflight": len(self._inflight), "ts": time.time()}),
                )
                await asyncio.sleep(self.config.worker_heartbeat_ttl_seconds / 3)
        except asyncio.CancelledError:
            pass
        finally:
            try:
                await redis.delete(key)
            except Exception:
                pass

    async def _delayed_mover_loop(self) -> None:
        redis = get_redis_client()
        try:
            while not self._stop_event.is_set():
                try:
                    now_ts = time.time()
                    due = await redis.zrangebyscore(self.config.delayed_queue, 0, now_ts, start=0, num=50)
                    for raw in due:
                        removed = await redis.zrem(self.config.delayed_queue, raw)
                        if removed:
                            task = JobEnvelope.from_json(raw)
                            await redis.lpush(self.dispatcher.ready_key(task.queue), raw)
                except Exception as exc:
                    logger.debug("迁移延迟任务失败: %s", exc)
                await asyncio.sleep(self.config.delayed_scan_interval_seconds)
        except asyncio.CancelledError:
            pass

    async def _reaper_loop(self) -> None:
        """回收租约已过期的在途任务（Worker 崩溃恢复）"""
        redis = get_redis_client()
        try:
            while not self._stop_event.is_set():
                try:
                    now_ts = int(time.time())
                    async for key in redis.scan_iter(f"{self.config.lease_prefix}:*"):
                        val = await redis.get(key)
                        if not val or ":" not in val:
                            continue
                        _, expire_ts = val.rsplit(":", 1)
                        if int(expire_ts) < now_ts:
                            # 租约已过期，重新入队由存活 Worker 接管
                            async for raw in self._iter_processing(redis):
                                if _lease_key(raw) == key:
                                    await redis.lrem(self.config.processing_queue, 1, raw)
                                    task = JobEnvelope.from_json(raw)
                                    await redis.lpush(self.dispatcher.ready_key(task.queue), raw)
                                    await redis.delete(key)
                                    logger.warning("♻️ 回收过期租约任务: %s", task.task_id)
                                    break
                except Exception as exc:
                    logger.debug("租约回收扫描失败: %s", exc)
                await asyncio.sleep(self.config.reaper_interval_seconds)
        except asyncio.CancelledError:
            pass

    @staticmethod
    async def _iter_processing(redis):
        # processing 为 List，通过 LRANGE 只读扫描（不弹出）
        items = await redis.lrange("scheduler:queue:processing", 0, 200)
        for item in items:
            yield item

    async def _consume_loop(self) -> None:
        redis = get_redis_client()
        queues = [self.dispatcher.ready_key(q) for q in self.config.queues]
        try:
            while not self._stop_event.is_set():
                if len(self._inflight) >= self.config.max_concurrent_tasks:
                    await asyncio.sleep(0.1)
                    continue

                raw: Optional[str] = None
                for ready_key in queues:
                    raw = await redis.rpoplpush(ready_key, self.config.processing_queue)
                    if raw:
                        break

                if not raw:
                    await asyncio.sleep(self.config.poll_interval_seconds)
                    continue

                await redis.setex(
                    _lease_key(raw),
                    self.config.visibility_timeout_seconds,
                    f"{self.worker_id}:{int(time.time()) + self.config.visibility_timeout_seconds}",
                )
                task = asyncio.create_task(self._execute_one(raw))
                self._inflight.add(task)
                task.add_done_callback(self._inflight.discard)
        except asyncio.CancelledError:
            pass

    async def _ack(self, raw: str) -> None:
        redis = get_redis_client()
        await redis.lrem(self.config.processing_queue, 1, raw)
        await redis.delete(_lease_key(raw))

    async def _execute_one(self, raw: str) -> None:
        started = time.monotonic()
        run_id: Optional[str] = None
        try:
            task = JobEnvelope.from_json(raw)
        except Exception as exc:
            logger.error("无法解析任务消息，直接丢弃: %s", exc)
            await self._ack(raw)
            return

        spec = self.registry.get(task.job_name)
        if spec is None:
            logger.error("未注册的任务类型: %s", task.job_name)
            await self._ack(raw)
            return

        if spec.trading_calendar and not is_trading_day(spec.trading_calendar):
            logger.info("📅 非交易日（%s），跳过任务 %s", spec.trading_calendar, task.job_name)
            await self.run_logger.ensure_indexes()
            run_id = await self.run_logger.start(task)
            await self.run_logger.finish(run_id, "skipped_non_trading_day", 0, result="非交易日跳过")
            await self._ack(raw)
            return

        run_id = await self.run_logger.start(task)
        try:
            if spec.run_in_process:
                if self._process_pool is None:
                    self._process_pool = concurrent.futures.ProcessPoolExecutor(max_workers=self.config.sync_process_pool_size)
                loop = asyncio.get_running_loop()
                coro = loop.run_in_executor(self._process_pool, _sync_process_entry, task.job_name, task.payload)
            else:
                coro = spec.handler(task.payload)

            result = await asyncio.wait_for(coro, timeout=spec.timeout_seconds)
            cost_ms = int((time.monotonic() - started) * 1000)
            await self.run_logger.finish(run_id, "done", cost_ms, result=result)
            await self._ack(raw)
        except Exception as exc:
            cost_ms = int((time.monotonic() - started) * 1000)
            final_status = await handle_task_failure(task, spec, exc, self.dispatcher)
            await self.run_logger.finish(run_id, final_status, cost_ms, error=str(exc))
            await self._ack(raw)
