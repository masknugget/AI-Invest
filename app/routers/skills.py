"""
技能中心路由（/api/v1/skills*）
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.models.skill import (
    SkillAuditLogResponse,
    SkillListResponse,
    SkillResponse,
    SkillSearchResponse,
    SkillToggleRequest,
)
from app.routers.auth_db import get_current_user
from app.services.skills.audit_service import list_audit_logs
from app.services.skills.registry import search_skills, skill_registry_service

router = APIRouter()


@router.get("/skills", response_model=SkillListResponse, summary="技能列表（官方预装 + 已安装）")
async def list_skills(user: dict = Depends(get_current_user)) -> SkillListResponse:
    return await skill_registry_service.list_skills(user["id"])


# 静态路径 /skills/search、/skills/audit-logs 先于动态参数路径注册
@router.get("/skills/search", response_model=SkillSearchResponse, summary="技能发现区搜索")
async def search_skill_discovery(
    q: Optional[str] = Query(default=None, description="搜索关键词，如 预警"),
    user: dict = Depends(get_current_user),
) -> SkillSearchResponse:
    return await search_skills(user["id"], q)


@router.get("/skills/audit-logs", response_model=SkillAuditLogResponse, summary="技能调用审计日志")
async def get_skill_audit_logs(
    skill_id: Optional[str] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    user: dict = Depends(get_current_user),
) -> SkillAuditLogResponse:
    return await list_audit_logs(user["id"], skill_id=skill_id, limit=limit)


@router.put("/skills/{skillId}/toggle", response_model=SkillResponse, summary="技能启停")
async def toggle_skill(
    skillId: str,
    payload: SkillToggleRequest,
    user: dict = Depends(get_current_user),
) -> SkillResponse:
    return await skill_registry_service.toggle_skill(user["id"], skillId, payload.enabled)
