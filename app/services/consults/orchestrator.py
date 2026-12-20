"""
团队会诊编排器（团长拆题路由 → 成员上下文隔离并行作答 → 虚假共识闸门 → 分歧强制呈现）

全流程落 consult_records 集合，并通过 /ws/consults 分阶段直播。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Dict, List

from app.core.database import get_mongo_db
from app.core.v1_response import not_found
from app.models.consult import Consult, ConsultCreateRequest
from app.services.consults.consult_ws_hub import consult_ws_hub
from app.services.consults.gatekeeper import enforce_gate
from app.services.consults.repository import CONSULT_RECORDS_COLLECTION, to_consult
from app.services.dashboard.sector_service import get_sector_performance
from app.services.dashboard.sentiment_engine import get_market_sentiment
from app.services.experts.registry import EXPERT_MAP, EXPERT_NAME_MAP, PERSONA_BOTTOM_LINE, get_expert_persona
from app.services.llm.client import chat_completion, resolve_llm_config
from app.services.market_data.daily_bars import fetch_daily_bars
from app.services.market_data.quote_service import get_stock_quote_detail
from app.services.market_data.search_service import search_stocks
from app.services.skills.audit_service import record_skill_call
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)


def _resolve_team(team_id: str) -> Dict[str, Any]:
    spec = EXPERT_MAP.get(team_id) or EXPERT_NAME_MAP.get(team_id)
    if spec is None or not spec.get("team"):
        raise not_found(f"会诊团 {team_id} 不存在")
    return spec


async def create_consult(user_id: str, payload: ConsultCreateRequest) -> Consult:
    team = _resolve_team(payload.team_id)
    db = get_mongo_db()
    consult_id = f"c_{uuid.uuid4().hex[:8]}"
    now = now_tz()
    doc = {
        "consult_id": consult_id,
        "user_id": user_id,
        "team_id": team["name"],
        "question": payload.question.strip(),
        "holdings": list(payload.holdings or []),
        "status": "进行中",
        "elapsed": "0.0s",
        "routing": [],
        "answers": [],
        "summary": None,
        "progress": "0/3",
        "created_at": now,
        "updated_at": now,
    }
    await db[CONSULT_RECORDS_COLLECTION].insert_one(doc)
    asyncio.create_task(run_consult(consult_id))
    return to_consult(doc)


def route_question(question: str, holdings: List[str]) -> List[Dict[str, str]]:
    holding_text = "、".join(holdings) if holdings else "未指定持仓"
    return [
        {"sub_question": f"当前市场情绪、量能与价格结构处于什么状态？（问题：{question[:40]}）", "assignee": "watch_trader"},
        {"sub_question": f"相关板块与标的基本面事实是否发生变化？（关注标的：{holding_text}）", "assignee": "review_researcher"},
        {"sub_question": f"面对「{question[:30]}」的想法，主要下行风险、回撤敞口与纪律约束是什么？", "assignee": "risk_guardian"},
    ]


async def _gather_member_facts(member_id: str, user_id: str, holdings: List[str]) -> Dict[str, Any]:
    facts: Dict[str, Any] = {}
    if member_id == "watch_trader":
        try:
            sent = await get_market_sentiment("cn", user_id)
            facts["sentiment"] = {"composite": sent.composite, "label": sent.label, "dimensions": sent.dimensions.model_dump(by_alias=True)}
            facts["data_time"] = sent.data_time
        except Exception as exc:
            facts["sentiment_error"] = str(exc)
    elif member_id == "review_researcher":
        try:
            sec = await get_sector_performance("cn", user_id)
            facts["strongest_sector"] = sec.strongest
            facts["weakest_sector"] = sec.weakest
        except Exception as exc:
            facts["sector_error"] = str(exc)
    elif member_id == "risk_guardian":
        facts["risk_rules"] = {"single_day_circuit_breaker": "-4%", "max_drawdown_redline": "-5%", "position_discipline": "单标的不超过 30%"}

    holding_quotes = []
    for h in holdings[:5]:
        code = h
        if not any(ch.isdigit() for ch in h):
            try:
                sr = await search_stocks(h, limit=1)
                if sr.results:
                    code = sr.results[0].code
            except Exception:
                continue
        try:
            q = await get_stock_quote_detail(code, user_id)
            bars = await fetch_daily_bars([q.code], limit=20)
            df = bars.get(q.code)
            ret20 = (float(df.iloc[-1]["close"]) / float(df.iloc[0]["close"]) - 1) * 100 if df is not None and len(df) >= 2 else None
            holding_quotes.append({"code": q.code, "name": q.name, "price": q.price, "change_pct": round(q.change_pct * 100, 2), "ret_20d_pct": round(ret20, 2) if ret20 is not None else None})
        except Exception:
            holding_quotes.append({"query": h, "status": "行情暂缺"})
    if holding_quotes:
        facts["holdings"] = holding_quotes
    return facts


def _offline_member_answer(member_id: str, member_name: str, sub_q: str, facts: Dict[str, Any], llm_draft_hint: bool = False) -> Dict[str, str]:
    if member_id == "watch_trader":
        sent = facts.get("sentiment")
        if sent:
            score = sent["composite"]
            stance = "偏积极" if score >= 65 else ("偏谨慎" if score <= 40 else "中性观察")
            content = f"六维情绪雷达 {score} 分（{sent['label']}），上涨广度 {sent['dimensions'].get('上涨广度')} 分、量能配合 {sent['dimensions'].get('量能配合')} 分。市场未出现全面过热或全面恐慌信号，需观察量能能否持续配合。"
        else:
            stance = "中性观察"
            content = "当前市场情绪数据暂缺，无法确认整体温度，建议先等待行情数据恢复。"
    elif member_id == "review_researcher":
        strong = facts.get("strongest_sector") or "暂无领涨板块数据"
        weak = facts.get("weakest_sector") or "暂无领跌板块数据"
        stance = "偏谨慎"
        content = f"板块层面领涨为 {strong}，领跌为 {weak}。持仓标的基本面需结合最新财报与估值核查，不能仅凭账户短期回血或指数上涨推导个股高估。"
    else:
        stance = "偏谨慎"
        holdings_info = facts.get("holdings") or []
        risk_notes = []
        for h in holdings_info:
            if h.get("ret_20d_pct") is not None and h["ret_20d_pct"] > 15:
                risk_notes.append(f"{h['name']} 近 20 日涨幅 {h['ret_20d_pct']:+.1f}%，短线波动加大")
        extra = "；".join(risk_notes) if risk_notes else "未提供具体高波动持仓明细"
        content = f"从风控纪律看，{extra}。在缺乏明确止损与仓位上限时，不宜因市场情绪回暖而放松单一标的 30% 仓位上限与 -4% 单日熔断纪律。"

    return {"member": member_name, "answers_sub": sub_q, "content": content, "stance": stance, "source": f"本地行情库与指标引擎 · {now_tz().strftime('%Y-%m-%d')}"}


async def _answer_member(member_id: str, sub_q: str, user_id: str, holdings: List[str], use_llm: bool) -> Dict[str, str]:
    spec = EXPERT_MAP[member_id]
    member_name = spec["name"]
    facts = await _gather_member_facts(member_id, user_id, holdings)

    if use_llm:
        try:
            persona = get_expert_persona(member_id) or ""
            raw = await chat_completion(
                [
                    {
                        "role": "system",
                        "content": (
                            f"{persona}\n你正在参与团队会诊，只回答分配给你的子问题，不臆测其他成员观点。\n"
                            '严格输出 JSON：{"stance":"偏积极|偏谨慎|中性观察","content":"120–200 字事实分析"}。'
                        ),
                    },
                    {"role": "user", "content": f"子问题：{sub_q}\n事实数据：{json.dumps(facts, ensure_ascii=False, default=str)}"},
                ],
                temperature=0.3,
                max_tokens=500,
            )
            parsed = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip())
            if parsed.get("content"):
                return {
                    "member": member_name,
                    "answers_sub": sub_q,
                    "content": str(parsed["content"]),
                    "stance": str(parsed.get("stance") or "中性观察"),
                    "source": f"本地行情库与指标引擎 · {now_tz().strftime('%Y-%m-%d')}",
                }
        except Exception as exc:
            logger.debug("成员 %s LLM 作答失败，使用事实模板: %s", member_id, exc)

    return _offline_member_answer(member_id, member_name, sub_q, facts)


async def run_consult(consult_id: str) -> None:
    started = time.monotonic()
    db = get_mongo_db()
    doc = await db[CONSULT_RECORDS_COLLECTION].find_one({"consult_id": consult_id})
    if not doc:
        return
    user_id = str(doc["user_id"])
    question = str(doc["question"])
    holdings = list(doc.get("holdings") or [])
    team = _resolve_team(str(doc["team_id"]))

    try:
        # Stage 1: 团长拆题路由
        routing = route_question(question, holdings)
        await db[CONSULT_RECORDS_COLLECTION].update_one(
            {"consult_id": consult_id}, {"$set": {"routing": routing, "updated_at": now_tz()}}
        )
        await consult_ws_hub.emit(
            user_id,
            consult_id,
            "consult.routed",
            {"sub_questions": [{"n": idx + 1, "q": r["sub_question"], "assignee": EXPERT_MAP[r["assignee"]]["name"]} for idx, r in enumerate(routing)]},
        )

        # Stage 2: 成员上下文隔离并行作答（每个成员仅接收自己的子问题与事实切片）
        use_llm = await resolve_llm_config() is not None
        tasks = [
            asyncio.create_task(_answer_member(r["assignee"], r["sub_question"], user_id, holdings, use_llm))
            for r in routing
        ]
        answers: List[Dict[str, Any]] = []
        for coro in asyncio.as_completed(tasks):
            ans = await coro
            answers.append(ans)
            progress = f"{len(answers)}/{len(tasks)}"
            await db[CONSULT_RECORDS_COLLECTION].update_one(
                {"consult_id": consult_id},
                {"$set": {"answers": answers, "progress": progress, "updated_at": now_tz()}},
            )
            await consult_ws_hub.emit(
                user_id,
                consult_id,
                "consult.answer",
                {
                    "member": ans["member"],
                    "answers_sub": ans["answers_sub"],
                    "stance": ans["stance"],
                    "content": ans["content"],
                    "source": ans["source"],
                    "progress": progress,
                },
            )

        # 按路由顺序排列，保证留痕稳定
        order = {EXPERT_MAP[r["assignee"]]["name"]: idx for idx, r in enumerate(routing)}
        answers.sort(key=lambda a: order.get(a["member"], 99))

        # Stage 3: 团长汇总草稿 → 虚假共识闸门
        draft = ""
        if use_llm:
            try:
                draft = await chat_completion(
                    [
                        {
                            "role": "system",
                            "content": f"你是会诊团团长。综合成员作答给出 200 字汇总，必须如实呈现分歧，禁止虚假共识。{PERSONA_BOTTOM_LINE}",
                        },
                        {"role": "user", "content": f"问题：{question}\n成员作答：{json.dumps(answers, ensure_ascii=False)}"},
                    ],
                    temperature=0.3,
                    max_tokens=600,
                )
            except Exception:
                draft = ""

        final_content, gate_record, div_flag, div_detail = enforce_gate(draft, question, answers)
        if gate_record:
            await consult_ws_hub.emit(user_id, consult_id, "consult.gate", {"action": "rewrite", "reason": gate_record})

        elapsed = f"{time.monotonic() - started:.1f}s"
        summary = {
            "by": "团长汇总",
            "content": final_content,
            "divergence_flag": div_flag,
            "divergence_detail": div_detail,
            "gate_record": gate_record,
        }
        await db[CONSULT_RECORDS_COLLECTION].update_one(
            {"consult_id": consult_id},
            {"$set": {"status": "已完成", "elapsed": elapsed, "summary": summary, "progress": f"{len(answers)}/{len(answers)}", "updated_at": now_tz()}},
        )
        await consult_ws_hub.emit(
            user_id,
            consult_id,
            "consult.summary",
            {"summary": summary, "divergence_flag": div_flag, "divergence_detail": div_detail, "gate_record": gate_record, "elapsed": elapsed},
        )
        await record_skill_call(user_id, user_id, "trading_consult_team", team["name"], "ashare_mcp", now_tz().strftime("%Y-%m-%d"), success=True, latency_ms=int((time.monotonic() - started) * 1000))
    except Exception as exc:
        logger.exception("会诊 %s 执行失败", consult_id)
        await db[CONSULT_RECORDS_COLLECTION].update_one(
            {"consult_id": consult_id},
            {"$set": {"status": "失败", "error": str(exc), "elapsed": f"{time.monotonic() - started:.1f}s", "updated_at": now_tz()}},
        )
