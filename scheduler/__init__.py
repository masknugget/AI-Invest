"""
AI-Invest 独立任务调度系统（与 app 并列）

- 控制面（scheduler）：APScheduler 定时触发 + Redis Leader 选举（多实例仅一个触发）
- 执行面（worker）：Redis 可靠队列消费 + Tenacity 重试 + 同步阻塞任务进程池隔离 + 死信队列
- 业务逻辑复用 app/services/*，本目录只负责调度、投递、幂等与生命周期管理
"""

__version__ = "0.1.0"
