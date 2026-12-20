"""
/api/v1 分析任务编排服务

- 统一入队（完整报告复用 SimpleAnalysisService；单项专项复用 section_generator）
- 10 只/天配额校验（Redis Set 原子计数，Redis 不可用时降级 MongoDB 去重统计；入队失败回滚）
- 排队位置 / 进度百分比 / ETA 计算与 /ws/tasks 实时广播
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.core.database import get_mongo_db, get_redis_client
from app.core.v1_response import V1Error, bad_request, not_found, quota_exceeded
from app.models.analysis_task import (
    AnalysisTaskCancelResponse,
    AnalysisTaskCreateRequest,
    AnalysisTaskListResponse,
    AnalysisTaskResponse,
)
from app.services.analysis.task_ws_hub import task_ws_hub
from app.services.market_data.symbol_utils import NormalizedSymbol, normalize_stock_code, parse_datetime
from app.services.reports.constants import SECTION_MAP
from app.services.watchlist.service import lookup_stock_meta
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

V1_TASKS_COLLECTION = "v1_analysis_tasks"
DAILY_STOCK_QUOTA = 10
QUOTA_TTL_SECONDS = 48 * 3600
DEFAULT_TASK_SECONDS = 120

_TEAM_TO_INTERNAL = {
    "市场分析师": "market",
    "基本面分析师": "fundamentals",
    "新闻分析师": "news",
    "社交媒体分析师": "social",
}


async def ensure_task_indexes() -> None:
    db = get_mongo_db()
    await db[V1_TASKS_COLLECTION].create_index([("user_id", 1), ("created_at", -1)])
    await db[V1_TASKS_COLLECTION].create_index("task_id", unique=True)
    await db[V1_TASKS_COLLECTION].create_index([("user_id", 1), ("quota_date", 1), ("code", 1)])


def _today_str() -> str:
    return now_tz().strftime("%Y-%m-%d")


def _quota_redis_key(user_id: str) -> str:
    return f"quota:v1:analysis:{user_id}:{now_tz().strftime('%Y%m%d')}"


async def check_and_reserve_quota(user_id: str, full_code: str) -> None:
    """校验并预占当日分析股票配额（最多 10 只不同股票/天）"""
    try:
        redis = get_redis_client()
        key = _quota_redis_key(user_id)
        already = await redis.sismember(key, full_code)
        count = await redis.scard(key)
        if not already and int(count) >= DAILY_STOCK_QUOTA:
            raise quota_exceeded()
        await redis.sadd(key, full_code)
        await redis.expire(key, QUOTA_TTL_SECONDS)
        return
    except V1Error:
        raise
    except Exception as exc:
        logger.debug("Redis 配额计数不可用，降级 MongoDB: %s", type(exc).__name__)

    db = get_mongo_db()
    codes = await db[V1_TASKS_COLLECTION].distinct(
        "code",
        {"user_id": user_id, "quota_date": _today_str(), "status": {"$ne": "cancelled"}},
    )
    if full_code not in codes and len(codes) >= DAILY_STOCK_QUOTA:
        raise quota_exceeded()


async def _rollback_quota(user_id: str, full_code: str) -> None:
    try:
        redis = get_redis_client()
        await redis.srem(_quota_redis_key(user_id), full_code)
    except Exception:
        pass


def _validate_sections(sections: List[str]) -> List[str]:
    cleaned: List[str] = []
    for raw in sections:
        sec = str(raw).strip()
        if sec in {"full", "full_report", "00"}:
            sec = "full_report"
        elif sec.isdigit() and sec.zfill(2) in SECTION_MAP:
            sec = sec.zfill(2)
        else:
            raise bad_request(f"不支持的报告专项: {raw}（应为 full_report 或 01–09）")
        if sec not in cleaned:
            cleaned.append(sec)
    if not cleaned:
        raise bad_request("sections 不能为空")
    return cleaned


def _build_title(sections: List[str], stock_name: str) -> str:
    if "full_report" in sections:
        return f"完整报告 · {stock_name}"
    if len(sections) == 1:
        sec = sections[0]
        return f"{sec} {SECTION_MAP[sec]['name']} · {stock_name}"
    return f"{len(sections)} 项专项（{', '.join(sections)}）· {stock_name}"


def _compute_eta(doc: Dict[str, Any]) -> tuple[int, Optional[int], Optional[str]]:
    status = doc.get("status")
    if status == "queued":
        pos = int(doc.get("queue_position", 0))
        seconds = (pos + 1) * DEFAULT_TASK_SECONDS
        minutes = max(1, round(seconds / 60))
        return pos, seconds, f"排队中 · 预计 {minutes} 分钟"
    if status == "running":
        pct = max(1, min(99, int(doc.get("progress_pct", 0))))
        started = parse_datetime(doc.get("started_at")) or parse_datetime(doc.get("created_at")) or now_tz()
        elapsed = max(1.0, (now_tz() - started).total_seconds())
        remaining = int(max(5, round(elapsed * (100 - pct) / pct)))
        return 0, remaining, f"约 {remaining} 秒"
    return 0, None, None


def _to_response(doc: Dict[str, Any]) -> AnalysisTaskResponse:
    queue_pos, eta_seconds, eta = _compute_eta(doc)
    created = parse_datetime(doc.get("created_at")) or now_tz()
    return AnalysisTaskResponse(
        task_id=str(doc["task_id"]),
        code=str(doc["code"]),
        title=str(doc["title"]),
        status=doc.get("status", "queued"),
        progress_pct=int(doc.get("progress_pct", 0)),
        eta=eta,
        result_ref=doc.get("result_ref"),
        created_at=created.isoformat(),
        queue_position=queue_pos,
        eta_seconds=eta_seconds,
        error=doc.get("error"),
    )


async def create_task(
    user_id: str,
    payload: AnalysisTaskCreateRequest,
    *,
    kind: str = "analysis",
    spawn: bool = True,
) -> AnalysisTaskResponse:
    try:
        norm = normalize_stock_code(payload.code)
    except ValueError as exc:
        raise bad_request(str(exc)) from exc

    sections = _validate_sections(payload.sections)
    await ensure_task_indexes()
    await check_and_reserve_quota(user_id, norm.full_code)

    db = get_mongo_db()
    try:
        meta = await lookup_stock_meta(norm)
        stock_name = meta["name"]
        task_id = f"t_{uuid.uuid4().hex[:10]}"
        now = now_tz()
        queue_position = await db[V1_TASKS_COLLECTION].count_documents({"status": "queued"})

        doc = {
            "task_id": task_id,
            "user_id": user_id,
            "code": norm.full_code,
            "symbol": norm.symbol,
            "market": norm.market,
            "stock_name": stock_name,
            "title": _build_title(sections, stock_name),
            "kind": kind,
            "sections": sections,
            "analysis_date": payload.analysis_date.isoformat() if payload.analysis_date else _today_str(),
            "language": payload.language,
            "analyst_team": list(payload.analyst_team),
            "quota_date": _today_str(),
            "status": "queued",
            "progress_pct": 0,
            "queue_position": queue_position,
            "result_ref": None,
            "result_refs": {},
            "created_at": now,
            "updated_at": now,
        }
        await db[V1_TASKS_COLLECTION].insert_one(doc)
    except Exception:
        await _rollback_quota(user_id, norm.full_code)
        raise

    await task_ws_hub.broadcast_task(user_id, doc)
    if spawn:
        if not await _try_dispatch_to_scheduler(task_id):
            asyncio.create_task(run_task(task_id))
    return _to_response(doc)


async def _try_dispatch_to_scheduler(task_id: str) -> bool:
    """若独立调度 Worker 在线则投递到可靠队列（Web 重启不丢任务），否则降级进程内执行"""
    try:
        from scheduler.dispatcher import JobDispatcher
        from scheduler.jobs import register_all_jobs
        from scheduler.registry import job_registry

        if not job_registry.list_specs():
            register_all_jobs(job_registry)
        dispatcher = JobDispatcher(registry=job_registry)
        if await dispatcher.has_live_worker():
            task_id_new = await dispatcher.dispatch(
                "analysis_task_run",
                {"task_id": task_id},
                idempotency_key=f"analysis_task_run:{task_id}",
            )
            return task_id_new is not None
    except Exception as exc:
        logger.debug("调度队列不可用，降级进程内执行 %s: %s", task_id, exc)
    return False


async def _update_task(task_id: str, updates: Dict[str, Any], broadcast: bool = True) -> Optional[Dict[str, Any]]:
    db = get_mongo_db()
    updates = {**updates, "updated_at": now_tz()}
    await db[V1_TASKS_COLLECTION].update_one({"task_id": task_id}, {"$set": updates})
    doc = await db[V1_TASKS_COLLECTION].find_one({"task_id": task_id})
    if doc and broadcast:
        await task_ws_hub.broadcast_task(str(doc["user_id"]), doc)
    return doc


async def run_task(task_id: str) -> None:
    """后台执行入口（捕获全部异常并落库，绝不产生未处理协程异常）"""
    db = get_mongo_db()
    doc = await db[V1_TASKS_COLLECTION].find_one({"task_id": task_id})
    if not doc or doc.get("status") != "queued":
        return

    started = time.monotonic()
    doc = await _update_task(
        task_id,
        {"status": "running", "progress_pct": 5, "queue_position": 0, "started_at": now_tz()},
    )
    if not doc:
        return

    try:
        if "full_report" in doc.get("sections", []):
            result_ref = await _run_full_analysis(doc)
        else:
            result_ref = await _run_sections(doc)

        cost_ms = int((time.monotonic() - started) * 1000)
        await _update_task(
            task_id,
            {
                "status": "done",
                "progress_pct": 100,
                "result_ref": result_ref,
                "cost_ms": cost_ms,
                "completed_at": now_tz(),
            },
        )
    except V1Error as exc:
        await _update_task(
            task_id,
            {
                "status": "failed",
                "error": exc.message,
                "error_code": exc.code,
                "guide": exc.guide,
                "cost_ms": int((time.monotonic() - started) * 1000),
                "completed_at": now_tz(),
            },
        )
    except Exception as exc:
        logger.exception("v1 任务 %s 执行失败", task_id)
        await _update_task(
            task_id,
            {
                "status": "failed",
                "error": str(exc),
                "error_code": "INTERNAL_SERVER_ERROR",
                "cost_ms": int((time.monotonic() - started) * 1000),
                "completed_at": now_tz(),
            },
        )


async def _run_sections(doc: Dict[str, Any]) -> str:
    from app.services.reports.section_generator import generate_section

    task_id = doc["task_id"]
    sections: List[str] = list(doc.get("sections") or [])
    result_refs: Dict[str, str] = {}
    last_ref = ""

    for idx, sec_id in enumerate(sections):
        await _update_task(
            task_id,
            {
                "progress_pct": 10 + int(idx / max(1, len(sections)) * 80),
                "current_step": f"正在生成 {sec_id} {SECTION_MAP[sec_id]['name']}",
            },
        )
        report_id = await generate_section(
            user_id=str(doc["user_id"]),
            code=str(doc["code"]),
            section_id=sec_id,
            task_id=task_id,
        )
        result_refs[sec_id] = report_id
        last_ref = report_id
        await _update_task(task_id, {"result_refs": result_refs, "result_ref": last_ref})

    total_words = 0
    async for r in get_mongo_db()["v1_reports"].find({"report_id": {"$in": list(result_refs.values())}}, {"word_count": 1}):
        total_words += int(r.get("word_count") or 0)
    await _update_task(task_id, {"word_count": total_words})
    return last_ref


async def _run_full_analysis(doc: Dict[str, Any]) -> str:
    """复用现有 SimpleAnalysisService 执行完整报告，并同步进度到 v1 任务与 /ws/tasks"""
    from app.models.analysis import AnalysisParameters, SingleAnalysisRequest
    from app.services.analysis.simple_analysis_service import get_simple_analysis_service

    task_id = doc["task_id"]
    user_id = str(doc["user_id"])
    language = "en-US" if doc.get("language") == "英文" else "zh-CN"
    analysts = [_TEAM_TO_INTERNAL[a] for a in doc.get("analyst_team", []) if a in _TEAM_TO_INTERNAL]
    if not analysts:
        analysts = ["market", "fundamentals", "news"]

    analysis_date_str = doc.get("analysis_date") or _today_str()
    analysis_dt = datetime.strptime(analysis_date_str, "%Y-%m-%d")

    svc = get_simple_analysis_service()
    request = SingleAnalysisRequest(
        symbol=str(doc["symbol"]),
        parameters=AnalysisParameters(
            analysis_date=analysis_dt,
            selected_analysts=analysts,
            language=language,
        ),
    )
    created = await svc.create_analysis_task(user_id, request)
    legacy_id = str(created["task_id"])
    await _update_task(task_id, {"legacy_task_id": legacy_id, "progress_pct": 10}, broadcast=False)

    db = get_mongo_db()
    stop_watcher = asyncio.Event()

    async def _watch_progress() -> None:
        while not stop_watcher.is_set():
            try:
                legacy = await db["analysis_tasks"].find_one({"task_id": legacy_id})
                if legacy:
                    pct = int(legacy.get("progress") or 0)
                    pct = max(10, min(95, pct))
                    current = await db[V1_TASKS_COLLECTION].find_one({"task_id": task_id}, {"progress_pct": 1})
                    if current and pct > int(current.get("progress_pct", 0)):
                        await _update_task(task_id, {"progress_pct": pct})
            except Exception:
                pass
            try:
                await asyncio.wait_for(stop_watcher.wait(), timeout=1.5)
            except asyncio.TimeoutError:
                pass

    watcher = asyncio.create_task(_watch_progress())
    try:
        await svc.execute_analysis_background(legacy_id, user_id, request)
    finally:
        stop_watcher.set()
        await watcher

    legacy = await db["analysis_tasks"].find_one({"task_id": legacy_id})
    if not legacy or legacy.get("status") != "completed":
        raise RuntimeError(str((legacy or {}).get("last_error") or "完整报告生成失败"))

    result = legacy.get("result") or {}
    analysis_id = result.get("analysis_id")
    if not analysis_id:
        report = await db["analysis_reports"].find_one({"task_id": legacy_id}, {"analysis_id": 1})
        analysis_id = (report or {}).get("analysis_id")
    if not analysis_id:
        raise RuntimeError("分析完成但未找到报告产物 ID")
    return str(analysis_id)


async def _sync_running_progress(doc: Dict[str, Any]) -> Dict[str, Any]:
    """轮询兜底：若关联了旧版任务，读取最新进度"""
    legacy_id = doc.get("legacy_task_id")
    if doc.get("status") == "running" and legacy_id:
        db = get_mongo_db()
        legacy = await db["analysis_tasks"].find_one({"task_id": legacy_id}, {"progress": 1, "status": 1})
        if legacy and legacy.get("progress") is not None:
            pct = max(int(doc.get("progress_pct", 0)), min(95, int(legacy["progress"])))
            doc["progress_pct"] = pct
    return doc


async def list_tasks(
    user_id: str,
    code: Optional[str] = None,
    status: Optional[str] = None,
) -> AnalysisTaskListResponse:
    db = get_mongo_db()
    await ensure_task_indexes()
    query: Dict[str, Any] = {"user_id": user_id}
    if code:
        try:
            query["code"] = normalize_stock_code(code).full_code
        except ValueError as exc:
            raise bad_request(str(exc)) from exc
    if status:
        query["status"] = status

    docs = await db[V1_TASKS_COLLECTION].find(query).sort("created_at", -1).to_list(length=100)
    docs = [await _sync_running_progress(d) for d in docs]
    running = sum(1 for d in docs if d.get("status") == "running")
    return AnalysisTaskListResponse(running=running, tasks=[_to_response(d) for d in docs])


async def get_task(user_id: str, task_id: str) -> AnalysisTaskResponse:
    db = get_mongo_db()
    doc = await db[V1_TASKS_COLLECTION].find_one({"task_id": task_id})
    if not doc or str(doc.get("user_id")) != str(user_id):
        raise not_found("任务不存在")
    doc = await _sync_running_progress(doc)
    return _to_response(doc)


async def cancel_task(user_id: str, task_id: str) -> AnalysisTaskCancelResponse:
    db = get_mongo_db()
    doc = await db[V1_TASKS_COLLECTION].find_one({"task_id": task_id})
    if not doc or str(doc.get("user_id")) != str(user_id):
        raise not_found("任务不存在")
    if doc.get("status") != "queued":
        raise bad_request("仅排队中的任务可取消")

    result = await db[V1_TASKS_COLLECTION].update_one(
        {"task_id": task_id, "user_id": user_id, "status": "queued"},
        {"$set": {"status": "cancelled", "completed_at": now_tz(), "updated_at": now_tz()}},
    )
    if result.modified_count == 0:
        raise bad_request("任务状态已变更，无法取消")

    doc["status"] = "cancelled"
    await task_ws_hub.broadcast_task(user_id, doc)
    return AnalysisTaskCancelResponse(task_id=task_id, status="cancelled", message="已取消")
