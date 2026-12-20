"""
券商通道条件单服务（首单强制 App 人工确认，实盘日志独立集合存储）
"""

from __future__ import annotations

import json
import uuid

from app.core.database import get_mongo_db
from app.core.v1_response import bad_request
from app.models.order import OrderCreateRequest, OrderCreateResponse
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.orders.broker_adapter import BrokerTicket, broker_adapter
from app.utils.timezone import now_tz

BROKER_ORDERS_COLLECTION = "broker_orders"
OPERATION_LOGS_COLLECTION = "operation_logs"


async def _audit_live_order(user_id: str, action: str, details: dict) -> None:
    try:
        db = get_mongo_db()
        now = now_tz().replace(tzinfo=None)
        await db[OPERATION_LOGS_COLLECTION].insert_one(
            {
                "user_id": user_id,
                "username": user_id,
                "action_type": "broker_order",
                "action": action,
                "details": {**details, "env": "实盘条件单", "fund_touch": False},
                "success": True,
                "created_at": now,
                "timestamp": now,
            }
        )
    except Exception:
        pass


async def submit_order(user_id: str, payload: OrderCreateRequest) -> OrderCreateResponse:
    try:
        norm = normalize_stock_code(payload.code)
    except ValueError as exc:
        raise bad_request(str(exc)) from exc

    try:
        condition = json.loads(payload.condition)
        if not isinstance(condition, dict):
            raise ValueError("条件必须是 JSON 对象")
    except (TypeError, ValueError) as exc:
        raise bad_request(f"条件树 JSON 解析失败: {exc}") from exc

    if payload.quantity <= 0:
        raise bad_request("委托数量必须大于 0")

    db = get_mongo_db()
    await db[BROKER_ORDERS_COLLECTION].create_index([("user_id", 1), ("created_at", -1)])

    # 首单强制人工确认：同一用户在同一券商通道尚无已生效/执行中订单时，须先在 App 人工确认
    prior_active = await db[BROKER_ORDERS_COLLECTION].count_documents(
        {"user_id": user_id, "broker": payload.broker, "status": {"$in": ["已生效", "券商执行中"]}}
    )

    order_id = f"ord_{uuid.uuid4().hex[:10]}"
    now = now_tz()

    if prior_active == 0:
        status = "待首单人工确认"
        broker_ref = None
        message = "首单需 App 内人工点击确认后下发券商柜台；平台不接触资金"
        requires_confirm = True
    else:
        ticket = BrokerTicket(
            order_id=order_id,
            user_id=user_id,
            code=norm.full_code,
            condition=condition,
            broker=payload.broker,
            quantity=payload.quantity,
        )
        receipt = await broker_adapter.submit(ticket)
        status = receipt["status"]
        broker_ref = receipt["broker_ref"]
        message = "已下发券商柜台执行（平台资金零接触）"
        requires_confirm = False

    await db[BROKER_ORDERS_COLLECTION].insert_one(
        {
            "order_id": order_id,
            "user_id": user_id,
            "code": norm.full_code,
            "condition": condition,
            "broker": payload.broker,
            "quantity": payload.quantity,
            "status": status,
            "broker_ref": broker_ref,
            "requires_manual_confirm": requires_confirm,
            "env": "实盘条件单",
            "created_at": now,
            "updated_at": now,
        }
    )
    await _audit_live_order(
        user_id,
        f"提交券商条件单 · {norm.full_code}",
        {"order_id": order_id, "broker": payload.broker, "quantity": payload.quantity, "status": status},
    )
    return OrderCreateResponse(order_id=order_id, status=status, requires_manual_confirm=requires_confirm, message=message)
