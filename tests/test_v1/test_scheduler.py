"""
独立任务调度系统（scheduler/）单元测试（标准库 unittest + 内存 Fake DB/Redis）

覆盖：
- Leader 选举与分布式锁（多实例防重）
- 任务投递与幂等去重、延迟队列
- Worker 消费执行与 job_runs 留痕
- Tenacity 指数退避重试、死信队列（DLQ）与站内告警、不可重试 4xx 直接进 DLQ
- 非交易日跳过、崩溃 Worker 租约回收
- 控制面单 Leader 触发与窗口幂等
- 与 task_orchestrator 的队列投递/进程内降级联动

运行方式：
    .venv\\Scripts\\python.exe -m unittest tests.test_v1.test_scheduler -v
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bson import ObjectId

from app.core.v1_response import intent_rejected
from scheduler.calendar import is_market_open, is_trading_day
from scheduler.config import SchedulerConfig
from scheduler.daemon import SchedulerDaemon
from scheduler.dispatcher import JobDispatcher
from scheduler.leader import DistributedLock, RedisLeaderElector
from scheduler.registry import JobRegistry, JobSpec
from scheduler.retry import compute_backoff_seconds
from scheduler.worker import SchedulerWorker, _lease_key

try:
    from .fakes import FakeDatabase, FakeRedis
except ImportError:
    from fakes import FakeDatabase, FakeRedis

TEST_USER_ID = str(ObjectId())


class FakeMongoClient:
    def __init__(self, main_db: FakeDatabase):
        self.main_db = main_db
        self.other_dbs = {}

    def __getitem__(self, name: str) -> FakeDatabase:
        if name == "tradingagents":
            return self.main_db
        return self.other_dbs.setdefault(name, FakeDatabase())


class SchedulerTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.db = FakeDatabase()
        self.redis = FakeRedis()
        self.client_wrapper = FakeMongoClient(self.db)
        self._patches = [
            patch("app.core.database.mongo_db", self.db),
            patch("app.core.database.redis_client", self.redis),
            patch("app.core.database.mongo_client", self.client_wrapper),
        ]
        for p in self._patches:
            p.start()
        await self.db["users"].insert_one({"_id": ObjectId(TEST_USER_ID), "username": "tester", "is_active": True})

        self.config = SchedulerConfig(
            poll_interval_seconds=0.01,
            delayed_scan_interval_seconds=0.01,
            reaper_interval_seconds=0.02,
            worker_heartbeat_ttl_seconds=3,
            retry_backoff_seconds=0.01,
        )
        self.registry = JobRegistry()

    async def asyncTearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()

    async def test_leader_election_and_distributed_lock(self) -> None:
        e1 = RedisLeaderElector(self.config, instance_id="node-1")
        e2 = RedisLeaderElector(self.config, instance_id="node-2")
        try:
            self.assertTrue(await e1.try_acquire())
            self.assertFalse(await e2.try_acquire())
            self.assertTrue(e1.is_leader)

            async with DistributedLock("scheduler:lock:test", ttl_ms=5000) as lock1:
                self.assertTrue(lock1.acquired)
                async with DistributedLock("scheduler:lock:test", ttl_ms=5000) as lock2:
                    self.assertFalse(lock2.acquired)

            await e1.release()
            self.assertTrue(await e2.try_acquire())
        finally:
            await e1.release()
            await e2.release()

    async def test_dispatcher_idempotency_and_delayed_queue(self) -> None:
        self.registry.register(JobSpec(name="echo", handler=AsyncMock()))
        dispatcher = JobDispatcher(self.config, self.registry)

        id1 = await dispatcher.dispatch("echo", {"v": 1}, idempotency_key="win-1")
        id2 = await dispatcher.dispatch("echo", {"v": 1}, idempotency_key="win-1")
        self.assertIsNotNone(id1)
        self.assertIsNone(id2)
        self.assertEqual(len(self.redis.lists["scheduler:queue:ready:default"]), 1)

        await dispatcher.dispatch("echo", {"v": 2}, delay_seconds=60)
        self.assertEqual(len(self.redis.zsets["scheduler:queue:delayed"]), 1)

    async def test_worker_executes_job_and_logs_run(self) -> None:
        from scheduler.registry import JobSpec

        async def echo_handler(payload):
            await asyncio.sleep(0.01)
            return {"echo": payload["x"] * 2}

        self.registry.register(JobSpec(name="echo", handler=echo_handler))
        dispatcher = JobDispatcher(self.config, self.registry)
        task_id = await dispatcher.dispatch("echo", {"x": 21})

        worker = SchedulerWorker(self.config, self.registry, worker_id="w-test")
        run_task = asyncio.create_task(worker.start())
        try:
            for _ in range(100):
                runs = await self.db["job_runs"].find({"task_id": task_id}).to_list(10)
                if runs and runs[0]["status"] == "done":
                    break
                await asyncio.sleep(0.01)
        finally:
            await worker.stop()
            await run_task

        runs = await self.db["job_runs"].find({"task_id": task_id}).to_list(10)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["status"], "done")
        self.assertIn("42", runs[0]["result_summary"])
        self.assertGreaterEqual(runs[0]["cost_ms"], 0)
        self.assertEqual(self.redis.lists.get("scheduler:queue:processing", []), [])
        self.assertEqual(self.redis.lists.get("scheduler:queue:ready:default", []), [])

    async def test_worker_retry_then_dlq_and_notification(self) -> None:
        from scheduler.registry import JobSpec

        calls = []

        async def flaky_handler(payload):
            calls.append(payload)
            raise RuntimeError("boom")

        self.registry.register(JobSpec(name="flaky", handler=flaky_handler, max_retries=1))
        dispatcher = JobDispatcher(self.config, self.registry)
        task_id = await dispatcher.dispatch("flaky", {"user_id": TEST_USER_ID})

        worker = SchedulerWorker(self.config, self.registry, worker_id="w-retry")
        run_task = asyncio.create_task(worker.start())
        try:
            for _ in range(200):
                if self.redis.lists.get("scheduler:queue:dlq"):
                    break
                await asyncio.sleep(0.01)
        finally:
            await worker.stop()
            await run_task

        self.assertEqual(len(calls), 2)  # 首次 + 1 次重试
        self.assertEqual(len(self.redis.lists["scheduler:queue:dlq"]), 1)
        runs = await self.db["job_runs"].find({"task_id": task_id}).to_list(10)
        # 两次尝试各自有一条 run 记录（task_id 每次重试生成新 id，但 idempotency 不同）
        all_runs = await self.db["job_runs"].find({"job_name": "flaky"}).to_list(10)
        statuses = sorted(r["status"] for r in all_runs)
        self.assertEqual(statuses, ["dead_letter", "retrying"])

        notifs = await self.db["notifications"].find({"user_id": TEST_USER_ID}).to_list(10)
        self.assertEqual(len(notifs), 1)
        self.assertIn("flaky", notifs[0]["title"])

    async def test_non_retryable_error_goes_straight_to_dlq(self) -> None:
        from scheduler.registry import JobSpec

        async def bad_request_handler(payload):
            raise intent_rejected("命中禁区")

        self.registry.register(JobSpec(name="bad_job", handler=bad_request_handler, max_retries=3))
        dispatcher = JobDispatcher(self.config, self.registry)
        await dispatcher.dispatch("bad_job", {})

        worker = SchedulerWorker(self.config, self.registry, worker_id="w-dlq")
        run_task = asyncio.create_task(worker.start())
        try:
            for _ in range(100):
                if self.redis.lists.get("scheduler:queue:dlq"):
                    break
                await asyncio.sleep(0.01)
        finally:
            await worker.stop()
            await run_task

        runs = await self.db["job_runs"].find({"job_name": "bad_job"}).to_list(10)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["status"], "dead_letter")

    async def test_non_trading_day_skip_and_lease_reaper(self) -> None:
        from scheduler.registry import JobSpec

        handler = AsyncMock()
        self.registry.register(JobSpec(name="cn_job", handler=handler, trading_calendar="XSHG"))
        dispatcher = JobDispatcher(self.config, self.registry)
        await dispatcher.dispatch("cn_job", {})

        worker = SchedulerWorker(self.config, self.registry, worker_id="w-cal")
        with patch("scheduler.worker.is_trading_day", return_value=False):
            run_task = asyncio.create_task(worker.start())
            try:
                for _ in range(100):
                    runs = await self.db["job_runs"].find({"job_name": "cn_job"}).to_list(10)
                    if runs and runs[0]["status"] == "skipped_non_trading_day":
                        break
                    await asyncio.sleep(0.01)
            finally:
                await worker.stop()
                await run_task
        handler.assert_not_called()

        # 构造崩溃 Worker 遗留的过期租约任务
        raw_task = (await dispatcher.dispatch("cn_job", {"recover": True}))
        from scheduler.dispatcher import JobEnvelope

        raw = JobEnvelope(task_id=raw_task, job_name="cn_job").to_json()
        await self.redis.lpush("scheduler:queue:processing", raw)
        await self.redis.setex(_lease_key(raw), 300, "dead-worker:1")
        # 清空 ready 队列以便观察回收结果
        self.redis.lists["scheduler:queue:ready:default"] = []

        recovery_worker = SchedulerWorker(self.config, self.registry, worker_id="w-recovery")
        reaper = asyncio.create_task(recovery_worker._reaper_loop())
        try:
            await asyncio.sleep(0.08)
        finally:
            reaper.cancel()
            await asyncio.gather(reaper, return_exceptions=True)

        self.assertEqual(len(self.redis.lists["scheduler:queue:ready:default"]), 1)
        self.assertEqual(self.redis.lists.get("scheduler:queue:processing", []), [])
        self.assertIsNone(await self.redis.get(_lease_key(raw)))

    async def test_daemon_single_leader_and_window_idempotency(self) -> None:
        from scheduler.registry import JobSpec

        self.registry.register(JobSpec(name="tick", handler=AsyncMock(), trigger="interval", interval_seconds=60))
        d1 = SchedulerDaemon(self.config, self.registry)
        d2 = SchedulerDaemon(self.config, self.registry)
        try:
            self.assertTrue(await d1.elector.try_acquire())
            self.assertFalse(await d2.elector.try_acquire())
            d1._start_apscheduler()
            self.assertIsNotNone(d1._scheduler)
            self.assertEqual(len(d1._scheduler.get_jobs()), 1)

            spec = self.registry.get("tick")
            await d1._fire(spec)
            await d1._fire(spec)  # 同一窗口重复触发应被幂等键拦截
            self.assertEqual(len(self.redis.lists["scheduler:queue:ready:default"]), 1)
        finally:
            await d1.stop()
            await d2.stop()

    async def test_task_orchestrator_routes_to_scheduler_when_worker_alive(self) -> None:
        from app.models.analysis_task import AnalysisTaskCreateRequest
        from app.services.analysis.task_orchestrator import create_task

        await self.db["stock_basic_info"].insert_one(
            {"code": "600519", "symbol": "600519", "full_symbol": "600519.SH", "name": "贵州茅台"}
        )
        # 无存活 Worker -> 进程内执行
        with patch("app.services.analysis.task_orchestrator.run_task", new=AsyncMock()) as inline_run:
            resp = await create_task(TEST_USER_ID, AnalysisTaskCreateRequest(code="600519", sections=["01"]))
            await asyncio.sleep(0.02)
            self.assertTrue(inline_run.called)

        # 有存活 Worker -> 投递到 scheduler 队列
        await self.redis.setex("scheduler:worker:w-online", 30, "{}")
        from scheduler.jobs import register_all_jobs
        from scheduler.registry import job_registry

        register_all_jobs(job_registry)
        with patch("app.services.analysis.task_orchestrator.run_task", new=AsyncMock()) as inline_run2:
            resp2 = await create_task(TEST_USER_ID, AnalysisTaskCreateRequest(code="600519", sections=["01"]))
            await asyncio.sleep(0.02)
            inline_run2.assert_not_called()
        queued = self.redis.lists.get("scheduler:queue:ready:default", [])
        self.assertEqual(len(queued), 1)
        self.assertEqual(json.loads(queued[0])["job_name"], "analysis_task_run")

    def test_trading_calendar_and_backoff(self) -> None:
        self.assertFalse(is_trading_day("XSHG", date(2026, 12, 20)))  # 周日
        self.assertTrue(is_trading_day("XSHG", date(2026, 12, 21)))  # 周一
        with patch.dict("os.environ", {"EXTRA_MARKET_HOLIDAYS": "2026-12-21"}):
            self.assertFalse(is_trading_day("XSHG", date(2026, 12, 21)))

        lunch = datetime(2026, 12, 21, 12, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        morning = datetime(2026, 12, 21, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        self.assertFalse(is_market_open("XSHG", lunch))
        self.assertTrue(is_market_open("XSHG", morning))

        self.assertEqual(compute_backoff_seconds(0, self.config), 0.01)
        self.assertEqual(compute_backoff_seconds(1, self.config), 0.02)
        self.assertEqual(compute_backoff_seconds(2, self.config), 0.04)


if __name__ == "__main__":
    unittest.main()
