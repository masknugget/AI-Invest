"""
券商通道条件单相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

OrderStatus = Literal["待首单人工确认", "已生效", "券商执行中"]


class OrderCreateRequest(BaseModel):
    code: str = Field(..., min_length=1, description="股票代码，如 600036.SH")
    condition: str = Field(..., min_length=1, description="条件树 JSON")
    broker: str = Field(..., min_length=1, description="券商通道，如 券商柜台")
    quantity: int = Field(default=100, gt=0, description="委托数量（股）")


class OrderCreateResponse(BaseModel):
    order_id: str
    status: OrderStatus
    requires_manual_confirm: bool = False
    message: str = ""
