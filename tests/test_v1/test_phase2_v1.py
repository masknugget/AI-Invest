"""
Phase 2 接口单元/契约/WebSocket 测试（标准库 unittest，零额外依赖）

覆盖：
- B2.1 自选池与持仓（6 个操作）：幂等添加、移除、分组重命名/删除、持仓导入与盈亏、聚合列表
- B2.2 智能看板（7 个操作 + /ws/dashboard）：配置、指数/广度、板块、六维情绪、异动、热度、WS 推送
- B2.3 报告读取（3 个操作）：个股报告状态、白话/专业读取与归属隔离、PDF 导出与下载

运行方式：
    .venv\\Scripts\\python.exe -m unittest tests.test_v1.test_phase2_v1 -v
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bson import ObjectId
from bson.decimal128 import Decimal128
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.v1_response import V1Error, v1_error_handler, v1_http_exception_handler, v1_request_validation_handler
from app.middleware.request_id import RequestIDMiddleware
from app.routers.auth_db import get_current_user
from app.routers.v1 import router as v1_router
from app.services.auth.auth_service import AuthService
from app.services.dashboard.hot_service import clear_hot_cache
from app.services.dashboard.sentiment_engine import clear_sentiment_cache, score_sentiment
from app.services.dashboard.snapshot import clear_snapshot_cache
from app.services.dashboard.ws_hub import DashboardWSHub
from app.services.market_data.daily_bars import compute_watch_indicators
from app.services.reports import export_service
from app.utils.report_exporter import report_exporter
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


def create_test_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestIDMiddleware)
    app.add_exception_handler(V1Error, v1_error_handler)
    app.add_exception_handler(StarletteHTTPException, v1_http_exception_handler)
    app.add_exception_handler(RequestValidationError, v1_request_validation_handler)
    app.include_router(v1_router, prefix="/api/v1")
    return app


class Phase2V1TestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        clear_snapshot_cache()
        clear_sentiment_cache()
        clear_hot_cache()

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
        # 用户
        await self.db["users"].insert_one(
            {"_id": ObjectId(TEST_USER_ID), "username": "tester", "is_active": True, "favorite_stocks": []}
        )
        await self.db["users"].insert_one(
            {"_id": ObjectId(OTHER_USER_ID), "username": "other", "is_active": True, "favorite_stocks": []}
        )

        # 基础信息与行情
        basics = [
            ("600519", "600519.SH", "贵州茅台", "白酒", 1521.0, -0.42, 3200000000.0, 0.3, 0.9),
            ("600036", "600036.SH", "招商银行", "银行", 13.58, 1.25, 1500000000.0, 0.8, 1.6),
            ("000001", "000001.SZ", "平安银行", "银行", 11.52, -0.60, 900000000.0, 0.5, 1.1),
            ("300750", "300750.SZ", "宁德时代", "电池", 210.0, 5.60, 5000000000.0, 3.2, 2.8),
        ]
        for code, full, name, industry, price, pct, amount, tr, vr in basics:
            await self.db["stock_basic_info"].insert_one(
                {"code": code, "symbol": code, "full_symbol": full, "name": name, "industry": industry, "status": "L"}
            )
            await self.db["market_quotes"].insert_one(
                {
                    "code": code,
                    "symbol": code,
                    "full_symbol": full,
                    "name": name,
                    "current_price": price,
                    "close": price,
                    "pct_chg": pct,
                    "amount": amount,
                    "turnover_rate": tr,
                    "volume_ratio": vr,
                    "updated_at": now,
                    "trade_date": now.strftime("%Y-%m-%d"),
                    "market_info": {"market_type": "CN"},
                }
            )

        # 日线数据（stock_db.stock_daily_technical，datetime trade_date + Decimal128）
        stock_db = self.client_wrapper["stock_db"]
        base_dt = datetime(2026, 11, 1)
        for i in range(25):
            close = 1450.0 + i * 3.0
            await stock_db["stock_daily_technical"].insert_one(
                {
                    "symbol": "600519.SH",
                    "trade_date": base_dt + timedelta(days=i),
                    "close": Decimal128(str(round(close, 2))),
                    "pct_chg": Decimal128("0.20"),
                    "vol": Decimal128("10000"),
                }
            )
        await stock_db["stock_daily_basic"].insert_one(
            {"symbol": "600519.SH", "trade_date": "2025-12-31", "roe": 34.2, "gross_margin": 91.5}
        )

        # 旧版任务与报告（当前用户 + 其他用户）
        await self.db["analysis_tasks"].insert_one(
            {"task_id": "task-owned-1", "user_id": TEST_USER_ID, "stock_code": "600519", "status": "completed"}
        )
        await self.db["analysis_tasks"].insert_one(
            {"task_id": "task-running-1", "user_id": TEST_USER_ID, "stock_code": "600519", "status": "processing"}
        )
        await self.db["analysis_tasks"].insert_one(
            {"task_id": "task-other-1", "user_id": OTHER_USER_ID, "stock_code": "600036", "status": "completed"}
        )
        await self.db["analysis_reports"].insert_one(
            {
                "analysis_id": "600519_20261126_094700",
                "task_id": "task-owned-1",
                "stock_symbol": "600519",
                "stock_name": "贵州茅台",
                "model_info": "deepseek-chat",
                "analysis_date": "2026-11-26",
                "timestamp": datetime(2026, 11, 26, 9, 47),
                "summary": "公司盈利稳健，现金流充沛。",
                "reports": {
                    "fundamentals_report": "2025 年 ROE 达 34.2%，毛利率 91.5%，经营现金流优异。",
                    "market_report": "股价位于年线附近震荡，MACD 金叉初现。",
                    "final_trade_decision": "建议保持关注，等待缩量企稳信号。",
                },
            }
        )
        await self.db["analysis_reports"].insert_one(
            {
                "analysis_id": "600036_20261126_100000",
                "task_id": "task-other-1",
                "stock_symbol": "600036",
                "stock_name": "招商银行",
                "timestamp": datetime(2026, 11, 26, 10, 0),
                "summary": "其他用户的私有报告",
                "reports": {"fundamentals_report": "私有财务分析"},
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

    # ---------- B2.1 自选池与持仓 ----------

    async def test_watchlist_add_idempotent_and_delete(self) -> None:
        resp = await self.http.post(
            "/api/v1/watchlist",
            json={"code": "600519", "group": "行业观察", "remark": "缩量回踩才接"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["added"])
        self.assertFalse(body["already_exists"])

        # 重复添加幂等
        resp = await self.http.post("/api/v1/watchlist", json={"code": "600519.SH"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["added"])
        self.assertTrue(resp.json()["already_exists"])

        # 已同步旧版 users.favorite_stocks
        user_doc = await self.db["users"].find_one({"_id": ObjectId(TEST_USER_ID)})
        self.assertEqual(len(user_doc["favorite_stocks"]), 1)
        self.assertEqual(user_doc["favorite_stocks"][0]["stock_code"], "600519")

        # 移除自选（204），且同步清理 favorite_stocks
        resp = await self.http.delete("/api/v1/watchlist/600519.SH")
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(resp.content, b"")
        user_doc = await self.db["users"].find_one({"_id": ObjectId(TEST_USER_ID)})
        self.assertEqual(user_doc["favorite_stocks"], [])
        resp = await self.http.get("/api/v1/watchlist")
        self.assertEqual(resp.json()["total"], 0)

    async def test_watchlist_groups_rename_reorder_delete(self) -> None:
        await self.http.post("/api/v1/watchlist", json={"code": "600519", "group": "行业观察"})
        await self.http.post("/api/v1/watchlist", json={"code": "600036", "group": "题材跟踪"})

        payload = {"groups": [{"name": "行业研究", "order": 1}, {"name": "持仓", "order": 0}]}
        resp = await self.http.put("/api/v1/watchlist/groups", json=payload)
        self.assertEqual(resp.status_code, 200)
        groups = resp.json()["groups"]
        self.assertEqual([g["name"] for g in groups], ["持仓", "行业研究"])

        # 重命名联动：600519 进入「行业研究」
        resp = await self.http.get("/api/v1/watchlist", params={"group": "行业研究"})
        self.assertEqual(resp.json()["total"], 1)
        self.assertEqual(resp.json()["items"][0]["code"], "600519.SH")

        # 删除分组联动：600036 的「题材跟踪」被删后归入「默认」
        resp = await self.http.get("/api/v1/watchlist", params={"group": "默认"})
        self.assertEqual(resp.json()["total"], 1)
        self.assertEqual(resp.json()["items"][0]["code"], "600036.SH")

        # 重复分组名返回 400
        resp = await self.http.put(
            "/api/v1/watchlist/groups", json={"groups": [{"name": "持仓"}, {"name": "持仓"}]}
        )
        self.assertEqual(resp.status_code, 400)

    async def test_portfolio_import_and_pnl_isolation(self) -> None:
        payload = {
            "positions": [
                {"code": "600036.SH", "cost": 12.90, "shares": 1000},
                {"code": "600519.SH", "cost": -5, "shares": 100},
                {"code": "300750.SZ", "cost": 200, "shares": 0},
            ]
        }
        resp = await self.http.post("/api/v1/watchlist/import", json=payload)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["imported"], 1)
        self.assertEqual(len(body["skipped"]), 2)

        resp = await self.http.get("/api/v1/portfolio")
        self.assertEqual(resp.status_code, 200)
        positions = resp.json()["positions"]
        self.assertEqual(len(positions), 1)
        pos = positions[0]
        self.assertEqual(pos["code"], "600036.SH")
        self.assertAlmostEqual(pos["pnl_pct"], round((13.58 - 12.90) / 12.90 * 100, 2))

        # 导入的持仓自动进入自选「持仓」分组
        resp = await self.http.get("/api/v1/watchlist", params={"group": "持仓"})
        self.assertEqual(resp.json()["total"], 1)

        # 用户隔离：切换为 other 用户后无持仓
        self.app.dependency_overrides[get_current_user] = lambda: {"id": OTHER_USER_ID, "username": "other"}
        resp = await self.http.get("/api/v1/portfolio")
        self.assertEqual(resp.json()["positions"], [])

    async def test_watchlist_aggregation(self) -> None:
        await self.http.post("/api/v1/watchlist/import", json={"positions": [{"code": "600519", "cost": 1400, "shares": 100}]})
        await self.http.post("/api/v1/watchlist", json={"code": "600519", "remark": "关注回踩"})
        # 注意：持仓导入已在自选「持仓」分组，重复添加会更新分组但保留 remark

        resp = await self.http.get("/api/v1/watchlist")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["total"], 1)
        item = body["items"][0]
        self.assertEqual(item["code"], "600519.SH")
        self.assertEqual(item["name"], "贵州茅台")
        self.assertAlmostEqual(item["change_pct"], -0.0042)
        self.assertEqual(item["turnover"], "0.3%")
        self.assertIsNotNone(item["dist_ma20"])
        self.assertTrue(item["boll_position"])
        self.assertEqual(item["cost"], 1400.0)
        self.assertAlmostEqual(item["pnl_pct"], round((1521.0 - 1400) / 1400 * 100, 2))
        self.assertNotEqual(item["reports_status"], "未生成")

    def test_indicator_pure_calculation(self) -> None:
        import pandas as pd

        df = pd.DataFrame({"close": [100.0] * 19 + [90.0]})
        dist, pos = compute_watch_indicators(90.0, df)
        # MA20 = 99.5，(90 - 99.5) / 99.5 = -9.547% -> -9.5%；跌破布林下轨
        self.assertEqual(dist, "-9.5%")
        self.assertEqual(pos, "跌破下轨")

        dist2, pos2 = compute_watch_indicators(95.5, df)
        self.assertEqual(dist2, "-4.0%")
        self.assertEqual(pos2, "下轨附近")

    # ---------- B2.2 智能看板 + WS ----------

    async def test_dashboard_config_and_cards(self) -> None:
        resp = await self.http.get("/api/v1/dashboard/config")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["cards"]), 5)

        custom = {
            "cards": [
                {"id": "sentiment_radar", "title": "市场情绪雷达 · A股", "market": "cn", "refresh": "实时", "order": 2},
                {"id": "index_overview", "title": "指数概览", "market": "cn", "refresh": "实时", "order": 1},
            ]
        }
        resp = await self.http.put("/api/v1/dashboard/config", json=custom)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([c["id"] for c in resp.json()["cards"]], ["index_overview", "sentiment_radar"])

        # 重复 id 返回 400
        resp = await self.http.put(
            "/api/v1/dashboard/config",
            json={"cards": [{"id": "x", "title": "A"}, {"id": "x", "title": "B"}]},
        )
        self.assertEqual(resp.status_code, 400)

        # 市场概览
        resp = await self.http.get("/api/v1/dashboard/markets", params={"market": "cn"})
        self.assertEqual(resp.status_code, 200)
        mk = resp.json()
        self.assertEqual(mk["timezone"], "Asia/Shanghai")
        self.assertEqual(mk["advance_count"], 2)
        self.assertEqual(mk["decline_count"], 2)
        self.assertGreater(mk["total_amount"], 0)

        # 板块表现
        resp = await self.http.get("/api/v1/dashboard/sectors", params={"market": "cn"})
        self.assertEqual(resp.status_code, 200)
        sec = resp.json()
        self.assertTrue(sec["strongest"])
        self.assertTrue(sec["weakest"])
        bank = next(s for s in sec["sectors"] if s["name"] == "银行")
        self.assertAlmostEqual(bank["change_pct"], round(((1.25 - 0.60) / 2) / 100, 6))

        # 情绪雷达
        resp = await self.http.get("/api/v1/dashboard/sentiment", params={"market": "cn"})
        self.assertEqual(resp.status_code, 200)
        sent = resp.json()
        self.assertTrue(0 <= sent["composite"] <= 100)
        for dim in ("赚钱效应", "趋势强度", "量能配合", "波动水平", "风险偏好", "上涨广度"):
            self.assertIn(dim, sent["dimensions"])

        # 无港股行情时返回 424
        resp = await self.http.get("/api/v1/dashboard/sentiment", params={"market": "hk"})
        self.assertEqual(resp.status_code, 424)
        self.assertEqual(resp.json()["code"], "DATA_UNAVAILABLE")

        # 异动与热度
        resp = await self.http.get("/api/v1/dashboard/moves", params={"market": "cn"})
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(resp.json()["count"], 1)
        resp = await self.http.get("/api/v1/dashboard/hot", params={"market": "cn"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["items"]), 4)

    def test_sentiment_pure_rules(self) -> None:
        bull = [{"pct_chg": 2.0, "turnover_rate": 4.0, "volume_ratio": 1.8} for _ in range(80)] + [
            {"pct_chg": -0.5, "turnover_rate": 1.0, "volume_ratio": 0.8} for _ in range(20)
        ]
        res_bull = score_sentiment(bull, above_ma20_ratio=0.85)
        self.assertGreater(res_bull.composite, 65)

        bear = [{"pct_chg": -3.0, "turnover_rate": 3.5, "volume_ratio": 1.5} for _ in range(80)] + [
            {"pct_chg": 0.3, "turnover_rate": 0.8, "volume_ratio": 0.7} for _ in range(20)
        ]
        res_bear = score_sentiment(bear, above_ma20_ratio=0.15)
        self.assertLess(res_bear.composite, 40)

        with self.assertRaises(V1Error):
            score_sentiment([])

    async def test_dashboard_ws_hub_and_config_push(self) -> None:
        hub = DashboardWSHub()

        class FakeWS:
            def __init__(self) -> None:
                self.frames: List[Dict[str, Any]] = []

            async def send_text(self, text: str) -> None:
                self.frames.append(json.loads(text))

        ws = FakeWS()
        await hub.register(ws, TEST_USER_ID)
        await hub.subscribe(ws, "cn")
        self.assertEqual(ws.frames[0]["op"], "sub_ack")
        self.assertEqual(ws.frames[1]["type"], "dashboard.update")
        self.assertEqual(ws.frames[1]["payload"]["market"], "cn")
        self.assertGreater(len(ws.frames[1]["payload"]["cards"]), 0)

        # 修改配置后主动推送
        from app.models.dashboard import DashboardConfig

        await self.http.put(
            "/api/v1/dashboard/config",
            json={"cards": [{"id": "sentiment_radar", "title": "情绪", "market": "cn", "order": 0}]},
        )
        await hub.notify_config_changed(TEST_USER_ID)
        last = ws.frames[-1]
        self.assertEqual(last["type"], "dashboard.update")
        self.assertEqual(last["payload"]["cards"][0]["id"], "sentiment")

        # 断线重连 resume_from 补拉
        ws2 = FakeWS()
        await hub.register(ws2, TEST_USER_ID)
        last_seq = ws.frames[-1]["seq"]
        await hub.subscribe(ws2, "cn", resume_from=last_seq - 1)
        types = [f.get("type") or f.get("op") for f in ws2.frames]
        self.assertIn("dashboard.update", types)

    def test_dashboard_websocket_endpoint(self) -> None:
        # TestClient 使用独立事件循环，重置 WS Hub 锁避免跨循环绑定
        from app.services.dashboard.ws_hub import dashboard_ws_hub

        dashboard_ws_hub._lock = asyncio.Lock()
        dashboard_ws_hub.user_connections.clear()
        dashboard_ws_hub.conn_user.clear()
        dashboard_ws_hub.conn_markets.clear()

        token = AuthService.create_access_token(sub="tester")
        with TestClient(self.app) as client:
            with client.websocket_connect(f"/api/v1/ws/dashboard?token={token}") as ws:
                ws.send_json({"op": "sub", "topic": "dashboard", "market": "cn"})
                ack = ws.receive_json()
                self.assertEqual(ack["op"], "sub_ack")
                update = ws.receive_json()
                self.assertEqual(update["type"], "dashboard.update")
                self.assertIn("seq", update)
                self.assertIn("ts", update)

                ws.send_json({"op": "ping", "t": 12345})
                pong = ws.receive_json()
                self.assertEqual(pong, {"op": "pong", "t": 12345})

        # 无 token 连接被拒绝
        with TestClient(self.app) as client:
            with self.assertRaises(Exception):
                with client.websocket_connect("/api/v1/ws/dashboard"):
                    pass

    def test_phase2_openapi_contract_coverage(self) -> None:
        from scripts.check_v1_contract import build_v1_openapi

        spec = build_v1_openapi()
        expected = {
            "/api/v1/watchlist": {"get", "post"},
            "/api/v1/watchlist/{code}": {"delete"},
            "/api/v1/watchlist/groups": {"put"},
            "/api/v1/watchlist/import": {"post"},
            "/api/v1/portfolio": {"get"},
            "/api/v1/dashboard/config": {"get", "put"},
            "/api/v1/dashboard/markets": {"get"},
            "/api/v1/dashboard/sectors": {"get"},
            "/api/v1/dashboard/sentiment": {"get"},
            "/api/v1/dashboard/moves": {"get"},
            "/api/v1/dashboard/hot": {"get"},
            "/api/v1/stocks/{code}/reports/status": {"get"},
            "/api/v1/reports/{reportId}": {"get"},
            "/api/v1/reports/{reportId}/export": {"post"},
        }
        for path, methods in expected.items():
            self.assertIn(path, spec["paths"], f"缺少路径 {path}")
            for method in methods:
                self.assertIn(method, spec["paths"][path], f"缺少 {method.upper()} {path}")

        # 校验情绪雷达六维中文别名输出
        schemas = spec["components"]["schemas"]
        dim_props = set(schemas["SentimentDimensions"]["properties"].keys())
        self.assertEqual(dim_props, {"赚钱效应", "趋势强度", "量能配合", "波动水平", "风险偏好", "上涨广度"})

    # ---------- B2.3 报告状态 / 读取 / 导出 ----------

    async def test_reports_status_and_read_modes(self) -> None:
        resp = await self.http.get("/api/v1/stocks/600519/reports/status")
        self.assertEqual(resp.status_code, 200)
        st = resp.json()
        self.assertEqual(st["total"], 10)
        self.assertEqual(st["full_report"]["status"], "已生成")
        self.assertEqual(st["full_report"]["report_id"], "600519_20261126_094700")
        sec_map = {s["id"]: s for s in st["sections"]}
        self.assertEqual(sec_map["01"]["status"], "已生成")
        self.assertEqual(sec_map["05"]["status"], "已生成")
        self.assertEqual(sec_map["09"]["status"], "已生成")
        self.assertEqual(sec_map["02"]["status"], "生成中")

        # 读取完整报告（专业版）
        resp = await self.http.get("/api/v1/reports/600519_20261126_094700", params={"mode": "pro"})
        self.assertEqual(resp.status_code, 200)
        rep = resp.json()
        self.assertEqual(rep["code"], "600519.SH")
        self.assertEqual(rep["section"], "完整报告")
        self.assertIn("财务分析", rep["body_markdown"])
        self.assertTrue(rep["traceable"])
        self.assertGreater(rep["word_count"], 50)

        # 读取单项专项
        resp = await self.http.get(f"/api/v1/reports/{sec_map['01']['report_id']}", params={"mode": "pro"})
        self.assertEqual(resp.status_code, 200)
        sec_rep = resp.json()
        self.assertEqual(sec_rep["section"], "01 · 财务分析")
        self.assertIn("ROE", sec_rep["body_markdown"])

        # 白话版（Phase 2 预留字段，回退专业版）
        resp = await self.http.get("/api/v1/reports/600519_20261126_094700", params={"mode": "plain"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["mode"], "plain")
        self.assertFalse(resp.json()["plain_available"])

        # 越权访问他人报告返回 404
        resp = await self.http.get("/api/v1/reports/600036_20261126_100000")
        self.assertEqual(resp.status_code, 404)
        resp = await self.http.get("/api/v1/reports/rep_sec_01_600036")
        self.assertEqual(resp.status_code, 404)

    async def test_report_export_done_and_engine_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            with (
                patch.object(export_service, "EXPORT_DIR", Path(tmp_dir)),
                patch.object(report_exporter, "pdfkit_available", True),
                patch.object(report_exporter, "generate_pdf_report", return_value=b"%PDF-1.4\nfake-pdf"),
            ):
                resp = await self.http.post(
                    "/api/v1/reports/600519_20261126_094700/export", json={"mode": "pro"}
                )
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertEqual(body["status"], "done")
                self.assertIsNotNone(body["download_url"])

                dl = await self.http.get(body["download_url"])
                self.assertEqual(dl.status_code, 200)
                self.assertEqual(dl.content, b"%PDF-1.4\nfake-pdf")

                # 他人无法下载
                self.app.dependency_overrides[get_current_user] = lambda: {"id": OTHER_USER_ID, "username": "other"}
                dl_other = await self.http.get(body["download_url"])
                self.assertEqual(dl_other.status_code, 404)
                self.app.dependency_overrides[get_current_user] = lambda: {"id": TEST_USER_ID, "username": "tester"}

        # 无 wkhtmltopdf 引擎时返回 processing，不伪造下载地址
        with patch.object(report_exporter, "pdfkit_available", False):
            resp = await self.http.post("/api/v1/reports/600519_20261126_094700/export", json={})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["status"], "processing")
            self.assertIsNone(resp.json()["download_url"])
            await asyncio.sleep(0.05)


if __name__ == "__main__":
    unittest.main()
