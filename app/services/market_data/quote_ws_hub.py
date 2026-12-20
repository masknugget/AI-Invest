"""
实时行情订阅 WebSocket 枢纽（/ws/quotes）

- 客户端订阅 {op: 'sub', topic: 'quotes', codes: ['600519.SH', '00700.HK']}
- 服务端下发 quote.tick（含 price / change_pct / turnover / dist_ma20 / boll_position / data_time / degraded）
- 免费兜底源 degraded=true 强制标注，前端据此提示「数据可能延迟」
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Set

from fastapi import WebSocket

from app.core.database import get_mongo_db
from app.services.market_data.daily_bars import compute_watch_indicators, fetch_daily_bars, to_float
from app.services.market_data.symbol_utils import build_db_code_filter, normalize_stock_code, parse_datetime
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

MAX_QUOTE_SUBS = 200


def _market_status(now) -> str:
    if now.weekday() >= 5:
        return "休市"
    minutes = now.hour * 60 + now.minute
    if (9 * 60 + 30 <= minutes <= 11 * 60 + 30) or (13 * 60 <= minutes <= 15 * 60):
        return "盘中"
    return "休市"


async def build_quote_tick(user_id: str, full_code: str) -> Optional[Dict[str, Any]]:
    try:
        norm = normalize_stock_code(full_code)
    except ValueError:
        return None
    db = get_mongo_db()
    doc = await db["market_quotes"].find_one(build_db_code_filter(norm))
    if not doc:
        return None
    price = to_float(doc.get("current_price") or doc.get("price") or doc.get("close"))
    if price is None:
        return None
    change = to_float(doc.get("change"))
    pre_close = to_float(doc.get("pre_close"))
    if change is None and pre_close:
        change = round(price - pre_close, 4)
    raw_pct = to_float(doc.get("pct_chg") if doc.get("pct_chg") is not None else doc.get("change_percent"))
    change_pct = round(raw_pct / 100.0, 6) if raw_pct is not None else 0.0
    tr = to_float(doc.get("turnover_rate"))
    if tr is None:
        turnover = None
    else:
        tr_text = f"{tr:.1f}" if tr >= 1 else f"{tr:.2f}"
        turnover = f"{tr_text.rstrip('0').rstrip('.') or '0'}%"

    bars_map = await fetch_daily_bars([norm.full_code], limit=30)
    dist_ma20, boll_pos = compute_watch_indicators(price, bars_map.get(norm.full_code))
    dt = parse_datetime(doc.get("updated_at") or doc.get("last_sync") or doc.get("trade_date"), norm.timezone) or now_tz()
    now = now_tz()

    return {
        "code": norm.full_code,
        "price": price,
        "change": change if change is not None else 0.0,
        "change_pct": change_pct,
        "turnover": turnover,
        "dist_ma20": dist_ma20,
        "boll_position": boll_pos,
        "data_time": dt.isoformat(),
        "market_status": _market_status(now),
        "source": "ashare_mcp",
        "degraded": True,
    }


class QuoteWSHub:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.conn_user: Dict[WebSocket, str] = {}
        self.conn_codes: Dict[WebSocket, Set[str]] = {}
        self._seq = 0
        self._history: Deque[Dict[str, Any]] = deque(maxlen=300)

    async def register(self, websocket: WebSocket, user_id: str) -> None:
        async with self._lock:
            self.conn_user[websocket] = user_id
            self.conn_codes[websocket] = set()

    async def unregister(self, websocket: WebSocket) -> None:
        async with self._lock:
            self.conn_user.pop(websocket, None)
            self.conn_codes.pop(websocket, None)

    async def subscribed_codes(self, websocket: WebSocket) -> List[str]:
        async with self._lock:
            return list(self.conn_codes.get(websocket, set()))

    async def subscribe(self, websocket: WebSocket, codes: List[str], resume_from: Optional[int] = None) -> int:
        normalized: List[str] = []
        for c in codes:
            try:
                fc = normalize_stock_code(c).full_code
                if fc not in normalized:
                    normalized.append(fc)
            except ValueError:
                continue

        async with self._lock:
            subs = self.conn_codes.setdefault(websocket, set())
            if len(subs.union(normalized)) > MAX_QUOTE_SUBS:
                await self._safe_send(websocket, {"op": "error", "code": "TOO_MANY_SUBS"})
                return len(subs)
            subs.update(normalized)
            count = len(subs)

        await self._safe_send(websocket, {"op": "sub_ack", "topic": "quotes", "count": count})
        if resume_from is not None:
            oldest = self._history[0]["seq"] if self._history else self._seq + 1
            if resume_from < oldest - 1:
                await self._safe_send(websocket, {"op": "resync_required"})
            else:
                for frame in list(self._history):
                    if frame["seq"] > resume_from and frame["payload"].get("code") in normalized:
                        await self._safe_send(websocket, {k: v for k, v in frame.items() if not k.startswith("_")})

        user_id = self.conn_user.get(websocket, "")
        for fc in normalized:
            await self.push_tick(websocket, user_id, fc)
        return count

    async def unsubscribe(self, websocket: WebSocket, codes: List[str]) -> None:
        async with self._lock:
            subs = self.conn_codes.get(websocket, set())
            for c in codes:
                try:
                    subs.discard(normalize_stock_code(c).full_code)
                except ValueError:
                    continue

    async def push_tick(self, websocket: WebSocket, user_id: str, full_code: str) -> None:
        tick = await build_quote_tick(user_id, full_code)
        if tick is None:
            return
        async with self._lock:
            self._seq += 1
            frame = {
                "type": "quote.tick",
                "seq": self._seq,
                "ts": now_tz().isoformat(),
                "payload": tick,
            }
            self._history.append(frame)
        await self._safe_send(websocket, frame)

    @staticmethod
    async def _safe_send(websocket: WebSocket, message: Dict[str, Any]) -> None:
        try:
            await websocket.send_text(json.dumps(message, ensure_ascii=False))
        except Exception as exc:
            logger.debug("行情 WS 发送失败: %s", exc)


quote_ws_hub = QuoteWSHub()
