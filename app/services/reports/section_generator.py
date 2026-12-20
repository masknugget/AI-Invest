"""
九宫格单项专项生成服务（01–09，600–1000 字）

- 数据面：经 Phase 1/2 行情、财务、日线服务取真实数据，缺失行情抛 424；
- 智能面：统一 LLM 客户端定向生成，财务数字使用 {{fact:xxx}} 标签绑定溯源后由后端渲染；
- 产物落 v1_reports 集合（report_id = rep_sec_{section_id}_{symbol}），并失效旧白话缓存。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.core.database import get_mongo_db
from app.models.report import ReportResponse
from app.services.llm.client import chat_completion
from app.services.market_data.daily_bars import compute_ma_boll, fetch_daily_bars, to_float
from app.services.market_data.fundamentals_service import get_fundamentals
from app.services.market_data.quote_service import get_stock_quote_detail
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.reports.constants import SECTION_MAP, extract_section_markdown
from app.services.reports.plain_rewriter import invalidate_plain_cache, render_fact_tags
from app.services.reports.status_service import filter_owned_reports
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

V1_REPORTS_COLLECTION = "v1_reports"

# 常用财务指标列名 -> 标签前缀
_INDICATOR_SLUGS = {
    "ROE": "roe",
    "毛利率": "gross_margin",
    "净利率": "net_margin",
    "EPS": "eps",
    "BPS": "bps",
    "资产负债率": "debt_ratio",
    "营收增速": "revenue_yoy",
    "净利润增速": "profit_yoy",
    "经营现金流": "ocf",
}


def _slugify_indicator(name: str) -> str:
    for cn, slug in _INDICATOR_SLUGS.items():
        if cn.lower() in name.lower():
            return slug
    return "ind"


def _build_facts(fundamentals: Optional[Any]) -> Dict[str, Any]:
    """从 /fundamentals 逐期表构造 fact 标签字典（如 roe_2024 -> 34.2%）"""
    facts: Dict[str, Any] = {}
    if not fundamentals:
        return facts
    periods = list(fundamentals.periods or [])
    for row in fundamentals.rows or []:
        slug = _slugify_indicator(row.indicator)
        unit = row.unit or ""
        for idx, period in enumerate(periods):
            if idx < len(row.values) and row.values[idx] is not None:
                year = str(period).replace("E", "")
                facts[f"{slug}_{year}"] = f"{row.values[idx]}{unit}"
    return facts


async def _load_reference_context(
    user_id: str,
    section_id: str,
    norm,
    quote,
    fundamentals,
    facts: Dict[str, Any],
) -> str:
    parts: List[str] = [
        f"股票：{quote.name}（{norm.full_code}）",
        f"最新价：{quote.price}，涨跌幅：{quote.change_pct * 100:+.2f}%",
        f"市盈率 TTM：{quote.pe_ttm}，市净率：{quote.pb}，总市值：{quote.market_cap}",
        f"52 周区间：{quote.week52_range}",
    ]

    bars_map = await fetch_daily_bars([norm.full_code], limit=60)
    df = bars_map.get(norm.full_code)
    if df is not None and not df.empty:
        ma20, mid, upper, lower = compute_ma_boll(df, quote.price)
        if ma20:
            parts.append(f"技术面：MA20={ma20:.2f}，BOLL 上/中/下轨={upper:.2f}/{mid:.2f}/{lower:.2f}，近 20 日收盘区间 {df['close'].tail(20).min():.2f}–{df['close'].tail(20).max():.2f}")

    if fundamentals and fundamentals.rows:
        parts.append(f"财务数据源：{fundamentals.source}（{', '.join(fundamentals.periods)}）")
        for row in fundamentals.rows[:12]:
            slug = _slugify_indicator(row.indicator)
            vals = []
            for idx, p in enumerate(fundamentals.periods):
                if idx < len(row.values) and row.values[idx] is not None:
                    tag = f"{slug}_{str(p).replace('E', '')}"
                    facts[tag] = f"{row.values[idx]}{row.unit or ''}"
                    vals.append(f"{p}: {{{{fact:{tag}}}}}")
            if vals:
                parts.append(f"- {row.indicator}：" + "，".join(vals))

    # 参考已有旧版报告同专项内容（若存在）
    db = get_mongo_db()
    candidates = [norm.symbol, norm.full_code, norm.full_code.replace(".SH", ".SS")]
    legacy_docs = await (
        db["analysis_reports"]
        .find({"$or": [{"stock_symbol": {"$in": candidates}}, {"code": {"$in": candidates}}]})
        .sort("timestamp", -1)
        .to_list(length=5)
    )
    owned = await filter_owned_reports(db, legacy_docs, user_id)
    for doc in owned:
        ref = extract_section_markdown(doc.get("reports") or {}, section_id)
        if ref:
            parts.append(f"已有研究底稿参考（可提炼但不得照搬过期数字）：\n{ref[:2000]}")
            break
    return "\n".join(parts)

_SECTION_GUIDANCE: Dict[str, str] = {
    "01": "聚焦盈利能力（ROE/毛利率/净利率）、成长性、现金流与资产质量，解释数字背后的经营含义。",
    "02": "梳理公司主营业务、收入构成、核心产品与客户结构，说明公司在产业链中的位置。",
    "03": "拆解商业模式：如何赚钱、成本结构、规模效应、护城河与可持续性。",
    "04": "分析所处行业景气度、竞争格局、主要对手与上下游议价能力。",
    "05": "结合最新价、均线（MA20）、布林带与近 20 日波动区间，客观描述趋势、支撑与压力位（不预测涨跌）。",
    "06": "结合近期公告/新闻与舆情面，梳理潜在催化与负面扰动（无新闻数据时如实说明）。",
    "07": "结合 PE TTM、PB、总市值与 52 周价格区间，讨论当前估值水平与历史/同行对比（缺同行数据时如实说明）。",
    "08": "系统梳理财务、经营、行业、估值与流动性风险，区分已发生事实与潜在风险。",
    "09": "汇总基本面、技术面、估值与风险要点，形成平衡的多空对照清单与后续观察指标。",
}


async def generate_section(user_id: str, code: str, section_id: str, task_id: Optional[str] = None) -> str:
    if section_id not in SECTION_MAP:
        from app.core.v1_response import bad_request

        raise bad_request(f"无效的专项 ID: {section_id}")

    norm = normalize_stock_code(code)
    quote = await get_stock_quote_detail(norm.full_code, user_id)  # 无行情抛 424

    fundamentals = None
    try:
        fundamentals = await get_fundamentals(norm.full_code, user_id)
    except Exception:
        fundamentals = None

    facts: Dict[str, Any] = _build_facts(fundamentals)
    context = await _load_reference_context(user_id, section_id, norm, quote, fundamentals, facts)
    spec = SECTION_MAP[section_id]

    system_prompt = (
        f"你是证券研究分析师，负责撰写「{section_id} {spec['name']}」专项报告（600–1000 字）。\n"
        f"写作重点：{_SECTION_GUIDANCE.get(section_id, '')}\n"
        "硬性约束：\n"
        "1. 只能使用下方提供的真实数据，取不到的数据明确写「暂无数据」，严禁用记忆补数字；\n"
        "2. 引用财务表格中的数字时，必须写成 {{fact:标签}} 形式（如 {{fact:roe_2024}}），由系统回填真实值；\n"
        "3. 首行输出一句话核心结论（不超过 50 字），正文分 2–4 个小节；\n"
        "4. 不预测目标价、不给买卖指令、不承诺收益，不自行添加免责声明。"
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"请基于以下数据撰写「{spec['name']}」专项：\n\n{context}"},
    ]

    raw_markdown = await chat_completion(messages, temperature=0.3, max_tokens=2200)
    body_markdown = render_fact_tags(raw_markdown, facts)
    lines = [ln.strip().lstrip("#").strip() for ln in body_markdown.splitlines() if ln.strip()]
    conclusion = lines[0][:60] if lines else f"{quote.name} {spec['name']}专项"

    report_id = f"rep_sec_{section_id}_{norm.symbol}"
    data_sources = [f"本地行情库 · {quote.data_time[:10]}"]
    traceable = False
    if fundamentals:
        data_sources.append(f"{fundamentals.source} · {fundamentals.data_time}")
        traceable = True

    db = get_mongo_db()
    now = now_tz()
    await db[V1_REPORTS_COLLECTION].update_one(
        {"user_id": user_id, "report_id": report_id},
        {
            "$set": {
                "code": norm.full_code,
                "symbol": norm.symbol,
                "section_id": section_id,
                "status": "已生成",
                "conclusion": conclusion,
                "body_markdown": body_markdown,
                "facts": facts,
                "word_count": len(body_markdown),
                "data_sources": data_sources,
                "traceable": traceable,
                "generated_at": now,
                "task_id": task_id,
                "updated_at": now,
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )
    await invalidate_plain_cache(report_id)
    return report_id
