"""
技能中心相关 Pydantic 模型
"""

from __future__ import annotations

from typing import List, Literal

from pydantic import BaseModel, Field


class SkillResponse(BaseModel):
    id: str
    name: str
    official: bool = True
    enabled: bool = True
    description: str = ""
    depends: List[str] = Field(default_factory=list)
    usage_30d: int = 0


class SkillListResponse(BaseModel):
    installed: int = 0
    items: List[SkillResponse] = Field(default_factory=list)


class SkillToggleRequest(BaseModel):
    enabled: bool


class SkillSearchItem(BaseModel):
    name: str
    version: str = "v1.0"
    rating: float = 5.0
    review_status: Literal["内测邀请中", "已上架"] = "已上架"
    description: str = ""
    official: bool = True


class SkillSearchResponse(BaseModel):
    results: List[SkillSearchItem] = Field(default_factory=list)


class SkillAuditLogItem(BaseModel):
    time: str
    skill: str
    connector: str = ""
    data_time: str = ""
    result: str = "成功"
    latency_ms: int = 0


class SkillAuditLogResponse(BaseModel):
    items: List[SkillAuditLogItem] = Field(default_factory=list)
