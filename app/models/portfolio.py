"""
持仓与成本相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class PositionInput(BaseModel):
    code: str = Field(..., min_length=1, description="股票代码，如 600036.SH")
    cost: float = Field(..., description="持仓成本价（须 > 0，非法行将被跳过并计入 skipped）")
    shares: int = Field(..., description="持仓股数（须 > 0，非法行将被跳过并计入 skipped）")


class PortfolioImportRequest(BaseModel):
    positions: List[PositionInput] = Field(default_factory=list)


class PortfolioImportResponse(BaseModel):
    imported: int = 0
    skipped: List[str] = Field(default_factory=list)


class PortfolioPosition(BaseModel):
    code: str
    name: Optional[str] = None
    cost: float
    shares: int
    price: Optional[float] = None
    market_value: Optional[float] = None
    pnl_pct: Optional[float] = Field(default=None, description="实时盈亏百分比（如 5.3 表示 +5.3%）")


class PortfolioResponse(BaseModel):
    positions: List[PortfolioPosition] = Field(default_factory=list)
