"""
定时与队列任务装配入口

所有业务实现均复用 app/services/*，此处仅做任务注册与参数接线。
"""

from __future__ import annotations

from scheduler.registry import JobRegistry


def register_all_jobs(registry: JobRegistry) -> None:
    from scheduler.jobs import alerts, bots, dashboard, market_sync, reports, reviews

    alerts.register(registry)
    reviews.register(registry)
    bots.register(registry)
    reports.register(registry)
    market_sync.register(registry)
    dashboard.register(registry)
