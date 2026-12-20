"""
调度系统命令行入口

使用方式：
    # 同时启动控制面与执行 Worker（本地开发 / 单机部署推荐）
    python -m scheduler --role all

    # 仅启动定时控制面（多副本部署时自动选主）
    python -m scheduler --role scheduler

    # 仅启动执行 Worker（可水平扩多实例）
    python -m scheduler --role worker

    # 查看已注册任务
    python -m scheduler --list

    # 手动立即执行一次指定任务（运维补跑，不经队列）
    python -m scheduler --run-once daily_review_pregenerate
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sys
from typing import Optional, Set

from app.core.database import close_db, init_db
from app.core.logging_config import setup_logging
from scheduler.config import scheduler_config
from scheduler.daemon import SchedulerDaemon
from scheduler.jobs import register_all_jobs
from scheduler.registry import job_registry
from scheduler.worker import SchedulerWorker

logger = logging.getLogger("scheduler")


def _install_signal_handlers(loop: asyncio.AbstractEventLoop, stop_event: asyncio.Event) -> None:
    """跨平台优雅停机（兼容 Windows ProactorEventLoop 与 Linux）"""

    def _request_stop(signum, _frame) -> None:
        logger.info("收到退出信号 %s，准备优雅停机...", signum)
        loop.call_soon_threadsafe(stop_event.set)

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _request_stop)
            except (ValueError, OSError):
                pass


async def _init_runtime(require_redis: bool) -> None:
    """初始化数据库；手动补跑任务在 Redis 临时不可用时仍可使用 MongoDB 执行"""
    try:
        await init_db()
    except Exception as exc:
        if require_redis:
            raise
        from app.core.database import db_manager

        logger.warning("Redis 初始化失败（%s），手动任务降级为仅 MongoDB 模式", exc)
        if db_manager.mongo_db is None:
            await db_manager.init_mongodb()
        import app.core.database as db_mod

        db_mod.mongo_client = db_manager.mongo_client
        db_mod.mongo_db = db_manager.mongo_db


async def _run(role: str, run_once: Optional[str], payload: dict) -> None:
    setup_logging()
    register_all_jobs(job_registry)

    if run_once:
        spec = job_registry.get(run_once)
        if spec is None:
            raise SystemExit(f"未注册的任务: {run_once}（可用 --list 查看）")
        await _init_runtime(require_redis=False)
        try:
            logger.info("▶️ 手动执行任务: %s", run_once)
            result = await spec.handler(payload)
            logger.info("✅ 执行结果: %s", result)
        finally:
            await close_db()
        return

    await _init_runtime(require_redis=(role == "worker"))
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()
    _install_signal_handlers(loop, stop_event)

    tasks: Set[asyncio.Task] = set()
    daemon: Optional[SchedulerDaemon] = None
    worker: Optional[SchedulerWorker] = None

    try:
        if role in {"scheduler", "all"}:
            daemon = SchedulerDaemon(scheduler_config, job_registry)
            t = asyncio.create_task(daemon.start())
            tasks.add(t)

        if role in {"worker", "all"}:
            worker = SchedulerWorker(scheduler_config, job_registry)
            t = asyncio.create_task(worker.start())
            tasks.add(t)

        logger.info("🚀 scheduler 运行中 (role=%s)，队列=%s", role, scheduler_config.queues)
        await stop_event.wait()
    finally:
        if daemon is not None:
            await daemon.stop()
        if worker is not None:
            await worker.stop()
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await close_db()
        logger.info("👋 scheduler 已全部退出")


def main() -> None:
    parser = argparse.ArgumentParser(description="AI-Invest 独立任务调度系统")
    parser.add_argument("--role", choices=["all", "scheduler", "worker"], default="all", help="运行角色")
    parser.add_argument("--list", action="store_true", help="列出所有已注册任务")
    parser.add_argument("--run-once", metavar="JOB_NAME", help="手动立即执行一次指定任务")
    parser.add_argument("--payload", default="{}", help="JSON 格式任务参数（配合 --run-once）")
    args = parser.parse_args()

    if args.list:
        register_all_jobs(job_registry)
        for spec in job_registry.list_specs():
            trigger_desc = (
                f"cron({spec.cron_kwargs})"
                if spec.trigger == "cron"
                else (f"interval({spec.interval_seconds}s)" if spec.trigger == "interval" else "queue")
            )
            print(f"{spec.name:<32} {trigger_desc:<28} queue={spec.queue:<8} {spec.description}")
        return

    payload = json.loads(args.payload or "{}")
    try:
        asyncio.run(_run(args.role, args.run_once, payload))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
