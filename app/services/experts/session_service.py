"""
专家会话服务：创建上下文隔离的专家会话，后续对话复用 POST /chat(expert_id, session_id)
"""

from __future__ import annotations

import uuid

from app.core.database import get_mongo_db
from app.core.v1_response import bad_request, not_found
from app.models.expert import ExpertSessionCreateResponse
from app.services.chat.pipeline import CHAT_SESSIONS_COLLECTION
from app.services.experts.registry import EXPERT_MAP
from app.utils.timezone import now_tz


async def create_expert_session(user_id: str, expert_id: str) -> ExpertSessionCreateResponse:
    spec = EXPERT_MAP.get(expert_id)
    if spec is None:
        raise not_found(f"专家 {expert_id} 不存在")
    if spec.get("team"):
        raise bad_request("会诊团请通过 POST /consults 发起团队会诊")

    db = get_mongo_db()
    session_id = f"s_exp_{uuid.uuid4().hex[:10]}"
    opening = str(spec["opening"])
    now = now_tz()
    await db[CHAT_SESSIONS_COLLECTION].insert_one(
        {
            "session_id": session_id,
            "user_id": user_id,
            "expert_id": expert_id,
            "context": "expert",
            "messages": [{"role": "assistant", "content": opening, "created_at": now}],
            "created_at": now,
            "updated_at": now,
        }
    )
    return ExpertSessionCreateResponse(session_id=session_id, opening=opening)
