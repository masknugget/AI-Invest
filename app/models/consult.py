"""
团队会诊相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class ConsultCreateRequest(BaseModel):
    team_id: str = Field(..., min_length=1, description="会诊团 ID 或名称，如 交易分析团队")
    question: str = Field(..., min_length=1, description="会诊问题")
    holdings: List[str] = Field(default_factory=list, description="关联持仓标的")


class ConsultRoutingItem(BaseModel):
    sub_question: str
    assignee: str


class ConsultAnswer(BaseModel):
    member: str
    answers_sub: str
    content: str
    stance: str = "中性观察"
    source: str = ""


class ConsultSummary(BaseModel):
    by: str = "团长汇总"
    content: str = ""
    divergence_flag: bool = Field(default=False, description="存在成员分歧，强制呈现")
    divergence_detail: Optional[str] = None
    gate_record: Optional[str] = Field(default=None, description="闸门拦截记录（如虚假共识被重写）")


class Consult(BaseModel):
    consult_id: str
    team_id: str
    question: str
    status: str = "进行中"
    elapsed: str = "0.0s"
    routing: List[ConsultRoutingItem] = Field(default_factory=list)
    answers: List[ConsultAnswer] = Field(default_factory=list)
    summary: Optional[ConsultSummary] = None
    holdings: List[str] = Field(default_factory=list)
    progress: str = "0/3"
