"""
预警规则 CRUD 服务（归属当前 JWT 用户）
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta
from typing import Any, Dict, List, Optional

from app.core.database import get_mongo_db
from app.core.v1_response import bad_request, not_found
from app.models.alert import AlertRule, AlertRuleInput, AlertRuleListResponse
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.watchlist.service import lookup_stock_meta
from app.utils.timezone import now_tz

ALERT_RULES_COLLECTION = "alert_rules"
ALERT_TRIGGERS_COLLECTION = "alert_triggers"


async def ensure_alert_indexes() -> None:
    db = get_mongo_db()
    await db[ALERT_RULES_COLLECTION].create_index("alert_id", unique=True)
    await db[ALERT_RULES_COLLECTION].create_index([("user_id", 1), ("enabled", 1)])
    await db[ALERT_TRIGGERS_COLLECTION].create_index([("user_id", 1), ("trigger_date", -1)])


def parse_daily_limit(raw: Optional[str]) -> int:
    if not raw:
        return 5
    m = re.search(r"(\d+)", str(raw))
    return max(1, int(m.group(1))) if m else 5


def compute_expires_at(validity: str):
    now = now_tz()
    if validity == "7 天":
        return now + timedelta(days=7)
    if validity == "30 天":
        return now + timedelta(days=30)
    return None


def describe_rule(condition_type: str, params: Dict[str, Any], composite: Optional[Dict[str, Any]] = None) -> str:
    suffix = ""
    if composite and composite.get("conditions"):
        sub = composite["conditions"][0]
        if sub.get("condition_type") == "量能异动" and (sub.get("params") or {}).get("vol_ratio_max"):
            suffix = " 且缩量"
        elif sub.get("condition_type") == "量能异动":
            suffix = " 且放量"
    if condition_type == "均线":
        return f"{params.get('direction', '接近')} {params.get('ma', 'MA20')} {params.get('tolerance', '±1.5%')}{suffix}"
    if condition_type == "固定价格":
        op_map = {"<=": "跌破", ">=": "突破", "接近": "接近"}
        op = op_map.get(str(params.get("operator", "接近")), str(params.get("operator")))
        return f"{op} {params.get('price')} 元"
    if condition_type == "BOLL":
        return f"{params.get('direction', '接近')} BOLL {params.get('band', '下轨')}"
    return "量能异动"


def _is_expired(doc: Dict[str, Any]) -> bool:
    exp = doc.get("expires_at")
    if exp is None:
        return False
    if hasattr(exp, "tzinfo") and exp.tzinfo is None:
        exp = exp.replace(tzinfo=now_tz().tzinfo)
    return exp < now_tz()


def _to_rule(doc: Dict[str, Any]) -> AlertRule:
    today = now_tz().strftime("%Y-%m-%d")
    today_count = int(doc.get("today_trigger_count", 0)) if doc.get("last_trigger_date") == today else 0
    enabled = bool(doc.get("enabled", True))
    if _is_expired(doc):
        status = "已过期"
        enabled = False
    elif not enabled:
        status = str(doc.get("status") or "已暂停")
        if status == "生效中":
            status = "已暂停"
    else:
        status = "生效中"

    validity = doc.get("validity", "30 天")
    kind = "复合" if doc.get("composite") else "单条件"
    meta = f"{kind}条件 · {validity}有效 · 今日已触发 {today_count} 次"
    return AlertRule(
        id=str(doc["alert_id"]),
        title=str(doc["title"]),
        kind=kind,
        status=status,
        meta=meta,
        enabled=enabled,
        code=doc.get("code"),
        condition_type=doc.get("condition_type"),
        params=doc.get("params") or {},
    )


async def create_rule(user_id: str, payload: AlertRuleInput) -> AlertRule:
    try:
        norm = normalize_stock_code(payload.code)
    except ValueError as exc:
        raise bad_request(str(exc)) from exc

    if payload.condition_type == "固定价格" and not (payload.params or {}).get("price"):
        raise bad_request("固定价格预警必须提供 params.price")

    db = get_mongo_db()
    await ensure_alert_indexes()
    meta = await lookup_stock_meta(norm)
    now = now_tz()
    alert_id = f"a_{uuid.uuid4().hex[:8]}"
    composite = payload.composite.model_dump() if payload.composite else None
    title = f"{meta['name']} · {describe_rule(payload.condition_type, payload.params, composite)}"

    doc = {
        "alert_id": alert_id,
        "user_id": user_id,
        "code": norm.full_code,
        "symbol": norm.symbol,
        "stock_name": meta["name"],
        "condition_type": payload.condition_type,
        "params": dict(payload.params or {}),
        "composite": composite,
        "validity": payload.validity,
        "expires_at": compute_expires_at(payload.validity),
        "action_on_trigger": payload.action_on_trigger,
        "trigger_limit": payload.trigger_limit,
        "max_daily_triggers": parse_daily_limit(payload.trigger_limit),
        "title": title,
        "enabled": True,
        "status": "生效中",
        "today_trigger_count": 0,
        "last_trigger_date": now.strftime("%Y-%m-%d"),
        "created_at": now,
        "updated_at": now,
    }
    await db[ALERT_RULES_COLLECTION].insert_one(doc)
    return _to_rule(doc)


async def list_rules(user_id: str) -> AlertRuleListResponse:
    db = get_mongo_db()
    await ensure_alert_indexes()
    docs = await db[ALERT_RULES_COLLECTION].find({"user_id": user_id}).sort("created_at", -1).to_list(length=200)
    rules = [_to_rule(d) for d in docs]
    active = sum(1 for r in rules if r.enabled and r.status == "生效中")
    return AlertRuleListResponse(active=active, rules=rules)


async def get_rule_doc(user_id: str, alert_id: str) -> Dict[str, Any]:
    db = get_mongo_db()
    doc = await db[ALERT_RULES_COLLECTION].find_one({"alert_id": alert_id})
    if not doc or str(doc.get("user_id")) != str(user_id):
        raise not_found("预警规则不存在")
    return doc


async def toggle_rule(user_id: str, alert_id: str, enabled: bool) -> AlertRule:
    db = get_mongo_db()
    doc = await get_rule_doc(user_id, alert_id)
    if enabled and _is_expired(doc):
        raise bad_request("预警规则已过有效期，请重新创建")
    status = "生效中" if enabled else "已暂停"
    await db[ALERT_RULES_COLLECTION].update_one(
        {"alert_id": alert_id, "user_id": user_id},
        {"$set": {"enabled": enabled, "status": status, "updated_at": now_tz()}},
    )
    doc.update({"enabled": enabled, "status": status})
    return _to_rule(doc)


async def delete_rule(user_id: str, alert_id: str) -> None:
    db = get_mongo_db()
    result = await db[ALERT_RULES_COLLECTION].delete_one({"alert_id": alert_id, "user_id": user_id})
    if result.deleted_count == 0:
        raise not_found("预警规则不存在")
