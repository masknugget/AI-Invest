"""
团队会诊路由（/api/v1/consults*）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.models.consult import Consult, ConsultCreateRequest
from app.routers.auth_db import get_current_user
from app.services.consults.orchestrator import create_consult
from app.services.consults.repository import get_consult

router = APIRouter()


@router.post("/consults", response_model=Consult, status_code=202, summary="发起团队会诊（团长路由拆题并行作答）")
async def create_consult_endpoint(
    payload: ConsultCreateRequest,
    user: dict = Depends(get_current_user),
) -> Consult:
    return await create_consult(user["id"], payload)


@router.get("/consults/{consultId}", response_model=Consult, summary="会诊详情（完整留痕）")
async def get_consult_endpoint(
    consultId: str,
    user: dict = Depends(get_current_user),
) -> Consult:
    return await get_consult(user["id"], consultId)
