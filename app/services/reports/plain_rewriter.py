"""
报告白话版二次改写（450–700 字，数字标签绑定 /fundamentals 溯源）

- 优先读取 report_plain_cache 缓存；
- 调用统一 LLM 客户端改写（未配置 LLM 时降级为确定性摘要，不编造内容）；
- 改写后清理缓存，报告重生成后自动失效。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

from app.core.database import get_mongo_db
from app.core.v1_response import V1Error
from app.models.report import ReportResponse
from app.services.llm.client import chat_completion
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

REPORT_PLAIN_CACHE_COLLECTION = "report_plain_cache"

_PLAIN_SYSTEM_PROMPT = (
    "你是投资研究白话解读助手。请将用户提供的专业研报改写为 450–700 字的通俗中文解读。\n"
    "要求：\n"
    "1. 不堆砌专业术语，用生活化语言解释财务与经营变化；\n"
    "2. 所有数字必须严格沿用原文，若原文含 {{fact:xxx}} 标签必须原样保留，禁止编造新数字；\n"
    "3. 结构：首行一句话结论（不超过 50 字），随后 3–4 个自然段；\n"
    "4. 严禁预测股价、给出目标价或买卖指令、承诺收益；\n"
    "5. 不要自行添加免责声明（由服务端统一拼接）。"
)


def render_fact_tags(text: str, facts: Dict[str, Any]) -> str:
    """将 {{fact:key}} 占位标签渲染为真实查询值，未命中标签保留原样以便审计"""
    if not facts:
        return text

    def _repl(match: re.Match) -> str:
        key = match.group(1).strip()
        return str(facts[key]) if key in facts else match.group(0)

    return re.sub(r"\{\{\s*fact:([a-zA-Z0-9_\.]+)\s*\}\}", _repl, text)


def _extractive_fallback(report: ReportResponse, max_chars: int = 700) -> tuple[str, str]:
    """无 LLM 时的确定性降级摘要（仅摘录原文，不生成新数字）"""
    lines = [ln.strip() for ln in report.body_markdown.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    picked: list[str] = []
    total = 0
    for ln in lines:
        if ln.startswith("**") or ln.startswith("---"):
            continue
        if total + len(ln) > max_chars:
            break
        picked.append(ln)
        total += len(ln)
        if total >= 450:
            break
    body = "\n\n".join(picked) if picked else report.body_markdown[:max_chars]
    return report.conclusion or (picked[0][:60] if picked else ""), body


async def get_or_build_plain_report(report: ReportResponse, user_id: str) -> ReportResponse:
    db = get_mongo_db()
    report_id = report.report_id

    cached = await db[REPORT_PLAIN_CACHE_COLLECTION].find_one({"report_id": report_id, "user_id": user_id})
    if cached and cached.get("plain_body"):
        body = str(cached["plain_body"])
        return report.model_copy(
            update={
                "mode": "plain",
                "body_markdown": body,
                "conclusion": str(cached.get("conclusion") or report.conclusion),
                "word_count": len(body),
                "plain_available": True,
            }
        )

    messages = [
        {"role": "system", "content": _PLAIN_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": f"股票：{report.code}\n章节：{report.section}\n一句话结论：{report.conclusion}\n\n专业版正文：\n{report.body_markdown[:8000]}",
        },
    ]

    plain_body: Optional[str] = None
    try:
        plain_body = await chat_completion(messages, temperature=0.3, max_tokens=1200)
    except V1Error as exc:
        logger.info("白话改写 LLM 不可用，使用确定性摘要降级: %s", exc.message)
    except Exception as exc:
        logger.warning("白话改写失败，使用确定性摘要降级: %s", exc)

    if plain_body:
        conclusion = report.conclusion
        first_line = plain_body.splitlines()[0].strip().lstrip("#").strip() if plain_body.splitlines() else ""
        if 10 <= len(first_line) <= 60:
            conclusion = first_line
        await db[REPORT_PLAIN_CACHE_COLLECTION].update_one(
            {"report_id": report_id, "user_id": user_id},
            {
                "$set": {
                    "plain_body": plain_body,
                    "conclusion": conclusion,
                    "word_count": len(plain_body),
                    "updated_at": now_tz(),
                },
                "$setOnInsert": {"created_at": now_tz()},
            },
            upsert=True,
        )
        return report.model_copy(
            update={
                "mode": "plain",
                "body_markdown": plain_body,
                "conclusion": conclusion,
                "word_count": len(plain_body),
                "plain_available": True,
            }
        )

    conclusion, fallback_body = _extractive_fallback(report)
    return report.model_copy(
        update={
            "mode": "plain",
            "body_markdown": fallback_body,
            "conclusion": conclusion,
            "word_count": len(fallback_body),
            "plain_available": False,
        }
    )


async def invalidate_plain_cache(report_id: str) -> None:
    db = get_mongo_db()
    await db[REPORT_PLAIN_CACHE_COLLECTION].delete_many({"report_id": report_id})
