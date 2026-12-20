"""
预警历史胜率回测服务（统计计算 · 非 AI 生成）

基于近一年日线直接查行情库计算：触发次数、触发后 10 日上涨概率、单次收益分布。
与盘中扫描共用 services/rules/condition_evaluator.py。
"""

from __future__ import annotations

import json
import statistics
from typing import Any, Dict, List

import pandas as pd

from app.core.v1_response import bad_request, data_unavailable
from app.models.alert import AlertBacktest
from app.services.market_data.daily_bars import fetch_daily_bars
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.rules.condition_evaluator import (
    build_context_at,
    evaluate_condition,
    prepare_indicator_frame,
)


def compute_backtest_stats(df: pd.DataFrame, condition: Dict[str, Any], forward_days: int = 10) -> Dict[str, Any]:
    """纯函数：对日线 DataFrame 逐 bar 求值并统计未来 forward_days 个交易日收益（无未来函数）"""
    if df is None or len(df) < 30:
        return {
            "trigger_count_1y": 0,
            "win_rate_10d": 0,
            "wins": 0,
            "distribution": [],
            "avg_return": 0.0,
            "triggers": [],
            "backtest_range": "",
        }

    ind_df = prepare_indicator_frame(df)
    triggers: List[Dict[str, Any]] = []
    warmup = 20
    last_eval = len(ind_df) - forward_days - 1

    for i in range(warmup, last_eval + 1):
        ctx = build_context_at(ind_df, i)
        matched, reasons = evaluate_condition(condition, ctx)
        if matched:
            entry_close = float(ind_df.iloc[i]["close"])
            exit_close = float(ind_df.iloc[i + forward_days]["close"])
            ret = (exit_close - entry_close) / entry_close * 100.0
            triggers.append(
                {
                    "index": i,
                    "date": str(ind_df.iloc[i].get("trade_date") or ""),
                    "close": entry_close,
                    "return_pct": round(ret, 2),
                    "reasons": reasons,
                }
            )

    count = len(triggers)
    wins = sum(1 for t in triggers if t["return_pct"] > 0)
    distribution = [t["return_pct"] for t in triggers]
    win_rate = int(round(wins / count * 100)) if count else 0
    avg_ret = round(statistics.fmean(distribution), 2) if distribution else 0.0
    start_date = str(ind_df.iloc[0].get("trade_date") or "")[:10]
    end_date = str(ind_df.iloc[-1].get("trade_date") or "")[:10]

    return {
        "trigger_count_1y": count,
        "win_rate_10d": win_rate,
        "wins": wins,
        "distribution": distribution,
        "avg_return": avg_ret,
        "triggers": triggers,
        "backtest_range": f"{start_date} – {end_date}" if start_date and end_date else "",
    }


async def backtest_alert(code: str, condition_json: str) -> AlertBacktest:
    try:
        condition = json.loads(condition_json)
        if not isinstance(condition, dict):
            raise ValueError("条件树必须是 JSON 对象")
    except (TypeError, ValueError) as exc:
        raise bad_request(f"条件树 JSON 解析失败: {exc}") from exc

    norm = normalize_stock_code(code)
    bars_map = await fetch_daily_bars([norm.full_code], limit=260)
    df = bars_map.get(norm.full_code)
    if df is None or df.empty:
        raise data_unavailable(f"{norm.full_code} 近一年日线数据不足，无法执行历史回测。")

    stats = compute_backtest_stats(df, condition, forward_days=10)
    count = stats["trigger_count_1y"]
    wins = stats["wins"]
    win_rate = stats["win_rate_10d"]
    avg_ret = stats["avg_return"]

    if count == 0:
        return AlertBacktest(
            trigger_count_1y=0,
            recent_note="近一年无触发记录，可尝试放宽阈值或容差",
            win_rate_10d=0,
            win_note="0 次触发，暂无胜率样本",
            avg_return_10d="样本不足，暂无 10 日收益统计",
            distribution=[],
            backtest_range=stats["backtest_range"],
        )

    max_dd_note = f"单次最大 10 日回撤 {min(stats['distribution']):+.1f}%"
    return AlertBacktest(
        trigger_count_1y=count,
        recent_note=f"最近触发 {stats['triggers'][-1]['date'][:10]}，{max_dd_note}",
        win_rate_10d=win_rate,
        win_note=f"{count} 次中 {wins} 次上涨",
        avg_return_10d=f"平均 10 日收益 {avg_ret:+.1f}%（统计区间 {stats['backtest_range']}）",
        distribution=stats["distribution"],
        backtest_range=stats["backtest_range"],
    )
