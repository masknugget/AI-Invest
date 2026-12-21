"""
Phase 5 接口单元/契约/WebSocket 测试（标准库 unittest，零额外依赖）

覆盖：
- B5.1 专家团队（2 个操作）：按场景列表、人格底线、隔离会话与开场白
- B5.2 会诊（2 个操作 + /ws/consults）：团长路由、并行隔离作答、虚假共识闸门重写、分歧呈现、归属隔离
- B5.3 模拟盘 Bot（10 个操作）：NL→DSL 编译与合规 422、签名校验创建、日频撮合、幂等、熔断、账本、暂停/恢复/不可逆 kill
- B5.4 条件单与分享（2 个操作）：首单人工确认、二次单自动下发沙箱、分享漏斗统计
- 全量契约：71 个 REST 操作全部实现并通过 OpenAPI 校验

运行方式：
    .venv\\Scripts\\python.exe -m unittest tests.test_v1.test_phase5_v1 -v
"""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bson import ObjectId
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.v1_response import V1Error, v1_error_handler, v1_http_exception_handler, v1_request_validation_handler
from app.middleware.request_id import RequestIDMiddleware
from app.models.bot import BotCompileRequest
from app.routers.auth_db import get_current_user
from app.routers.v1 import router as v1_router
from app.services.auth.auth_service import AuthService
from app.services.bots import compiler as bot_compiler
from app.services.bots.engine import run_bot_daily
from app.services.chat import pipeline as chat_pipeline
from app.services.consults import orchestrator as consult_orchestrator
from app.services.consults.consult_ws_hub import ConsultWSHub, consult_ws_hub
from app.services.consults.gatekeeper import enforce_gate, find_false_consensus
from app.services.dashboard.hot_service import clear_hot_cache
from app.services.dashboard.sentiment_engine import clear_sentiment_cache
from app.services.dashboard.snapshot import clear_snapshot_cache
from app.services.market_data.search_service import clear_search_cache
from app.utils.timezone import now_tz

try:
    from .fakes import FakeDatabase, FakeRedis
except ImportError:
    from fakes import FakeDatabase, FakeRedis

TEST_USER_ID = str(ObjectId())
OTHER_USER_ID = str(ObjectId())


class FakeMongoClient:
    def __init__(self, main_db: FakeDatabase):
        self.main_db = main_db
        self.other_dbs: Dict[str, FakeDatabase] = {}

    def __getitem__(self, name: str) -> FakeDatabase:
        if name == "tradingagents":
            return self.main_db
        return self.other_dbs.setdefault(name, FakeDatabase())


class FakeWS:
    def __init__(self) -> None:
        self.frames: List[Dict[str, Any]] = []

    async def send_text(self, text: str) -> None:
        self.frames.append(json.loads(text))


def create_test_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.add_exception_handler(V1Error, v1_error_handler)
    app.add_exception_handler(StarletteHTTPException, v1_http_exception_handler)
    app.add_exception_handler(RequestValidationError, v1_request_validation_handler)
    app.include_router(v1_router, prefix="/api/v1")
    return app


class Phase5V1TestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        clear_snapshot_cache()
        clear_sentiment_cache()
        clear_hot_cache()
        clear_search_cache()

        self.db = FakeDatabase()
        self.redis = FakeRedis()
        self.client_wrapper = FakeMongoClient(self.db)
        self._patches = [
            patch("app.core.database.mongo_db", self.db),
            patch("app.core.database.redis_client", self.redis),
            patch("app.core.database.mongo_client", self.client_wrapper),
        ]
        for p in self._patches:
            p.start()

        now = now_tz()
        await self.db["users"].insert_one({"_id": ObjectId(TEST_USER_ID), "username": "tester", "is_active": True})
        await self.db["users"].insert_one({"_id": ObjectId(OTHER_USER_ID), "username": "other", "is_active": True})
        await self.db["stock_basic_info"].insert_one(
            {"code": "600036", "symbol": "600036", "full_symbol": "600036.SH", "name": "招商银行", "industry": "银行", "status": "L"}
        )
        await self.db["market_quotes"].insert_one(
            {
                "code": "600036",
                "symbol": "600036",
                "full_symbol": "600036.SH",
                "name": "招商银行",
                "current_price": 34.85,
                "close": 34.85,
                "pct_chg": 2.10,
                "amount": 1500000000.0,
                "updated_at": now,
                "trade_date": now.strftime("%Y-%m-%d"),
                "market_info": {"market_type": "CN"},
            }
        )

        self.app = create_test_app()
        self.app.dependency_overrides[get_current_user] = lambda: {
            "id": TEST_USER_ID,
            "username": "tester",
            "is_admin": False,
        }
        self.http = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://testserver")

    async def asyncTearDown(self) -> None:
        await self.http.aclose()
        self.app.dependency_overrides.clear()
        for p in reversed(self._patches):
            p.stop()
        clear_snapshot_cache()
        clear_sentiment_cache()
        clear_hot_cache()
        clear_search_cache()

    async def _seed_bars(self, prices: List[float], start_price_open_gap: float = 0.0) -> None:
        base = datetime(2026, 10, 1)
        col = self.client_wrapper["stock_db"]["stock_daily_technical"]
        for i, close in enumerate(prices):
            open_p = round(close - start_price_open_gap, 2) if i == len(prices) - 1 else close
            await col.insert_one(
                {
                    "symbol": "600036.SH",
                    "trade_date": (base + timedelta(days=i)).strftime("%Y-%m-%d"),
                    "open": open_p,
                    "high": max(open_p, close) + 0.2,
                    "low": min(open_p, close) - 0.2,
                    "close": close,
                    "volume": 1000000.0,
                    "pct_chg": 0.5,
                }
            )

    # ---------- B5.1 专家团队 ----------

    async def test_experts_list_and_isolated_sessions(self) -> None:
        resp = await self.http.get("/api/v1/experts")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["total"], 6)
        self.assertIn("团队会诊", body["scenarios"])
        self.assertTrue(any(e["team"] for e in body["experts"]))
        self.assertTrue(all("不预测股价" in e["persona"] for e in body["experts"]))

        s1 = await self.http.post("/api/v1/experts/watch_trader/sessions")
        s2 = await self.http.post("/api/v1/experts/watch_trader/sessions")
        self.assertEqual(s1.status_code, 201)
        self.assertNotEqual(s1.json()["session_id"], s2.json()["session_id"])
        self.assertIn("盯盘助手", s1.json()["opening"])

        # 会话上下文隔离：在 s1 中对话不影响 s2
        with patch.object(chat_pipeline, "resolve_llm_config", new=AsyncMock(return_value=None)):
            await self.http.post(
                "/api/v1/chat",
                json={"message": "招商银行估值如何", "session_id": s1.json()["session_id"], "expert_id": "watch_trader", "context": "expert"},
            )
        doc1 = await self.db["chat_sessions"].find_one({"session_id": s1.json()["session_id"]})
        doc2 = await self.db["chat_sessions"].find_one({"session_id": s2.json()["session_id"]})
        self.assertEqual(len(doc1["messages"]), 3)  # opening + user + assistant
        self.assertEqual(len(doc2["messages"]), 1)  # 仅 opening

        resp = await self.http.post("/api/v1/experts/trading_consult_team/sessions")
        self.assertEqual(resp.status_code, 400)
        resp = await self.http.post("/api/v1/experts/not_exist/sessions")
        self.assertEqual(resp.status_code, 404)

    # ---------- B5.2 会诊与虚假共识闸门 ----------

    def test_gatekeeper_pure(self) -> None:
        answers = [
            {"member": "盯盘助手", "stance": "中性观察", "content": "情绪处于中性区间"},
            {"member": "风控纪律官", "stance": "偏谨慎", "content": "注意回撤风险"},
        ]
        reason = find_false_consensus("团队一致认为可考虑减仓", answers)
        self.assertIsNotNone(reason)
        final, gate, div_flag, div_detail = enforce_gate("团队一致认为可考虑减仓", "要不要减仓？", answers)
        self.assertNotIn("一致认为", final)
        self.assertIsNotNone(gate)
        self.assertTrue(div_flag)
        self.assertIn("分歧", final)

    async def test_consult_orchestration_gate_and_ownership(self) -> None:
        with patch.object(consult_orchestrator, "run_consult", new=AsyncMock()):
            resp = await self.http.post(
                "/api/v1/consults",
                json={"team_id": "交易分析团队", "question": "最近市场涨了不少，要不要减仓？", "holdings": ["招商银行"]},
            )
        self.assertEqual(resp.status_code, 202)
        consult_id = resp.json()["consult_id"]

        hub = ConsultWSHub()
        ws = FakeWS()
        await hub.register(ws, TEST_USER_ID)
        await hub.subscribe(ws, consult_id)

        async def fake_llm(messages, **kwargs):
            sys_prompt = messages[0]["content"]
            if "团长" in sys_prompt:
                return "团队一致认为可考虑减仓。"
            if "盯盘助手" in sys_prompt:
                return json.dumps({"stance": "中性观察", "content": "情绪雷达处于中性区间，未全面过热。"}, ensure_ascii=False)
            return json.dumps({"stance": "偏谨慎", "content": "需关注回撤风险与仓位纪律。"}, ensure_ascii=False)

        with (
            patch.object(consult_orchestrator, "consult_ws_hub", hub),
            patch.object(consult_orchestrator, "resolve_llm_config", new=AsyncMock(return_value=object())),
            patch.object(consult_orchestrator, "chat_completion", new=fake_llm),
        ):
            await consult_orchestrator.run_consult(consult_id)

        types = [f.get("type") for f in ws.frames if "type" in f]
        self.assertIn("consult.routed", types)
        self.assertEqual(types.count("consult.answer"), 3)
        self.assertIn("consult.gate", types)
        self.assertEqual(types[-1], "consult.summary")

        resp = await self.http.get(f"/api/v1/consults/{consult_id}")
        self.assertEqual(resp.status_code, 200)
        detail = resp.json()
        self.assertEqual(detail["status"], "已完成")
        self.assertEqual(len(detail["routing"]), 3)
        self.assertEqual(len(detail["answers"]), 3)
        self.assertTrue(detail["summary"]["divergence_flag"])
        self.assertIsNotNone(detail["summary"]["gate_record"])
        self.assertNotIn("一致认为", detail["summary"]["content"])

        self.app.dependency_overrides[get_current_user] = lambda: {"id": OTHER_USER_ID, "username": "other"}
        resp = await self.http.get(f"/api/v1/consults/{consult_id}")
        self.assertEqual(resp.status_code, 404)

    # ---------- B5.3 模拟盘 Bot ----------

    async def test_bot_compile_compliance_and_signature(self) -> None:
        resp = await self.http.post(
            "/api/v1/bots/compile",
            json={"text": "招商银行 20 日线上方持有，跌破减半，回踩缩量接回"},
        )
        self.assertEqual(resp.status_code, 200)
        compiled = resp.json()
        dsl_obj = json.loads(compiled["dsl"])
        self.assertEqual(dsl_obj["universe"], ["600036.SH"])
        self.assertGreaterEqual(len(compiled["rules"]), 2)
        # 风控减仓 50%，买入规则不受「减半」影响仍为 30% / 20%
        actions = {r["action"] for r in compiled["rules"]}
        self.assertIn("减仓 50%", actions)
        self.assertIn("买入 30%", actions)
        self.assertIn("买入 20%", actions)
        self.assertIn("通过", compiled["review"]["compliance"])
        self.assertEqual(len(compiled["dsl_signature"]), 64)

        # 合规前置校验：拒绝收益承诺 -> 422
        resp = await self.http.post("/api/v1/bots/compile", json={"text": "写一个保证收益的稳赚策略"})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.json()["code"], "INTENT_REJECTED")

        # 未带签名 / 篡改 DSL 创建 -> 400
        resp = await self.http.post("/api/v1/bots", json={"name": "测试 Bot", "dsl": compiled["dsl"]})
        self.assertEqual(resp.status_code, 400)
        tampered = compiled["dsl"].replace('"pct": 50', '"pct": 100')
        resp = await self.http.post(
            "/api/v1/bots",
            json={"name": "测试 Bot", "dsl": tampered, "dsl_signature": compiled["dsl_signature"]},
        )
        self.assertEqual(resp.status_code, 400)

    async def test_bot_trading_ledgers_circuit_breaker_and_kill(self) -> None:
        # 25 根平稳 30 元 + 最后 1 根放量突破至 34.85（站上 MA20，触发买入）
        prices = [30.0] * 25 + [34.85]
        await self._seed_bars(prices)

        compiled = await bot_compiler.compile_strategy(
            TEST_USER_ID, BotCompileRequest(text="招商银行 20 日线上方持有，跌破减半")
        )
        resp = await self.http.post(
            "/api/v1/bots",
            json={
                "name": "均线趋势跟踪 · 招商银行",
                "dsl": compiled.dsl,
                "dsl_signature": compiled.dsl_signature,
                "initial_cash": 100000,
            },
        )
        self.assertEqual(resp.status_code, 201)
        bot = resp.json()
        bot_id = bot["id"]
        self.assertEqual(bot["status"], "运行中")
        self.assertIsNotNone(bot["circuit_breaker"])
        self.assertIsNotNone(bot["promotion"])

        # 执行日频模拟撮合
        res = await run_bot_daily(bot_id)
        self.assertTrue(res["executed"], res)
        # 幂等：同日重复执行跳过
        res2 = await run_bot_daily(bot_id)
        self.assertFalse(res2["executed"])

        resp = await self.http.get("/api/v1/bots")
        self.assertEqual(resp.json()["count"], 1)

        resp = await self.http.get(f"/api/v1/bots/{bot_id}/positions")
        pos = resp.json()
        self.assertGreater(pos["total_assets"], 0)
        self.assertEqual(len(pos["positions"]), 1)
        self.assertEqual(pos["positions"][0]["code"], "600036.SH")
        self.assertEqual(pos["positions"][0]["shares"] % 100, 0)

        resp = await self.http.get(f"/api/v1/bots/{bot_id}/equity")
        self.assertEqual(len(resp.json()["series"]), 1)

        resp = await self.http.get(f"/api/v1/bots/{bot_id}/logs", params={"type": "成交"})
        logs = resp.json()["items"]
        self.assertEqual(len(logs), 1)
        self.assertIn("买入", logs[0]["action"])
        self.assertIn("MA20", logs[0]["ai_explain"])

        # 新增下一交易日跳空低开 10%（触发单日亏损/跳空熔断）
        await self.db["paper_bots"].update_one(
            {"bot_id": bot_id},
            {"$set": {"equity_curve": [{"date": "2026-10-25", "total_assets": 120000.0, "benchmark_close": 3000.0}]}},
        )
        await self.client_wrapper["stock_db"]["stock_daily_technical"].insert_one(
            {
                "symbol": "600036.SH",
                "trade_date": "2026-10-27",
                "open": 30.0,
                "high": 30.2,
                "low": 29.8,
                "close": 30.0,
                "volume": 1000000.0,
                "pct_chg": -13.9,
            }
        )
        res3 = await run_bot_daily(bot_id)
        self.assertTrue(res3["executed"], res3)
        self.assertEqual(res3["status"], "已熔断")
        resp = await self.http.get(f"/api/v1/bots/{bot_id}/logs", params={"type": "熔断"})
        self.assertEqual(len(resp.json()["items"]), 1)

        # 恢复 -> 暂停 -> kill -> kill 后不可恢复
        resp = await self.http.post(f"/api/v1/bots/{bot_id}/resume")
        self.assertEqual(resp.json()["status"], "运行中")
        resp = await self.http.post(f"/api/v1/bots/{bot_id}/pause")
        self.assertEqual(resp.json()["status"], "已暂停")
        resp = await self.http.post(f"/api/v1/bots/{bot_id}/kill")
        self.assertEqual(resp.json()["status"], "已终止")
        resp = await self.http.post(f"/api/v1/bots/{bot_id}/resume")
        self.assertEqual(resp.status_code, 400)

        # 他人无法访问
        self.app.dependency_overrides[get_current_user] = lambda: {"id": OTHER_USER_ID, "username": "other"}
        resp = await self.http.get(f"/api/v1/bots/{bot_id}")
        self.assertEqual(resp.status_code, 404)

    # ---------- B5.4 条件单与分享 ----------

    async def test_orders_first_manual_confirm_then_auto(self) -> None:
        payload = {
            "code": "600036.SH",
            "condition": json.dumps({"condition_type": "固定价格", "params": {"price": 33.5, "operator": "<="}}),
            "broker": "券商柜台",
            "quantity": 500,
        }
        resp = await self.http.post("/api/v1/orders", json=payload)
        self.assertEqual(resp.status_code, 202)
        first = resp.json()
        self.assertEqual(first["status"], "待首单人工确认")
        self.assertTrue(first["requires_manual_confirm"])

        # 模拟 App 内人工确认首单后，第二单可直接下发券商柜台沙箱
        await self.db["broker_orders"].update_one({"order_id": first["order_id"]}, {"$set": {"status": "券商执行中"}})
        resp = await self.http.post("/api/v1/orders", json=payload)
        self.assertEqual(resp.status_code, 202)
        second = resp.json()
        self.assertEqual(second["status"], "券商执行中")
        self.assertFalse(second["requires_manual_confirm"])

        # 实盘条件单与模拟盘分集合存储
        self.assertEqual(await self.db["broker_orders"].count_documents({"user_id": TEST_USER_ID}), 2)
        self.assertEqual(await self.db["paper_bots"].count_documents({"user_id": TEST_USER_ID}), 0)

    async def test_share_funnel_stats(self) -> None:
        for event in ("shared", "opened", "installed"):
            resp = await self.http.post("/api/v1/share/events", json={"event_type": event, "target_type": "expert", "target_id": "watch_trader"})
            self.assertEqual(resp.status_code, 200)
        resp = await self.http.get("/api/v1/share/stats")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual((body["shared"], body["opened"], body["installed"]), (1, 1, 1))

    # ---------- WS / 全量契约 ----------

    def test_ws_consults_endpoint(self) -> None:
        consult_ws_hub._lock = asyncio.Lock()
        consult_ws_hub.conn_user.clear()
        consult_ws_hub.conn_consults.clear()

        token = AuthService.create_access_token(sub="tester")
        with TestClient(self.app) as client:
            with client.websocket_connect(f"/api/v1/ws/consults?token={token}") as ws:
                # 未创建的 consult_id 返回 NOT_FOUND
                ws.send_json({"op": "sub", "topic": "consults", "consult_id": "c_missing"})
                self.assertEqual(ws.receive_json()["code"], "NOT_FOUND")

    def test_all_71_operations_contract_complete(self) -> None:
        from scripts.check_v1_contract import check_contract

        checked, errors = check_contract(require_all=True)
        self.assertEqual(errors, [])
        self.assertEqual(checked, 71)

        # 验证 6 条 WebSocket 通道全部挂载
        # fastapi>=0.130 的 include_router 生成 _IncludedRouter 惰性节点，需递归展开 original_router
        from app.routers.v1 import router as v1_router

        def _iter_routes(routes):
            for r in routes:
                if r.__class__.__name__ == "_IncludedRouter":
                    yield from _iter_routes(r.original_router.routes)
                else:
                    yield r

        ws_paths = {
            r.path for r in _iter_routes(v1_router.routes) if r.__class__.__name__ == "APIWebSocketRoute"
        }
        for ch in ("quotes", "tasks", "dashboard", "alerts", "consults", "chat"):
            self.assertIn(f"/ws/{ch}", ws_paths)

    def test_ws_quotes_endpoint(self) -> None:
        import asyncio as _asyncio

        from app.services.market_data.quote_ws_hub import quote_ws_hub

        quote_ws_hub._lock = _asyncio.Lock()
        quote_ws_hub.conn_user.clear()
        quote_ws_hub.conn_codes.clear()

        token = AuthService.create_access_token(sub="tester")
        with TestClient(self.app) as client:
            with client.websocket_connect(f"/api/v1/ws/quotes?token={token}") as ws:
                ws.send_json({"op": "sub", "topic": "quotes", "codes": ["600036.SH"]})
                ack = ws.receive_json()
                self.assertEqual(ack["op"], "sub_ack")
                tick = ws.receive_json()
                self.assertEqual(tick["type"], "quote.tick")
                self.assertEqual(tick["payload"]["code"], "600036.SH")
                self.assertTrue(tick["payload"]["degraded"])
                ws.send_json({"op": "ping", "t": 5})
                self.assertEqual(ws.receive_json(), {"op": "pong", "t": 5})


if __name__ == "__main__":
    unittest.main()
