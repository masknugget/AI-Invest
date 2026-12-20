"""
自选池相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class WatchlistAddRequest(BaseModel):
    """添加自选请求（幂等）"""

    code: str = Field(..., min_length=1, description="股票代码，如 600519.SH / 00700.HK / NVDA")
    group: Optional[str] = Field(default=None, description="所属分组，如 持仓 / 行业观察 / 题材跟踪")
    remark: Optional[str] = Field(default=None, description="备注（联动预警）")


class WatchlistAddResponse(BaseModel):
    added: bool
    already_exists: bool = False
    message: str


class WatchlistGroupItem(BaseModel):
    name: str = Field(..., min_length=1, max_length=32, description="分组名称")
    order: int = Field(default=0, description="排序序号，越小越靠前")

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("分组名称不能为空")
        return text


class WatchlistGroupsUpdateRequest(BaseModel):
    groups: List[WatchlistGroupItem] = Field(default_factory=list)


class WatchlistGroupsUpdateResponse(BaseModel):
    saved: bool = True
    groups: List[WatchlistGroupItem] = Field(default_factory=list)


class WatchItem(BaseModel):
    """自选列表聚合行"""

    code: str
    name: str
    price: Optional[float] = None
    change_pct: Optional[float] = Field(default=None, description="涨跌幅（小数，如 -0.0042 表示 -0.42%）")
    turnover: Optional[str] = Field(default=None, description="换手率，如 0.3%")
    dist_ma20: Optional[str] = Field(default=None, description="现价距 MA20 偏离，如 -2.8%")
    boll_position: Optional[str] = Field(default=None, description="布林位置，如 下轨附近")
    cost: Optional[float] = None
    pnl_pct: Optional[float] = Field(default=None, description="持仓盈亏百分比（如 5.3 表示 +5.3%）")
    remark: Optional[str] = None
    alerts: int = Field(default=0, description="生效中的预警规则数")
    reports_status: str = Field(default="未生成", description="报告生成状态摘要")


class WatchlistListResponse(BaseModel):
    total: int = 0
    items: List[WatchItem] = Field(default_factory=list)
    groups: List[WatchlistGroupItem] = Field(default_factory=list)
    page: int = 1
    page_size: int = 10
