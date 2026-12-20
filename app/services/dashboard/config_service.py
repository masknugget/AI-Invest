"""
看板卡片配置服务：用户级持久化，保存后主动推送 WS 全量刷新
"""

from __future__ import annotations

from typing import List

from app.core.database import get_mongo_db
from app.core.v1_response import bad_request
from app.models.dashboard import DashboardCard, DashboardConfig
from app.utils.timezone import now_tz

DASHBOARD_CONFIGS_COLLECTION = "dashboard_configs"

DEFAULT_CARDS: List[dict] = [
    {"id": "index_overview", "title": "市场指数概览", "market": "cn", "refresh": "实时", "order": 0},
    {"id": "sector_strength", "title": "板块表现", "market": "cn", "refresh": "5分钟", "order": 1},
    {"id": "sentiment_radar", "title": "市场情绪雷达", "market": "cn", "refresh": "实时", "order": 2},
    {"id": "intraday_moves", "title": "盘中异动监控", "market": "cn", "refresh": "实时", "order": 3},
    {"id": "hot_stocks", "title": "热门股票榜", "market": "cn", "refresh": "5分钟", "order": 4},
]


class DashboardConfigService:
    async def ensure_indexes(self) -> None:
        db = get_mongo_db()
        await db[DASHBOARD_CONFIGS_COLLECTION].create_index("user_id", unique=True)

    async def get_config(self, user_id: str) -> DashboardConfig:
        db = get_mongo_db()
        doc = await db[DASHBOARD_CONFIGS_COLLECTION].find_one({"user_id": user_id})
        if doc and isinstance(doc.get("cards"), list):
            cards = [DashboardCard(**c) for c in doc["cards"] if isinstance(c, dict)]
            cards.sort(key=lambda c: c.order)
            return DashboardConfig(cards=cards)
        return DashboardConfig(cards=[DashboardCard(**c) for c in DEFAULT_CARDS])

    async def save_config(self, user_id: str, config: DashboardConfig) -> DashboardConfig:
        ids = [c.id for c in config.cards]
        if len(set(ids)) != len(ids):
            raise bad_request("看板卡片 id 不能重复")

        ordered = sorted(enumerate(config.cards), key=lambda pair: (pair[1].order, pair[0]))
        normalized = [
            DashboardCard(id=c.id, title=c.title, market=c.market, refresh=c.refresh, order=pos)
            for pos, (_, c) in enumerate(ordered)
        ]
        saved = DashboardConfig(cards=normalized)

        db = get_mongo_db()
        await self.ensure_indexes()
        await db[DASHBOARD_CONFIGS_COLLECTION].update_one(
            {"user_id": user_id},
            {
                "$set": {"cards": [c.model_dump() for c in normalized], "updated_at": now_tz()},
                "$setOnInsert": {"created_at": now_tz()},
            },
            upsert=True,
        )

        # 配置变更后，主动向该用户已订阅的 /ws/dashboard 连接推送全量 dashboard.update
        try:
            from app.services.dashboard.ws_hub import dashboard_ws_hub

            await dashboard_ws_hub.notify_config_changed(user_id)
        except Exception:
            pass

        return saved


dashboard_config_service = DashboardConfigService()
