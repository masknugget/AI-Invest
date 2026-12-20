"""
预警中心相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

ConditionType = Literal["固定价格", "均线", "BOLL", "量能异动"]
AlertValidity = Literal["单次", "7 天", "30 天", "长期有效"]
TriggerAction = Literal["自动暂停", "自动删除", "一键续设"]
TriggerVerdict = Literal["有效", "观察中", "失效"]


class AlertParseRequest(BaseModel):
    text: str = Field(..., min_length=1, description="自然语言预警描述")


class CompositeCondition(BaseModel):
    logic: Literal["AND", "OR"] = "AND"
    conditions: List[Dict[str, Any]] = Field(default_factory=list)


class AlertParseResult(BaseModel):
    status: str = "解析结果 · 请确认后创建"
    stock: str
    code: str = ""
    condition_type: ConditionType
    params: Dict[str, Any] = Field(default_factory=dict)
    validity: str = "30 天"
    ai_suggestion: str = ""
    history_hint: str = ""
    needs_confirmation: bool = True
    composite: Optional[CompositeCondition] = None


class AlertRuleInput(BaseModel):
    code: str = Field(..., min_length=1)
    condition_type: ConditionType
    params: Dict[str, Any] = Field(default_factory=dict)
    validity: AlertValidity = "30 天"
    action_on_trigger: TriggerAction = "自动暂停"
    trigger_limit: str = Field(default="5 次/日", description="单日触发次数上限")
    composite: Optional[CompositeCondition] = None


class AlertRule(BaseModel):
    id: str
    title: str
    kind: str = "单条件"
    status: str = "生效中"
    meta: str = ""
    enabled: bool = True
    code: Optional[str] = None
    condition_type: Optional[ConditionType] = None
    params: Dict[str, Any] = Field(default_factory=dict)


class AlertRuleCreateResponse(AlertRule):
    pass


class AlertRuleListResponse(BaseModel):
    active: int = 0
    rules: List[AlertRule] = Field(default_factory=list)


class AlertToggleRequest(BaseModel):
    enabled: bool


class AlertBacktest(BaseModel):
    stat_note: str = "统计计算 · 非 AI 生成"
    trigger_count_1y: int = 0
    recent_note: str = ""
    win_rate_10d: int = 0
    win_note: str = ""
    avg_return_10d: str = ""
    distribution: List[float] = Field(default_factory=list)
    backtest_range: str = ""


class AlertTriggerItem(BaseModel):
    time: str
    title: str
    detail: str = ""
    verdict: TriggerVerdict = "观察中"


class AlertTriggerListResponse(BaseModel):
    count: int = 0
    triggers: List[AlertTriggerItem] = Field(default_factory=list)
