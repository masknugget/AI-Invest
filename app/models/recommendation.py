"""
推荐服务数据模型
"""

from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field
from enum import Enum


class RiskLevel(str, Enum):
    """风险等级"""
    LOW = "低"
    MEDIUM = "中"
    HIGH = "高"


class InvestmentStyle(str, Enum):
    """投资风格"""
    VALUE = "价值投资"
    GROWTH = "成长投资"
    DIVIDEND = "股息投资"
    MOMENTUM = "趋势投资"


class RecommendationLevel(str, Enum):
    """推荐等级"""
    STRONG_BUY = "强烈买入"
    BUY = "买入"
    HOLD = "持有"
    SELL = "卖出"


# ==================== 请求模型 ====================

class RecommendationQuery(BaseModel):
    """推荐查询参数"""
    top_k: int = Field(default=10, ge=1, le=50, description="推荐数量")
    skip: int = Field(default=0, ge=0, description="跳过数量（用于分页）")
    exclude_viewed: bool = Field(default=True, description="是否排除已查看的")
    date: Optional[str] = Field(None, description="指定日期(YYYY-MM-DD)，默认最新")
    risk_level: Optional[RiskLevel] = None
    industries: Optional[List[str]] = None
    min_score: Optional[float] = Field(None, ge=0, le=100, description="最低评分")


class BatchGenerateRequest(BaseModel):
    """批量生成请求"""
    max_stocks: Optional[int] = Field(None, ge=1, description="最大处理数量(测试用)")


# ==================== 响应模型 ====================

class StockMetrics(BaseModel):
    """股票指标"""
    pe: Optional[float] = Field(None, description="市盈率")
    pb: Optional[float] = Field(None, description="市净率")
    roe: Optional[float] = Field(None, description="净资产收益率(%)")
    dividend_yield: Optional[float] = Field(None, description="股息率(%)")


class RecommendationReasons(BaseModel):
    """推荐理由"""
    general: str = Field("", description="通用推荐理由")
    for_value: str = Field("", description="价值投资理由")
    for_growth: str = Field("", description="成长投资理由")
    for_dividend: str = Field("", description="股息投资理由")


class StockRecommendationResponse(BaseModel):
    """股票推荐响应"""
    # 基本信息
    symbol: str
    name: str
    industry: str
    
    # 指标
    metrics: StockMetrics
    
    # 推荐数据
    overall_score: float = Field(..., ge=0, le=100, description="综合评分")
    recommendation: RecommendationLevel
    risk_level: RiskLevel
    suitable_for: List[InvestmentStyle] = Field(default_factory=list, description="适合的投资风格")
    
    # 推荐理由
    reasons: RecommendationReasons
    
    # 元数据
    analysis_date: str
    updated_at: Optional[datetime] = None


class RecommendationListResponse(BaseModel):
    """推荐列表响应"""
    date: str
    total: int
    recommendations: List[StockRecommendationResponse]
    has_more: bool = Field(default=False, description="是否还有更多")
    skip: int = Field(default=0, description="当前跳过数量")


class BatchGenerateResponse(BaseModel):
    """批量生成响应"""
    date: str
    total_stocks: int
    processed: int
    status: str
    message: str


class RecommendationStats(BaseModel):
    """推荐统计"""
    date: str
    total_stocks: int
    recommendation_distribution: Dict[str, int]  # 推荐等级分布
    risk_distribution: Dict[str, int]           # 风险等级分布
    style_distribution: Dict[str, int]          # 投资风格分布


class HotStock(BaseModel):
    """热门股票"""
    symbol: str
    name: str
    industry: str
    overall_score: float
    recommendation: str
    trend: str = Field("up", description="趋势: up/down/flat")


class DashboardData(BaseModel):
    """推荐仪表盘数据"""
    latest_date: str
    total_stocks: int
    hot_stocks: List[HotStock]
    stats: RecommendationStats
