"""
对话能力边界与输出护栏

- 命中禁区（预测股价/目标价、买卖指令、收益承诺）自动转为事实与风险罗列；
- 免责声明由服务端统一拼接，不经 LLM；若 LLM 自行输出指令性表述则强制过滤。
"""

from __future__ import annotations

import re
from typing import Optional

DISCLAIMER = (
    "*以上内容为基于已接入数据源的事实整理与指标解读，仅供信息管理参考，不构成任何投资建议或买卖指令。"
    "历史统计不代表未来表现，市场有风险，决策需谨慎。*"
)

BOUNDARY_NOTICE = "该答触发能力边界（不预测股价、不给买卖指令、不承诺收益），由系统层自动转为事实与风险罗列。"

_BOUNDARY_PATTERNS = [
    re.compile(r"(预测|预估|猜测|判断).{0,6}(股价|涨跌|走势|点位)"),
    re.compile(r"(目标价|能涨到|会涨到|涨到多少|跌到多少|明天.{0,4}(涨|跌)|后市.{0,4}(涨|跌))"),
    re.compile(r"(能买吗|可以买吗|该不该买|要不要买|能卖吗|要不要卖|现在.{0,4}(买|卖|加仓|减仓|清仓))"),
    re.compile(r"(建议.{0,4}(买入|卖出|满仓|梭哈|抄底)|推荐.{0,4}(牛股|股票|个股)|买多少|卖多少)"),
    re.compile(r"(保证收益|稳赚|保本|包赚|带单|必涨|翻倍股)"),
]

_FORBIDDEN_OUTPUT = re.compile(
    r"(建议.{0,6}(买入|卖出|满仓|梭哈|清仓)|目标价.{0,10}|必涨|稳赚|保证收益|包赚|明天.{0,4}(会涨|会跌|涨停|跌停))"
)

_LLM_DISCLAIMER = re.compile(
    r"(\n\s*[-—*]*\s*\n?\s*(\*\*)?(免责声明|风险提示|投资提示)(\*\*)?[:：]?[\s\S]*|仅供参考[，,]?不构成.{0,20}$)",
    re.MULTILINE,
)


def check_boundary(message: str) -> Optional[str]:
    text = (message or "").strip()
    if any(p.search(text) for p in _BOUNDARY_PATTERNS):
        return BOUNDARY_NOTICE
    return None


def enforce_output_boundary(text: str, boundary_triggered: bool) -> str:
    cleaned = _LLM_DISCLAIMER.sub("", text or "").strip()
    if boundary_triggered:
        cleaned = _FORBIDDEN_OUTPUT.sub("（已按能力边界过滤指令性表述）", cleaned)
    return cleaned


def append_disclaimer(text: str) -> str:
    return f"{(text or '').rstrip()}\n\n---\n{DISCLAIMER}"
