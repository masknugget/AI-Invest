"""
预警中心路由（/api/v1/alerts*）

路由顺序：静态路径 /alerts/parse、/alerts/backtest、/alerts/triggers 先于 /alerts/{alertId} 注册。
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response

from app.models.alert import (
    AlertBacktest,
    AlertParseRequest,
    AlertParseResult,
    AlertRule,
    AlertRuleInput,
    AlertRuleListResponse,
    AlertToggleRequest,
    AlertTriggerListResponse,
    TriggerVerdict,
)
from app.routers.auth_db import get_current_user
from app.services.alerts.backtest import backtest_alert
from app.services.alerts.nl_parser import parse_alert_text
from app.services.alerts.rule_service import (
    ALERT_TRIGGERS_COLLECTION,
    create_rule,
    delete_rule,
    list_rules,
    toggle_rule,
)
from app.core.database import get_mongo_db
from app.utils.timezone import now_tz

router = APIRouter()


@router.post("/alerts/parse", response_model=AlertParseResult, summary="自然语言解析为预警条件（待确认）")
async def parse_alert(
    payload: AlertParseRequest,
    user: dict = Depends(get_current_user),
) -> AlertParseResult:
    return await parse_alert_text(user["id"], payload.text)


@router.get("/alerts/backtest", response_model=AlertBacktest, summary="历史胜率回测（统计计算，非 AI 生成）")
async def get_alert_backtest(
    code: str = Query(..., description="股票代码，如 600036.SH"),
    condition: str = Query(..., description="条件树 JSON"),
    user: dict = Depends(get_current_user),
) -> AlertBacktest:
    return await backtest_alert(code, condition)


@router.get("/alerts/triggers", response_model=AlertTriggerListResponse, summary="预警触发流水")
async def list_alert_triggers(
    date: Optional[date] = Query(default=None, description="触发日期 YYYY-MM-DD，缺省今日"),
    verdict: Optional[TriggerVerdict] = Query(default=None, description="有效 / 观察中 / 失效"),
    user: dict = Depends(get_current_user),
) -> AlertTriggerListResponse:
    db = get_mongo_db()
    target_date = (date or now_tz().date()).isoformat()
    query: dict = {"user_id": user["id"], "trigger_date": target_date}
    if verdict:
        query["verdict"] = verdict
    docs = await db[ALERT_TRIGGERS_COLLECTION].find(query).sort("triggered_at", -1).to_list(length=200)
    items = [
        {
            "time": d["triggered_at"].strftime("%H:%M") if hasattr(d.get("triggered_at"), "strftime") else str(d.get("triggered_at", ""))[11:16],
            "title": d.get("title", ""),
            "detail": d.get("attribution") or d.get("detail", ""),
            "verdict": d.get("verdict", "观察中"),
        }
        for d in docs
    ]
    return AlertTriggerListResponse(count=len(items), triggers=items)


@router.post("/alerts", response_model=AlertRule, status_code=201, summary="确认创建预警")
async def create_alert_rule(
    payload: AlertRuleInput,
    user: dict = Depends(get_current_user),
) -> AlertRule:
    return await create_rule(user["id"], payload)


@router.get("/alerts", response_model=AlertRuleListResponse, summary="预警规则列表")
async def list_alert_rules(
    user: dict = Depends(get_current_user),
) -> AlertRuleListResponse:
    return await list_rules(user["id"])


@router.put("/alerts/{alertId}/toggle", response_model=AlertRule, summary="预警启停开关")
async def toggle_alert_rule(
    alertId: str,
    payload: AlertToggleRequest,
    user: dict = Depends(get_current_user),
) -> AlertRule:
    return await toggle_rule(user["id"], alertId, payload.enabled)


@router.delete("/alerts/{alertId}", status_code=204, summary="删除预警")
async def delete_alert_rule(
    alertId: str,
    user: dict = Depends(get_current_user),
) -> Response:
    await delete_rule(user["id"], alertId)
    return Response(status_code=204)
