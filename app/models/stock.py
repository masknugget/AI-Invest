"""
行情数据与股票搜索相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

MarketStatus = Literal["已上市", "未上市", "主题指数"]


class StockSearchResult(BaseModel):
    code: str = Field(..., description="带市场后缀的股票代码，如 600519.SH")
    name: str
    industry: Optional[str] = None
    market_status: MarketStatus = "已上市"
    listed_years: Optional[int] = None
    quote_missing: bool = False


class StockSearchResponse(BaseModel):
    count: int = 0
    source: str = "本地行情库"
    results: List[StockSearchResult] = Field(default_factory=list)


class StockQuote(BaseModel):
    code: str
    name: str
    price: float
    change_pct: float = Field(..., description="涨跌幅（小数，如 0.06 表示 +6%）")


class BatchQuoteResponse(BaseModel):
    data_time: str
    timezone: str = "Asia/Shanghai"
    quotes: List[StockQuote] = Field(default_factory=list)


class StockQuoteDetail(BaseModel):
    code: str
    name: str
    price: float
    change: float = 0.0
    change_pct: float = Field(..., description="涨跌幅（小数，如 -0.0042 表示 -0.42%）")
    pe_ttm: Optional[float] = None
    pb: Optional[float] = None
    market_cap: Optional[str] = None
    week52_range: Optional[str] = None
    reports_generated: int = 0
    reports_total: int = 10
    in_watchlist: bool = False
    data_time: str
    timezone: str = "Asia/Shanghai"


class FundamentalsRow(BaseModel):
    indicator: str
    unit: str = ""
    values: List[Optional[float]] = Field(default_factory=list)


class FundamentalsResponse(BaseModel):
    source: str
    data_time: str
    indicator_count: int = 0
    periods: List[str] = Field(default_factory=list)
    rows: List[FundamentalsRow] = Field(default_factory=list)
