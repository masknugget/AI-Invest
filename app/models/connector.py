"""
连接器（L5 数据源授权）相关 Pydantic 模型
对齐 docs/next1/智能股票分析平台_API接口文档.openapi.yaml
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

ConnectorType = Literal["ifind_mcp", "ashare_mcp", "miaoxiang", "hengsheng"]
AuthMode = Literal["paste", "scan_qr"]
ConnectorStatus = Literal["已连接", "未配置", "已启用", "兜底"]


class ConnectorCreateRequest(BaseModel):
    """添加连接器请求（BYOK 粘贴密钥 / 扫码授权）"""

    type: ConnectorType = Field(..., description="连接器类型")
    credential: str = Field(..., min_length=1, description="密钥或授权凭证（仅服务端内存解密，加密落库）")
    auth_mode: AuthMode = Field(default="paste", description="授权方式")


class ConnectorTestRequest(BaseModel):
    """连接测试请求"""

    connector_id: str = Field(..., min_length=1, description="连接器 ID")


class ConnectorResponse(BaseModel):
    """连接器状态"""

    id: str
    type: str
    name: str
    status: ConnectorStatus
    byok: bool = True
    latency: str = "未知"
    coverage: str = ""
    health_today: float = 0.0
    route_priority: int = 99


class ConnectorListResponse(BaseModel):
    items: List[ConnectorResponse] = Field(default_factory=list)


class ConnectorTestResponse(BaseModel):
    """连接测试结果"""

    ok: bool
    latency_ms: float = 0.0
    quota_check: str = ""
    failures_in_row: int = 0


class ConnectorQualityItem(BaseModel):
    connector: str
    calls: int = 0
    success_rate: float = 0.0
    avg_latency_ms: int = 0
    status: str = "未配置"


class ConnectorQualityResponse(BaseModel):
    items: List[ConnectorQualityItem] = Field(default_factory=list)


class RoutingRule(BaseModel):
    data_type: str
    primary: str
    fallback: str
    fallback_enabled: bool = True


class ConnectorRoutingResponse(BaseModel):
    routes: List[RoutingRule] = Field(default_factory=list)
