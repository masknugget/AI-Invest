"""
分享传播统计相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ShareEventType = Literal["shared", "opened", "installed"]


class ShareStatsResponse(BaseModel):
    shared: int = 0
    opened: int = 0
    installed: int = 0
    week: str = ""


class ShareEventCreate(BaseModel):
    event_type: ShareEventType
    target_type: str = Field(default="expert", description="expert / report / bundle")
    target_id: str = Field(default="", description="分享对象 ID")
