"""
智能看板相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

MarketType = Literal["cn", "hk", "us"]
MoveType = Literal["大单异动", "急涨急跌"]


class DashboardCard(BaseModel):
    id: str = Field(..., min_length=1, description="卡片标识")
    title: str = Field(..., min_length=1, description="卡片标题")
    market: MarketType = Field(default="cn", description="所属市场")
    refresh: str = Field(default="实时", description="刷新频率说明")
    order: int = Field(default=0, description="排序序号")

    @field_validator("id", "title")
    @classmethod
    def strip_text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("卡片标识与标题不能为空")
        return text


class DashboardConfig(BaseModel):
    cards: List[DashboardCard] = Field(default_factory=list)


class IndexCard(BaseModel):
    id: Optional[str] = None
    name: str
    value: float
    change_pct: float = Field(..., description="涨跌幅（小数，如 0.0013 表示 +0.13%）")
    amount: Optional[float] = Field(default=None, description="成交额")
    week52_high: Optional[float] = None
    week52_low: Optional[float] = None


class CrossMarketItem(BaseModel):
    market: MarketType
    name: str
    value: Optional[float] = None
    change_pct: Optional[float] = None


class DashboardMarketsResponse(BaseModel):
    data_time: str
    timezone: str
    indices: List[IndexCard] = Field(default_factory=list)
    advance_count: int = 0
    decline_count: int = 0
    flat_count: int = 0
    total_amount: Optional[float] = None
    cross_market: List[CrossMarketItem] = Field(default_factory=list)


class SectorItem(BaseModel):
    name: str
    change_pct: float = Field(..., description="板块涨跌幅（小数，如 0.021 表示 +2.1%）")
    top_movers: List[str] = Field(default_factory=list)


class DashboardSectorsResponse(BaseModel):
    strongest: str = ""
    weakest: str = ""
    sectors: List[SectorItem] = Field(default_factory=list)


class SentimentDimensions(BaseModel):
    """六维情绪评分（0–100，序列化输出中文维度名）"""

    model_config = ConfigDict(populate_by_name=True)

    profit_effect: int = Field(default=50, ge=0, le=100, alias="赚钱效应")
    trend_strength: int = Field(default=50, ge=0, le=100, alias="趋势强度")
    volume_cooperation: int = Field(default=50, ge=0, le=100, alias="量能配合")
    volatility_level: int = Field(default=50, ge=0, le=100, alias="波动水平")
    risk_appetite: int = Field(default=50, ge=0, le=100, alias="风险偏好")
    advance_breadth: int = Field(default=50, ge=0, le=100, alias="上涨广度")


class DashboardSentimentResponse(BaseModel):
    composite: int = Field(..., ge=0, le=100)
    label: str
    dimensions: SentimentDimensions
    data_time: Optional[str] = None


class MoveItem(BaseModel):
    time: str
    name: str
    type: MoveType
    detail: str
    code: Optional[str] = None


class DashboardMovesResponse(BaseModel):
    count: int = 0
    items: List[MoveItem] = Field(default_factory=list)


class HotItem(BaseModel):
    name: str
    change_pct: float = Field(..., description="涨跌幅（小数）")
    code: Optional[str] = None
    heat_score: Optional[float] = None


class DashboardHotResponse(BaseModel):
    source: str = ""
    items: List[HotItem] = Field(default_factory=list)
