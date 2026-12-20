"""
券商柜台条件单适配层（沙箱实现）

合规边界：
- 平台不接触用户资金、不保管券商交易密码，仅向券商柜台转发已确认的条件单参数；
- 首单必须在 App 内由用户人工点击确认后才允许下发柜台；
- 真实券商通道可按 BrokerAdapter 接口插拔替换。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Dict

from app.core.v1_response import bad_request


@dataclass(frozen=True)
class BrokerTicket:
    order_id: str
    user_id: str
    code: str
    condition: Dict[str, Any]
    broker: str
    quantity: int


class SandboxBrokerAdapter:
    """券商柜台沙箱适配器（不触碰资金，仅生成柜台受理回执）"""

    SUPPORTED_BROKERS = {"券商柜台", "sandbox", "模拟券商柜台"}

    async def submit(self, ticket: BrokerTicket) -> Dict[str, Any]:
        if ticket.broker not in self.SUPPORTED_BROKERS:
            raise bad_request(f"暂不支持的券商通道: {ticket.broker}（当前支持：券商柜台沙箱）")
        if ticket.quantity <= 0:
            raise bad_request("委托数量必须大于 0")
        return {
            "accepted": True,
            "broker_ref": f"brk_{uuid.uuid4().hex[:10]}",
            "status": "券商执行中",
            "fund_touch": False,
        }


broker_adapter = SandboxBrokerAdapter()
