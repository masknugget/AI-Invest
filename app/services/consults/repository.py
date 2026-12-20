"""
会诊记录存储与读取（consult_records 集合，按 user_id 隔离）
"""

from __future__ import annotations

from typing import Any, Dict

from app.core.database import get_mongo_db
from app.core.v1_response import not_found
from app.models.consult import Consult

CONSULT_RECORDS_COLLECTION = "consult_records"


def to_consult(doc: Dict[str, Any]) -> Consult:
    return Consult(
        consult_id=str(doc["consult_id"]),
        team_id=str(doc["team_id"]),
        question=str(doc["question"]),
        status=str(doc.get("status") or "进行中"),
        elapsed=str(doc.get("elapsed") or "0.0s"),
        routing=list(doc.get("routing") or []),
        answers=list(doc.get("answers") or []),
        summary=doc.get("summary"),
        holdings=list(doc.get("holdings") or []),
        progress=str(doc.get("progress") or "0/3"),
    )


async def get_consult(user_id: str, consult_id: str) -> Consult:
    db = get_mongo_db()
    doc = await db[CONSULT_RECORDS_COLLECTION].find_one({"consult_id": consult_id})
    if not doc or str(doc.get("user_id")) != str(user_id):
        raise not_found("会诊记录不存在")
    return to_consult(doc)
