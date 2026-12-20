"""
统一对话六步链路 Pipeline

1 意图识别 → 2 依赖校验(424) → 3 路由取数 → 4 强制打标 → 5 生成回答 → 6 服务端拼接免责声明
全程留痕并通过 /ws/chat 推送 chat.chain / chat.chunk / chat.done。
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.core.database import get_mongo_db
from app.core.v1_response import data_unavailable, not_found
from app.models.chat import ChatCitation, ChatReply, ChatRequest
from app.services.chat.chat_ws_hub import chat_ws_hub
from app.services.chat.guardrails import append_disclaimer, check_boundary, enforce_output_boundary
from app.services.dashboard.market_service import MARKET_NAMES, get_market_overview
from app.services.dashboard.sector_service import get_sector_performance
from app.services.dashboard.sentiment_engine import get_market_sentiment
from app.services.dashboard.snapshot import load_market_quotes
from app.services.llm.client import chat_completion_stream, resolve_llm_config
from app.services.market_data.daily_bars import compute_watch_indicators, fetch_daily_bars
from app.services.market_data.fundamentals_service import get_fundamentals
from app.services.market_data.quote_service import get_stock_quote_detail
from app.services.market_data.search_service import search_stocks
from app.services.market_data.symbol_utils import normalize_stock_code, parse_datetime
from app.services.reports.status_service import get_stock_reports_status
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

CHAT_SESSIONS_COLLECTION = "chat_sessions"

_CODE_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])((?i:SH|SZ|BJ|HK|US)[.\-_]?\d{5,6}|\d{6}\.(?:SH|SZ|BJ|SS)|\d{5}\.HK|\d{6}|\^[A-Z]{2,6}|[A-Z]{2,5}(?:\.[A-Z])?)(?![A-Za-z0-9])"
)

_NON_TICKER_WORDS = {
    "MA", "EMA", "MACD", "RSI", "BOLL", "KDJ", "ATR", "PE", "PB", "PS", "ROE", "ROA", "EPS", "BPS",
    "ETF", "AI", "GDP", "CPI", "VIX", "SOXX", "US", "HK", "SH", "SZ", "BJ", "CN", "API", "LLM",
}

_MARKET_KEYWORDS = {
    "us": ("美股", "纳指", "纳斯达克", "标普", "道指", "道琼斯", "中概", "金龙", "vix"),
    "hk": ("港股", "恒生", "恒指", "国企指数"),
    "cn": ("a股", "沪深", "上证", "深证", "创业板", "大a"),
}

_INTENT_LABELS = {
    "stock_qa": "个股事实查询",
    "market_qa": "市场/板块解读",
    "alert_create": "对话式建预警",
    "general_qa": "通用问答",
}

_EXPERT_PERSONAS = {
    "watch_trader": "你是「盯盘助手」，只讲变化不讲废话，聚焦价格、量能与预警条件。",
    "researcher": "你是「复盘研究助理」，聚焦财报质量、行业格局与事实核查。",
    "portfolio_doctor": "你是「持仓诊断专家」，聚焦集中度、回撤与风险敞口。",
    "macro_strategist": "你是「宏观策略分析师」，聚焦市场广度、情绪与跨市场联动。",
}


async def _detect_stock(message: str) -> Optional[str]:
    """从消息中识别股票代码或简称"""
    match = _CODE_PATTERN.search(message)
    if match:
        token = match.group(1).upper()
        if token not in _NON_TICKER_WORDS:
            try:
                return normalize_stock_code(token).full_code
            except ValueError:
                pass

    # 中文简称匹配（取前 12 个汉字片段检索）
    chinese_parts = re.findall(r"[\u4e00-\u9fff]{2,8}", message)
    stop_words = {"今天", "明天", "现在", "最近", "市场", "大盘", "股价", "涨跌", "帮我", "一下", "什么", "怎么", "如何", "能不能", "要不要", "提醒", "如果", "缩量", "新高", "新低"}
    for part in chinese_parts:
        if part in stop_words or len(part) < 2:
            continue
        for size in (4, 3, 2):
            if len(part) < size:
                continue
            candidate = part[:size]
            if candidate in stop_words:
                continue
            try:
                res = await search_stocks(candidate, limit=1)
                if res.results:
                    return res.results[0].code
            except Exception:
                continue
    return None


def _detect_market(message: str) -> Optional[str]:
    lowered = message.lower()
    for market, words in _MARKET_KEYWORDS.items():
        if any(w in lowered for w in words):
            return market
    return None


async def _record_step(user_id: str, session_id: str, chain: List[str], step: str, detail: str) -> None:
    chain.append(f"{len(chain) + 1} {step} · {detail}")
    await chat_ws_hub.emit(user_id, session_id, "chat.chain", {"step": step, "detail": detail})


async def _emit_text_chunks(user_id: str, session_id: str, text: str, start_seq: int = 1, chunk_size: int = 24) -> int:
    seq_no = start_seq
    for i in range(0, len(text), chunk_size):
        delta = text[i : i + chunk_size]
        await chat_ws_hub.emit(user_id, session_id, "chat.chunk", {"delta": delta, "seq_no": seq_no})
        seq_no += 1
    return seq_no


async def _load_history(user_id: str, session_id: str) -> List[Dict[str, str]]:
    db = get_mongo_db()
    doc = await db[CHAT_SESSIONS_COLLECTION].find_one({"session_id": session_id})
    if not doc:
        return []
    if str(doc.get("user_id")) != str(user_id):
        raise not_found("会话不存在")
    history = []
    for m in (doc.get("messages") or [])[-6:]:
        if m.get("role") in {"user", "assistant"} and m.get("content"):
            history.append({"role": m["role"], "content": str(m["content"])})
    return history


async def _save_session(
    user_id: str,
    session_id: str,
    payload: ChatRequest,
    chain: List[str],
    answer: str,
) -> None:
    db = get_mongo_db()
    now = now_tz()
    await db[CHAT_SESSIONS_COLLECTION].update_one(
        {"session_id": session_id},
        {
            "$set": {
                "user_id": user_id,
                "expert_id": payload.expert_id,
                "context": payload.context,
                "last_chain": chain,
                "updated_at": now,
            },
            "$push": {
                "messages": {
                    "$each": [
                        {"role": "user", "content": payload.message, "created_at": now},
                        {"role": "assistant", "content": answer, "created_at": now},
                    ]
                }
            },
            "$setOnInsert": {"created_at": now},
        },
        upsert=True,
    )


def _build_offline_stock_answer(quote, dist_ma20: Optional[str], boll_pos: Optional[str], reports_status, fundamentals=None) -> str:
    pe_text = f"{quote.pe_ttm:.2f}" if quote.pe_ttm is not None else "暂无"
    pb_text = f"{quote.pb:.2f}" if quote.pb is not None else "暂无"
    lines = [
        f"**{quote.name}（{quote.code}）行情事实摘要**（数据时点：{quote.data_time}）",
        "",
        f"- 最新价 **{quote.price}**，涨跌 **{quote.change_pct * 100:+.2f}%**；市盈率 TTM {pe_text}，市净率 {pb_text}，总市值 {quote.market_cap or '暂无'}。",
    ]
    if quote.week52_range:
        lines.append(f"- 近 52 周价格区间：{quote.week52_range}。")
    if dist_ma20 or boll_pos:
        lines.append(f"- 技术位置：距 MA20 偏离 {dist_ma20 or '暂无'}，布林位置 {boll_pos or '暂无'}。")
    if fundamentals and fundamentals.rows:
        fin_parts = []
        for row in fundamentals.rows:
            if row.values and row.values[-1] is not None:
                fin_parts.append(f"{row.indicator} {row.values[-1]}{row.unit}")
        if fin_parts:
            period_label = fundamentals.periods[-1] if fundamentals.periods else "最新期"
            lines.append(f"- 财务事实（{period_label}）：" + "；".join(fin_parts[:4]) + "。")
    lines.append(f"- 平台报告：已生成 {reports_status.generated}/{reports_status.total} 份（完整报告 + 九大专项）。")
    return "\n".join(lines)


def _build_offline_market_answer(market: str, overview, sentiment, sectors) -> str:
    lines = [
        f"**{MARKET_NAMES.get(market, market)}市场事实摘要**（数据时点：{overview.data_time}）",
        "",
        f"- 市场广度：上涨 **{overview.advance_count}** 家，下跌 **{overview.decline_count}** 家，平盘 {overview.flat_count} 家。",
    ]
    if overview.indices:
        idx_text = "；".join(f"{i.name} {i.value}（{i.change_pct * 100:+.2f}%）" for i in overview.indices[:4])
        lines.append(f"- 主要指数：{idx_text}。")
    if sentiment:
        lines.append(f"- 六维情绪雷达：**{sentiment.composite} 分（{sentiment.label}）**。")
    if sectors and sectors.sectors:
        lines.append(f"- 板块强弱：领涨 {sectors.strongest or '暂无'}；领跌 {sectors.weakest or '暂无'}。")
    return "\n".join(lines)


async def run_chat_pipeline(user_id: str, payload: ChatRequest) -> ChatReply:
    session_id = (payload.session_id or "").strip() or f"s_{uuid.uuid4().hex[:10]}"
    history = await _load_history(user_id, session_id)
    chain: List[str] = []
    boundary_notice = check_boundary(payload.message)

    # Step 1: 意图识别
    stock_code = await _detect_stock(payload.message)
    market = _detect_market(payload.message) or "cn"
    if payload.context == "alert_create" or any(k in payload.message for k in ("提醒我", "预警", "叫我")):
        intent = "alert_create"
    elif stock_code:
        intent = "stock_qa"
    elif market and any(w in payload.message.lower() for w in sum(_MARKET_KEYWORDS.values(), ())):
        intent = "market_qa"
    else:
        intent = "general_qa"
    skill_name = {"stock_qa": "个股速读", "market_qa": "情绪解读", "alert_create": "智能预警", "general_qa": "研究助手"}[intent]
    await _record_step(user_id, session_id, chain, "意图识别", f"{_INTENT_LABELS[intent]} → 匹配「{skill_name}」")

    # Step 2: 依赖校验（缺数据抛 424，禁止编造）
    facts: Dict[str, Any] = {}
    citations: List[ChatCitation] = []
    quote = None
    fundamentals = None
    dist_ma20 = boll_pos = None
    reports_status = None
    overview = sentiment = sectors = None

    if intent in {"stock_qa", "alert_create"} and stock_code:
        try:
            norm = normalize_stock_code(stock_code)
        except ValueError as exc:
            raise data_unavailable(f"无法识别股票代码 {stock_code}。") from exc
        try:
            quote = await get_stock_quote_detail(norm.full_code, user_id)
        except Exception as exc:
            await _record_step(user_id, session_id, chain, "依赖校验", f"{norm.full_code} 行情缺失 → 拒答")
            raise data_unavailable(f"{norm.full_code} 行情数据暂缺，取不到数据时不回答。") from exc
        await _record_step(user_id, session_id, chain, "依赖校验", f"需要行情数据 → {norm.full_code} 已命中 ✓")
    elif intent == "market_qa":
        quotes = await load_market_quotes(market)
        if not quotes:
            await _record_step(user_id, session_id, chain, "依赖校验", f"{MARKET_NAMES.get(market)} 行情缺失 → 拒答")
            raise data_unavailable(f"{MARKET_NAMES.get(market)} 行情数据暂缺，取不到数据时不回答。")
        await _record_step(user_id, session_id, chain, "依赖校验", f"需要{MARKET_NAMES.get(market)}行情 → 本地行情库已启用 ✓")
    else:
        await _record_step(user_id, session_id, chain, "依赖校验", "通用对话无需强制行情依赖 ✓")

    # Step 3: 路由取数
    if quote is not None:
        norm = normalize_stock_code(quote.code)
        bars_map = await fetch_daily_bars([norm.full_code], limit=30)
        dist_ma20, boll_pos = compute_watch_indicators(quote.price, bars_map.get(norm.full_code))
        reports_status = await get_stock_reports_status(norm.full_code, user_id)
        try:
            fundamentals = await get_fundamentals(norm.full_code, user_id)
        except Exception:
            fundamentals = None
        facts = {
            "code": quote.code,
            "name": quote.name,
            "price": quote.price,
            "change_pct": f"{quote.change_pct * 100:+.2f}%",
            "pe_ttm": quote.pe_ttm,
            "pb": quote.pb,
            "market_cap": quote.market_cap,
            "week52_range": quote.week52_range,
            "dist_ma20": dist_ma20,
            "boll_position": boll_pos,
            "reports_generated": f"{reports_status.generated}/{reports_status.total}",
        }
        if fundamentals and fundamentals.rows:
            facts["fundamentals_periods"] = fundamentals.periods
            facts["fundamentals_sample"] = [
                {"indicator": r.indicator, "unit": r.unit, "values": r.values}
                for r in fundamentals.rows[:6]
            ]
        dt_short = (parse_datetime(quote.data_time) or now_tz()).strftime("%Y-%m-%d %H:%M")
        citations.append(
            ChatCitation(
                label=f"数据来源：本地行情库 {dt_short}" + ("（数据可能延迟）" if False else ""),
                connector="ashare_mcp",
                data_time=quote.data_time,
                degraded=False,
            )
        )
        await _record_step(user_id, session_id, chain, "路由取数", f"已获取 {quote.name} 行情、估值与技术指标")
    elif intent == "market_qa":
        overview = await get_market_overview(market, user_id)
        try:
            sentiment = await get_market_sentiment(market, user_id)
        except Exception:
            sentiment = None
        sectors = await get_sector_performance(market, user_id)
        facts = {
            "market": MARKET_NAMES.get(market, market),
            "advance_count": overview.advance_count,
            "decline_count": overview.decline_count,
            "flat_count": overview.flat_count,
            "total_amount": overview.total_amount,
            "indices": [i.model_dump() for i in overview.indices],
            "sentiment": (
                {
                    "composite": sentiment.composite,
                    "label": sentiment.label,
                    "dimensions": sentiment.dimensions.model_dump(by_alias=True),
                }
                if sentiment
                else None
            ),
            "strongest_sector": sectors.strongest,
            "weakest_sector": sectors.weakest,
        }
        citations.append(
            ChatCitation(
                label=f"数据来源：本地行情库 {MARKET_NAMES.get(market)} 全市场快照",
                connector="ashare_mcp",
                data_time=overview.data_time,
                degraded=False,
            )
        )
        await _record_step(user_id, session_id, chain, "路由取数", f"已获取市场广度、板块与六维情绪")
    else:
        await _record_step(user_id, session_id, chain, "路由取数", "无额外行情查询")

    # Step 4: 强制打标
    await _record_step(user_id, session_id, chain, "强制打标", f"已绑定 {len(citations)} 个数据来源与数据时点")

    # Step 5: 生成回答（流式推送 /ws/chat）
    system_prompt = (
        "你是智能股票分析平台的助手。只能基于下方「事实数据 JSON」中的真实数字回答，禁止编造未提供的数字。\n"
        "严禁预测股价/目标价、给出买卖指令或承诺收益；若用户问及买卖或涨跌预测，仅罗列支持因素与风险因素。\n"
        "若需设置预警，请说明可配置的条件参数（如 MA20 ±1.5%），并提示用户前往「预警中心」确认后创建，不要声称已静默创建。\n"
        "不要自行输出免责声明（由服务端统一拼接）。"
    )
    if payload.expert_id:
        from app.services.experts.registry import get_expert_persona

        persona = get_expert_persona(payload.expert_id) or _EXPERT_PERSONAS.get(
            payload.expert_id, f"你是平台专家 {payload.expert_id}，保持专业、客观、可溯源。"
        )
        system_prompt = f"{persona}\n{system_prompt}"
    if boundary_notice:
        system_prompt += "\n【重要】用户本次提问触及能力边界，请仅做事实与多空风险罗列，明确说明无法提供股价预测或买卖指令。"

    user_content = f"事实数据 JSON：\n{json.dumps(facts, ensure_ascii=False, default=str)}\n\n用户问题：{payload.message}"
    messages = [{"role": "system", "content": system_prompt}, *history, {"role": "user", "content": user_content}]

    answer = ""
    chunk_seq = 1
    llm_cfg = await resolve_llm_config()
    if llm_cfg is not None:
        try:
            async for delta in chat_completion_stream(messages, temperature=0.3, max_tokens=1200):
                answer += delta
                await chat_ws_hub.emit(user_id, session_id, "chat.chunk", {"delta": delta, "seq_no": chunk_seq})
                chunk_seq += 1
        except Exception as exc:
            logger.warning("对话 LLM 流式生成失败，降级为事实摘要: %s", exc)
            answer = ""

    if not answer.strip():
        if quote is not None:
            answer = _build_offline_stock_answer(quote, dist_ma20, boll_pos, reports_status, fundamentals)
        elif overview is not None:
            answer = _build_offline_market_answer(market, overview, sentiment, sectors)
        else:
            answer = "当前未配置可用的大模型，且该问题未关联可查询的行情/财务事实数据，暂时无法作答。请配置模型或尝试询问具体股票/市场。"
        # 离线/降级摘要同样按流式帧推送，保证 /ws/chat 订阅端体验一致
        chunk_seq = await _emit_text_chunks(user_id, session_id, answer, start_seq=chunk_seq)

    if intent == "alert_create":
        answer += "\n\n> 如需创建预警，可在「预警中心」输入条件（例如「接近 MA20 ±1.5% 时提醒我」），经你确认后生效。"
    if boundary_notice:
        answer = f"> **能力边界提示**：{boundary_notice}\n\n" + answer

    await _record_step(
        user_id,
        session_id,
        chain,
        "生成回答",
        "已生成回答" + ("（禁区自动转事实罗列）" if boundary_notice else ""),
    )

    # Step 6: 服务端输出拼接
    answer = enforce_output_boundary(answer, bool(boundary_notice))
    answer = append_disclaimer(answer)
    await _save_session(user_id, session_id, payload, chain, answer)
    await _record_step(user_id, session_id, chain, "输出拼接", "服务端已拼接免责声明并写入审计留痕")

    await chat_ws_hub.emit(
        user_id,
        session_id,
        "chat.done",
        {
            "citations": [c.model_dump() for c in citations],
            "boundary_notice": boundary_notice,
        },
    )

    return ChatReply(
        session_id=session_id,
        answer_markdown=answer,
        citations=citations,
        chain=chain,
        boundary_notice=boundary_notice,
    )
