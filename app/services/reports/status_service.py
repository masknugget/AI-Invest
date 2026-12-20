"""
个股报告状态汇总服务：完整报告 + 九大专项（已生成 / 生成中 / 排队中 / 未生成）

聚合来源：
- 新版 v1_reports / v1_analysis_tasks（Phase 3 起写入）
- 旧版 analysis_reports / analysis_tasks（按 task_id / user_id 校验归属，只读兼容）
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional, Set

from app.core.database import get_mongo_db
from app.core.v1_response import not_found
from app.models.report import ReportRef, SectionStatus, StockReportStatusResponse
from app.services.market_data.symbol_utils import NormalizedSymbol, normalize_stock_code, parse_datetime
from app.services.reports.constants import SECTION_DEFINITIONS, TOTAL_SECTIONS, extract_section_markdown
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

ACTIVE_TASK_STATUSES = {"pending", "processing", "queued", "running"}


def format_report_time(value: Any) -> Optional[str]:
    dt = parse_datetime(value)
    if dt is None:
        return None
    return dt.astimezone(now_tz().tzinfo).strftime("%m-%d %H:%M")


def section_report_id(section_id: str, norm: NormalizedSymbol) -> str:
    return f"rep_sec_{section_id}_{norm.symbol}"


async def get_owned_task_ids(db, user_id: str) -> Set[str]:
    owned: Set[str] = set()
    async for row in db["analysis_tasks"].find({"user_id": user_id}, {"task_id": 1}):
        if row.get("task_id"):
            owned.add(str(row["task_id"]))
    if "v1_analysis_tasks" in await db.list_collection_names():
        async for row in db["v1_analysis_tasks"].find({"user_id": user_id}, {"task_id": 1}):
            if row.get("task_id"):
                owned.add(str(row["task_id"]))
    return owned


async def filter_owned_reports(db, docs: List[Dict[str, Any]], user_id: str) -> List[Dict[str, Any]]:
    """过滤出属于当前用户的报告；未记录归属的历史遗留报告只读共享"""
    task_ids = [str(d["task_id"]) for d in docs if d.get("task_id")]
    task_owners: Dict[str, Any] = {}
    if task_ids:
        async for t in db["analysis_tasks"].find({"task_id": {"$in": task_ids}}, {"task_id": 1, "user_id": 1}):
            task_owners[str(t["task_id"])] = t.get("user_id")
        if "v1_analysis_tasks" in await db.list_collection_names():
            async for t in db["v1_analysis_tasks"].find({"task_id": {"$in": task_ids}}, {"task_id": 1, "user_id": 1}):
                task_owners[str(t["task_id"])] = t.get("user_id")

    owned: List[Dict[str, Any]] = []
    for doc in docs:
        owner = doc.get("user_id") or task_owners.get(str(doc.get("task_id")))
        if owner is None or str(owner) == str(user_id):
            owned.append(doc)
    return owned


async def get_reports_status_map(user_id: str, norms: Iterable[NormalizedSymbol]) -> Dict[str, StockReportStatusResponse]:
    """批量计算多只股票的报告状态，避免自选列表 N+1 查询"""
    norm_list = list(norms)
    if not norm_list:
        return {}

    db = get_mongo_db()
    candidates: Set[str] = set()
    for n in norm_list:
        candidates.update({n.symbol, n.full_code, n.full_code.replace(".SH", ".SS")})
    cand_list = list(candidates)

    # 1. 新版 v1_reports
    v1_docs: List[Dict[str, Any]] = []
    if "v1_reports" in await db.list_collection_names():
        v1_docs = await (
            db["v1_reports"]
            .find({"user_id": user_id, "$or": [{"code": {"$in": cand_list}}, {"symbol": {"$in": cand_list}}]})
            .sort("updated_at", -1)
            .to_list(length=500)
        )

    # 2. 旧版 analysis_reports
    legacy_docs = await (
        db["analysis_reports"]
        .find({"$or": [{"stock_symbol": {"$in": cand_list}}, {"code": {"$in": cand_list}}, {"symbol": {"$in": cand_list}}]})
        .sort("timestamp", -1)
        .to_list(length=500)
    )
    owned_legacy = await filter_owned_reports(db, legacy_docs, user_id)

    # 3. 进行中 / 排队中的任务
    active_states: Dict[str, str] = {}
    async for task in db["analysis_tasks"].find(
        {"user_id": user_id, "status": {"$in": list(ACTIVE_TASK_STATUSES)}},
        {"stock_code": 1, "stock_symbol": 1, "code": 1, "status": 1},
    ):
        raw = str(task.get("stock_code") or task.get("stock_symbol") or task.get("code") or "")
        try:
            key = normalize_stock_code(raw).full_code
        except ValueError:
            continue
        state = "生成中" if task.get("status") in {"processing", "running"} else "排队中"
        if active_states.get(key) != "生成中":
            active_states[key] = state

    if "v1_analysis_tasks" in await db.list_collection_names():
        async for task in db["v1_analysis_tasks"].find(
            {"user_id": user_id, "status": {"$in": ["queued", "running"]}},
            {"code": 1, "symbol": 1, "status": 1},
        ):
            raw = str(task.get("code") or task.get("symbol") or "")
            try:
                key = normalize_stock_code(raw).full_code
            except ValueError:
                continue
            state = "生成中" if task.get("status") == "running" else "排队中"
            if active_states.get(key) != "生成中":
                active_states[key] = state

    result: Dict[str, StockReportStatusResponse] = {}
    for norm in norm_list:
        keys = {norm.symbol, norm.full_code, norm.full_code.replace(".SH", ".SS")}
        v1_for_stock = [d for d in v1_docs if str(d.get("code") or d.get("symbol")) in keys]
        legacy_for_stock = [
            d for d in owned_legacy if str(d.get("stock_symbol") or d.get("code") or d.get("symbol")) in keys
        ]
        result[norm.full_code] = _build_status_for_stock(norm, v1_for_stock, legacy_for_stock, active_states.get(norm.full_code))
    return result


def _build_status_for_stock(
    norm: NormalizedSymbol,
    v1_docs: List[Dict[str, Any]],
    legacy_docs: List[Dict[str, Any]],
    active_state: Optional[str],
) -> StockReportStatusResponse:
    latest_legacy = legacy_docs[0] if legacy_docs else None
    legacy_reports = (latest_legacy or {}).get("reports") or {}

    # 完整报告状态
    full_report = ReportRef(length_range="2500-4000 字", status="未生成")
    full_v1 = next((d for d in v1_docs if str(d.get("section_id")) in {"full", "00", "full_report"}), None)
    if full_v1 and full_v1.get("status", "已生成") == "已生成":
        full_report = ReportRef(
            length_range="2500-4000 字",
            status="已生成",
            generated_at=format_report_time(full_v1.get("generated_at") or full_v1.get("updated_at")),
            report_id=str(full_v1.get("report_id") or full_v1.get("_id")),
        )
    elif latest_legacy and (str(latest_legacy.get("summary") or "").strip() or legacy_reports):
        full_report = ReportRef(
            length_range="2500-4000 字",
            status="已生成",
            generated_at=format_report_time(latest_legacy.get("timestamp") or latest_legacy.get("created_at")),
            report_id=str(latest_legacy.get("analysis_id") or latest_legacy.get("_id")),
        )

    sections: List[SectionStatus] = []
    generated_sections = 0
    for spec in SECTION_DEFINITIONS:
        sec_id = spec["id"]
        v1_sec = next((d for d in v1_docs if str(d.get("section_id")) == sec_id), None)
        summary_text: Optional[str] = None
        if v1_sec and v1_sec.get("status", "已生成") == "已生成":
            status = "已生成"
            report_id = str(v1_sec.get("report_id") or v1_sec.get("_id"))
            summary_text = v1_sec.get("conclusion") or v1_sec.get("summary")
        elif extract_section_markdown(legacy_reports, sec_id):
            status = "已生成"
            report_id = section_report_id(sec_id, norm)
            summary_text = _first_line(extract_section_markdown(legacy_reports, sec_id))
        else:
            status = active_state or "未生成"
            report_id = None

        if status == "已生成":
            generated_sections += 1
        sections.append(
            SectionStatus(
                id=sec_id,
                name=spec["name"],
                summary=summary_text,
                status=status,
                report_id=report_id,
            )
        )

    generated_total = generated_sections + (1 if full_report.status == "已生成" else 0)
    return StockReportStatusResponse(
        full_report=full_report,
        generated=generated_total,
        total=TOTAL_SECTIONS,
        sections=sections,
    )


def _first_line(text: str, max_len: int = 60) -> str:
    for line in text.splitlines():
        cleaned = line.strip().lstrip("#").strip()
        if cleaned:
            return cleaned[:max_len]
    return ""


async def get_stock_reports_status(code: str, user_id: str) -> StockReportStatusResponse:
    try:
        norm = normalize_stock_code(code)
    except ValueError as exc:
        raise not_found(str(exc)) from exc
    mapping = await get_reports_status_map(user_id, [norm])
    return mapping[norm.full_code]
