"""
/api/v1 WebSocket 通道（已交付 /ws/dashboard、/ws/tasks、/ws/chat；后续阶段扩展 alerts/consults/quotes）

鉴权方式（对齐接口文档 4.0 节）：
- ws://host/ws/<channel>?token=<JWT>&resume_from=<seq>
- 或 Sec-WebSocket-Protocol: bearer.<token>
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.database import get_mongo_db
from app.services.alerts.alert_ws_hub import alert_ws_hub
from app.services.analysis.task_orchestrator import list_tasks
from app.services.analysis.task_ws_hub import task_ws_hub
from app.services.auth.auth_service import AuthService
from app.services.chat.chat_ws_hub import chat_ws_hub
from app.services.consults.consult_ws_hub import consult_ws_hub
from app.services.consults.repository import CONSULT_RECORDS_COLLECTION
from app.services.dashboard.ws_hub import VALID_MARKETS, dashboard_ws_hub
from app.services.market_data.quote_ws_hub import quote_ws_hub
from app.services.market_data.symbol_utils import normalize_stock_code

logger = logging.getLogger("webapi.websocket.v1")

router = APIRouter()

_SUBSCRIBE_TIMEOUT_SECONDS = 10.0
_REFRESH_INTERVAL_SECONDS = 5.0
_MAX_SUBSCRIPTIONS = 200


def _extract_ws_token(websocket: WebSocket) -> tuple[Optional[str], Optional[str]]:
    """返回 (token, accepted_subprotocol)"""
    token = websocket.query_params.get("token")
    offered = websocket.headers.get("sec-websocket-protocol", "")
    for part in [p.strip() for p in offered.split(",") if p.strip()]:
        if part.lower().startswith("bearer."):
            if not token:
                token = part.split(".", 1)[1]
            return token, part
        if part.lower() == "bearer":
            return token, part
    return token, None


async def _resolve_ws_user_id(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    token_data = AuthService.verify_token(token)
    if not token_data or not token_data.sub:
        return None
    db = get_mongo_db()
    user = await db["users"].find_one({"username": token_data.sub}, {"_id": 1, "is_active": 1})
    if not user or user.get("is_active") is False:
        return None
    return str(user["_id"])


@router.websocket("/ws/dashboard")
async def websocket_dashboard(websocket: WebSocket) -> None:
    token, subprotocol = _extract_ws_token(websocket)
    user_id = await _resolve_ws_user_id(token)
    if not user_id:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    if subprotocol:
        await websocket.accept(subprotocol=subprotocol)
    else:
        await websocket.accept()

    await dashboard_ws_hub.register(websocket, user_id)
    resume_from_raw = websocket.query_params.get("resume_from")
    resume_from = int(resume_from_raw) if resume_from_raw and resume_from_raw.lstrip("-").isdigit() else None

    async def _refresh_loop() -> None:
        try:
            while True:
                await asyncio.sleep(_REFRESH_INTERVAL_SECONDS)
                markets = await dashboard_ws_hub.subscribed_markets(websocket)
                for market in markets:
                    await dashboard_ws_hub.push_to_connection(websocket, market)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("看板 WS 刷新循环结束: %s", exc)

    refresh_task: Optional[asyncio.Task] = None
    subscribed_once = False
    try:
        while True:
            timeout = None if subscribed_once else _SUBSCRIBE_TIMEOUT_SECONDS
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=timeout)
            except asyncio.TimeoutError:
                await websocket.close(code=1008, reason="Subscription required within 10s")
                break

            try:
                msg = json.loads(raw)
            except (TypeError, ValueError):
                await websocket.send_json({"op": "error", "code": "INVALID_FRAME"})
                continue

            op = msg.get("op")
            if op == "ping":
                await websocket.send_json({"op": "pong", "t": msg.get("t")})
                continue

            if op == "sub":
                topic = msg.get("topic")
                market = str(msg.get("market") or "cn").lower()
                if topic != "dashboard" or market not in VALID_MARKETS:
                    await websocket.send_json({"op": "error", "code": "INVALID_TOPIC"})
                    continue
                current = await dashboard_ws_hub.subscribed_markets(websocket)
                if market not in current and len(current) >= _MAX_SUBSCRIPTIONS:
                    await websocket.send_json({"op": "error", "code": "TOO_MANY_SUBS"})
                    continue
                await dashboard_ws_hub.subscribe(websocket, market, resume_from=resume_from)
                resume_from = None
                if not subscribed_once:
                    subscribed_once = True
                    refresh_task = asyncio.create_task(_refresh_loop())
                continue

            if op == "unsub":
                market = str(msg.get("market") or "").lower()
                await dashboard_ws_hub.unsubscribe(websocket, market)
                await websocket.send_json({"op": "unsub_ack", "topic": "dashboard", "market": market})
                continue

            if op == "resync":
                for market in await dashboard_ws_hub.subscribed_markets(websocket):
                    await dashboard_ws_hub.push_to_connection(websocket, market)
                continue

            await websocket.send_json({"op": "error", "code": "UNKNOWN_OP"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("看板 WS 连接异常: %s", exc)
    finally:
        if refresh_task is not None:
            refresh_task.cancel()
            try:
                await refresh_task
            except asyncio.CancelledError:
                pass
        await dashboard_ws_hub.unregister(websocket)


@router.websocket("/ws/tasks")
async def websocket_tasks(websocket: WebSocket) -> None:
    """任务进度广播：订阅 {op: 'sub', topic: 'tasks', task_ids?: [...], code?: '600519.SH'}"""
    token, subprotocol = _extract_ws_token(websocket)
    user_id = await _resolve_ws_user_id(token)
    if not user_id:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    if subprotocol:
        await websocket.accept(subprotocol=subprotocol)
    else:
        await websocket.accept()

    await task_ws_hub.register(websocket, user_id)
    resume_from_raw = websocket.query_params.get("resume_from")
    resume_from = int(resume_from_raw) if resume_from_raw and resume_from_raw.lstrip("-").isdigit() else None
    subscribed_once = False

    try:
        while True:
            timeout = None if subscribed_once else _SUBSCRIBE_TIMEOUT_SECONDS
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=timeout)
            except asyncio.TimeoutError:
                await websocket.close(code=1008, reason="Subscription required within 10s")
                break

            try:
                msg = json.loads(raw)
            except (TypeError, ValueError):
                await websocket.send_json({"op": "error", "code": "INVALID_FRAME"})
                continue

            op = msg.get("op")
            if op == "ping":
                await websocket.send_json({"op": "pong", "t": msg.get("t")})
                continue

            if op == "sub":
                if msg.get("topic") != "tasks":
                    await websocket.send_json({"op": "error", "code": "INVALID_TOPIC"})
                    continue
                task_ids = msg.get("task_ids") if isinstance(msg.get("task_ids"), list) else None
                code = msg.get("code")
                if code:
                    try:
                        code = normalize_stock_code(str(code)).full_code
                    except ValueError:
                        await websocket.send_json({"op": "error", "code": "INVALID_CODE"})
                        continue
                await task_ws_hub.subscribe(websocket, task_ids=task_ids, code=code, resume_from=resume_from)
                resume_from = None
                subscribed_once = True

                # 订阅后立即下发当前匹配任务的最新状态快照（兜底）
                snapshot = await list_tasks(user_id, code=code)
                for task in snapshot.tasks:
                    if task_ids and task.task_id not in task_ids:
                        continue
                    await task_ws_hub.broadcast_task(
                        user_id,
                        {
                            "task_id": task.task_id,
                            "code": task.code,
                            "title": task.title,
                            "status": task.status,
                            "progress_pct": task.progress_pct,
                            "queue_position": task.queue_position,
                            "eta_seconds": task.eta_seconds,
                            "result_ref": task.result_ref,
                            "error": task.error,
                        },
                    )
                continue

            if op == "unsub":
                await task_ws_hub.unregister(websocket)
                await task_ws_hub.register(websocket, user_id)
                await websocket.send_json({"op": "unsub_ack", "topic": "tasks"})
                continue

            await websocket.send_json({"op": "error", "code": "UNKNOWN_OP"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("任务 WS 连接异常: %s", exc)
    finally:
        await task_ws_hub.unregister(websocket)


@router.websocket("/ws/chat")
async def websocket_chat(websocket: WebSocket) -> None:
    """对话流式通道：订阅 {op: 'sub', topic: 'chat', session_id: 's_42'}，回答仍由 POST /chat 触发"""
    token, subprotocol = _extract_ws_token(websocket)
    user_id = await _resolve_ws_user_id(token)
    if not user_id:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    if subprotocol:
        await websocket.accept(subprotocol=subprotocol)
    else:
        await websocket.accept()

    await chat_ws_hub.register(websocket, user_id)
    resume_from_raw = websocket.query_params.get("resume_from")
    resume_from = int(resume_from_raw) if resume_from_raw and resume_from_raw.lstrip("-").isdigit() else None
    subscribed_once = False

    try:
        while True:
            timeout = None if subscribed_once else _SUBSCRIBE_TIMEOUT_SECONDS
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=timeout)
            except asyncio.TimeoutError:
                await websocket.close(code=1008, reason="Subscription required within 10s")
                break

            try:
                msg = json.loads(raw)
            except (TypeError, ValueError):
                await websocket.send_json({"op": "error", "code": "INVALID_FRAME"})
                continue

            op = msg.get("op")
            if op == "ping":
                await websocket.send_json({"op": "pong", "t": msg.get("t")})
                continue

            if op == "sub":
                session_id = str(msg.get("session_id") or "").strip()
                if msg.get("topic") != "chat" or not session_id:
                    await websocket.send_json({"op": "error", "code": "INVALID_TOPIC"})
                    continue
                await chat_ws_hub.subscribe(websocket, session_id, resume_from=resume_from)
                resume_from = None
                subscribed_once = True
                continue

            if op == "unsub":
                session_id = str(msg.get("session_id") or "").strip()
                await chat_ws_hub.unsubscribe(websocket, session_id)
                await websocket.send_json({"op": "unsub_ack", "topic": "chat", "session_id": session_id})
                continue

            await websocket.send_json({"op": "error", "code": "UNKNOWN_OP"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("对话 WS 连接异常: %s", exc)
    finally:
        await chat_ws_hub.unregister(websocket)


@router.websocket("/ws/alerts")
async def websocket_alerts(websocket: WebSocket) -> None:
    """预警触发通知：订阅 {op: 'sub', topic: 'alerts', alert_ids?: ['a_102']}"""
    token, subprotocol = _extract_ws_token(websocket)
    user_id = await _resolve_ws_user_id(token)
    if not user_id:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    if subprotocol:
        await websocket.accept(subprotocol=subprotocol)
    else:
        await websocket.accept()

    await alert_ws_hub.register(websocket, user_id)
    resume_from_raw = websocket.query_params.get("resume_from")
    resume_from = int(resume_from_raw) if resume_from_raw and resume_from_raw.lstrip("-").isdigit() else None
    subscribed_once = False

    try:
        while True:
            timeout = None if subscribed_once else _SUBSCRIBE_TIMEOUT_SECONDS
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=timeout)
            except asyncio.TimeoutError:
                await websocket.close(code=1008, reason="Subscription required within 10s")
                break

            try:
                msg = json.loads(raw)
            except (TypeError, ValueError):
                await websocket.send_json({"op": "error", "code": "INVALID_FRAME"})
                continue

            op = msg.get("op")
            if op == "ping":
                await websocket.send_json({"op": "pong", "t": msg.get("t")})
                continue

            if op == "sub":
                if msg.get("topic") != "alerts":
                    await websocket.send_json({"op": "error", "code": "INVALID_TOPIC"})
                    continue
                alert_ids = msg.get("alert_ids") if isinstance(msg.get("alert_ids"), list) else None
                await alert_ws_hub.subscribe(websocket, alert_ids=alert_ids, resume_from=resume_from)
                resume_from = None
                subscribed_once = True
                continue

            if op == "unsub":
                await alert_ws_hub.unregister(websocket)
                await alert_ws_hub.register(websocket, user_id)
                await websocket.send_json({"op": "unsub_ack", "topic": "alerts"})
                continue

            await websocket.send_json({"op": "error", "code": "UNKNOWN_OP"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("预警 WS 连接异常: %s", exc)
    finally:
        await alert_ws_hub.unregister(websocket)


@router.websocket("/ws/consults")
async def websocket_consults(websocket: WebSocket) -> None:
    """会诊进度直播：订阅 {op: 'sub', topic: 'consults', consult_id: 'c_612'}"""
    token, subprotocol = _extract_ws_token(websocket)
    user_id = await _resolve_ws_user_id(token)
    if not user_id:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    if subprotocol:
        await websocket.accept(subprotocol=subprotocol)
    else:
        await websocket.accept()

    await consult_ws_hub.register(websocket, user_id)
    resume_from_raw = websocket.query_params.get("resume_from")
    resume_from = int(resume_from_raw) if resume_from_raw and resume_from_raw.lstrip("-").isdigit() else None
    subscribed_once = False

    try:
        while True:
            timeout = None if subscribed_once else _SUBSCRIBE_TIMEOUT_SECONDS
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=timeout)
            except asyncio.TimeoutError:
                await websocket.close(code=1008, reason="Subscription required within 10s")
                break

            try:
                msg = json.loads(raw)
            except (TypeError, ValueError):
                await websocket.send_json({"op": "error", "code": "INVALID_FRAME"})
                continue

            op = msg.get("op")
            if op == "ping":
                await websocket.send_json({"op": "pong", "t": msg.get("t")})
                continue

            if op == "sub":
                consult_id = str(msg.get("consult_id") or "").strip()
                if msg.get("topic") != "consults" or not consult_id:
                    await websocket.send_json({"op": "error", "code": "INVALID_TOPIC"})
                    continue
                # 校验会诊归属
                doc = await get_mongo_db()[CONSULT_RECORDS_COLLECTION].find_one({"consult_id": consult_id, "user_id": user_id})
                if not doc:
                    await websocket.send_json({"op": "error", "code": "NOT_FOUND"})
                    continue
                await consult_ws_hub.subscribe(websocket, consult_id, resume_from=resume_from)
                resume_from = None
                subscribed_once = True

                # 若会诊已完成，补发汇总帧便于晚订阅客户端直接渲染
                if doc.get("status") == "已完成" and doc.get("summary"):
                    await consult_ws_hub.emit(
                        user_id,
                        consult_id,
                        "consult.summary",
                        {
                            "summary": doc["summary"],
                            "divergence_flag": doc["summary"].get("divergence_flag", False),
                            "divergence_detail": doc["summary"].get("divergence_detail"),
                            "gate_record": doc["summary"].get("gate_record"),
                            "elapsed": doc.get("elapsed"),
                        },
                    )
                continue

            if op == "unsub":
                await consult_ws_hub.unregister(websocket)
                await consult_ws_hub.register(websocket, user_id)
                await websocket.send_json({"op": "unsub_ack", "topic": "consults"})
                continue

            await websocket.send_json({"op": "error", "code": "UNKNOWN_OP"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("会诊 WS 连接异常: %s", exc)
    finally:
        await consult_ws_hub.unregister(websocket)


@router.websocket("/ws/quotes")
async def websocket_quotes(websocket: WebSocket) -> None:
    """实时行情订阅：{op: 'sub', topic: 'quotes', codes: ['600519.SH', '00700.HK']}，3s 合批刷新"""
    token, subprotocol = _extract_ws_token(websocket)
    user_id = await _resolve_ws_user_id(token)
    if not user_id:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    if subprotocol:
        await websocket.accept(subprotocol=subprotocol)
    else:
        await websocket.accept()

    await quote_ws_hub.register(websocket, user_id)
    resume_from_raw = websocket.query_params.get("resume_from")
    resume_from = int(resume_from_raw) if resume_from_raw and resume_from_raw.lstrip("-").isdigit() else None

    async def _quote_loop() -> None:
        try:
            while True:
                await asyncio.sleep(3.0)
                for fc in await quote_ws_hub.subscribed_codes(websocket):
                    await quote_ws_hub.push_tick(websocket, user_id, fc)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("行情 WS 刷新结束: %s", exc)

    loop_task: Optional[asyncio.Task] = None
    try:
        while True:
            timeout = None if loop_task is not None else _SUBSCRIBE_TIMEOUT_SECONDS
            try:
                raw = await asyncio.wait_for(websocket.receive_text(), timeout=timeout)
            except asyncio.TimeoutError:
                await websocket.close(code=1008, reason="Subscription required within 10s")
                break

            try:
                msg = json.loads(raw)
            except (TypeError, ValueError):
                await websocket.send_json({"op": "error", "code": "INVALID_FRAME"})
                continue

            op = msg.get("op")
            if op == "ping":
                await websocket.send_json({"op": "pong", "t": msg.get("t")})
                continue

            if op == "sub":
                codes = msg.get("codes") if isinstance(msg.get("codes"), list) else []
                if msg.get("topic") != "quotes" or not codes:
                    await websocket.send_json({"op": "error", "code": "INVALID_TOPIC"})
                    continue
                await quote_ws_hub.subscribe(websocket, codes, resume_from=resume_from)
                resume_from = None
                if loop_task is None:
                    loop_task = asyncio.create_task(_quote_loop())
                continue

            if op == "unsub":
                codes = msg.get("codes") if isinstance(msg.get("codes"), list) else []
                await quote_ws_hub.unsubscribe(websocket, codes)
                await websocket.send_json({"op": "unsub_ack", "topic": "quotes", "count": len(await quote_ws_hub.subscribed_codes(websocket))})
                continue

            await websocket.send_json({"op": "error", "code": "UNKNOWN_OP"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("行情 WS 连接异常: %s", exc)
    finally:
        if loop_task is not None:
            loop_task.cancel()
            try:
                await loop_task
            except asyncio.CancelledError:
                pass
        await quote_ws_hub.unregister(websocket)
