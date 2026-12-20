"""
模拟盘 Bot 账本查询：近 60 日净值曲线、实时持仓资金、逐笔 AI 解释日志
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.core.database import get_mongo_db
from app.models.bot import BotEquityPoint, BotEquityResponse, BotLogItem, BotLogsResponse, BotLogType, BotPositionsResponse, BotPositionItem
from app.services.bots.query_service import _latest_prices
from app.services.bots.service import BOT_EXECUTION_LOGS_COLLECTION, get_bot_doc


async def get_bot_equity(user_id: str, bot_id: str) -> BotEquityResponse:
    doc = await get_bot_doc(user_id, bot_id)
    curve = list(doc.get("equity_curve") or [])[-60:]
    if not curve:
        return BotEquityResponse(series=[])

    initial_cash = float(doc.get("initial_cash") or 100000.0)
    base_bench = next((float(p["benchmark_close"]) for p in curve if p.get("benchmark_close")), None)
    series: List[BotEquityPoint] = []
    for pt in curve:
        assets = float(pt.get("total_assets") or initial_cash)
        strat_ret = round((assets - initial_cash) / initial_cash * 100.0, 2) if initial_cash > 0 else 0.0
        bench_close = pt.get("benchmark_close")
        bench_ret = round((float(bench_close) - base_bench) / base_bench * 100.0, 2) if (bench_close and base_bench) else 0.0
        series.append(BotEquityPoint(date=str(pt.get("date"))[:10], strategy=strat_ret, benchmark=bench_ret))
    return BotEquityResponse(series=series)


async def get_bot_positions(user_id: str, bot_id: str) -> BotPositionsResponse:
    doc = await get_bot_doc(user_id, bot_id)
    positions: Dict[str, Dict[str, Any]] = doc.get("positions") or {}
    prices = await _latest_prices(list(positions.keys()))
    cash = float(doc.get("cash") or 0.0)

    items: List[BotPositionItem] = []
    market_value_total = 0.0
    for code, pos in positions.items():
        shares = int(pos.get("shares", 0))
        if shares <= 0:
            continue
        cost = float(pos.get("cost") or 0.0)
        price = prices.get(code) or prices.get(code.split(".")[0]) or cost
        mv = round(shares * price, 2)
        market_value_total += mv
        pnl_pct = round((price - cost) / cost * 100.0, 2) if cost > 0 else 0.0
        items.append(BotPositionItem(code=code, shares=shares, cost=round(cost, 4), market_value=mv, pnl_pct=pnl_pct))

    total_assets = round(cash + market_value_total, 2)
    position_pct = round(market_value_total / total_assets * 100.0, 1) if total_assets > 0 else 0.0
    return BotPositionsResponse(total_assets=total_assets, cash=round(cash, 2), position_pct=position_pct, positions=items)


async def get_bot_logs(user_id: str, bot_id: str, log_type: Optional[BotLogType] = None) -> BotLogsResponse:
    await get_bot_doc(user_id, bot_id)
    db = get_mongo_db()
    query: Dict[str, Any] = {"bot_id": bot_id}
    if log_type:
        query["type"] = log_type
    docs = await db[BOT_EXECUTION_LOGS_COLLECTION].find(query).sort("created_at", -1).to_list(length=100)
    items: List[BotLogItem] = []
    for d in docs:
        dt = d.get("created_at")
        time_str = dt.strftime("%m-%d %H:%M") if hasattr(dt, "strftime") else str(dt or "")[5:16]
        items.append(
            BotLogItem(
                time=time_str,
                title=str(d.get("title") or ""),
                action=str(d.get("action") or ""),
                rule=str(d.get("rule") or ""),
                ai_explain=str(d.get("ai_explain") or ""),
                type=d.get("type") or "成交",
            )
        )
    return BotLogsResponse(items=items)
