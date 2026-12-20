"""
分析任务（/api/v1/analysis/tasks）相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from datetime import date
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from app.models.analysis_config import AnalystTeamMember

TaskStatus = Literal["queued", "running", "done", "failed", "cancelled"]
TaskLanguage = Literal["中文", "英文"]


class AnalysisTaskCreateRequest(BaseModel):
    code: str = Field(..., min_length=1, description="股票代码，如 600519.SH")
    analysis_date: Optional[date] = Field(default=None, description="分析日期，缺省取今日")
    language: TaskLanguage = Field(default="中文")
    analyst_team: List[AnalystTeamMember] = Field(
        default_factory=lambda: ["市场分析师", "基本面分析师", "新闻分析师"]
    )
    sections: List[str] = Field(
        ...,
        min_length=1,
        description="要生成的专项（01–09），full_report 表示完整报告",
        examples=[["01", "03", "05"]],
    )


class AnalysisTaskResponse(BaseModel):
    task_id: str
    code: str
    title: str
    status: TaskStatus
    progress_pct: int = Field(default=0, ge=0, le=100)
    eta: Optional[str] = None
    result_ref: Optional[str] = None
    created_at: str
    queue_position: int = 0
    eta_seconds: Optional[int] = None
    error: Optional[str] = None


class AnalysisTaskListResponse(BaseModel):
    running: int = 0
    tasks: List[AnalysisTaskResponse] = Field(default_factory=list)


class AnalysisTaskCancelResponse(BaseModel):
    task_id: str
    status: TaskStatus = "cancelled"
    message: str = "已取消"
