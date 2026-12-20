"""
模拟盘 Bot 合规前置校验（纯函数）

拒绝「保证收益」「稳赚」「目标价」类表述与信号，命中返回 422 INTENT_REJECTED。
"""

from __future__ import annotations

import re

from app.core.v1_response import intent_rejected

_FORBIDDEN_PATTERN = re.compile(r"(保证收益|稳赚|保本|包赚|必涨|翻倍|目标价|满仓梭哈|带单|稳盈|零风险)")


def validate_compliance(text: str) -> str:
    match = _FORBIDDEN_PATTERN.search(text or "")
    if match:
        raise intent_rejected(
            f"策略包含违规表述「{match.group(0)}」：模拟盘仅支持客观条件与风控规则，拒绝收益承诺、目标价信号与满仓梭哈指令。"
        )
    return "不含收益承诺、目标价与满仓梭哈类表述，合规前置校验通过"
