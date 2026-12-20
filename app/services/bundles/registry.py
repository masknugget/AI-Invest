"""
场景套件注册表（盯盘 / 投研 / 纪律 三件套）
"""

from __future__ import annotations

from typing import Any, Dict, List

from app.core.database import get_mongo_db
from app.models.bundle import Bundle, BundleListResponse
from app.services.connectors.constants import CONNECTOR_CATALOG, FREE_FALLBACK_TYPE
from app.services.skills.registry import USER_SKILLS_COLLECTION, _SKILL_MAP

USER_BUNDLES_COLLECTION = "user_bundles"
CONNECTORS_COLLECTION = "connectors"

BUNDLES: List[Dict[str, Any]] = [
    {
        "id": "bundle_watch",
        "name": "盯盘套件",
        "audience": "面向日常盯盘、需要价格/均线/异动实时提醒的用户",
        "skills": ["smart_alert", "abnormal_attribution", "sentiment_radar"],
        "connectors": [FREE_FALLBACK_TYPE, "ifind_mcp"],
        "byok_guide": True,
    },
    {
        "id": "bundle_research",
        "name": "投研套件",
        "audience": "面向基本面研究与财报核查的进阶投资者",
        "skills": ["stock_quick_read", "financial_check", "daily_review", "overnight_review"],
        "connectors": [FREE_FALLBACK_TYPE, "ifind_mcp", "hengsheng"],
        "byok_guide": True,
    },
    {
        "id": "bundle_discipline",
        "name": "纪律套件",
        "audience": "面向持仓风控与交易纪律执行的稳健型用户（仅需免费行情源）",
        "skills": ["smart_alert", "portfolio_diagnosis", "daily_review"],
        "connectors": [FREE_FALLBACK_TYPE],
        "byok_guide": False,
    },
]

BUNDLE_MAP: Dict[str, Dict[str, Any]] = {b["id"]: b for b in BUNDLES}


async def list_bundles(user_id: str) -> BundleListResponse:
    db = get_mongo_db()
    installed_docs = await db[USER_BUNDLES_COLLECTION].find({"user_id": user_id}).to_list(length=50)
    installed_ids = {d["bundle_id"] for d in installed_docs}
    skill_docs = await db[USER_SKILLS_COLLECTION].find({"user_id": user_id}).to_list(length=100)
    skill_state = {d["skill_id"]: bool(d.get("enabled", True)) for d in skill_docs}
    conn_docs = await db[CONNECTORS_COLLECTION].find({"user_id": user_id}).to_list(length=50)
    active_conns = {d["type"] for d in conn_docs if d.get("status") in {"已连接", "已启用", "兜底"}}

    items: List[Bundle] = []
    for b in BUNDLES:
        missing = [
            str(CONNECTOR_CATALOG[c]["name"])
            for c in b["connectors"]
            if c != FREE_FALLBACK_TYPE and c not in active_conns
        ]
        items.append(
            Bundle(
                id=b["id"],
                name=b["name"],
                audience=b["audience"],
                skills=[_SKILL_MAP[s]["name"] for s in b["skills"]],
                connectors=[str(CONNECTOR_CATALOG[c]["name"]) for c in b["connectors"]],
                byok_guide=bool(b["byok_guide"] and missing),
                installed=b["id"] in installed_ids,
                missing_connectors=missing,
            )
        )
    return BundleListResponse(items=items)
