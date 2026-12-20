"""
报告读取服务（Phase 2：完整实现 mode=pro 映射旧版 analysis_reports，预留 mode=plain 字段）
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from bson import ObjectId

from app.core.database import get_mongo_client, get_mongo_db
from app.core.v1_response import not_found
from app.models.report import ReportResponse
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.reports.constants import SECTION_MAP, build_full_markdown, extract_section_markdown
from app.services.reports.status_service import filter_owned_reports, format_report_time
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

_SECTION_REF_PATTERN = re.compile(r"^rep_sec_(\d{2})_(.+)$")


async def _has_traceable_fundamentals(symbol: str, full_code: str) -> bool:
    """检查是否存在可回溯的原始财务数据"""
    try:
        client = get_mongo_client()
        candidates = [symbol, full_code, full_code.replace(".SH", ".SS")]
        sdb = client["stock_db"]
        if "stock_daily_basic" in await sdb.list_collection_names():
            if await sdb["stock_daily_basic"].count_documents({"symbol": {"$in": candidates}}) > 0:
                return True
        db = get_mongo_db()
        if "stock_financial_data" in await db.list_collection_names():
            if await db["stock_financial_data"].count_documents({"code": {"$in": candidates}}) > 0:
                return True
    except Exception as exc:
        logger.debug("检查财务溯源数据失败: %s", exc)
    return False


def _build_data_sources(doc: Dict[str, Any], traceable: bool) -> List[str]:
    sources: List[str] = []
    if doc.get("data_sources") and isinstance(doc["data_sources"], list):
        return [str(s) for s in doc["data_sources"]]
    sources.append("本地行情库（AKShare / Tushare）")
    if traceable:
        sources.append("东方财富 F10 财务三表 / stock_daily_basic")
    if doc.get("model_info"):
        sources.append(f"多智能体分析引擎（{doc['model_info']}）")
    return sources


async def get_report(report_id: str, user_id: str, mode: str = "plain") -> ReportResponse:
    if mode not in {"plain", "pro"}:
        raise not_found(f"不支持的报告模式: {mode}")

    db = get_mongo_db()
    base_report: Optional[ReportResponse] = None

    # 1. 优先查询新版 v1_reports 集合
    v1_doc = await db["v1_reports"].find_one({"report_id": report_id}) if "v1_reports" in await db.list_collection_names() else None
    if v1_doc is not None:
        if str(v1_doc.get("user_id")) != str(user_id):
            raise not_found("报告不存在")
        base_report = await _from_v1_doc(v1_doc, "pro" if mode == "plain" else mode)

    # 2. 解析专项引用 rep_sec_{section_id}_{symbol}
    if base_report is None:
        match = _SECTION_REF_PATTERN.match(report_id)
        if match:
            sec_id, raw_symbol = match.group(1), match.group(2)
            if sec_id not in SECTION_MAP:
                raise not_found("专项不存在")
            try:
                norm = normalize_stock_code(raw_symbol)
            except ValueError as exc:
                raise not_found("股票代码无效") from exc

            candidates = [norm.symbol, norm.full_code, norm.full_code.replace(".SH", ".SS")]
            legacy_docs = await (
                db["analysis_reports"]
                .find({"$or": [{"stock_symbol": {"$in": candidates}}, {"code": {"$in": candidates}}, {"symbol": {"$in": candidates}}]})
                .sort("timestamp", -1)
                .to_list(length=20)
            )
            owned = await filter_owned_reports(db, legacy_docs, user_id)
            for doc in owned:
                markdown = extract_section_markdown(doc.get("reports") or {}, sec_id)
                if markdown:
                    base_report = await _from_legacy_doc(doc, report_id, f"{sec_id} · {SECTION_MAP[sec_id]['name']}", markdown, "pro")
                    break
            if base_report is None:
                raise not_found("该专项报告尚未生成")

    # 3. 完整报告：按 analysis_id 或 _id 查询
    if base_report is None:
        query: Dict[str, Any] = {"analysis_id": report_id}
        if ObjectId.is_valid(report_id):
            query = {"$or": [{"analysis_id": report_id}, {"_id": ObjectId(report_id)}]}
        legacy_doc = await db["analysis_reports"].find_one(query)
        if legacy_doc is None:
            raise not_found("报告不存在")

        owned_docs = await filter_owned_reports(db, [legacy_doc], user_id)
        if not owned_docs:
            raise not_found("报告不存在")

        markdown = build_full_markdown(legacy_doc)
        conclusion = str(legacy_doc.get("summary") or legacy_doc.get("recommendation") or "").strip()
        base_report = await _from_legacy_doc(legacy_doc, report_id, "完整报告", markdown, "pro", conclusion=conclusion)

    if mode == "plain" and not base_report.plain_available:
        from app.services.reports.plain_rewriter import get_or_build_plain_report

        return await get_or_build_plain_report(base_report, user_id)
    return base_report.model_copy(update={"mode": mode})


async def regenerate_report(report_id: str, user_id: str) -> "AnalysisTaskResponse":
    """按原报告参数重新入队生成，返回 202 新任务"""
    from app.models.analysis_task import AnalysisTaskCreateRequest, AnalysisTaskResponse
    from app.services.analysis.config_service import analysis_config_service
    from app.services.analysis.task_orchestrator import create_task

    report = await get_report(report_id, user_id, mode="pro")
    if report.section == "完整报告":
        sections = ["full_report"]
    else:
        sec_id = report.section.split(" ")[0].strip()
        sections = [sec_id]

    cfg = await analysis_config_service.get_config(user_id)
    payload = AnalysisTaskCreateRequest(
        code=report.code,
        sections=sections,
        language=cfg.language,
        analyst_team=cfg.analyst_team,
    )
    return await create_task(user_id, payload, kind="regenerate")


async def get_report_checks(report_id: str, user_id: str) -> "FinancialChecksResponse":
    """财务异常自检（纯统计规则引擎，非 LLM）"""
    from app.models.report import FinancialChecksResponse
    from app.services.rules.financial_checks import run_financial_checks

    report = await get_report(report_id, user_id, mode="pro")
    return await run_financial_checks(report.code)


async def _from_legacy_doc(
    doc: Dict[str, Any],
    report_id: str,
    section_title: str,
    body_markdown: str,
    mode: str,
    conclusion: Optional[str] = None,
) -> ReportResponse:
    raw_code = str(doc.get("stock_symbol") or doc.get("code") or "")
    try:
        norm = normalize_stock_code(raw_code)
        full_code = norm.full_code
        symbol = norm.symbol
    except ValueError:
        full_code = raw_code
        symbol = raw_code

    traceable = await _has_traceable_fundamentals(symbol, full_code)
    generated_at = format_report_time(doc.get("timestamp") or doc.get("created_at")) or now_tz().strftime("%m-%d %H:%M")
    if conclusion is None:
        conclusion = _extract_conclusion(body_markdown)

    # Phase 2 预留 plain 字段：若文档中已有白话版则使用，否则回退专业版正文（Phase 3 接入 LLM 二次改写）
    plain_body = doc.get("plain_body") or doc.get("body_plain")
    plain_available = bool(isinstance(plain_body, str) and plain_body.strip())
    final_body = plain_body.strip() if (mode == "plain" and plain_available) else body_markdown

    return ReportResponse(
        report_id=report_id,
        code=full_code,
        section=section_title,
        mode=mode,
        status="已生成",
        generated_at=generated_at,
        word_count=len(final_body),
        conclusion=conclusion,
        body_markdown=final_body,
        data_sources=_build_data_sources(doc, traceable),
        traceable=traceable,
        plain_available=plain_available,
    )


async def _from_v1_doc(doc: Dict[str, Any], mode: str) -> ReportResponse:
    sec_id = str(doc.get("section_id") or "full")
    if sec_id in SECTION_MAP:
        section_title = f"{sec_id} · {SECTION_MAP[sec_id]['name']}"
    else:
        section_title = "完整报告"

    raw_code = str(doc.get("code") or doc.get("symbol") or "")
    try:
        full_code = normalize_stock_code(raw_code).full_code
    except ValueError:
        full_code = raw_code

    pro_body = str(doc.get("body_markdown") or doc.get("pro_body") or "")
    plain_body = str(doc.get("plain_body") or doc.get("body_plain") or "")
    plain_available = bool(plain_body.strip())
    final_body = plain_body if (mode == "plain" and plain_available) else pro_body
    if not final_body:
        raise not_found("报告正文为空")

    traceable = bool(doc.get("traceable", False))
    generated_at = format_report_time(doc.get("generated_at") or doc.get("updated_at")) or ""
    return ReportResponse(
        report_id=str(doc.get("report_id") or doc.get("_id")),
        code=full_code,
        section=section_title,
        mode=mode,
        status=str(doc.get("status") or "已生成"),
        generated_at=generated_at,
        word_count=len(final_body),
        conclusion=str(doc.get("conclusion") or _extract_conclusion(final_body)),
        body_markdown=final_body,
        data_sources=[str(s) for s in (doc.get("data_sources") or ["本地行情库"])],
        traceable=traceable,
        plain_available=plain_available,
    )


def _extract_conclusion(markdown: str, max_len: int = 160) -> str:
    for line in markdown.splitlines():
        cleaned = line.strip().lstrip("#").strip()
        if cleaned and not cleaned.startswith("**") and not cleaned.startswith("---"):
            return cleaned[:max_len]
    return ""
