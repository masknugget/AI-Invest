"""
NL → StrategyDSL 白盒编译器

- 输出可读、可导出、可回测的结构化 DSL（meta + universe + rules + risk）；
- 同 bar 多规则冲突按优先级消解（风控减仓优先于加仓买入），每根 K 线最多执行一条规则；
- 合规前置校验（422）；服务端 HMAC-SHA256 签名，确保 POST /bots 必须经编译确认后创建。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.models.bot import BotCompileRequest, BotCompileResponse, BotCompileReview, BotCompileRule
from app.services.bots.compliance import validate_compliance
from app.services.chat.pipeline import _detect_stock
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.watchlist.service import WATCHLISTS_COLLECTION
from app.core.database import get_mongo_db

logger = logging.getLogger(__name__)

DEFAULT_RISK_BLOCK = {
    "max_daily_loss_pct": -4.0,
    "max_consecutive_stops": 2,
    "max_gap_down_pct": -3.0,
    "cooldown_bars": 5,
}


def canonical_dsl(dsl_str: str) -> str:
    obj = json.loads(dsl_str)
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sign_dsl(dsl_str: str) -> str:
    canonical = canonical_dsl(dsl_str)
    return hmac.new(settings.JWT_SECRET.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_dsl_signature(dsl_str: str, signature: Optional[str]) -> bool:
    if not signature:
        return False
    try:
        expected = sign_dsl(dsl_str)
        return hmac.compare_digest(expected, signature)
    except Exception:
        return False


def _extract_ma_period(text: str) -> int:
    m = re.search(r"(?:MA|ma)\s*(\d+)|(\d+)\s*日线", text)
    return int(m.group(1) or m.group(2)) if m else 20


def _extract_pct(text: str, keywords: Tuple[str, ...], default: int, allow_half: bool = False) -> int:
    for kw in keywords:
        m = re.search(kw + r".{0,4}?(\d+)\s*%", text)
        if m:
            return int(m.group(1))
    if allow_half and "减半" in text and any(k in text for k in ("减", "卖", "跌破")):
        return 50
    return default


def _parse_rules_from_text(text: str, ma_period: int) -> List[Dict[str, Any]]:
    rules: List[Dict[str, Any]] = []
    ma_ref = f"MA{ma_period}"
    vol_filter = bool(re.search(r"量比\s*>\s*1\.5|放量", text))

    if re.search(r"跌破|下穿|低于", text) and re.search(r"减半|减仓|卖出|清仓|止损", text):
        if "清仓" in text or "全部卖出" in text:
            action = {"type": "clear", "pct": 100}
            action_text = "清仓"
        else:
            pct = _extract_pct(text, ("减仓", "卖出"), 50, allow_half=True)
            action = {"type": "reduce", "pct": pct}
            action_text = f"减仓 {pct}%"
        rules.append(
            {
                "id": f"r{len(rules) + 1}",
                "priority": len(rules) + 1,
                "when": {"condition_type": "均线", "params": {"ma": ma_ref, "direction": "跌破"}},
                "when_text": f"收盘价 < {ma_ref}",
                "action": action,
                "action_text": action_text,
                "is_risk_off": True,
            }
        )

    if re.search(r"上方|突破|上穿|站上", text):
        when = {"condition_type": "均线", "params": {"ma": ma_ref, "direction": "突破"}}
        when_text = f"收盘价 > {ma_ref}"
        if vol_filter:
            when["composite"] = {"logic": "AND", "conditions": [{"condition_type": "量能异动", "params": {"vol_ratio_min": 1.5}}]}
            when_text += " 且 量比 > 1.5"
        pct = _extract_pct(text, ("买入", "加仓"), 30)
        rules.append(
            {
                "id": f"r{len(rules) + 1}",
                "priority": len(rules) + 1,
                "when": when,
                "when_text": when_text,
                "action": {"type": "buy", "pct": pct},
                "action_text": f"买入 {pct}%",
                "is_risk_off": False,
            }
        )

    if re.search(r"回踩|接回|缩量.*接", text):
        when = {
            "condition_type": "均线",
            "params": {"ma": ma_ref, "direction": "接近", "tolerance": "±1.5%"},
            "composite": {"logic": "AND", "conditions": [{"condition_type": "量能异动", "params": {"vol_ratio_max": 0.6}}]},
        }
        pct = _extract_pct(text, ("接回", "买入", "加仓"), 20)
        rules.append(
            {
                "id": f"r{len(rules) + 1}",
                "priority": len(rules) + 1,
                "when": when,
                "when_text": f"接近 {ma_ref}（±1.5%）且缩量",
                "action": {"type": "buy", "pct": pct},
                "action_text": f"买入 {pct}%",
                "is_risk_off": False,
            }
        )

    if not rules:
        rules = [
            {
                "id": "r1",
                "priority": 1,
                "when": {"condition_type": "均线", "params": {"ma": ma_ref, "direction": "突破"}},
                "when_text": f"收盘价 > {ma_ref}",
                "action": {"type": "buy", "pct": 30},
                "action_text": "买入 30%",
                "is_risk_off": False,
            },
            {
                "id": "r2",
                "priority": 2,
                "when": {"condition_type": "均线", "params": {"ma": ma_ref, "direction": "跌破"}},
                "when_text": f"收盘价 < {ma_ref}",
                "action": {"type": "reduce", "pct": 50},
                "action_text": "减仓 50%",
                "is_risk_off": True,
            },
        ]

    # 冲突消解：风控减仓类规则优先级高于买入类规则
    rules.sort(key=lambda r: (0 if r["is_risk_off"] else 1, r["priority"]))
    for idx, rule in enumerate(rules, start=1):
        rule["priority"] = idx
    return rules


async def compile_strategy(user_id: str, payload: BotCompileRequest) -> BotCompileResponse:
    compliance_msg = validate_compliance(payload.text)

    full_code = await _detect_stock(payload.text)
    if not full_code:
        watch = await get_mongo_db()[WATCHLISTS_COLLECTION].find_one({"user_id": user_id}, sort=[("created_at", -1)])
        full_code = str(watch["code"]) if watch and watch.get("code") else "600036.SH"
    norm = normalize_stock_code(full_code)

    ma_period = _extract_ma_period(payload.text)
    rules = _parse_rules_from_text(payload.text, ma_period)

    dsl_obj = {
        "version": "1.0",
        "meta": {"symbol": norm.full_code, "name": norm.symbol, "timeframe": "1d", "source_text": payload.text},
        "universe": [norm.full_code],
        "rules": rules,
        "risk": dict(DEFAULT_RISK_BLOCK),
    }
    dsl_str = json.dumps(dsl_obj, ensure_ascii=False, indent=2)
    signature = sign_dsl(dsl_str)

    risk_count = sum(1 for r in rules if r["is_risk_off"])
    buy_count = len(rules) - risk_count
    conflict_msg = (
        f"共 {len(rules)} 条规则（风控 {risk_count} 条、买入 {buy_count} 条）；同 bar 多规则触发时按优先级 "
        + " > ".join(str(r["priority"]) for r in rules)
        + " 仅执行 1 条，风控规则优先于买入规则"
    )
    suggestion = (
        f"已为买入规则增加 {DEFAULT_RISK_BLOCK['cooldown_bars']} 根 K 线冷却期，降低震荡市反复打脸成本；"
        "默认熔断阈值：单日 -4% / 连亏 2 次 / 跳空 -3%，可在创建后于模拟盘观察 30 个交易日。"
    )

    return BotCompileResponse(
        dsl=dsl_str,
        rules=[BotCompileRule(priority=r["priority"], when=r["when_text"], action=r["action_text"]) for r in rules],
        review=BotCompileReview(
            conflict_resolution=conflict_msg,
            compliance=compliance_msg,
            suggestion=suggestion,
        ),
        dsl_signature=signature,
    )
