"""
九大专项与完整报告的统一定义及旧版 analysis_reports 字段映射
"""

from __future__ import annotations

from typing import Any, Dict, List

TOTAL_SECTIONS = 10  # 完整报告 + 九大专项

# 九大专项定义：id、名称、在旧版 analysis_reports.reports 中的候选字段（按优先级拼接）
SECTION_DEFINITIONS: List[Dict[str, Any]] = [
    {"id": "01", "name": "财务分析", "keys": ["fundamentals_report", "financial_analysis"]},
    {"id": "02", "name": "公司概况", "keys": ["company_overview"]},
    {"id": "03", "name": "商业模式", "keys": ["business_model"]},
    {"id": "04", "name": "行业与竞争", "keys": ["industry_analysis", "market_analysis"]},
    {"id": "05", "name": "技术面分析", "keys": ["market_report", "technical_analysis"]},
    {"id": "06", "name": "新闻与舆情", "keys": ["news_report", "sentiment_report"]},
    {"id": "07", "name": "估值分析", "keys": ["valuation_analysis"]},
    {
        "id": "08",
        "name": "风险分析",
        "keys": ["risk_management_decision", "risk_analysis", "risky_analyst", "safe_analyst", "neutral_analyst"],
    },
    {
        "id": "09",
        "name": "综合结论",
        "keys": ["final_trade_decision", "investment_plan", "trader_investment_plan", "research_team_decision", "investment_recommendation"],
    },
]

SECTION_MAP: Dict[str, Dict[str, Any]] = {item["id"]: item for item in SECTION_DEFINITIONS}

# 完整报告正文拼装顺序
FULL_REPORT_ORDER: List[tuple] = [
    ("fundamentals_report", "财务分析"),
    ("financial_analysis", "财务分析"),
    ("company_overview", "公司概况"),
    ("business_model", "商业模式"),
    ("industry_analysis", "行业与竞争"),
    ("market_report", "技术面与市场分析"),
    ("technical_analysis", "技术面与市场分析"),
    ("news_report", "新闻动态"),
    ("sentiment_report", "市场情绪"),
    ("valuation_analysis", "估值分析"),
    ("bull_researcher", "多头研究观点"),
    ("bear_researcher", "空头研究观点"),
    ("research_team_decision", "研究团队决议"),
    ("investment_plan", "投资计划"),
    ("trader_investment_plan", "交易员执行计划"),
    ("risk_management_decision", "风险管理决议"),
    ("final_trade_decision", "最终交易决策"),
    ("investment_recommendation", "综合建议"),
]


def extract_section_markdown(reports: Dict[str, Any], section_id: str) -> str:
    """从旧版 reports 字典中提取指定专项正文（自动去重）"""
    spec = SECTION_MAP.get(section_id)
    if not spec or not isinstance(reports, dict):
        return ""
    parts: List[str] = []
    seen = set()
    for key in spec["keys"]:
        val = reports.get(key)
        if isinstance(val, str) and val.strip() and val.strip() not in seen:
            seen.add(val.strip())
            parts.append(val.strip())
    return "\n\n".join(parts)


def build_full_markdown(doc: Dict[str, Any]) -> str:
    """将旧版 analysis_reports 文档拼装为完整 Markdown 报告"""
    stock_name = doc.get("stock_name") or doc.get("stock_symbol") or ""
    stock_symbol = doc.get("stock_symbol") or ""
    analysis_date = doc.get("analysis_date") or ""
    parts: List[str] = [f"# {stock_name}（{stock_symbol}）智能分析报告", ""]
    if analysis_date:
        parts.extend([f"**分析日期**：{analysis_date}", ""])

    summary = doc.get("summary")
    if isinstance(summary, str) and summary.strip():
        parts.extend(["## 执行摘要", "", summary.strip(), ""])

    reports = doc.get("reports") or {}
    used_keys = set()
    used_titles = set()
    for key, title in FULL_REPORT_ORDER:
        val = reports.get(key)
        if isinstance(val, str) and val.strip():
            used_keys.add(key)
            if title in used_titles and len(val.strip()) < 200:
                continue
            used_titles.add(title)
            parts.extend([f"## {title}", "", val.strip(), ""])

    # 追加未在预定义顺序中的扩展字段
    for key, val in reports.items():
        if key not in used_keys and isinstance(val, str) and val.strip():
            parts.extend([f"## {key}", "", val.strip(), ""])

    recommendation = doc.get("recommendation")
    if isinstance(recommendation, str) and recommendation.strip():
        parts.extend(["## 综合结论", "", recommendation.strip(), ""])

    parts.extend(["---", "*本报告由 AI 多智能体生成，仅供研究参考，不构成投资建议。*"])
    return "\n".join(parts)
