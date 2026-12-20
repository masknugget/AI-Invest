"""
统一对话路由（/api/v1/chat）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.models.chat import ChatReply, ChatRequest
from app.routers.auth_db import get_current_user
from app.services.chat.pipeline import run_chat_pipeline

router = APIRouter()


@router.post("/chat", response_model=ChatReply, summary="统一对话入口（看板助手 / 对话式建预警 / 专家对话）")
async def post_chat(
    payload: ChatRequest,
    user: dict = Depends(get_current_user),
) -> ChatReply:
    return await run_chat_pipeline(user["id"], payload)
