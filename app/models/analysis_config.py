"""
分析工作台配置相关 Pydantic 模型
"""

from __future__ import annotations

from datetime import date
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

AnalystTeamMember = Literal["市场分析师", "基本面分析师", "新闻分析师", "社交媒体分析师"]
AnalysisLanguage = Literal["中文", "英文"]


class AnalysisConfig(BaseModel):
    preset: str = Field(default="沿用原「单股分析」工作台配置")
    code: str = Field(default="600519", description="默认分析股票代码")
    analysis_date: Optional[date] = Field(default=None, description="默认分析日期")
    language: AnalysisLanguage = Field(default="中文")
    analyst_team: List[AnalystTeamMember] = Field(
        default_factory=lambda: ["市场分析师", "基本面分析师", "新闻分析师"]
    )
