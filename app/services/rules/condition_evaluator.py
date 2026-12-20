"""
共用条件树求值引擎（纯函数，无 DB / LLM 依赖）

预警 NL 解析、历史胜率回测（/alerts/backtest）、盘中扫描（/ws/alerts）、模拟盘 Bot 共用同一求值器，
保证「回测信号与实盘扫描信号一致」，且严格使用当日及历史数据，无未来函数。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from tradingagents.utils.indicators import IndicatorSpec, compute_many

_TYPE_ALIASES = {
    "固定价格": "price",
    "价格": "price",
    "price": "price",
    "均线": "ma",
    "ma": "ma",
    "boll": "boll",
    "布林": "boll",
    "布林带": "boll",
    "量能异动": "volume",
    "量能": "volume",
    "volume": "volume",
}


def parse_percent(value: Any, default: float = 0.015) -> float:
    """将 '±1.5%' / '1.5%' / 1.5 / 0.015 统一解析为小数 0.015"""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        v = float(value)
        return v / 100.0 if abs(v) > 0.5 else v
    text = str(value).replace("±", "").replace("%", "").strip()
    try:
        v = float(text)
        return v / 100.0 if abs(v) > 0.5 else v
    except ValueError:
        return default


def parse_int(value: Any, default: int = 20) -> int:
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return int(value)
    m = re.search(r"(\d+)", str(value))
    return int(m.group(1)) if m else default


def prepare_indicator_frame(df: pd.DataFrame) -> pd.DataFrame:
    """预计算条件求值所需技术指标列"""
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if "volume" not in out.columns and "vol" in out.columns:
        out["volume"] = out["vol"]
    out = compute_many(
        out,
        [
            IndicatorSpec("ma", {"n": 5}),
            IndicatorSpec("ma", {"n": 10}),
            IndicatorSpec("ma", {"n": 20}),
            IndicatorSpec("ma", {"n": 60}),
            IndicatorSpec("boll", {"n": 20, "k": 2.0}),
        ],
    )
    if "volume" in out.columns:
        out["vol_ma5"] = out["volume"].rolling(window=5, min_periods=1).mean()
    return out


def build_context_at(df: pd.DataFrame, idx: int) -> Dict[str, Any]:
    """提取第 idx 根 K 线的求值上下文（仅含截至当日的数据）"""
    row = df.iloc[idx]
    prev_close = float(df.iloc[idx - 1]["close"]) if idx > 0 else float(row.get("pre_close") or row["close"])
    ctx: Dict[str, Any] = {
        "close": float(row["close"]),
        "pre_close": prev_close,
        "open": float(row["open"]) if pd.notna(row.get("open")) else float(row["close"]),
        "high": float(row["high"]) if pd.notna(row.get("high")) else float(row["close"]),
        "low": float(row["low"]) if pd.notna(row.get("low")) else float(row["close"]),
        "volume": float(row["volume"]) if pd.notna(row.get("volume")) else None,
        "vol_ma5": float(row["vol_ma5"]) if pd.notna(row.get("vol_ma5")) else None,
        "ma5": _safe(row.get("ma5")),
        "ma10": _safe(row.get("ma10")),
        "ma20": _safe(row.get("ma20")),
        "ma60": _safe(row.get("ma60")),
        "boll_upper": _safe(row.get("boll_upper")),
        "boll_mid": _safe(row.get("boll_mid")),
        "boll_lower": _safe(row.get("boll_lower")),
    }
    for key in ("ma5", "ma10", "ma20", "ma60"):
        if ctx[key]:
            ctx[f"prev_{key}"] = _safe(df.iloc[idx - 1].get(key)) if idx > 0 else ctx[key]
    return ctx


def _safe(value: Any) -> Optional[float]:
    if value is None or pd.isna(value):
        return None
    return float(value)


def _leaf_type(node: Dict[str, Any]) -> str:
    raw = str(node.get("condition_type") or node.get("type") or "").strip().lower()
    return _TYPE_ALIASES.get(raw, raw)


def _merge_params(node: Dict[str, Any]) -> Dict[str, Any]:
    params = dict(node.get("params") or {})
    for k, v in node.items():
        if k not in {"condition_type", "type", "params", "composite", "logic", "conditions"}:
            params.setdefault(k, v)
    return params


def _eval_leaf(node: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[bool, List[str]]:
    ltype = _leaf_type(node)
    params = _merge_params(node)
    close = ctx["close"]

    if ltype == "price":
        target = params.get("price") or params.get("value") or params.get("target")
        if target is None:
            return False, ["固定价格条件缺少 price 参数"]
        target = float(target)
        op = str(params.get("operator") or params.get("direction") or params.get("op") or "接近")
        tol = parse_percent(params.get("tolerance"), 0.015)
        if op in {"接近", "near"}:
            ok = abs(close - target) / target <= tol
            return ok, [f"现价 {close:.2f} {'接近' if ok else '未接近'} {target:.2f}（容差 ±{tol * 100:.1f}%）"]
        if op in {">=", ">", "突破", "上方", "above"}:
            ok = close >= target
            return ok, [f"现价 {close:.2f} {'>=' if ok else '<'} {target:.2f}"]
        if op in {"<=", "<", "跌破", "下方", "below"}:
            ok = close <= target
            return ok, [f"现价 {close:.2f} {'<=' if ok else '>'} {target:.2f}"]
        return False, [f"不支持的价格比较符: {op}"]

    if ltype == "ma":
        period = parse_int(params.get("ma") or params.get("period"), 20)
        ma_val = ctx.get(f"ma{period}")
        if ma_val is None or ma_val <= 0:
            return False, [f"MA{period} 数据不足"]
        direction = str(params.get("direction") or params.get("op") or "接近")
        tol = parse_percent(params.get("tolerance"), 0.015)
        if direction in {"接近", "回踩", "near"}:
            ok = abs(close - ma_val) / ma_val <= tol
            reason = f"现价 {close:.2f} {'接近' if ok else '偏离'} MA{period}({ma_val:.2f}) ±{tol * 100:.1f}%"
        elif direction in {"突破", "上穿", "上方", "above"}:
            ok = close > ma_val
            reason = f"现价 {close:.2f} {'站上' if ok else '低于'} MA{period}({ma_val:.2f})"
        elif direction in {"跌破", "下穿", "下方", "below"}:
            ok = close < ma_val
            reason = f"现价 {close:.2f} {'跌破' if ok else '高于'} MA{period}({ma_val:.2f})"
        else:
            return False, [f"不支持的均线方向: {direction}"]
        reasons = [reason]
        if params.get("volume_shrink"):
            vol, vma5 = ctx.get("volume"), ctx.get("vol_ma5")
            shrink_ok = bool(vol is not None and vma5 and vol <= vma5 * 0.7)
            reasons.append(f"量能{'萎缩' if shrink_ok else '未萎缩'}（{vol or 0:.0f} vs 5日均量 {vma5 or 0:.0f}）")
            ok = ok and shrink_ok
        return ok, reasons

    if ltype == "boll":
        band = str(params.get("band") or params.get("line") or "下轨")
        key_map = {"上轨": "boll_upper", "upper": "boll_upper", "中轨": "boll_mid", "mid": "boll_mid", "下轨": "boll_lower", "lower": "boll_lower"}
        band_key = key_map.get(band, "boll_lower")
        band_val = ctx.get(band_key)
        if band_val is None or band_val <= 0:
            return False, ["BOLL 数据不足"]
        direction = str(params.get("direction") or params.get("op") or "接近")
        tol = parse_percent(params.get("tolerance"), 0.015)
        if direction in {"接近", "near"}:
            ok = abs(close - band_val) / band_val <= tol
            return ok, [f"现价 {close:.2f} {'接近' if ok else '未接近'} BOLL {band}({band_val:.2f})"]
        if direction in {"突破", "上穿", "above"}:
            ok = close > band_val
            return ok, [f"现价 {close:.2f} {'突破' if ok else '未突破'} BOLL {band}({band_val:.2f})"]
        if direction in {"跌破", "下穿", "below"}:
            ok = close < band_val
            return ok, [f"现价 {close:.2f} {'跌破' if ok else '未跌破'} BOLL {band}({band_val:.2f})"]
        return False, [f"不支持的 BOLL 方向: {direction}"]

    if ltype == "volume":
        vol, vma5 = ctx.get("volume"), ctx.get("vol_ma5")
        if vol is None or not vma5 or vma5 <= 0:
            return False, ["成交量数据不足"]
        ratio = vol / vma5
        if params.get("shrink") or params.get("vol_ratio_max") is not None or params.get("max_ratio") is not None:
            threshold = float(params.get("vol_ratio_max") or params.get("max_ratio") or 0.6)
            ok = ratio <= threshold
            return ok, [f"量比(对5日) {ratio:.2f} {'<=' if ok else '>'} {threshold:.2f}"]
        threshold = float(params.get("vol_ratio_min") or params.get("min_ratio") or 2.0)
        ok = ratio >= threshold
        return ok, [f"量比(对5日) {ratio:.2f} {'>=' if ok else '<'} {threshold:.2f}"]

    return False, [f"未知条件类型: {ltype}"]


def evaluate_condition(condition: Dict[str, Any], ctx: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """递归求值条件树（支持 composite AND/OR 与叶子条件），返回 (是否命中, 命中明细)"""
    if not condition:
        return False, ["空条件"]

    composite = condition.get("composite")
    if composite and composite.get("conditions"):
        logic = str(composite.get("logic") or "AND").upper()
        results = [evaluate_condition(sub, ctx) for sub in composite["conditions"]]
        if logic == "OR":
            ok = any(r[0] for r in results)
        else:
            ok = all(r[0] for r in results)
        reasons = [reason for _, rs in results for reason in rs]
        return ok, reasons

    if condition.get("logic") and condition.get("conditions"):
        logic = str(condition.get("logic")).upper()
        results = [evaluate_condition(sub, ctx) for sub in condition["conditions"]]
        ok = any(r[0] for r in results) if logic == "OR" else all(r[0] for r in results)
        return ok, [reason for _, rs in results for reason in rs]

    if condition.get("condition_type") or condition.get("type"):
        return _eval_leaf(condition, ctx)

    return False, ["无法识别的条件结构"]
