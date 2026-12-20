"""
预警触发 WebSocket 枢纽（/ws/alerts）

默认推送本用户全部规则触发事件；也可通过 alert_ids 指定订阅。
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


class AlertWSHub:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.conn_user: Dict[WebSocket, str] = {}
        self.conn_alert_ids: Dict[WebSocket, Optional[Set[str]]] = {}
        self._seq = 0
        self._history: Deque[Dict[str, Any]] = deque(maxlen=300)

    async def register(self, websocket: WebSocket, user_id: str) -> None:
        async with self._lock:
            self.conn_user[websocket] = user_id
            self.conn_alert_ids[websocket] = None

    async def unregister(self, websocket: WebSocket) -> None:
        async with self._lock:
            self.conn_user.pop(websocket, None)
            self.conn_alert_ids.pop(websocket, None)

    async def subscribe(self, websocket: WebSocket, alert_ids: Optional[List[str]] = None, resume_from: Optional[int] = None) -> int:
        async with self._lock:
            ids = {str(a) for a in alert_ids} if alert_ids else None
            self.conn_alert_ids[websocket] = ids
            count = len(ids) if ids else 1

        await self._safe_send(websocket, {"op": "sub_ack", "topic": "alerts", "count": count})
        if resume_from is not None:
            user_id = self.conn_user.get(websocket)
            oldest = self._history[0]["seq"] if self._history else self._seq + 1
            if resume_from < oldest - 1:
                await self._safe_send(websocket, {"op": "resync_required"})
            else:
                for frame in list(self._history):
                    if frame["seq"] > resume_from and frame.get("_user_id") == user_id and self._matches(ids, frame["payload"]):
                        await self._safe_send(websocket, {k: v for k, v in frame.items() if not k.startswith("_")})
        return count

    @staticmethod
    def _matches(ids: Optional[Set[str]], payload: Dict[str, Any]) -> bool:
        if ids is None:
            return True
        if payload.get("alert_id") in ids:
            return True
        return bool(ids.intersection(payload.get("alert_ids") or []))

    async def emit_alert(self, user_id: str, payload: Dict[str, Any]) -> None:
        async with self._lock:
            self._seq += 1
            frame = {
                "type": "alert.triggered",
                "seq": self._seq,
                "ts": now_tz().isoformat(),
                "payload": payload,
                "_user_id": str(user_id),
            }
            self._history.append(frame)
            targets = [
                ws
                for ws, uid in self.conn_user.items()
                if uid == str(user_id) and self._matches(self.conn_alert_ids.get(ws), payload)
            ]
        public = {k: v for k, v in frame.items() if not k.startswith("_")}
        for ws in targets:
            await self._safe_send(ws, public)

    @staticmethod
    async def _safe_send(websocket: WebSocket, message: Dict[str, Any]) -> None:
        try:
            await websocket.send_text(json.dumps(message, ensure_ascii=False))
        except Exception as exc:
            logger.debug("预警 WS 发送失败: %s", exc)


alert_ws_hub = AlertWSHub()
