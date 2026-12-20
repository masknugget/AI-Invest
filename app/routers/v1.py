"""
/api/v1 智能股票分析平台路由聚合器

说明：
- 在现有 FastAPI 应用中增量挂载新功能域路由，统一前缀 /api/v1。
- 每个子路由文件内部均保证静态路径先于动态参数路径注册。
- 后续阶段（预警、看板、报告生成、Bot 等）在此追加 include_router 即可。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.routers import (
    alerts,
    analysis_task,
    bots,
    bundles,
    chat,
    connectors,
    consults,
    dashboard,
    experts,
    notification_settings,
    orders,
    portfolio,
    quotes,
    report_center,
    review,
    share,
    skills,
    stocks,
    v1_ws,
    watchlist,
)

router = APIRouter()

# Phase 1：数据与连接底座 + 基础配置
router.include_router(connectors.router, tags=["连接器"])
router.include_router(stocks.router, tags=["行情数据"])
router.include_router(quotes.router, tags=["行情数据"])
router.include_router(skills.router, tags=["技能"])
router.include_router(notification_settings.router, tags=["通知设置"])
router.include_router(analysis_task.router, tags=["分析任务"])

# Phase 2：自选持仓 + 智能看板 + 报告读取
router.include_router(watchlist.router, tags=["自选池"])
router.include_router(portfolio.router, tags=["自选池"])
router.include_router(dashboard.router, tags=["智能看板"])
router.include_router(report_center.router, tags=["报告"])
router.include_router(v1_ws.router, tags=["WebSocket"])

# Phase 3：异步任务 + 报告生成 + 统一对话
router.include_router(chat.router, tags=["对话助手"])

# Phase 4：预警 + 技能审计/套件 + 复盘日报
router.include_router(alerts.router, tags=["预警"])
router.include_router(bundles.router, tags=["套件"])
router.include_router(review.router, tags=["复盘日报"])

# Phase 5：专家团队 + 会诊 + 模拟盘 Bot + 条件单 + 分享
router.include_router(experts.router, tags=["专家团队"])
router.include_router(consults.router, tags=["会诊"])
router.include_router(bots.router, tags=["模拟盘Bot"])
router.include_router(orders.router, tags=["条件单"])
router.include_router(share.router, tags=["分享"])
