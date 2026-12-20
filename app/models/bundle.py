"""
场景套件相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

StepStatus = Literal["ok", "skipped", "failed", "rolled_back"]


class Bundle(BaseModel):
    id: str
    name: str
    audience: str = ""
    skills: List[str] = Field(default_factory=list)
    connectors: List[str] = Field(default_factory=list)
    byok_guide: bool = False
    installed: bool = False
    missing_connectors: List[str] = Field(default_factory=list)


class BundleListResponse(BaseModel):
    items: List[Bundle] = Field(default_factory=list)


class BundleInstallStep(BaseModel):
    step: str
    status: StepStatus
    detail: Optional[str] = None


class BundleInstallResponse(BaseModel):
    success: bool
    steps: List[BundleInstallStep] = Field(default_factory=list)
