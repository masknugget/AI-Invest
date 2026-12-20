"""
复盘日报相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import Dict, Optional

from pydantic import BaseModel, Field


class DailyReview(BaseModel):
    title: str
    generated_at: str
    auto_generated: bool = True
    columns: Dict[str, str] = Field(default_factory=dict)
    disclaimer: str = ""


class WeeklyItemCreate(BaseModel):
    report_id: str = Field(..., min_length=1)
    note: Optional[str] = None


class WeeklyItemResponse(BaseModel):
    added: bool = True
    report_id: str
    week: str
    message: str = "已加入本周复盘"
