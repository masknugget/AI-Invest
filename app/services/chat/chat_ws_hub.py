"""
对话流式输出 WebSocket 枢纽（/ws/chat）

事件类型：chat.chain（六步链路节点） / chat.chunk（流式增量） / chat.done（引用与边界提示）
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from typing import Any, Deque, Dict, Optional, Set

from fastapi import WebSocket

from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)


class ChatWSHub:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.conn_user: Dict[WebSocket, str] = {}
        self.conn_sessions: Dict[WebSocket, Set[str]] = {}
        self._seq = 0
        self._history: Deque[Dict[str, Any]] = deque(maxlen=500)

    async def register(self, websocket: WebSocket, user_id: str) -> None:
        async with self._lock:
            self.conn_user[websocket] = user_id
            self.conn_sessions[websocket] = set()

    async def unregister(self, websocket: WebSocket) -> None:
        async with self._lock:
            self.conn_user.pop(websocket, None)
            self.conn_sessions.pop(websocket, None)

    async def subscribe(self, websocket: WebSocket, session_id: str, resume_from: Optional[int] = None) -> int:
        async with self._lock:
            sessions = self.conn_sessions.setdefault(websocket, set())
            sessions.add(session_id)
            count = len(sessions)
        await self._safe_send(websocket, {"op": "sub_ack", "topic": "chat", "count": count})

        if resume_from is not None:
            user_id = self.conn_user.get(websocket)
            oldest = self._history[0]["seq"] if self._history else self._seq + 1
            if resume_from < oldest - 1:
                await self._safe_send(websocket, {"op": "resync_required"})
            else:
                for frame in list(self._history):
                    if frame["seq"] > resume_from and frame.get("_user_id") == user_id and frame["payload"].get("session_id") == session_id:
                        await self._safe_send(websocket, {k: v for k, v in frame.items() if not k.startswith("_")})
        return count

    async def unsubscribe(self, websocket: WebSocket, session_id: str) -> None:
        async with self._lock:
            self.conn_sessions.get(websocket, set()).discard(session_id)

    async def emit(self, user_id: str, session_id: str, event_type: str, payload: Dict[str, Any]) -> None:
        async with self._lock:
            self._seq += 1
            frame = {
                "type": event_type,
                "seq": self._seq,
                "ts": now_tz().isoformat(),
                "payload": {"session_id": session_id, **payload},
                "_user_id": str(user_id),
            }
            self._history.append(frame)
            targets = [
                ws
                for ws, uid in self.conn_user.items()
                if uid == str(user_id) and session_id in self.conn_sessions.get(ws, set())
            ]
        public = {k: v for k, v in frame.items() if not k.startswith("_")}
        for ws in targets:
            await self._safe_send(ws, public)

    @staticmethod
    async def _safe_send(websocket: WebSocket, message: Dict[str, Any]) -> None:
        try:
            await websocket.send_text(json.dumps(message, ensure_ascii=False))
        except Exception as exc:
            logger.debug("对话 WS 发送失败: %s", exc)


chat_ws_hub = ChatWSHub()
