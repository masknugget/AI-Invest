"""
专家团队路由（/api/v1/experts*）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.models.expert import ExpertListResponse, ExpertSessionCreateResponse
from app.routers.auth_db import get_current_user
from app.services.experts.registry import list_experts
from app.services.experts.session_service import create_expert_session

router = APIRouter()


@router.get("/experts", response_model=ExpertListResponse, summary="专家列表（按场景找人）")
async def get_experts(user: dict = Depends(get_current_user)) -> ExpertListResponse:
    return await list_experts(user["id"])


@router.post("/experts/{expertId}/sessions", response_model=ExpertSessionCreateResponse, status_code=201, summary="新建专家会话")
async def create_session(
    expertId: str,
    user: dict = Depends(get_current_user),
) -> ExpertSessionCreateResponse:
    return await create_expert_session(user["id"], expertId)
