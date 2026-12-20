"""
专家团队相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List

from pydantic import BaseModel, Field


class Expert(BaseModel):
    id: str
    name: str
    avatar: str = ""
    official: bool = True
    scenario: str
    persona: str
    skills: List[str] = Field(default_factory=list)
    usage: str = ""
    team: bool = Field(default=False, description="是否为会诊团")


class ExpertListResponse(BaseModel):
    total: int = 0
    scenarios: List[str] = Field(default_factory=list)
    experts: List[Expert] = Field(default_factory=list)


class ExpertSessionCreateResponse(BaseModel):
    session_id: str
    opening: str
