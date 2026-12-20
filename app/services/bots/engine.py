"""
模拟盘 Bot 日频 Bar 级撮合与风控熔断引擎

- 信号求值复用共用条件引擎 condition_evaluator（与预警回测/盘中扫描一致）；
- 每个交易日幂等执行一次，同 bar 多规则按优先级仅执行一条；
- 风控熔断：单日亏损 ≤ -4% / 连亏 ≥ 2 次 / 跳空 ≤ -3%；
- 全部成交、跳过、风控、熔断动作写入 bot_execution_logs 与 operation_logs（逐笔 AI 解释，可回放审计）。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional

from app.core.database import get_mongo_db
from app.services.bots.query_service import _calc_max_drawdown_pct
from app.services.bots.service import BOT_EXECUTION_LOGS_COLLECTION, PAPER_BOTS_COLLECTION, write_bot_audit
from app.services.market_data.daily_bars import fetch_daily_bars
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.rules.condition_evaluator import build_context_at, evaluate_condition, prepare_indicator_frame
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

BENCHMARK_SYMBOL = "000001.SZ"


def _lot_size(market: str) -> int:
    return 100 if market.upper() == "CN" else 1


async def _write_execution_log(
    bot: Dict[str, Any],
    log_type: str,
    title: str,
    action: str,
    rule_text: str,
    ai_explain: str,
) -> None:
    db = get_mongo_db()
    now = now_tz()
    await db[BOT_EXECUTION_LOGS_COLLECTION].insert_one(
        {
            "log_id": f"blg_{uuid.uuid4().hex[:10]}",
            "bot_id": bot["bot_id"],
            "user_id": bot["user_id"],
            "type": log_type,
            "title": title,
            "action": action,
            "rule": rule_text,
            "ai_explain": ai_explain,
            "created_at": now,
        }
    )
    await write_bot_audit(
        str(bot["user_id"]),
        "paper_bot_execution",
        f"[{log_type}] {title}",
        {"bot_id": bot["bot_id"], "action": action, "rule": rule_text, "ai_explain": ai_explain},
    )


async def run_bot_daily(bot_id: str, trade_date: Optional[str] = None) -> Dict[str, Any]:
    db = get_mongo_db()
    bot = await db[PAPER_BOTS_COLLECTION].find_one({"bot_id": bot_id})
    if not bot or bot.get("status") != "运行中":
        return {"bot_id": bot_id, "executed": False, "reason": "Bot 非运行状态"}

    universe: List[str] = list((bot.get("dsl") or {}).get("universe") or [])
    if not universe:
        return {"bot_id": bot_id, "executed": False, "reason": "DSL 缺少交易标的"}
    symbol = str(universe[0])
    bars_map = await fetch_daily_bars([symbol, BENCHMARK_SYMBOL], limit=80)
    df = bars_map.get(symbol)
    if df is None or len(df) < 21:
        await _write_execution_log(bot, "跳过", f"{symbol} 日线数据不足", "跳过", "数据校验", "日线不足 21 根，无法计算 MA20/BOLL，本日跳过")
        return {"bot_id": bot_id, "executed": False, "reason": "日线数据不足"}

    target_date = trade_date or str(df.iloc[-1]["trade_date"])[:10]
    if target_date in set(bot.get("processed_dates") or []):
        return {"bot_id": bot_id, "executed": False, "reason": f"{target_date} 已处理（幂等跳过）"}

    ind_df = prepare_indicator_frame(df)
    ctx = build_context_at(ind_df, len(ind_df) - 1)
    price = float(ctx["close"])
    pre_close = float(ctx["pre_close"])
    gap_pct = (float(ctx["open"]) - pre_close) / pre_close * 100.0 if pre_close > 0 else 0.0

    cash = float(bot.get("cash") or 0.0)
    positions: Dict[str, Dict[str, Any]] = dict(bot.get("positions") or {})
    initial_cash = float(bot.get("initial_cash") or 100000.0)
    prev_assets = float(bot["equity_curve"][-1]["total_assets"]) if bot.get("equity_curve") else initial_cash
    held = positions.get(symbol, {"shares": 0, "cost": 0.0})
    prev_value = cash + int(held.get("shares", 0)) * pre_close
    daily_loss_pct = (prev_value - prev_assets) / prev_assets * 100.0 if prev_assets > 0 else 0.0

    cb = dict(bot.get("circuit_breaker") or {})
    cb["last_daily_loss_pct"] = round(daily_loss_pct, 2)
    cb["last_gap_pct"] = round(gap_pct, 2)

    risk_cfg = (bot.get("dsl") or {}).get("risk") or {}
    max_daily_loss = float(cb.get("daily_loss_pct", risk_cfg.get("max_daily_loss_pct", -4.0)))
    max_stops = int(cb.get("max_consecutive_stops", risk_cfg.get("max_consecutive_stops", 2)))
    max_gap = float(cb.get("max_gap_down_pct", risk_cfg.get("max_gap_down_pct", -3.0)))

    now = now_tz()
    processed_dates = list(bot.get("processed_dates") or []) + [target_date]
    realized_trades = list(bot.get("realized_trades") or [])
    status = "运行中"
    pause_reason = bot.get("pause_reason")
    qualified_days = int(bot.get("qualified_days", 0))

    # 1. 风控熔断检查
    breaker_reason: Optional[str] = None
    if daily_loss_pct <= max_daily_loss:
        breaker_reason = f"单日组合亏损 {daily_loss_pct:.2f}% 触及 {max_daily_loss:.1f}% 熔断线"
    elif int(cb.get("consecutive_stops", 0)) >= max_stops:
        breaker_reason = f"连续止损 {cb['consecutive_stops']} 次，触发连亏熔断"
    elif gap_pct <= max_gap:
        breaker_reason = f"标的跳空低开 {gap_pct:.2f}%，触发跳空 {max_gap:.1f}% 风控"

    if breaker_reason:
        status = "已熔断"
        pause_reason = breaker_reason
        await _write_execution_log(bot, "熔断", f"{bot['name']} 触发风控熔断", "熔断", "风控模块", breaker_reason)
    else:
        # 2. 冷却期检查
        cooldown = int(bot.get("cooldown_remaining") or 0)
        if cooldown > 0:
            bot["cooldown_remaining"] = cooldown - 1
            await _write_execution_log(bot, "跳过", f"{symbol} 处于交易冷却期", "跳过", "冷却模块", f"剩余冷却 {cooldown} 根 K 线，避免同向反复交易")
        else:
            # 3. 按优先级求值规则，同 bar 仅执行第一条命中规则
            rules = sorted((bot.get("dsl") or {}).get("rules") or [], key=lambda r: int(r.get("priority", 99)))
            executed_rule: Optional[Dict[str, Any]] = None
            for rule in rules:
                matched, reasons = evaluate_condition(rule.get("when") or {}, ctx)
                if matched:
                    executed_rule = rule
                    action_cfg = rule.get("action") or {}
                    action_type = str(action_cfg.get("type") or "buy")
                    pct = float(action_cfg.get("pct") or 0.0)
                    lot = _lot_size(normalize_stock_code(symbol).market)
                    current_assets = cash + int(held.get("shares", 0)) * price
                    stock_name = bot.get("dsl", {}).get("meta", {}).get("name") or symbol
                    explain = f"{rule.get('when_text')} 成立（{'；'.join(reasons)}），按优先级 {rule.get('priority')} 执行「{rule.get('action_text')}」"

                    if action_type == "buy":
                        budget = min(cash, current_assets * pct / 100.0)
                        shares = int(budget // (price * lot)) * lot
                        if shares >= lot and cash >= shares * price:
                            cost_sum = int(held.get("shares", 0)) * float(held.get("cost", 0.0)) + shares * price
                            new_shares = int(held.get("shares", 0)) + shares
                            positions[symbol] = {"shares": new_shares, "cost": round(cost_sum / new_shares, 4)}
                            cash = round(cash - shares * price, 2)
                            realized_trades.append({"date": target_date, "code": symbol, "side": "buy", "shares": shares, "price": price, "pnl": None})
                            bot["cooldown_remaining"] = int(risk_cfg.get("cooldown_bars", 5))
                            await _write_execution_log(
                                bot, "成交", f"{stock_name} 买入 {shares} 股 @{price:.2f}（市值 ¥{shares * price:,.0f}）",
                                "买入", f"规则 {rule['priority']} · 已执行", explain,
                            )
                        else:
                            await _write_execution_log(bot, "跳过", f"{stock_name} 买入资金不足", "跳过", f"规则 {rule['priority']} · 未执行", f"可用现金 ¥{cash:,.0f} 不足一手（{lot} 股）")
                    elif action_type in {"reduce", "sell", "clear"}:
                        held_shares = int(held.get("shares", 0))
                        if held_shares <= 0:
                            await _write_execution_log(bot, "跳过", f"{stock_name} 无持仓可减", "跳过", f"规则 {rule['priority']} · 未执行", explain + "；当前无持仓")
                        else:
                            sell_shares = held_shares if action_type in {"sell", "clear"} or pct >= 100 else max(lot, int(held_shares * pct / 100.0) // lot * lot)
                            sell_shares = min(held_shares, sell_shares)
                            avg_cost = float(held.get("cost", price))
                            pnl = round((price - avg_cost) * sell_shares, 2)
                            cash = round(cash + sell_shares * price, 2)
                            remain = held_shares - sell_shares
                            if remain > 0:
                                positions[symbol] = {"shares": remain, "cost": avg_cost}
                            else:
                                positions.pop(symbol, None)
                            realized_trades.append({"date": target_date, "code": symbol, "side": "sell", "shares": sell_shares, "price": price, "pnl": pnl})
                            cb["consecutive_stops"] = int(cb.get("consecutive_stops", 0)) + 1 if pnl < 0 else 0
                            bot["cooldown_remaining"] = int(risk_cfg.get("cooldown_bars", 5))
                            await _write_execution_log(
                                bot, "成交", f"{stock_name} {'减仓' if remain > 0 else '卖出'} {sell_shares} 股 @{price:.2f}（市值 ¥{sell_shares * price:,.0f}）",
                                "减仓" if remain > 0 else "卖出", f"规则 {rule['priority']} · 已执行", f"{explain}；本笔实现盈亏 ¥{pnl:+,.0f}",
                            )
                    break

            if executed_rule is None:
                await _write_execution_log(
                    bot, "跳过", f"{symbol} 无规则命中", "跳过", "信号扫描",
                    f"收盘价 {price:.2f}，MA20 {ctx.get('ma20') or 0:.2f}，未满足任何买卖条件",
                )

    current_total_assets = round(cash + int(positions.get(symbol, {}).get("shares", 0)) * price, 2)
    bench_df = bars_map.get(BENCHMARK_SYMBOL)
    bench_close = float(bench_df.iloc[-1]["close"]) if bench_df is not None and not bench_df.empty else None

    equity_curve = list(bot.get("equity_curve") or []) + [
        {"date": target_date, "total_assets": current_total_assets, "benchmark_close": bench_close}
    ]
    if _calc_max_drawdown_pct(equity_curve) >= -5.0 and status == "运行中":
        qualified_days += 1

    await db[PAPER_BOTS_COLLECTION].update_one(
        {"bot_id": bot_id},
        {
            "$set": {
                "cash": round(cash, 2),
                "positions": positions,
                "realized_trades": realized_trades[-200:],
                "circuit_breaker": cb,
                "equity_curve": equity_curve[-250:],
                "processed_dates": processed_dates[-250:],
                "qualified_days": qualified_days,
                "status": status,
                "pause_reason": pause_reason,
                "cooldown_remaining": int(bot.get("cooldown_remaining") or 0),
                "updated_at": now,
            }
        },
    )
    return {"bot_id": bot_id, "executed": True, "date": target_date, "status": status, "total_assets": current_total_assets}


async def run_all_active_bots() -> int:
    db = get_mongo_db()
    docs = await db[PAPER_BOTS_COLLECTION].find({"status": "运行中"}, {"bot_id": 1}).to_list(length=200)
    count = 0
    for d in docs:
        try:
            res = await run_bot_daily(str(d["bot_id"]))
            if res.get("executed"):
                count += 1
        except Exception as exc:
            logger.warning("Bot %s 日频执行失败: %s", d.get("bot_id"), exc)
    return count
