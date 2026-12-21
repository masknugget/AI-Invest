"""
Phase 3 接口单元/契约/WebSocket 测试（标准库 unittest，零额外依赖）

覆盖：
- B3.1 异步任务队列（4 个操作 + /ws/tasks）：入队 202、10 只/天配额 429（Redis + Mongo 降级）、
  列表/详情/ETA、取消排队任务与归属校验、WS 进度广播
- B3.2 报告生成（4 个操作）：九宫格专项生成（fact 标签真实回填）、报告重生成 202、
  财务异常自检纯规则引擎、白话版 450–700 字 LLM 改写与缓存
- B3.3 统一对话（1 个操作 + /ws/chat）：六步链路留痕、424 缺数据拒答、禁区转事实罗列、
  服务端拼接免责声明、WS chat.chain/chunk/done 推送

运行方式：
    .venv\\Scripts\\python.exe -m unittest tests.test_v1.test_phase3_v1 -v
"""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from datetime import datetime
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
from app.routers.auth_db import get_current_user
from app.routers.v1 import router as v1_router
from app.services.analysis.task_ws_hub import TaskWSHub, task_ws_hub
from app.services.auth.auth_service import AuthService
from app.services.chat import pipeline as chat_pipeline
from app.services.chat.chat_ws_hub import ChatWSHub, chat_ws_hub
from app.services.chat.guardrails import DISCLAIMER, check_boundary, enforce_output_boundary
from app.services.dashboard.hot_service import clear_hot_cache
from app.services.dashboard.sentiment_engine import clear_sentiment_cache
from app.services.dashboard.snapshot import clear_snapshot_cache
from app.services.market_data.search_service import clear_search_cache
from app.services.reports import plain_rewriter, section_generator
from app.services.rules.financial_checks import evaluate_financial_rules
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


class Phase3V1TestCase(unittest.IsolatedAsyncioTestCase):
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
            {"code": "600519", "symbol": "600519", "full_symbol": "600519.SH", "name": "贵州茅台", "industry": "白酒", "status": "L"}
        )
        await self.db["market_quotes"].insert_one(
            {
                "code": "600519",
                "symbol": "600519",
                "full_symbol": "600519.SH",
                "name": "贵州茅台",
                "current_price": 1521.0,
                "close": 1521.0,
                "pct_chg": -0.42,
                "amount": 3200000000.0,
                "turnover_rate": 0.3,
                "volume_ratio": 0.9,
                "pe_ttm": 22.8,
                "pb": 8.9,
                "updated_at": now,
                "trade_date": now.strftime("%Y-%m-%d"),
                "market_info": {"market_type": "CN"},
            }
        )
        stock_db = self.client_wrapper["stock_db"]
        for i in range(25):
            await stock_db["stock_daily_technical"].insert_one(
                {
                    "symbol": "600519.SH",
                    "trade_date": datetime(2026, 11, 1) .replace(day=min(28, i + 1)),
                    "close": 1500.0 + i,
                    "pct_chg": 0.2,
                }
            )
        # 两期财务数据（触发归母 vs 营收增速差 15pct、ROE 下滑 4pct、毛利率下滑 4pct）
        await stock_db["stock_daily_basic"].insert_one(
            {
                "symbol": "600519.SH",
                "trade_date": "2023-12-31",
                "roe": 36.0,
                "gross_margin": 92.0,
                "net_margin": 53.0,
                "profit_yoy": 18.0,
                "revenue_yoy": 15.0,
                "eps": 59.49,
            }
        )
        await stock_db["stock_daily_basic"].insert_one(
            {
                "symbol": "600519.SH",
                "trade_date": "2024-12-31",
                "roe": 32.0,
                "gross_margin": 88.0,
                "net_margin": 47.0,
                "profit_yoy": 25.0,
                "revenue_yoy": 10.0,
                "eps": 68.64,
            }
        )

        await self.db["analysis_tasks"].insert_one(
            {"task_id": "task-owned-1", "user_id": TEST_USER_ID, "stock_code": "600519", "status": "completed"}
        )
        await self.db["analysis_reports"].insert_one(
            {
                "analysis_id": "600519_20261126_094700",
                "task_id": "task-owned-1",
                "stock_symbol": "600519",
                "stock_name": "贵州茅台",
                "timestamp": datetime(2026, 11, 26, 9, 47),
                "summary": "公司盈利稳健，现金流充沛。",
                "reports": {
                    "fundamentals_report": "2024 年 ROE 为 32.0%，毛利率 88.0%，净利率 47.0%。",
                    "market_report": "股价位于年线附近震荡。",
                },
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

    async def _wait_task(self, task_id: str, timeout: float = 3.0) -> Dict[str, Any]:
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            doc = await self.db["v1_analysis_tasks"].find_one({"task_id": task_id})
            if doc and doc.get("status") in {"done", "failed", "cancelled"}:
                return doc
            await asyncio.sleep(0.02)
        raise AssertionError(f"任务 {task_id} 未在 {timeout}s 内完成")

    # ---------- B3.1 任务队列与配额 ----------

    async def test_task_create_list_detail_cancel_and_isolation(self) -> None:
        from unittest.mock import AsyncMock

        with patch("app.services.analysis.task_orchestrator.run_task", new=AsyncMock()):
            resp = await self.http.post(
                "/api/v1/analysis/tasks",
                json={"code": "600519.SH", "sections": ["full_report"], "language": "中文"},
            )
            self.assertEqual(resp.status_code, 202)
            task = resp.json()
            self.assertEqual(task["status"], "queued")
            self.assertEqual(task["title"], "完整报告 · 贵州茅台")
            task_id = task["task_id"]

        resp = await self.http.get("/api/v1/analysis/tasks")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["running"], 0)
        self.assertEqual(len(resp.json()["tasks"]), 1)

        resp = await self.http.get(f"/api/v1/analysis/tasks/{task_id}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("排队中", resp.json()["eta"])

        # 运行中任务不可取消
        await self.db["v1_analysis_tasks"].update_one({"task_id": task_id}, {"$set": {"status": "running"}})
        resp = await self.http.post(f"/api/v1/analysis/tasks/{task_id}")
        self.assertEqual(resp.status_code, 400)

        # 其他用户无法查看/取消
        self.app.dependency_overrides[get_current_user] = lambda: {"id": OTHER_USER_ID, "username": "other"}
        resp = await self.http.get(f"/api/v1/analysis/tasks/{task_id}")
        self.assertEqual(resp.status_code, 404)
        self.app.dependency_overrides[get_current_user] = lambda: {"id": TEST_USER_ID, "username": "tester"}

        # 排队任务可取消
        await self.db["v1_analysis_tasks"].update_one({"task_id": task_id}, {"$set": {"status": "queued"}})
        resp = await self.http.post(f"/api/v1/analysis/tasks/{task_id}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "cancelled")

        # 过滤查询
        resp = await self.http.get("/api/v1/analysis/tasks", params={"status": "cancelled", "code": "600519"})
        self.assertEqual(len(resp.json()["tasks"]), 1)

    async def test_daily_quota_10_stocks_redis_and_mongo_fallback(self) -> None:
        from unittest.mock import AsyncMock

        with patch("app.services.analysis.task_orchestrator.run_task", new=AsyncMock()):
            for i in range(10):
                code = f"6000{i:02d}.SH"
                resp = await self.http.post("/api/v1/analysis/tasks", json={"code": code, "sections": ["01"]})
                self.assertEqual(resp.status_code, 202, resp.text)

            # 同一股票重复创建不重复占用“10 只”名额
            resp = await self.http.post("/api/v1/analysis/tasks", json={"code": "600000.SH", "sections": ["01"]})
            self.assertEqual(resp.status_code, 202)

            # 第 11 只不同股票触发 429
            resp = await self.http.post("/api/v1/analysis/tasks", json={"code": "600100.SH", "sections": ["01"]})
            self.assertEqual(resp.status_code, 429)
            self.assertEqual(resp.json()["code"], "QUOTA_EXCEEDED")

        # MongoDB 降级路径（Redis 抛异常）
        self.db2 = FakeDatabase()
        self.client_wrapper.main_db = self.db2
        today = now_tz().strftime("%Y-%m-%d")
        for i in range(10):
            await self.db2["v1_analysis_tasks"].insert_one(
                {"task_id": f"t_m{i}", "user_id": TEST_USER_ID, "code": f"6000{i:02d}.SH", "quota_date": today, "status": "done"}
            )
        with patch("app.services.analysis.task_orchestrator.get_redis_client", side_effect=RuntimeError("no redis")):
            resp = await self.http.post("/api/v1/analysis/tasks", json={"code": "600100.SH", "sections": ["01"]})
            self.assertEqual(resp.status_code, 429)

    async def test_section_generate_fact_rendering_and_ws_tasks(self) -> None:
        hub = TaskWSHub()
        ws = FakeWS()
        await hub.register(ws, TEST_USER_ID)
        await hub.subscribe(ws, code="600519.SH")

        fake_llm = AsyncMock(
            return_value="ROE 维持 32.0% 高位。\n\n2024 年公司 ROE 为 {{fact:roe_2024}}，销售毛利率为 {{fact:gross_margin_2024}}，盈利能力依然突出。"
        )
        with (
            patch("app.services.reports.section_generator.chat_completion", new=fake_llm),
            patch("app.services.analysis.task_orchestrator.task_ws_hub", hub),
        ):
            resp = await self.http.post("/api/v1/stocks/600519/sections/01/generate")
            self.assertEqual(resp.status_code, 202)
            task_id = resp.json()["task_id"]
            doc = await self._wait_task(task_id)

        self.assertEqual(doc["status"], "done", doc.get("error"))
        self.assertEqual(doc["result_ref"], "rep_sec_01_600519")
        self.assertEqual(doc["progress_pct"], 100)

        # 验证 WS 事件序列包含 queued / progress / done
        event_types = [f["type"] for f in ws.frames if "type" in f]
        self.assertIn("task.queued", event_types)
        self.assertIn("task.progress", event_types)
        self.assertIn("task.done", event_types)

        # 验证报告中的 {{fact:...}} 已被真实财务数据渲染
        resp = await self.http.get("/api/v1/reports/rep_sec_01_600519", params={"mode": "pro"})
        self.assertEqual(resp.status_code, 200)
        rep = resp.json()
        self.assertIn("32.0%", rep["body_markdown"])
        self.assertIn("88.0%", rep["body_markdown"])
        self.assertNotIn("{{fact:", rep["body_markdown"])
        self.assertTrue(rep["traceable"])

        # 状态汇总现在应识别 v1_reports 中的 01 专项
        resp = await self.http.get("/api/v1/stocks/600519/reports/status")
        sec01 = next(s for s in resp.json()["sections"] if s["id"] == "01")
        self.assertEqual(sec01["status"], "已生成")

    async def test_regenerate_report(self) -> None:
        from unittest.mock import AsyncMock

        with patch("app.services.analysis.task_orchestrator.run_task", new=AsyncMock()):
            resp = await self.http.post("/api/v1/reports/600519_20261126_094700/regenerate")
            self.assertEqual(resp.status_code, 202)
            body = resp.json()
            self.assertEqual(body["status"], "queued")
            self.assertEqual(body["title"], "完整报告 · 贵州茅台")
            self.assertTrue(body["task_id"].startswith("t_"))

    # ---------- B3.2 财务自检与白话改写 ----------

    def test_financial_checks_pure_rules(self) -> None:
        series = [
            {"period": "2023", "roe": 36.0, "gross_margin": 92.0, "net_margin": 53.0, "profit_yoy": 18.0, "revenue_yoy": 15.0},
            {"period": "2024", "roe": 32.0, "gross_margin": 88.0, "net_margin": 47.0, "profit_yoy": 25.0, "revenue_yoy": 10.0},
        ]
        items = evaluate_financial_rules(series)
        self.assertEqual(len(items), 3)
        self.assertTrue(all(i.status == "关注" for i in items))
        self.assertEqual(items[0].action, "设为预警条件")

        normal_series = [
            {"period": "2023", "roe": 20.0, "gross_margin": 40.0, "net_margin": 15.0, "profit_yoy": 12.0, "revenue_yoy": 10.0},
            {"period": "2024", "roe": 20.5, "gross_margin": 40.2, "net_margin": 15.3, "profit_yoy": 13.0, "revenue_yoy": 11.0},
        ]
        normal_items = evaluate_financial_rules(normal_series)
        self.assertTrue(all(i.status == "正常" for i in normal_items))

    async def test_financial_checks_endpoint(self) -> None:
        resp = await self.http.get("/api/v1/reports/600519_20261126_094700/checks")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["rules_total"], 3)
        self.assertEqual(body["items"][0]["status"], "关注")
        self.assertIn("pct", body["items"][0]["rule"])

    async def test_plain_rewriter_llm_and_cache(self) -> None:
        plain_text = "一句话结论：公司赚钱能力依然很稳。\n\n" + "茅台的毛利率保持在接近九成的高位，说明产品竞争力强，现金流也比较扎实。" * 12
        mock_llm = AsyncMock(return_value=plain_text)
        with patch("app.services.reports.plain_rewriter.chat_completion", new=mock_llm):
            resp = await self.http.get("/api/v1/reports/600519_20261126_094700", params={"mode": "plain"})
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(body["mode"], "plain")
            self.assertTrue(body["plain_available"])
            self.assertEqual(body["body_markdown"], plain_text)
            self.assertEqual(body["word_count"], len(plain_text))
            self.assertEqual(mock_llm.await_count, 1)

            # 第二次命中缓存，不再调用 LLM
            resp2 = await self.http.get("/api/v1/reports/600519_20261126_094700", params={"mode": "plain"})
            self.assertEqual(resp2.json()["body_markdown"], plain_text)
            self.assertEqual(mock_llm.await_count, 1)

    # ---------- B3.3 统一对话六步链路 + /ws/chat ----------

    def test_guardrails_pure(self) -> None:
        self.assertIsNotNone(check_boundary("那现在能买吗？"))
        self.assertIsNotNone(check_boundary("预测一下茅台目标价"))
        self.assertIsNone(check_boundary("茅台 ROE 是多少"))
        raw = "公司 ROE 为 32%。建议买入，目标价 2000 元。\n\n免责声明：仅供参考，不构成投资建议"
        cleaned = enforce_output_boundary(raw, True)
        self.assertNotIn("建议买入", cleaned)
        self.assertNotIn("免责声明", cleaned)

    async def test_chat_pipeline_six_steps_guardrail_and_ws(self) -> None:
        hub = ChatWSHub()
        ws = FakeWS()
        await hub.register(ws, TEST_USER_ID)
        await hub.subscribe(ws, "s_test_1")

        with (
            patch.object(chat_pipeline, "chat_ws_hub", hub),
            patch.object(chat_pipeline, "resolve_llm_config", new=AsyncMock(return_value=None)),
        ):
            resp = await self.http.post(
                "/api/v1/chat",
                json={"message": "贵州茅台现在能买吗？会涨到多少？", "session_id": "s_test_1"},
            )
        self.assertEqual(resp.status_code, 200)
        reply = resp.json()
        self.assertEqual(reply["session_id"], "s_test_1")
        self.assertEqual(len(reply["chain"]), 6)
        self.assertIsNotNone(reply["boundary_notice"])
        self.assertIn("能力边界提示", reply["answer_markdown"])
        self.assertTrue(reply["answer_markdown"].endswith(DISCLAIMER))
        self.assertEqual(len(reply["citations"]), 1)
        self.assertIn("贵州茅台", reply["answer_markdown"])
        self.assertIn("32.0%", reply["answer_markdown"])  # 离线事实摘要引用真实基本面/行情

        # WS 收到 chat.chain / chat.chunk / chat.done
        types = [f.get("type") for f in ws.frames if "type" in f]
        self.assertEqual(types.count("chat.chain"), 6)
        self.assertIn("chat.chunk", types)
        self.assertEqual(types[-1], "chat.done")
        done_payload = ws.frames[-1]["payload"]
        self.assertIsNotNone(done_payload["boundary_notice"])
        self.assertEqual(len(done_payload["citations"]), 1)

    async def test_chat_market_and_data_unavailable(self) -> None:
        with patch.object(chat_pipeline, "resolve_llm_config", new=AsyncMock(return_value=None)):
            resp = await self.http.post("/api/v1/chat", json={"message": "A股今天市场情绪怎么样？"})
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(len(body["chain"]), 6)
            self.assertIsNone(body["boundary_notice"])
            self.assertTrue(body["session_id"].startswith("s_"))

            # 无行情数据股票返回 424
            await self.db["stock_basic_info"].insert_one(
                {"code": "600000", "symbol": "600000", "full_symbol": "600000.SH", "name": "浦发银行", "status": "L"}
            )
            resp = await self.http.post("/api/v1/chat", json={"message": "600000.SH 现在怎么样"})
            self.assertEqual(resp.status_code, 424)
            self.assertEqual(resp.json()["code"], "DATA_UNAVAILABLE")

            # 他人 session_id 不可串用
            await self.db["chat_sessions"].insert_one(
                {"session_id": "s_private", "user_id": OTHER_USER_ID, "messages": []}
            )
            resp = await self.http.post("/api/v1/chat", json={"message": "你好", "session_id": "s_private"})
            self.assertEqual(resp.status_code, 404)

    def test_ws_tasks_and_chat_endpoints(self) -> None:
        task_ws_hub._lock = asyncio.Lock()
        task_ws_hub.conn_user.clear()
        task_ws_hub.conn_filters.clear()
        chat_ws_hub._lock = asyncio.Lock()
        chat_ws_hub.conn_user.clear()
        chat_ws_hub.conn_sessions.clear()

        token = AuthService.create_access_token(sub="tester")
        with TestClient(self.app) as client:
            with client.websocket_connect(f"/api/v1/ws/tasks?token={token}") as ws:
                ws.send_json({"op": "sub", "topic": "tasks", "code": "600519.SH"})
                ack = ws.receive_json()
                self.assertEqual(ack["op"], "sub_ack")
                ws.send_json({"op": "ping", "t": 99})
                self.assertEqual(ws.receive_json(), {"op": "pong", "t": 99})

            with client.websocket_connect(f"/api/v1/ws/chat?token={token}") as ws:
                ws.send_json({"op": "sub", "topic": "chat", "session_id": "s_ws_e2e"})
                ack = ws.receive_json()
                self.assertEqual(ack["op"], "sub_ack")
                ws.send_json({"op": "ping", "t": 100})
                self.assertEqual(ws.receive_json(), {"op": "pong", "t": 100})

                # 通过 portal 推送一帧 chat.chunk，验证 WS 实时下发
                client.portal.call(
                    chat_ws_hub.emit,
                    TEST_USER_ID,
                    "s_ws_e2e",
                    "chat.chunk",
                    {"delta": "你好", "seq_no": 1},
                )
                frame = ws.receive_json()
                self.assertEqual(frame["type"], "chat.chunk")
                self.assertEqual(frame["payload"]["session_id"], "s_ws_e2e")
                self.assertEqual(frame["payload"]["delta"], "你好")

    def test_phase3_openapi_contract_coverage(self) -> None:
        from scripts.check_v1_contract import build_v1_openapi

        spec = build_v1_openapi()
        expected = {
            "/api/v1/analysis/tasks": {"get", "post"},
            "/api/v1/analysis/tasks/{taskId}": {"get", "post"},
            "/api/v1/stocks/{code}/sections/{sectionId}/generate": {"post"},
            "/api/v1/reports/{reportId}/regenerate": {"post"},
            "/api/v1/reports/{reportId}/checks": {"get"},
            "/api/v1/chat": {"post"},
        }
        for path, methods in expected.items():
            self.assertIn(path, spec["paths"])
            for method in methods:
                self.assertIn(method, spec["paths"][path])
        # POST /analysis/tasks 与专项生成、重生成必须声明 202
        self.assertIn("202", spec["paths"]["/api/v1/analysis/tasks"]["post"]["responses"])
        self.assertIn("202", spec["paths"]["/api/v1/stocks/{code}/sections/{sectionId}/generate"]["post"]["responses"])
        self.assertIn("202", spec["paths"]["/api/v1/reports/{reportId}/regenerate"]["post"]["responses"])


if __name__ == "__main__":
    unittest.main()
