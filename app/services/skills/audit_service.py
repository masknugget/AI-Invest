"""
技能调用审计日志服务（谁 / 何时 / 哪个技能 / 哪个连接器 / 数据时点 / 耗时）

写入现有 operation_logs 集合（新增文档，不修改旧文档结构），保留 3 年可导出。
"""

from __future__ import annotations

from typing import Optional

from app.core.database import get_mongo_db
from app.models.skill import SkillAuditLogItem, SkillAuditLogResponse
from app.services.market_data.symbol_utils import parse_datetime
from app.utils.timezone import now_tz

OPERATION_LOGS_COLLECTION = "operation_logs"
SKILL_AUDIT_ACTION = "skill_call"


async def record_skill_call(
    user_id: str,
    username: str,
    skill_id: str,
    skill_name: str,
    connector: str,
    data_time: str,
    *,
    success: bool = True,
    latency_ms: int = 0,
) -> None:
    """记录一次技能调用审计（异常静默，不阻塞业务）"""
    try:
        db = get_mongo_db()
        now = now_tz()
        await db[OPERATION_LOGS_COLLECTION].insert_one(
            {
                "user_id": user_id,
                "username": username,
                "action_type": SKILL_AUDIT_ACTION,
                "action": f"调用技能 · {skill_name}",
                "skill_id": skill_id,
                "details": {"connector": connector, "data_time": data_time},
                "success": bool(success),
                "error_message": None if success else "技能调用失败",
                "duration_ms": int(latency_ms),
                "created_at": now.replace(tzinfo=None),
                "timestamp": now.replace(tzinfo=None),
            }
        )
    except Exception:
        pass


async def list_audit_logs(user_id: str, skill_id: Optional[str] = None, limit: int = 20) -> SkillAuditLogResponse:
    db = get_mongo_db()
    limit = max(1, min(200, int(limit)))
    query: dict = {
        "user_id": user_id,
        "$or": [{"skill_id": {"$exists": True}}, {"action_type": SKILL_AUDIT_ACTION}],
    }
    if skill_id:
        query["skill_id"] = skill_id

    docs = await (
        db[OPERATION_LOGS_COLLECTION]
        .find(query)
        .sort("created_at", -1)
        .to_list(length=limit)
    )
    items = []
    for d in docs:
        dt = parse_datetime(d.get("created_at") or d.get("timestamp")) or now_tz()
        details = d.get("details") or {}
        items.append(
            SkillAuditLogItem(
                time=dt.strftime("%H:%M:%S"),
                skill=str(d.get("skill_name") or details.get("skill_name") or d.get("action", "").replace("调用技能 · ", "") or d.get("skill_id", "")),
                connector=str(details.get("connector") or d.get("connector") or "-"),
                data_time=str(details.get("data_time") or d.get("data_time") or "-"),
                result="成功" if d.get("success", True) else "失败",
                latency_ms=int(d.get("duration_ms") or 0),
            )
        )
    return SkillAuditLogResponse(items=items)
