"""
预警自然语言解析（NL → 条件树，需人工确认后才创建）

- 命中买卖指令/收益承诺意图返回 422 INTENT_REJECTED；
- 规则优先解析价格 / MA / BOLL / 量能条件，复杂句式可由统一 LLM 客户端兜底；
- AI 建议（容差、预计触发频率）与历史胜率提示均来自真实日线统计。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, Optional

from app.core.v1_response import intent_rejected
from app.models.alert import AlertParseResult
from app.services.alerts.backtest import compute_backtest_stats
from app.services.chat.pipeline import _detect_stock
from app.services.llm.client import chat_completion, resolve_llm_config
from app.services.market_data.daily_bars import fetch_daily_bars
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.rules.condition_evaluator import evaluate_condition, prepare_indicator_frame, build_context_at
from app.services.watchlist.service import lookup_stock_meta

logger = logging.getLogger(__name__)

_TRADE_INTENT = re.compile(r"(帮我|替我|自动|直接).{0,4}(买|卖|下单|加仓|减仓|清仓)|满仓|梭哈|保证收益|稳赚|推荐.{0,4}(买点|卖点|牛股)")


def _describe_condition(condition: Dict[str, Any]) -> str:
    ctype = condition.get("condition_type")
    params = condition.get("params") or {}
    comp = condition.get("composite")
    suffix = ""
    if comp and comp.get("conditions"):
        extra = comp["conditions"][0]
        if extra.get("condition_type") == "量能异动" and (extra.get("params") or {}).get("vol_ratio_max"):
            suffix = " 且缩量"
    if ctype == "均线":
        ma = params.get("ma", "MA20")
        tol = params.get("tolerance", "±1.5%")
        return f"{params.get('direction', '接近')} {ma} {tol}{suffix}"
    if ctype == "固定价格":
        return f"价格{params.get('operator', '接近')} {params.get('price')} 元"
    if ctype == "BOLL":
        return f"{params.get('direction', '接近')} BOLL {params.get('band', '下轨')}"
    if ctype == "量能异动":
        return "量能异动"
    return "条件触发"


def _rule_based_parse(text: str) -> Optional[Dict[str, Any]]:
    tolerance = "±1.5%"
    tol_match = re.search(r"[±+\-]?\s*(\d+(?:\.\d+)?)\s*%", text)
    if tol_match and ("容差" in text or "±" in text or "误差" in text):
        tolerance = f"±{tol_match.group(1)}%"

    volume_shrink = bool(re.search(r"缩量|量能萎缩", text))
    volume_surge = bool(re.search(r"放量|量能放大", text))

    condition: Optional[Dict[str, Any]] = None
    ma_match = re.search(r"(?:MA|ma)\s*(\d+)|(\d+)\s*日线", text)
    if ma_match:
        period = ma_match.group(1) or ma_match.group(2)
        direction = "接近"
        if re.search(r"跌破|下穿|低于", text):
            direction = "跌破"
        elif re.search(r"突破|上穿|站上|高于", text):
            direction = "突破"
        condition = {
            "condition_type": "均线",
            "params": {"ma": f"MA{period}", "direction": direction, "tolerance": tolerance},
        }
    elif re.search(r"BOLL|布林", text, re.IGNORECASE):
        band = "下轨"
        if "上轨" in text:
            band = "上轨"
        elif "中轨" in text:
            band = "中轨"
        direction = "跌破" if "跌破" in text else ("突破" if "突破" in text else "接近")
        condition = {"condition_type": "BOLL", "params": {"band": band, "direction": direction, "tolerance": tolerance}}
    else:
        price_match = re.search(r"(\d+(?:\.\d+)?)\s*元", text) or re.search(
            r"(?:跌到|跌至|降到|涨到|升至|突破|跌破|接近)\s*(\d+(?:\.\d+)?)", text
        )
        if price_match:
            price = float(price_match.group(1))
            if re.search(r"跌破|跌到|跌至|降到", text):
                op = "<="
            elif re.search(r"突破|涨到|升至", text):
                op = ">="
            else:
                op = "接近"
            condition = {"condition_type": "固定价格", "params": {"price": price, "operator": op, "tolerance": tolerance}}
        elif volume_surge:
            condition = {"condition_type": "量能异动", "params": {"vol_ratio_min": 2.0}}
        elif "均线" in text or "回踩" in text:
            condition = {"condition_type": "均线", "params": {"ma": "MA20", "direction": "接近", "tolerance": tolerance}}

    if condition is None:
        return None

    if volume_shrink and condition["condition_type"] != "量能异动":
        condition["composite"] = {
            "logic": "AND",
            "conditions": [{"condition_type": "量能异动", "params": {"vol_ratio_max": 0.6}}],
        }
    return condition


async def parse_alert_text(user_id: str, text: str) -> AlertParseResult:
    cleaned = (text or "").strip()
    if _TRADE_INTENT.search(cleaned):
        raise intent_rejected(
            "预警是条件触发的事实通知，不执行买卖指令，也不预测股价。可改为「跌到某价时叫我」或「接近 20 日线时提醒我」。"
        )

    full_code = await _detect_stock(cleaned)
    if not full_code:
        raise intent_rejected("未能识别预警股票，请补充股票代码或简称，如「招商银行接近 20 日线时叫我」。")

    norm = normalize_stock_code(full_code)
    meta = await lookup_stock_meta(norm)

    condition = _rule_based_parse(cleaned)
    if condition is None and await resolve_llm_config():
        try:
            raw = await chat_completion(
                [
                    {
                        "role": "system",
                        "content": (
                            "将用户的盯盘提醒编译为 JSON 条件树，仅输出 JSON。格式："
                            '{"condition_type":"固定价格|均线|BOLL|量能异动","params":{...}}。'
                            "均线 params: {ma:'MA20',direction:'接近|突破|跌破',tolerance:'±1.5%'}；"
                            "固定价格 params: {price:13.5,operator:'<='|'>='|'接近'}；"
                            "BOLL params: {band:'上轨|中轨|下轨',direction:'接近|突破|跌破'}；"
                            "量能异动 params: {vol_ratio_min:2.0} 或 {vol_ratio_max:0.6}。无法解析输出 {}。"
                        ),
                    },
                    {"role": "user", "content": cleaned},
                ],
                temperature=0.1,
                max_tokens=300,
            )
            parsed = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip())
            if isinstance(parsed, dict) and parsed.get("condition_type"):
                condition = parsed
        except Exception as exc:
            logger.debug("LLM 预警条件解析失败: %s", exc)

    if condition is None:
        raise intent_rejected("无法解析为有效的预警条件，请尝试「价格跌破 13.5 元」或「接近 MA20 ±1.5%」。")

    validity = "30 天"
    days_match = re.search(r"(\d+)\s*天", cleaned)
    if days_match:
        validity = f"{days_match.group(1)} 天"
    elif "长期" in cleaned:
        validity = "长期有效"
    elif "单次" in cleaned or "一次" in cleaned:
        validity = "单次"

    # 基于真实日线统计计算 AI 建议与历史胜率
    bars_map = await fetch_daily_bars([norm.full_code], limit=260)
    df = bars_map.get(norm.full_code)
    if df is None or len(df) < 30:
        from app.core.v1_response import data_unavailable

        raise data_unavailable(f"{norm.full_code} 日线数据不足，无法生成容差建议与历史回测。")

    recent = df.tail(20)
    amplitudes = [
        (float(recent.iloc[i]["high"]) - float(recent.iloc[i]["low"])) / float(df.iloc[len(df) - len(recent) + i - 1]["close"]) * 100
        for i in range(len(recent))
        if float(df.iloc[len(df) - len(recent) + i - 1]["close"]) > 0
    ] if "high" in recent.columns else []
    avg_amp = sum(amplitudes) / len(amplitudes) if amplitudes else 2.4
    suggested_tol = max(0.5, round(avg_amp / 2, 1))

    # 近 20 日触发频率（剔除最后 10 日无未来数据不影响触发计数本身）
    ind_df = prepare_indicator_frame(df)
    recent_hits = 0
    for i in range(max(20, len(ind_df) - 20), len(ind_df)):
        ok, _ = evaluate_condition(condition, build_context_at(ind_df, i))
        if ok:
            recent_hits += 1
    weekly_freq = recent_hits / 4.0

    stats = compute_backtest_stats(df, condition, forward_days=10)
    desc = _describe_condition(condition)
    ai_suggestion = (
        f"近 20 日日均振幅 {avg_amp:.1f}%，建议阈值容差 ±{suggested_tol:.1f}%；"
        f"按当前阈值近 20 日触发 {recent_hits} 次（预计每周约 {weekly_freq:.1f} 次）"
    )
    if stats["trigger_count_1y"] > 0:
        history_hint = (
            f"近一年「{desc}」共 {stats['trigger_count_1y']} 次，"
            f"10 日内上涨概率 {stats['win_rate_10d']}%（历史统计，不代表未来表现）"
        )
    else:
        history_hint = f"近一年「{desc}」无触发样本，可适当放宽阈值或容差（历史统计，不代表未来表现）"

    return AlertParseResult(
        status="解析结果 · 请确认后创建",
        stock=f"{meta['name']} {norm.symbol}",
        code=norm.full_code,
        condition_type=condition["condition_type"],
        params=condition.get("params") or {},
        validity=validity,
        ai_suggestion=ai_suggestion,
        history_hint=history_hint,
        needs_confirmation=True,
        composite=condition.get("composite"),
    )
