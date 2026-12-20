"""
模拟盘 Bot 路由（/api/v1/bots*）

静态路径 /bots/compile 先于动态路径 /bots/{botId} 注册。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.models.bot import (
    Bot,
    BotActionResponse,
    BotCompileRequest,
    BotCompileResponse,
    BotCreateRequest,
    BotEquityResponse,
    BotListResponse,
    BotLogsResponse,
    BotLogType,
    BotPositionsResponse,
)
from app.routers.auth_db import get_current_user
from app.services.bots.compiler import compile_strategy
from app.services.bots.ledger import get_bot_equity, get_bot_logs, get_bot_positions
from app.services.bots.query_service import get_bot, list_bots
from app.services.bots.service import create_bot, kill_bot, pause_bot, resume_bot

router = APIRouter()


@router.post("/bots/compile", response_model=BotCompileResponse, summary="NL→StrategyDSL 白盒编译")
async def compile_bot_strategy(
    payload: BotCompileRequest,
    user: dict = Depends(get_current_user),
) -> BotCompileResponse:
    return await compile_strategy(user["id"], payload)


@router.get("/bots", response_model=BotListResponse, summary="我的 Bot 列表")
async def list_my_bots(user: dict = Depends(get_current_user)) -> BotListResponse:
    return await list_bots(user["id"])


@router.post("/bots", response_model=Bot, status_code=201, summary="确认白盒创建 Bot（进模拟盘）")
async def create_paper_bot(
    payload: BotCreateRequest,
    user: dict = Depends(get_current_user),
) -> Bot:
    return await create_bot(user["id"], payload)


@router.get("/bots/{botId}", response_model=Bot, summary="Bot 详情")
async def get_bot_detail(
    botId: str,
    user: dict = Depends(get_current_user),
) -> Bot:
    return await get_bot(user["id"], botId)


@router.get("/bots/{botId}/equity", response_model=BotEquityResponse, summary="收益曲线（策略 vs 基准，近 60 交易日）")
async def get_bot_equity_curve(
    botId: str,
    user: dict = Depends(get_current_user),
) -> BotEquityResponse:
    return await get_bot_equity(user["id"], botId)


@router.get("/bots/{botId}/positions", response_model=BotPositionsResponse, summary="当前持仓与资金（模拟）")
async def get_bot_positions_endpoint(
    botId: str,
    user: dict = Depends(get_current_user),
) -> BotPositionsResponse:
    return await get_bot_positions(user["id"], botId)


@router.get("/bots/{botId}/logs", response_model=BotLogsResponse, summary="执行日志（逐笔 AI 解释）")
async def get_bot_execution_logs(
    botId: str,
    type: Optional[BotLogType] = Query(default=None, description="成交 / 跳过 / 风控 / 熔断"),
    user: dict = Depends(get_current_user),
) -> BotLogsResponse:
    return await get_bot_logs(user["id"], botId, log_type=type)


@router.post("/bots/{botId}/pause", response_model=BotActionResponse, summary="暂停")
async def pause_bot_endpoint(
    botId: str,
    user: dict = Depends(get_current_user),
) -> BotActionResponse:
    return await pause_bot(user["id"], botId)


@router.post("/bots/{botId}/resume", response_model=BotActionResponse, summary="恢复")
async def resume_bot_endpoint(
    botId: str,
    user: dict = Depends(get_current_user),
) -> BotActionResponse:
    return await resume_bot(user["id"], botId)


@router.post("/bots/{botId}/kill", response_model=BotActionResponse, summary="终止（kill 后不可恢复）")
async def kill_bot_endpoint(
    botId: str,
    user: dict = Depends(get_current_user),
) -> BotActionResponse:
    return await kill_bot(user["id"], botId)
