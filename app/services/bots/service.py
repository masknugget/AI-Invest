"""
模拟盘 Bot 创建、查询辅助与生命周期控制（暂停 / 恢复 / 不可逆终止）
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, Optional

from app.core.database import get_mongo_db
from app.core.v1_response import bad_request, not_found
from app.models.bot import BotActionResponse, BotCreateRequest, Bot
from app.services.bots.compiler import verify_dsl_signature
from app.services.bots.compliance import validate_compliance
from app.services.bots.query_service import build_bot_response
from app.utils.timezone import now_tz

PAPER_BOTS_COLLECTION = "paper_bots"
BOT_EXECUTION_LOGS_COLLECTION = "bot_execution_logs"
OPERATION_LOGS_COLLECTION = "operation_logs"


async def ensure_bot_indexes() -> None:
    db = get_mongo_db()
    await db[PAPER_BOTS_COLLECTION].create_index("bot_id", unique=True)
    await db[PAPER_BOTS_COLLECTION].create_index([("user_id", 1), ("created_at", -1)])
    await db[BOT_EXECUTION_LOGS_COLLECTION].create_index([("bot_id", 1), ("created_at", -1)])


async def write_bot_audit(user_id: str, action_type: str, action: str, details: Dict[str, Any], success: bool = True) -> None:
    try:
        db = get_mongo_db()
        now = now_tz().replace(tzinfo=None)
        await db[OPERATION_LOGS_COLLECTION].insert_one(
            {
                "user_id": user_id,
                "username": user_id,
                "action_type": action_type,
                "action": action,
                "details": {**details, "env": "模拟盘"},
                "success": success,
                "created_at": now,
                "timestamp": now,
            }
        )
    except Exception:
        pass


async def get_bot_doc(user_id: str, bot_id: str) -> Dict[str, Any]:
    db = get_mongo_db()
    doc = await db[PAPER_BOTS_COLLECTION].find_one({"bot_id": bot_id})
    if not doc or str(doc.get("user_id")) != str(user_id):
        raise not_found("Bot 不存在")
    return doc


async def create_bot(user_id: str, payload: BotCreateRequest) -> Bot:
    try:
        dsl_obj = json.loads(payload.dsl)
        if not isinstance(dsl_obj, dict) or not dsl_obj.get("rules") or not dsl_obj.get("universe"):
            raise ValueError("DSL 缺少 universe 或 rules")
    except (TypeError, ValueError) as exc:
        raise bad_request(f"StrategyDSL JSON 无效: {exc}") from exc

    if not verify_dsl_signature(payload.dsl, payload.dsl_signature):
        raise bad_request("DSL 签名校验失败：必须先通过 /bots/compile 编译并确认白盒预览后再创建 Bot")

    validate_compliance(payload.dsl)
    await ensure_bot_indexes()
    db = get_mongo_db()
    now = now_tz()
    bot_id = f"bot_{uuid.uuid4().hex[:8]}"
    risk = dsl_obj.get("risk") or {}

    doc = {
        "bot_id": bot_id,
        "user_id": user_id,
        "name": payload.name.strip(),
        "env": "模拟盘",
        "status": "运行中",
        "dsl": dsl_obj,
        "initial_cash": float(payload.initial_cash),
        "cash": float(payload.initial_cash),
        "positions": {},
        "realized_trades": [],
        "equity_curve": [],
        "circuit_breaker": {
            "daily_loss_pct": float(risk.get("max_daily_loss_pct", -4.0)),
            "max_consecutive_stops": int(risk.get("max_consecutive_stops", 2)),
            "max_gap_down_pct": float(risk.get("max_gap_down_pct", -3.0)),
            "consecutive_stops": 0,
            "last_daily_loss_pct": 0.0,
            "last_gap_pct": 0.0,
        },
        "cooldown_remaining": 0,
        "processed_dates": [],
        "qualified_days": 0,
        "pause_reason": None,
        "created_at": now,
        "updated_at": now,
    }
    await db[PAPER_BOTS_COLLECTION].insert_one(doc)
    await write_bot_audit(user_id, "paper_bot_create", f"创建模拟盘 Bot · {doc['name']}", {"bot_id": bot_id, "initial_cash": payload.initial_cash})
    return await build_bot_response(doc)


async def pause_bot(user_id: str, bot_id: str) -> BotActionResponse:
    db = get_mongo_db()
    doc = await get_bot_doc(user_id, bot_id)
    if doc["status"] == "已终止":
        raise bad_request("Bot 已终止，无法操作")
    if doc["status"] == "运行中":
        await db[PAPER_BOTS_COLLECTION].update_one(
            {"bot_id": bot_id},
            {"$set": {"status": "已暂停", "pause_reason": "用户手动暂停", "updated_at": now_tz()}},
        )
        await write_bot_audit(user_id, "paper_bot_pause", f"暂停 Bot · {doc['name']}", {"bot_id": bot_id})
    return BotActionResponse(id=bot_id, status="已暂停", message="已暂停")


async def resume_bot(user_id: str, bot_id: str) -> BotActionResponse:
    db = get_mongo_db()
    doc = await get_bot_doc(user_id, bot_id)
    if doc["status"] == "已终止":
        raise bad_request("Bot 已被 kill 终止，不可恢复")
    if doc["status"] in {"已暂停", "已熔断"}:
        cb = dict(doc.get("circuit_breaker") or {})
        cb["consecutive_stops"] = 0
        await db[PAPER_BOTS_COLLECTION].update_one(
            {"bot_id": bot_id},
            {"$set": {"status": "运行中", "pause_reason": None, "circuit_breaker": cb, "updated_at": now_tz()}},
        )
        await write_bot_audit(user_id, "paper_bot_resume", f"恢复 Bot · {doc['name']}", {"bot_id": bot_id, "from_status": doc["status"]})
    return BotActionResponse(id=bot_id, status="运行中", message="已恢复")


async def kill_bot(user_id: str, bot_id: str) -> BotActionResponse:
    db = get_mongo_db()
    doc = await get_bot_doc(user_id, bot_id)
    if doc["status"] != "已终止":
        await db[PAPER_BOTS_COLLECTION].update_one(
            {"bot_id": bot_id},
            {"$set": {"status": "已终止", "pause_reason": "用户执行 kill 终止（不可逆）", "killed_at": now_tz(), "updated_at": now_tz()}},
        )
        await write_bot_audit(user_id, "paper_bot_kill", f"终止 Bot · {doc['name']}（不可逆）", {"bot_id": bot_id, "irreversible": True})
    return BotActionResponse(id=bot_id, status="已终止", message="已终止")
