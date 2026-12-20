"""
模拟盘 Bot 相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

BotEnv = Literal["模拟盘", "实盘条件单"]
BotStatus = Literal["运行中", "已暂停", "已熔断", "已终止"]
BotLogType = Literal["成交", "跳过", "风控", "熔断"]


class BotCompileRequest(BaseModel):
    text: str = Field(..., min_length=1, description="自然语言策略描述")


class BotCompileRule(BaseModel):
    priority: int
    when: str
    action: str


class BotCompileReview(BaseModel):
    conflict_resolution: str = ""
    compliance: str = ""
    suggestion: str = ""


class BotCompileResponse(BaseModel):
    dsl: str
    rules: List[BotCompileRule] = Field(default_factory=list)
    review: BotCompileReview
    dsl_signature: str = Field(..., description="服务端 DSL 签名，创建 Bot 时须原样回传以证明已经白盒编译确认")


class BotCreateRequest(BaseModel):
    name: str = Field(..., min_length=1)
    dsl: str = Field(..., min_length=1, description="StrategyDSL JSON，由 /bots/compile 产出")
    initial_cash: float = Field(default=100000.0, gt=0, description="初始虚拟资金，默认 ¥100,000")
    dsl_signature: Optional[str] = Field(default=None, description="编译返回的 dsl_signature")


class CircuitBreakerStatus(BaseModel):
    daily_loss: str = "0.0%"
    consecutive_stops: str = "0 次"
    gap: str = "0.0%"


class BotPromotion(BaseModel):
    consecutive_days: int = 0
    required_days: int = 30
    checks: List[str] = Field(default_factory=list)


class Bot(BaseModel):
    id: str
    name: str
    env: BotEnv = "模拟盘"
    status: BotStatus = "运行中"
    sim_return_pct: float = 0.0
    max_drawdown: str = "0.0%"
    win_rate: str = "0%"
    running_days: int = 0
    pause_reason: Optional[str] = None
    circuit_breaker: Optional[CircuitBreakerStatus] = None
    promotion: Optional[BotPromotion] = None


class BotListResponse(BaseModel):
    count: int = 0
    items: List[Bot] = Field(default_factory=list)


class BotEquityPoint(BaseModel):
    date: str
    strategy: float = Field(..., description="策略累计收益率（%）")
    benchmark: float = Field(..., description="基准累计收益率（%）")


class BotEquityResponse(BaseModel):
    series: List[BotEquityPoint] = Field(default_factory=list)


class BotPositionItem(BaseModel):
    code: str
    shares: int
    cost: float
    market_value: float
    pnl_pct: float


class BotPositionsResponse(BaseModel):
    total_assets: float
    cash: float
    position_pct: float
    positions: List[BotPositionItem] = Field(default_factory=list)


class BotLogItem(BaseModel):
    time: str
    title: str
    action: str
    rule: str
    ai_explain: str = ""
    type: BotLogType = "成交"


class BotLogsResponse(BaseModel):
    items: List[BotLogItem] = Field(default_factory=list)


class BotActionResponse(BaseModel):
    id: str
    status: BotStatus
    message: str
