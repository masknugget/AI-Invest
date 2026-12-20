"""
分析工作台默认配置服务
"""

from __future__ import annotations

from datetime import date

from bson import ObjectId

from app.core.database import get_mongo_db
from app.models.analysis_config import AnalysisConfig
from app.utils.timezone import now_tz

ANALYSIS_CONFIGS_COLLECTION = "analysis_configs"

_TEAM_TO_INTERNAL = {
    "市场分析师": "market",
    "基本面分析师": "fundamentals",
    "新闻分析师": "news",
    "社交媒体分析师": "social",
}


class AnalysisConfigService:
    """分析配置读写（沿用原单股分析工作台偏好）"""

    async def ensure_indexes(self) -> None:
        db = get_mongo_db()
        await db[ANALYSIS_CONFIGS_COLLECTION].create_index("user_id", unique=True)

    async def get_config(self, user_id: str) -> AnalysisConfig:
        db = get_mongo_db()
        doc = await db[ANALYSIS_CONFIGS_COLLECTION].find_one({"user_id": user_id})
        if doc:
            return AnalysisConfig(
                preset=doc.get("preset", "沿用原「单股分析」工作台配置"),
                code=doc.get("code", "600519"),
                analysis_date=doc.get("analysis_date"),
                language=doc.get("language", "中文"),
                analyst_team=doc.get("analyst_team") or ["市场分析师", "基本面分析师", "新闻分析师"],
            )

        # 未单独保存时，回显用户偏好中的默认分析师与语言
        default_team = ["市场分析师", "基本面分析师", "新闻分析师"]
        language = "中文"
        if ObjectId.is_valid(user_id):
            user = await db["users"].find_one({"_id": ObjectId(user_id)}, {"preferences": 1})
            prefs = (user or {}).get("preferences") or {}
            raw_analysts = prefs.get("default_analysts")
            if isinstance(raw_analysts, list) and raw_analysts:
                mapped = [name for name in raw_analysts if name in _TEAM_TO_INTERNAL]
                if mapped:
                    default_team = mapped
            if prefs.get("language") in {"en-US", "en", "英文"}:
                language = "英文"

        return AnalysisConfig(
            analysis_date=date.today(),
            language=language,
            analyst_team=default_team,
        )

    async def save_config(self, user_id: str, config: AnalysisConfig) -> AnalysisConfig:
        db = get_mongo_db()
        await self.ensure_indexes()
        await db[ANALYSIS_CONFIGS_COLLECTION].update_one(
            {"user_id": user_id},
            {
                "$set": {
                    "preset": config.preset,
                    "code": config.code,
                    "analysis_date": config.analysis_date,
                    "language": config.language,
                    "analyst_team": config.analyst_team,
                    "updated_at": now_tz(),
                },
                "$setOnInsert": {"created_at": now_tz()},
            },
            upsert=True,
        )
        return config


analysis_config_service = AnalysisConfigService()
