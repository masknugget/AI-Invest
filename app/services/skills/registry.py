"""
官方技能注册表与用户技能启停服务
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict, List

from typing import Optional

from app.core.database import get_mongo_db
from app.core.v1_response import not_found
from app.models.skill import SkillListResponse, SkillResponse, SkillSearchItem, SkillSearchResponse
from app.services.connectors.constants import CONNECTOR_CATALOG
from app.utils.timezone import now_tz

USER_SKILLS_COLLECTION = "user_skills"

# 8 个官方预装技能（不可卸载，仅支持启停）
OFFICIAL_SKILLS: List[Dict[str, Any]] = [
    {
        "id": "stock_quick_read",
        "name": "个股速读",
        "description": "一页看懂公司业务、财务质量与估值水平，数字均可回溯。",
        "depends_on": ["ashare_mcp"],
    },
    {
        "id": "smart_alert",
        "name": "智能预警",
        "description": "自然语言创建价格/均线/BOLL 条件预警，支持历史胜率回测。",
        "depends_on": ["ashare_mcp"],
    },
    {
        "id": "abnormal_attribution",
        "name": "异动归因",
        "description": "盘中大单与急涨急跌监控，结合板块与资金给出事实归因。",
        "depends_on": ["ashare_mcp"],
    },
    {
        "id": "sentiment_radar",
        "name": "情绪解读",
        "description": "六维市场情绪雷达评分与跨市场赚钱效应解读。",
        "depends_on": ["ashare_mcp"],
    },
    {
        "id": "financial_check",
        "name": "财务异常自检",
        "description": "基于规则引擎检测归母/扣非背离、现金流异常等财务信号。",
        "depends_on": ["ifind_mcp", "ashare_mcp"],
    },
    {
        "id": "portfolio_diagnosis",
        "name": "持仓诊断",
        "description": "账户健康度五维评分、行业集中度与风险预警。",
        "depends_on": ["ashare_mcp"],
    },
    {
        "id": "daily_review",
        "name": "盘后预警复盘",
        "description": "收盘自动汇总今日/有效/失效/漏触发四栏复盘。",
        "depends_on": ["ashare_mcp"],
    },
    {
        "id": "overnight_review",
        "name": "隔夜复盘",
        "description": "按 A股/港股/美股生成归因、主线、资金与观察四栏复盘。",
        "depends_on": ["ashare_mcp"],
    },
]

_SKILL_MAP = {skill["id"]: skill for skill in OFFICIAL_SKILLS}


class SkillRegistryService:
    """技能注册与启停服务"""

    async def ensure_indexes(self) -> None:
        db = get_mongo_db()
        await db[USER_SKILLS_COLLECTION].create_index([("user_id", 1), ("skill_id", 1)], unique=True)

    async def list_skills(self, user_id: str) -> SkillListResponse:
        db = get_mongo_db()
        user_docs = await db[USER_SKILLS_COLLECTION].find({"user_id": user_id}).to_list(length=100)
        state_map = {doc["skill_id"]: doc for doc in user_docs}

        connectors = await db["connectors"].find({"user_id": user_id}).to_list(length=100)
        connected_types = {doc["type"] for doc in connectors if doc.get("status") in {"已连接", "已启用"}}

        since = now_tz() - timedelta(days=30)
        items: List[SkillResponse] = []
        installed = 0
        for skill in OFFICIAL_SKILLS:
            sid = skill["id"]
            state = state_map.get(sid)
            enabled = bool(state["enabled"]) if state else True
            if enabled:
                installed += 1

            depends = []
            for dep in skill["depends_on"]:
                dep_name = str(CONNECTOR_CATALOG.get(dep, {}).get("name", dep))
                if dep in connected_types:
                    depends.append(f"{dep_name}（已启用）")
                elif dep == "ashare_mcp":
                    depends.append(f"{dep_name}（兜底可用）")
                else:
                    depends.append(f"{dep_name}（未配置）")

            usage_30d = await db["operation_logs"].count_documents(
                {
                    "user_id": user_id,
                    "skill_id": sid,
                    "created_at": {"$gte": since},
                }
            )
            items.append(
                SkillResponse(
                    id=sid,
                    name=skill["name"],
                    official=True,
                    enabled=enabled,
                    description=skill["description"],
                    depends=depends,
                    usage_30d=usage_30d,
                )
            )
        return SkillListResponse(installed=installed, items=items)

    async def toggle_skill(self, user_id: str, skill_id: str, enabled: bool) -> SkillResponse:
        skill = _SKILL_MAP.get(skill_id)
        if skill is None:
            raise not_found(f"技能 {skill_id} 不存在")

        db = get_mongo_db()
        await self.ensure_indexes()
        await db[USER_SKILLS_COLLECTION].update_one(
            {"user_id": user_id, "skill_id": skill_id},
            {
                "$set": {
                    "enabled": enabled,
                    "depends_on": skill["depends_on"][0],
                    "updated_at": now_tz(),
                },
                "$setOnInsert": {"created_at": now_tz()},
            },
            upsert=True,
        )
        result = await self.list_skills(user_id)
        for item in result.items:
            if item.id == skill_id:
                return item
        raise not_found(f"技能 {skill_id} 不存在")


# 发现区第三方内测技能（需能力声明 + 安全审核，未正式上架前标记「内测邀请中」）
DISCOVERY_THIRD_PARTY_SKILLS: List[Dict[str, Any]] = [
    {
        "id": "grid_trading_assistant",
        "name": "网格交易助手",
        "version": "v1.2",
        "rating": 4.6,
        "review_status": "内测邀请中",
        "description": "基于波动区间的网格参数试算与风险提示（仅模拟，不直接下单）。",
    },
    {
        "id": "earnings_season_scanner",
        "name": "财报季扫描仪",
        "version": "v0.9",
        "rating": 4.3,
        "review_status": "内测邀请中",
        "description": "批量扫描自选股财报披露日期与业绩预告异动。",
    },
    {
        "id": "northbound_tracker",
        "name": "北向资金跟踪",
        "version": "v1.1",
        "rating": 4.5,
        "review_status": "内测邀请中",
        "description": "跟踪沪深港通持股变化与行业流向（数据时点强制标注）。",
    },
]


async def search_skills(user_id: str, q: Optional[str] = None) -> SkillSearchResponse:
    """发现区搜索：官方 8 技能（已上架）+ 第三方内测技能"""
    keyword = (q or "").strip().lower()
    results: List[SkillSearchItem] = []
    for skill in OFFICIAL_SKILLS:
        text = f"{skill['name']} {skill['description']} {skill['id']}".lower()
        if not keyword or keyword in text:
            results.append(
                SkillSearchItem(
                    name=skill["name"],
                    version="v1.0",
                    rating=5.0,
                    review_status="已上架",
                    description=skill["description"],
                    official=True,
                )
            )
    for skill in DISCOVERY_THIRD_PARTY_SKILLS:
        text = f"{skill['name']} {skill['description']} {skill['id']}".lower()
        if not keyword or keyword in text:
            results.append(
                SkillSearchItem(
                    name=skill["name"],
                    version=skill["version"],
                    rating=skill["rating"],
                    review_status=skill["review_status"],
                    description=skill["description"],
                    official=False,
                )
            )
    return SkillSearchResponse(results=results)


skill_registry_service = SkillRegistryService()
