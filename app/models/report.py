"""
报告中心相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

SectionId = Literal["01", "02", "03", "04", "05", "06", "07", "08", "09"]
SectionState = Literal["已生成", "生成中", "排队中", "未生成"]
ReportMode = Literal["plain", "pro"]


class ReportRef(BaseModel):
    length_range: str = "2500-4000 字"
    status: str = "未生成"
    generated_at: Optional[str] = None
    report_id: Optional[str] = None


class SectionStatus(BaseModel):
    id: str
    name: str
    summary: Optional[str] = None
    status: SectionState = "未生成"
    report_id: Optional[str] = None


class StockReportStatusResponse(BaseModel):
    full_report: ReportRef = Field(default_factory=ReportRef)
    generated: int = 0
    total: int = 10
    sections: List[SectionStatus] = Field(default_factory=list)


class ReportResponse(BaseModel):
    report_id: str
    code: str
    section: str
    mode: ReportMode
    status: str = "已生成"
    generated_at: str = ""
    word_count: int = 0
    conclusion: str = ""
    body_markdown: str = ""
    data_sources: List[str] = Field(default_factory=list)
    traceable: bool = Field(default=False, description="是否具备可回溯的原始数据")
    plain_available: bool = Field(default=False, description="是否已生成 LLM 白话改写版（Phase 3 起提供）")


class ReportExportRequest(BaseModel):
    mode: ReportMode = Field(default="plain", description="plain=白话版，pro=专业版")


class ReportExportResponse(BaseModel):
    export_id: str
    status: Literal["processing", "done"] = "processing"
    download_url: Optional[str] = None


class FinancialCheckItem(BaseModel):
    rule: str = Field(..., description="规则描述与统计结论")
    status: Literal["关注", "正常"]
    action: str = Field(default="保持关注", description="建议动作，如 设为预警条件")


class FinancialChecksResponse(BaseModel):
    rules_total: int = 0
    items: List[FinancialCheckItem] = Field(default_factory=list)
