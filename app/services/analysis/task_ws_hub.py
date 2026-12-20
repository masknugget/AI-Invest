"""
分析任务进度 WebSocket 枢纽（/ws/tasks）

事件类型：task.queued / task.progress / task.done / task.failed
支持按 task_ids 或 code 订阅；未指定过滤条件时订阅本用户全部任务。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Set

from fastapi import WebSocket

from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)


class TaskWSHub:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.conn_user: Dict[WebSocket, str] = {}
        self.conn_filters: Dict[WebSocket, Dict[str, Any]] = {}
        self._seq = 0
        self._history: Deque[Dict[str, Any]] = deque(maxlen=500)

    async def register(self, websocket: WebSocket, user_id: str) -> None:
        async with self._lock:
            self.conn_user[websocket] = user_id
            self.conn_filters[websocket] = {"all": False, "task_ids": set(), "codes": set()}

    async def unregister(self, websocket: WebSocket) -> None:
        async with self._lock:
            self.conn_user.pop(websocket, None)
            self.conn_filters.pop(websocket, None)

    async def subscribe(
        self,
        websocket: WebSocket,
        task_ids: Optional[List[str]] = None,
        code: Optional[str] = None,
        resume_from: Optional[int] = None,
    ) -> int:
        async with self._lock:
            flt = self.conn_filters.setdefault(websocket, {"all": False, "task_ids": set(), "codes": set()})
            if task_ids:
                flt["task_ids"].update(str(t) for t in task_ids)
            elif code:
                flt["codes"].add(str(code))
            else:
                flt["all"] = True
            total_subs = 1 if flt["all"] else len(flt["task_ids"]) + len(flt["codes"])

        await self._safe_send(websocket, {"op": "sub_ack", "topic": "tasks", "count": total_subs})

        if resume_from is not None:
            user_id = self.conn_user.get(websocket)
            oldest = self._history[0]["seq"] if self._history else self._seq + 1
            if resume_from < oldest - 1:
                await self._safe_send(websocket, {"op": "resync_required"})
            else:
                for frame in list(self._history):
                    if frame["seq"] > resume_from and frame.get("_user_id") == user_id and self._matches(websocket, frame["payload"]):
                        await self._safe_send(websocket, self._public_frame(frame))
        return total_subs

    def _matches(self, websocket: WebSocket, payload: Dict[str, Any]) -> bool:
        flt = self.conn_filters.get(websocket)
        if not flt:
            return False
        if flt.get("all"):
            return True
        if payload.get("task_id") in flt["task_ids"]:
            return True
        if payload.get("code") in flt["codes"]:
            return True
        return False

    @staticmethod
    def _public_frame(frame: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in frame.items() if not k.startswith("_")}

    async def broadcast_task(self, user_id: str, task_doc: Dict[str, Any]) -> None:
        status = task_doc.get("status")
        event_type = {
            "done": "task.done",
            "failed": "task.failed",
            "queued": "task.queued",
        }.get(status, "task.progress")

        payload: Dict[str, Any] = {
            "task_id": task_doc.get("task_id"),
            "code": task_doc.get("code"),
            "title": task_doc.get("title"),
            "status": status,
            "progress_pct": int(task_doc.get("progress_pct", 0)),
            "queue_position": int(task_doc.get("queue_position", 0)),
            "eta_seconds": task_doc.get("eta_seconds"),
            "result_ref": task_doc.get("result_ref"),
        }
        if status == "done":
            if task_doc.get("word_count") is not None:
                payload["word_count"] = task_doc["word_count"]
            if task_doc.get("cost_ms") is not None:
                payload["cost_ms"] = task_doc["cost_ms"]
        if status == "failed":
            payload["error"] = {
                "code": task_doc.get("error_code") or "INTERNAL_SERVER_ERROR",
                "message": task_doc.get("error") or "任务执行失败",
                "guide": task_doc.get("guide"),
            }

        async with self._lock:
            self._seq += 1
            frame = {
                "type": event_type,
                "seq": self._seq,
                "ts": now_tz().isoformat(),
                "payload": payload,
                "_user_id": str(user_id),
            }
            self._history.append(frame)
            targets = [
                ws
                for ws, uid in self.conn_user.items()
                if uid == str(user_id) and self._matches(ws, payload)
            ]

        for ws in targets:
            await self._safe_send(ws, self._public_frame(frame))

    @staticmethod
    async def _safe_send(websocket: WebSocket, message: Dict[str, Any]) -> None:
        try:
            await websocket.send_text(json.dumps(message, ensure_ascii=False))
        except Exception as exc:
            logger.debug("任务 WS 发送失败: %s", exc)


task_ws_hub = TaskWSHub()
