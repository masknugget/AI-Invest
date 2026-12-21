"""
AI 盘后预警复盘服务（收盘自动生成）

数据面（事实，不编造）：
- 四栏：今日触发 / 有效触发 / 失效触发 / 漏触发（alert_triggers 流水 + 自选股异动扫描）
- verdict 自动回判：满 10 个交易日的「观察中」触发按方向感知规则判定有效/失效并回写
  （bull：触发后第 10 个交易日收益 > 0 有效；bear（跌破类）：< 0 有效；数据不足保持观察中）
- 扩展事实包：当日大盘环境（dashboard 预计算 load_card）、触发后 3/5/10 日走势、
  同类条件历史胜率（复用预警回测引擎，限 5 条规则防成本爆炸）

智能面（review_agent 多角色编排）：
- 盯盘助手（触发/漏触发事实解读）+ 复盘研究助理（有效性归因与规则建议）并行 + 汇总「AI 复盘研判」栏
- LLM 未配置或失败时降级纯事实四栏，AI 栏如实标注未启用；缓存按 schema_version 判断重算
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from app.core.database import get_mongo_db
from app.models.review import DailyReview
from app.services.alerts.backtest import compute_backtest_stats
from app.services.alerts.rule_service import ALERT_RULES_COLLECTION, ALERT_TRIGGERS_COLLECTION
from app.services.dashboard.precompute_service import load_card
from app.services.llm.client import resolve_llm_config
from app.services.market_data.daily_bars import fetch_daily_bars, to_float
from app.services.review.review_agent import (
    REVIEW_SCHEMA_VERSION,
    RoleTask,
    SummarySpec,
    run_review_team,
)
from app.services.watchlist.service import WATCHLISTS_COLLECTION
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

DAILY_REVIEWS_COLLECTION = "daily_reviews"

AI_COLUMN = "AI 复盘研判"
AI_DISABLED_TEXT = "本次未启用 AI 复盘（LLM 未配置或调用失败），以上为事实数据。"

VERDICT_WINDOW_DAYS = 10
_BEARISH_WORDS = ("跌破", "下穿", "下方", "低于", "跌到", "跌至")
_RECENT_TRIGGER_DAYS = 15
_MAX_WIN_RATE_RULES = 5


# ---------- verdict 自动回判 ----------

def infer_trigger_direction(rule_doc: Optional[dict], trigger: dict) -> str:
    """
    判定触发方向：'bull' / 'bear'。

    优先读规则 condition_type/params.direction/operator（含复合子条件）；
    规则已被「自动删除」动作清理时用触发 title/detail 关键词兜底；仍无法判定默认 bull。
    """
    parts: List[str] = []
    if rule_doc:
        params = rule_doc.get("params") or {}
        parts.extend(
            [
                str(rule_doc.get("condition_type") or ""),
                str(params.get("direction") or ""),
                str(params.get("operator") or ""),
            ]
        )
        for sub in (rule_doc.get("composite") or {}).get("conditions") or []:
            sp = sub.get("params") or {}
            parts.extend([str(sub.get("condition_type") or ""), str(sp.get("direction") or "")])
    text = " ".join(parts)
    if "<=" in text or any(w in text for w in _BEARISH_WORDS):
        return "bear"
    if not text.strip():
        fallback_text = f"{trigger.get('title') or ''} {trigger.get('detail') or ''}"
        if any(w in fallback_text for w in _BEARISH_WORDS):
            return "bear"
    return "bull"


def judge_verdict(direction: str, ret_10d: Optional[float]) -> str:
    """方向感知回判：数据不足保持观察中；bull 涨为有效、bear 跌为有效"""
    if ret_10d is None:
        return "观察中"
    if direction == "bear":
        return "有效" if ret_10d < 0 else "失效"
    return "有效" if ret_10d > 0 else "失效"


def _forward_returns(df: Any, trigger_date: str) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """触发日（或其后首个交易日）收盘为基准的 3/5/10 个交易日收益百分数；数据不足返回 None"""
    if df is None or getattr(df, "empty", True) or "close" not in getattr(df, "columns", []):
        return None, None, None
    dates = df["trade_date"].astype(str).tolist()
    base_idx = next((i for i, d in enumerate(dates) if d >= trigger_date), None)
    if base_idx is None:
        return None, None, None
    base = to_float(df.iloc[base_idx]["close"])
    if not base or base <= 0:
        return None, None, None
    out: List[Optional[float]] = []
    for n in (3, 5, VERDICT_WINDOW_DAYS):
        idx = base_idx + n
        if idx < len(df):
            close = to_float(df.iloc[idx]["close"])
            out.append(round((close - base) / base * 100.0, 2) if close is not None else None)
        else:
            out.append(None)
    return out[0], out[1], out[2]


async def backfill_trigger_verdicts(user_id: str, as_of: str) -> int:
    """
    回写 alert_triggers 中到期的「观察中」触发。返回本次改判条数。

    条件更新 {trigger_id, verdict:"观察中"}：幂等且不覆盖人工改判；
    预生成与用户首访并发时同一触发只会被改判一次。
    """
    db = get_mongo_db()
    pending = (
        await db[ALERT_TRIGGERS_COLLECTION]
        .find({"user_id": user_id, "verdict": "观察中", "trigger_date": {"$lte": as_of}})
        .sort("triggered_at", 1)
        .to_list(length=200)
    )
    if not pending:
        return 0

    codes = sorted({str(t.get("code")) for t in pending if t.get("code")})
    bars_map = await fetch_daily_bars(codes, limit=60) if codes else {}
    rule_ids = [t.get("alert_id") for t in pending if t.get("alert_id")]
    rules: Dict[str, dict] = {}
    if rule_ids:
        async for r in db[ALERT_RULES_COLLECTION].find({"alert_id": {"$in": rule_ids}}):
            rules[str(r.get("alert_id"))] = r

    judged = 0
    for t in pending:
        trigger_date = str(t.get("trigger_date") or "")[:10]
        if not trigger_date:
            continue
        direction = infer_trigger_direction(rules.get(str(t.get("alert_id"))), t)
        ret3, ret5, ret10 = _forward_returns(bars_map.get(str(t.get("code"))), trigger_date)
        verdict = judge_verdict(direction, ret10)
        if verdict == "观察中":
            continue
        res = await db[ALERT_TRIGGERS_COLLECTION].update_one(
            {"trigger_id": t.get("trigger_id"), "verdict": "观察中"},
            {
                "$set": {
                    "verdict": verdict,
                    "judged_at": now_tz(),
                    "verdict_detail": {
                        "ret_3d": ret3,
                        "ret_5d": ret5,
                        "ret_10d": ret10,
                        "direction": direction,
                        "rule": f"触发后第 {VERDICT_WINDOW_DAYS} 个交易日收益方向",
                    },
                }
            },
        )
        judged += int(getattr(res, "modified_count", 0) or 0)
    return judged


# ---------- 扩展事实包 ----------

async def _build_daily_facts(
    user_id: str, date_str: str, triggers: List[dict], missed: List[dict]
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """
    组装角色事实切片与 {{fact:tag}} 标签表。

    返回 (facts 嵌套字典, facts_flat 标签->字符串值)。任何取数失败置 None/空，不阻断复盘。
    """
    db = get_mongo_db()
    facts: Dict[str, Any] = {}
    flat: Dict[str, str] = {}

    # a) 当日大盘环境（dashboard 预计算集合优先；单卡失败不阻断，424 在此吞掉）
    env: Dict[str, Any] = {}
    try:
        sent = await load_card("cn", "sentiment", user_id)
        env["sentiment_score"] = sent.composite
        env["sentiment_label"] = sent.label
    except Exception as exc:
        logger.debug("复盘事实包缺情绪数据: %s", exc)
    try:
        mk = await load_card("cn", "markets", user_id)
        env["advance_count"] = mk.advance_count
        env["decline_count"] = mk.decline_count
        env["total_amount_yi"] = round(mk.total_amount / 1e8, 1) if mk.total_amount else None
    except Exception as exc:
        logger.debug("复盘事实包缺广度数据: %s", exc)
    try:
        sec = await load_card("cn", "sectors", user_id)
        env["strongest_sector"] = sec.strongest or None
        env["weakest_sector"] = sec.weakest or None
    except Exception as exc:
        logger.debug("复盘事实包缺板块数据: %s", exc)
    facts["market_env"] = env

    # b) 触发后走势（近 15 日触发，限 30 条）
    since = (date.fromisoformat(date_str) - timedelta(days=_RECENT_TRIGGER_DAYS)).isoformat()
    recent = (
        await db[ALERT_TRIGGERS_COLLECTION]
        .find({"user_id": user_id, "trigger_date": {"$gte": since}})
        .sort("triggered_at", -1)
        .to_list(length=30)
    )
    recent.reverse()  # 时间升序，便于阅读
    recent_codes = sorted({str(t.get("code")) for t in recent if t.get("code")})
    recent_bars = await fetch_daily_bars(recent_codes, limit=60) if recent_codes else {}
    post_moves: List[Dict[str, Any]] = []
    for i, t in enumerate(recent):
        ret3, ret5, ret10 = _forward_returns(recent_bars.get(str(t.get("code"))), str(t.get("trigger_date") or "")[:10])
        post_moves.append(
            {
                "date": t.get("trigger_date"),
                "code": t.get("code"),
                "title": t.get("title"),
                "verdict": t.get("verdict"),
                "ret_3d": ret3,
                "ret_5d": ret5,
                "ret_10d": ret10,
            }
        )
        if ret10 is not None:
            flat[f"ret10_{i}"] = f"{ret10:+.1f}%"
    facts["post_moves"] = post_moves

    # c) 同类条件历史胜率（今日触发的规则，限 5 条；日线不足 30 根跳过）
    win_rates: List[Dict[str, Any]] = []
    today_alert_ids = list(dict.fromkeys(str(t.get("alert_id")) for t in triggers if t.get("alert_id")))[
        :_MAX_WIN_RATE_RULES
    ]
    if today_alert_ids:
        rule_docs = await db[ALERT_RULES_COLLECTION].find({"alert_id": {"$in": today_alert_ids}}).to_list(
            length=_MAX_WIN_RATE_RULES
        )
        wr_codes = sorted({str(r.get("code")) for r in rule_docs if r.get("code")})
        wr_bars = await fetch_daily_bars(wr_codes, limit=260) if wr_codes else {}
        for r in rule_docs:
            df = wr_bars.get(str(r.get("code")))
            if df is None or len(df) < 30:
                continue
            try:
                cond: Dict[str, Any] = {"condition_type": r.get("condition_type"), "params": r.get("params") or {}}
                if r.get("composite"):
                    cond["composite"] = r["composite"]
                stats = compute_backtest_stats(df, cond)
                win_rates.append(
                    {
                        "rule_title": r.get("title"),
                        "trigger_count_1y": stats.get("trigger_count_1y"),
                        "win_rate_10d": stats.get("win_rate_10d"),
                    }
                )
                if stats.get("win_rate_10d") is not None:
                    flat[f"win_rate_{len(win_rates) - 1}"] = f"{stats['win_rate_10d']}%"
            except Exception as exc:
                logger.debug("胜率回测失败 %s: %s", r.get("alert_id"), exc)
    facts["win_rates"] = win_rates

    # 四栏计数标签
    flat["trigger_total"] = str(len(triggers))
    flat["valid_total"] = str(sum(1 for t in triggers if t.get("verdict") == "有效"))
    flat["invalid_total"] = str(sum(1 for t in triggers if t.get("verdict") == "失效"))
    flat["watching_total"] = str(sum(1 for t in triggers if t.get("verdict") == "观察中"))
    flat["missed_total"] = str(len(missed))
    for key in ("sentiment_score", "advance_count", "decline_count"):
        if env.get(key) is not None:
            flat[key] = str(env[key])
    if env.get("total_amount_yi") is not None:
        flat["total_amount_yi"] = f"{env['total_amount_yi']}"
    return facts, flat


# ---------- 主流程 ----------

async def get_daily_review(user_id: str, target_date: Optional[date] = None) -> DailyReview:
    db = get_mongo_db()
    date_str = (target_date or now_tz().date()).isoformat()
    cached = await db[DAILY_REVIEWS_COLLECTION].find_one({"user_id": user_id, "review_date": date_str})
    if cached and cached.get("schema_version") == REVIEW_SCHEMA_VERSION:
        return DailyReview(
            title=cached["title"],
            generated_at=cached["generated_at"],
            auto_generated=True,
            columns=cached["columns"],
            disclaimer=cached["disclaimer"],
        )
    # 旧版缓存（无 schema_version / v1 纯事实版）落入重算，upsert 覆盖升级

    # 0. 先自动回判「观察中」触发，四栏即反映最新 verdict（失败不阻断复盘）
    try:
        await backfill_trigger_verdicts(user_id, date_str)
    except Exception as exc:
        logger.warning("verdict 回判失败（不阻断复盘）: %s", exc)

    triggers = await (
        db[ALERT_TRIGGERS_COLLECTION]
        .find({"user_id": user_id, "trigger_date": date_str})
        .sort("triggered_at", 1)
        .to_list(length=200)
    )
    valid = [t for t in triggers if t.get("verdict") == "有效"]
    invalid = [t for t in triggers if t.get("verdict") == "失效"]
    watching = [t for t in triggers if t.get("verdict") == "观察中"]
    triggered_codes = {str(t.get("code")) for t in triggers}

    def _fmt_trigger(t: dict) -> str:
        dt = t.get("triggered_at")
        hhmm = dt.strftime("%H:%M") if hasattr(dt, "strftime") else str(dt or "")[11:16]
        ret10 = (t.get("verdict_detail") or {}).get("ret_10d")
        suffix = f"（触发后10日 {ret10:+.1f}%）" if isinstance(ret10, (int, float)) else ""
        return f"- {hhmm} {t.get('title', '')}：{t.get('detail', '')}{suffix}"

    today_col = "\n".join(_fmt_trigger(t) for t in triggers) if triggers else "今日无预警触发记录。"
    valid_col = (
        "\n".join(_fmt_trigger(t) for t in valid)
        if valid
        else "暂无判定为「有效」的触发（有效判定将在收盘后结合后续走势更新）。"
    )
    invalid_col = "\n".join(_fmt_trigger(t) for t in invalid) if invalid else "暂无判定为「失效」的触发。"

    # 漏触发扫描：自选股中当日 |涨跌幅| >= 5% 或量比 >= 2.5，但未产生预警触发
    watch_docs = await db[WATCHLISTS_COLLECTION].find({"user_id": user_id}).to_list(length=500)
    enabled_rules = await db[ALERT_RULES_COLLECTION].find({"user_id": user_id, "enabled": True}).to_list(length=500)
    watched_codes = {str(d.get("code")) for d in watch_docs}
    symbols = [str(d.get("symbol") or "") for d in watch_docs if d.get("symbol")]

    missed: List[Dict[str, Any]] = []
    if watched_codes:
        async for q in db["market_quotes"].find(
            {"$or": [{"full_symbol": {"$in": list(watched_codes)}}, {"code": {"$in": symbols}}]}
        ):
            full = str(q.get("full_symbol") or q.get("code"))
            if full in triggered_codes:
                continue
            pct = to_float(q.get("pct_chg") if q.get("pct_chg") is not None else q.get("change_percent"))
            vr = to_float(q.get("volume_ratio"))
            if (pct is not None and abs(pct) >= 5.0) or (vr is not None and vr >= 2.5):
                has_rule = any(r.get("code") == full for r in enabled_rules)
                reason = "已有规则但未达阈值" if has_rule else "未配置预警规则"
                missed.append(
                    {
                        "code": full,
                        "name": q.get("name") or full,
                        "pct_chg": pct,
                        "volume_ratio": vr,
                        "reason": reason,
                    }
                )

    missed_col = (
        "\n".join(
            f"- {m['name']}（{m['code']}）涨跌 {m['pct_chg'] or 0:+.2f}%、量比 {m['volume_ratio'] or 0:.1f}：{m['reason']}"
            for m in missed
        )
        if missed
        else "未发现自选股出现大幅异动而漏触发的情况。"
    )

    # 扩展事实包 + 多角色 agent 复盘
    facts, facts_flat = await _build_daily_facts(user_id, date_str, triggers, missed)
    try:
        use_llm = (await resolve_llm_config()) is not None
    except Exception:
        use_llm = False

    watch_task = RoleTask(
        role_id="watch_trader",
        focus=(
            "你正在做盘后预警复盘。逐条解读今日触发流水的事实含义（触发条件、当时量价与大盘环境是否配合），"
            "并对漏触发清单逐条点评属于规则缺失还是阈值过严。只讲变化与事实，150-250 字。"
        ),
        facts={
            "today_triggers": [
                {"time": str(t.get("triggered_at"))[11:16], "title": t.get("title"), "detail": t.get("detail"),
                 "attribution": t.get("attribution")}
                for t in triggers[:20]
            ],
            "missed": missed[:10],
            "market_env": facts.get("market_env"),
        },
        output_keys=("content",),
        fallback=lambda: {"content": "暂无数据"},
    )
    researcher_task = RoleTask(
        role_id="review_researcher",
        focus=(
            "你正在做预警有效性归因。基于各规则历史胜率（近一年同类条件触发后 10 日上涨概率）与"
            "历史触发后 3/5/10 日真实收益，归因今日与近期触发的有效性，并给出规则阈值层面的调整方向"
            "（只谈规则参数的事实性建议，不谈个股买卖）。150-250 字。"
        ),
        facts={
            "win_rates": facts.get("win_rates"),
            "post_moves": facts.get("post_moves"),
            "verdict_stats": {
                "today_total": len(triggers),
                "valid": len(valid),
                "invalid": len(invalid),
                "watching": len(watching),
            },
        },
        output_keys=("content",),
        fallback=lambda: {"content": "暂无数据"},
    )
    outcome = await run_review_team(
        [watch_task, researcher_task],
        facts_flat,
        SummarySpec(
            instruction=(
                "综合盯盘助手与研究助理的复盘输出，合成一段 150-300 字的复盘研判："
                "先一句今日触发总体质量判断，再列 2-3 个关键事实（含 {{fact:xxx}} 数字），"
                "最后 1 条规则层面的观察点。两角色观点冲突时如实并列，禁止「一致认为」类表述。"
            ),
            fallback_text=AI_DISABLED_TEXT,
        ),
        question_hint=f"{date_str} 盘后预警复盘",
        use_llm=use_llm,
    )

    dt = now_tz()
    review = DailyReview(
        title=f"AI 盘后预警复盘 · {date_str[5:]}",
        generated_at=dt.strftime("%Y-%m-%d %H:%M"),
        auto_generated=True,
        columns={
            "今日触发": today_col,
            "有效触发": valid_col,
            "失效触发": invalid_col + (f"\n观察中 {len(watching)} 条。" if watching else ""),
            "漏触发": missed_col,
            AI_COLUMN: outcome.summary or AI_DISABLED_TEXT,
        },
        disclaimer=f"数据时点 {date_str} 收盘，仅供信息管理，不构成投资建议",
    )
    await db[DAILY_REVIEWS_COLLECTION].update_one(
        {"user_id": user_id, "review_date": date_str},
        {
            "$set": {
                **review.model_dump(),
                "review_date": date_str,
                "schema_version": REVIEW_SCHEMA_VERSION,
                "updated_at": dt,
            }
        },
        upsert=True,
    )
    return review
