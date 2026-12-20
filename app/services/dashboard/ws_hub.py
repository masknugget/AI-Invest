"""
智能看板 WebSocket 连接枢纽（/ws/dashboard）

- 统一信封 {type, seq, ts, payload}
- 支持 resume_from 断线补拉（内存环形缓冲 200 条）
- PUT /dashboard/config 保存后主动向该用户订阅连接推送全量 dashboard.update
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Set

from fastapi import WebSocket

from app.core.v1_response import V1Error
from app.models.dashboard import DashboardCard
from app.services.dashboard.config_service import DEFAULT_CARDS, dashboard_config_service
from app.services.dashboard.hot_service import get_hot_stocks
from app.services.dashboard.market_service import get_market_overview
from app.services.dashboard.moves_service import get_intraday_moves
from app.services.dashboard.sector_service import get_sector_performance
from app.services.dashboard.sentiment_engine import get_market_sentiment
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

VALID_MARKETS = {"cn", "hk", "us"}


async def build_dashboard_cards(user_id: str, market: str) -> List[Dict[str, Any]]:
    config = await dashboard_config_service.get_config(user_id)
    cards_cfg = [c for c in config.cards if c.market == market]
    if not cards_cfg:
        cards_cfg = [DashboardCard(**{**c, "market": market}) for c in DEFAULT_CARDS]

    overview = None
    cards: List[Dict[str, Any]] = []
    for card in sorted(cards_cfg, key=lambda c: c.order):
        cid = card.id
        try:
            if cid in {"index_overview", "spx", "ixic", "dji", "hxc", "vix", "sh000001", "sz399001", "sz399006", "sh000300", "hsi", "hstech"}:
                if overview is None:
                    overview = await get_market_overview(market, user_id)
                if cid == "index_overview":
                    for idx in overview.indices:
                        cards.append(
                            {
                                "id": idx.id,
                                "name": idx.name,
                                "value": idx.value,
                                "change_pct": idx.change_pct,
                                "data_time": overview.data_time,
                            }
                        )
                    cards.append(
                        {
                            "id": "breadth",
                            "advance_count": overview.advance_count,
                            "decline_count": overview.decline_count,
                            "flat_count": overview.flat_count,
                            "total_amount": overview.total_amount,
                            "data_time": overview.data_time,
                        }
                    )
                else:
                    matched = next((i for i in overview.indices if i.id == cid), None)
                    if matched:
                        cards.append(
                            {
                                "id": matched.id,
                                "name": matched.name,
                                "value": matched.value,
                                "change_pct": matched.change_pct,
                                "data_time": overview.data_time,
                            }
                        )
            elif cid in {"sentiment_radar", "sentiment"}:
                try:
                    sent = await get_market_sentiment(market, user_id)
                    cards.append(
                        {
                            "id": "sentiment",
                            "composite": sent.composite,
                            "label": sent.label,
                            "dimensions": sent.dimensions.model_dump(by_alias=True),
                            "data_time": sent.data_time,
                        }
                    )
                except V1Error as exc:
                    cards.append({"id": "sentiment", "status": exc.code, "message": exc.message})
            elif cid == "sector_strength":
                sec = await get_sector_performance(market, user_id)
                cards.append(
                    {
                        "id": cid,
                        "strongest": sec.strongest,
                        "weakest": sec.weakest,
                        "sectors": [s.model_dump() for s in sec.sectors],
                    }
                )
            elif cid == "intraday_moves":
                moves = await get_intraday_moves(market, user_id)
                cards.append({"id": cid, "count": moves.count, "items": [m.model_dump() for m in moves.items]})
            elif cid == "hot_stocks":
                hot = await get_hot_stocks(market, user_id)
                cards.append({"id": cid, "source": hot.source, "items": [h.model_dump() for h in hot.items]})
            else:
                cards.append({"id": cid, "title": card.title, "market": card.market, "status": "configured"})
        except V1Error as exc:
            cards.append({"id": cid, "status": exc.code, "message": exc.message})
        except Exception as exc:
            logger.warning("构建看板卡片 %s 失败: %s", cid, exc)
            cards.append({"id": cid, "status": "ERROR", "message": "卡片数据加载失败"})
    return cards


class DashboardWSHub:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self.user_connections: Dict[str, Set[WebSocket]] = {}
        self.conn_user: Dict[WebSocket, str] = {}
        self.conn_markets: Dict[WebSocket, Set[str]] = {}
        self._seq = 0
        self._history: Deque[Dict[str, Any]] = deque(maxlen=200)

    async def register(self, websocket: WebSocket, user_id: str) -> None:
        async with self._lock:
            self.user_connections.setdefault(user_id, set()).add(websocket)
            self.conn_user[websocket] = user_id
            self.conn_markets[websocket] = set()

    async def unregister(self, websocket: WebSocket) -> None:
        async with self._lock:
            user_id = self.conn_user.pop(websocket, None)
            self.conn_markets.pop(websocket, None)
            if user_id and user_id in self.user_connections:
                self.user_connections[user_id].discard(websocket)
                if not self.user_connections[user_id]:
                    del self.user_connections[user_id]

    async def subscribed_markets(self, websocket: WebSocket) -> Set[str]:
        async with self._lock:
            return set(self.conn_markets.get(websocket, set()))

    async def subscribe(self, websocket: WebSocket, market: str, resume_from: Optional[int] = None) -> None:
        async with self._lock:
            markets = self.conn_markets.setdefault(websocket, set())
            if market not in markets and len(markets) >= 200:
                await self._safe_send(websocket, {"op": "error", "code": "TOO_MANY_SUBS"})
                return
            markets.add(market)
            count = len(markets)

        await self._safe_send(websocket, {"op": "sub_ack", "topic": "dashboard", "count": count})

        if resume_from is not None:
            oldest = self._history[0]["seq"] if self._history else self._seq + 1
            if resume_from < oldest - 1:
                await self._safe_send(websocket, {"op": "resync_required"})
            else:
                for frame in list(self._history):
                    if frame["seq"] > resume_from and frame["payload"].get("market") == market:
                        await self._safe_send(websocket, frame)

        await self.push_to_connection(websocket, market)

    async def unsubscribe(self, websocket: WebSocket, market: str) -> None:
        async with self._lock:
            self.conn_markets.get(websocket, set()).discard(market)

    async def _send_frame(self, websocket: WebSocket, market: str, cards: List[Dict[str, Any]]) -> None:
        async with self._lock:
            self._seq += 1
            frame = {
                "type": "dashboard.update",
                "seq": self._seq,
                "ts": now_tz().isoformat(),
                "payload": {"market": market, "cards": cards},
            }
            self._history.append(frame)
        await self._safe_send(websocket, frame)

    async def push_to_connection(self, websocket: WebSocket, market: str) -> None:
        user_id = self.conn_user.get(websocket)
        if not user_id:
            return
        cards = await build_dashboard_cards(user_id, market)
        await self._send_frame(websocket, market, cards)

    async def notify_config_changed(self, user_id: str) -> None:
        async with self._lock:
            connections = list(self.user_connections.get(user_id, set()))
            targets = [(ws, list(self.conn_markets.get(ws, set()))) for ws in connections]
        for ws, markets in targets:
            for market in markets:
                await self.push_to_connection(ws, market)

    async def refresh_user(self, user_id: str) -> None:
        await self.notify_config_changed(user_id)

    @staticmethod
    async def _safe_send(websocket: WebSocket, message: Dict[str, Any]) -> None:
        try:
            await websocket.send_text(json.dumps(message, ensure_ascii=False))
        except Exception as exc:
            logger.debug("WS 发送失败: %s", exc)


dashboard_ws_hub = DashboardWSHub()
