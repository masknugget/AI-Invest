"""
模拟盘 Bot 列表与详情查询（收益 / 回撤 / 胜率 / 熔断状态 / 模拟→实盘 30 日转化进度）
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.core.database import get_mongo_db
from app.models.bot import Bot, BotListResponse, CircuitBreakerStatus, BotPromotion
from app.services.market_data.daily_bars import to_float


def _calc_max_drawdown_pct(equity_curve: List[Dict[str, Any]]) -> float:
    peak: Optional[float] = None
    max_dd = 0.0
    for pt in equity_curve:
        assets = to_float(pt.get("total_assets"))
        if assets is None or assets <= 0:
            continue
        if peak is None or assets > peak:
            peak = assets
        if peak and peak > 0:
            dd = (assets - peak) / peak * 100.0
            if dd < max_dd:
                max_dd = dd
    return round(max_dd, 2)


def _calc_win_rate(realized_trades: List[Dict[str, Any]]) -> tuple[float, int, int]:
    closed = [t for t in realized_trades if t.get("pnl") is not None]
    if not closed:
        return 0.0, 0, 0
    wins = sum(1 for t in closed if float(t["pnl"]) > 0)
    return round(wins / len(closed) * 100.0, 1), wins, len(closed)


async def _latest_prices(codes: List[str]) -> Dict[str, float]:
    if not codes:
        return {}
    db = get_mongo_db()
    symbols = [c.split(".")[0] for c in codes]
    prices: Dict[str, float] = {}
    async for q in db["market_quotes"].find(
        {"$or": [{"full_symbol": {"$in": codes}}, {"code": {"$in": symbols}}, {"symbol": {"$in": symbols}}]}
    ):
        p = to_float(q.get("current_price") or q.get("price") or q.get("close"))
        if p is None:
            continue
        for key in (q.get("full_symbol"), q.get("code"), q.get("symbol")):
            if key:
                prices[str(key)] = p
    return prices


async def build_bot_response(doc: Dict[str, Any]) -> Bot:
    positions = doc.get("positions") or {}
    codes = list(positions.keys())
    prices = await _latest_prices(codes)

    market_value = 0.0
    for code, pos in positions.items():
        price = prices.get(code) or prices.get(code.split(".")[0]) or float(pos.get("cost") or 0.0)
        market_value += int(pos.get("shares", 0)) * price

    initial_cash = float(doc.get("initial_cash") or 100000.0)
    total_assets = float(doc.get("cash") or 0.0) + market_value
    sim_return_pct = round((total_assets - initial_cash) / initial_cash * 100.0, 2) if initial_cash > 0 else 0.0

    mdd = _calc_max_drawdown_pct(doc.get("equity_curve") or [])
    win_rate, wins, closed_count = _calc_win_rate(doc.get("realized_trades") or [])
    cb = doc.get("circuit_breaker") or {}
    qualified_days = int(doc.get("qualified_days", 0))

    mdd_ok = abs(mdd) <= 5.0
    win_ok = win_rate >= 50.0 and closed_count > 0
    checks = [
        f"{'✓' if mdd_ok else '✗'} 最大回撤 {mdd:.1f}% ≤ 5% 红线",
        f"{'✓' if win_ok else '○'} 胜率 {win_rate:.0f}%（已平仓 {closed_count} 笔，目标 ≥ 50%）",
        f"{'✓' if qualified_days >= 30 else '○'} 连续达标 {qualified_days}/30 交易日",
    ]

    return Bot(
        id=str(doc["bot_id"]),
        name=str(doc["name"]),
        env=doc.get("env", "模拟盘"),
        status=doc.get("status", "运行中"),
        sim_return_pct=sim_return_pct,
        max_drawdown=f"{mdd:.1f}%",
        win_rate=f"{win_rate:.0f}%",
        running_days=len(doc.get("processed_dates") or []),
        pause_reason=doc.get("pause_reason"),
        circuit_breaker=CircuitBreakerStatus(
            daily_loss=f"{float(cb.get('last_daily_loss_pct', 0.0)):.1f}%",
            consecutive_stops=f"{int(cb.get('consecutive_stops', 0))} 次",
            gap=f"{float(cb.get('last_gap_pct', 0.0)):.1f}%",
        ),
        promotion=BotPromotion(consecutive_days=qualified_days, required_days=30, checks=checks),
    )


async def list_bots(user_id: str) -> BotListResponse:
    db = get_mongo_db()
    docs = await db["paper_bots"].find({"user_id": user_id}).sort("created_at", -1).to_list(length=100)
    items = [await build_bot_response(d) for d in docs]
    return BotListResponse(count=len(items), items=items)


async def get_bot(user_id: str, bot_id: str) -> Bot:
    from app.services.bots.service import get_bot_doc

    doc = await get_bot_doc(user_id, bot_id)
    return await build_bot_response(doc)
