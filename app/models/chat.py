"""
统一对话助手（/api/v1/chat）相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

ChatContext = Literal["dashboard", "alert_create", "expert"]


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, description="用户提问")
    session_id: Optional[str] = Field(default=None, description="会话标识（专家对话必填），缺省开新会话")
    expert_id: Optional[str] = Field(default=None, description="指定专家时路由到人格化 system prompt")
    context: ChatContext = Field(default="dashboard")


class ChatCitation(BaseModel):
    label: str
    connector: str
    data_time: str
    degraded: bool = Field(default=False, description="是否免费兜底源（强制标注「数据可能延迟」）")


class ChatReply(BaseModel):
    session_id: str
    answer_markdown: str
    citations: List[ChatCitation] = Field(default_factory=list)
    chain: List[str] = Field(default_factory=list, description="六步链路留痕")
    boundary_notice: Optional[str] = None
