"""
任务注册表（JobSpec + JobRegistry）

支持三种触发方式：
- cron：按 cron 表达式/时分秒触发（由 Leader 节点的 APScheduler 投递）
- interval：按固定秒数间隔触发（由 Leader 节点的 APScheduler 投递）
- queue：仅由 API 或人工通过 dispatcher 投递到队列执行

业务函数统一签名为 async def handler(payload: dict) -> Any。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Literal, Optional

logger = logging.getLogger(__name__)

TriggerType = Literal["cron", "interval", "queue"]
JobHandler = Callable[[Dict[str, Any]], Awaitable[Any]]


@dataclass
class JobSpec:
    name: str
    handler: JobHandler
    trigger: TriggerType = "queue"
    cron_kwargs: Dict[str, Any] = field(default_factory=dict)
    interval_seconds: Optional[int] = None
    queue: str = "default"
    timeout_seconds: int = 300
    max_retries: int = 3
    run_in_process: bool = False  # True 表示同步阻塞函数，放到独立进程池执行
    trading_calendar: Optional[str] = None  # 如 XSHG / XNYS，非交易日自动跳过
    description: str = ""


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: Dict[str, JobSpec] = {}

    def register(self, spec: JobSpec) -> JobSpec:
        if spec.name in self._jobs:
            logger.debug("覆盖已注册任务: %s", spec.name)
        self._jobs[spec.name] = spec
        return spec

    def job(
        self,
        name: str,
        *,
        trigger: TriggerType = "queue",
        queue: str = "default",
        timeout_seconds: int = 300,
        max_retries: int = 3,
        run_in_process: bool = False,
        trading_calendar: Optional[str] = None,
        description: str = "",
        **trigger_kwargs: Any,
    ) -> Callable[[JobHandler], JobHandler]:
        """装饰器注册任务：@registry.job('daily_review', trigger='cron', hour=15, minute=35)"""

        def _decorator(func: JobHandler) -> JobHandler:
            cron_kwargs = dict(trigger_kwargs) if trigger == "cron" else {}
            interval = trigger_kwargs.get("seconds") if trigger == "interval" else None
            self.register(
                JobSpec(
                    name=name,
                    handler=func,
                    trigger=trigger,
                    cron_kwargs=cron_kwargs,
                    interval_seconds=interval,
                    queue=queue,
                    timeout_seconds=timeout_seconds,
                    max_retries=max_retries,
                    run_in_process=run_in_process,
                    trading_calendar=trading_calendar,
                    description=description,
                )
            )
            return func

        return _decorator

    def get(self, name: str) -> Optional[JobSpec]:
        return self._jobs.get(name)

    def list_specs(self) -> List[JobSpec]:
        return list(self._jobs.values())

    async def apply_db_overrides(self, db, collection: str = "scheduled_jobs") -> None:
        """从 MongoDB 读取启用/禁用与 cron 覆盖配置（不修改代码即可调整调度计划）"""
        try:
            async for doc in db[collection].find({}):
                name = doc.get("name")
                spec = self._jobs.get(str(name))
                if not spec:
                    continue
                if doc.get("enabled") is False:
                    spec.trigger = "queue"
                    continue
                if isinstance(doc.get("cron_kwargs"), dict) and doc["cron_kwargs"]:
                    spec.trigger = "cron"
                    spec.cron_kwargs = dict(doc["cron_kwargs"])
                if doc.get("interval_seconds"):
                    spec.trigger = "interval"
                    spec.interval_seconds = int(doc["interval_seconds"])
                if doc.get("max_retries") is not None:
                    spec.max_retries = int(doc["max_retries"])
        except Exception as exc:
            logger.debug("读取 scheduled_jobs 覆盖配置失败: %s", exc)


job_registry = JobRegistry()
