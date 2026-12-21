"""
Phase 4 接口单元/契约/WebSocket 测试（标准库 unittest，零额外依赖）

覆盖：
- B4.1 预警（7 个操作 + /ws/alerts）：NL 解析与 422 禁区、近一年历史回测、规则 CRUD 与归属隔离、
  盘中扫描写流水、合并推送/静默延迟/自动暂停、WS alert.triggered
- B4.2 技能与套件（5 个操作）：发现区搜索、审计日志、套件列表、Saga 事务安装与失败整体回滚、卸载保留个人数据
- B4.3 复盘日报（3 个操作）：盘后四栏复盘、隔夜四栏复盘、报告加入本周复盘 201

运行方式：
    .venv\\Scripts\\python.exe -m unittest tests.test_v1.test_phase4_v1 -v
"""

from __future__ import annotations

import asyncio
import json
import math
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
from bson import ObjectId
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.v1_response import V1Error, v1_error_handler, v1_http_exception_handler, v1_request_validation_handler
from app.middleware.request_id import RequestIDMiddleware
from app.models.alert import AlertRuleInput
from app.routers.auth_db import get_current_user
from app.routers.v1 import router as v1_router
from app.services.alerts import engine as alert_engine
from app.services.alerts.alert_ws_hub import AlertWSHub, alert_ws_hub
from app.services.alerts.backtest import compute_backtest_stats
from app.services.alerts.rule_service import create_rule
from app.services.auth.auth_service import AuthService
from app.services.bundles import installer as bundle_installer
from app.services.dashboard.hot_service import clear_hot_cache
from app.services.dashboard.sentiment_engine import clear_sentiment_cache
from app.services.dashboard.snapshot import clear_snapshot_cache
from app.services.market_data.search_service import clear_search_cache
from app.services.review import daily_service, overnight_service
from app.services.rules.condition_evaluator import build_context_at, evaluate_condition, prepare_indicator_frame
from app.services.skills.audit_service import record_skill_call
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


def _sine_bars(symbol: str, days: int = 250) -> List[Dict[str, Any]]:
    base = datetime(2025, 11, 26)
    bars = []
    for i in range(days):
        close = round(13.0 + 1.5 * math.sin(i / 7.0), 2)
        bars.append(
            {
                "symbol": symbol,
                "trade_date": (base + timedelta(days=i)).strftime("%Y-%m-%d"),
                "open": close - 0.1,
                "high": close + 0.25,
                "low": close - 0.25,
                "close": close,
                "volume": 1000000 + (i % 5) * 100000,
                "pct_chg": 0.8 if i % 2 == 0 else -0.6,
            }
        )
    return bars


class Phase4V1TestCase(unittest.IsolatedAsyncioTestCase):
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
                "current_price": 14.20,
                "close": 14.20,
                "pct_chg": 1.25,
                "volume_ratio": 1.3,
                "amount": 1500000000.0,
                "updated_at": now,
                "trade_date": now.strftime("%Y-%m-%d"),
                "market_info": {"market_type": "CN"},
            }
        )
        for bar in _sine_bars("600036.SH", 250):
            await self.client_wrapper["stock_db"]["stock_daily_technical"].insert_one(bar)

        await self.db["watchlists"].insert_one(
            {
                "user_id": TEST_USER_ID,
                "code": "600036.SH",
                "symbol": "600036",
                "name": "招商银行",
                "group": "持仓",
                "remark": "缩量回踩才接",
                "created_at": now,
            }
        )
        await self.db["analysis_tasks"].insert_one(
            {"task_id": "task-cmb-1", "user_id": TEST_USER_ID, "stock_code": "600036", "status": "completed"}
        )
        await self.db["analysis_reports"].insert_one(
            {
                "analysis_id": "600036_20261126_100000",
                "task_id": "task-cmb-1",
                "stock_symbol": "600036",
                "stock_name": "招商银行",
                "timestamp": datetime(2026, 11, 26, 10, 0),
                "summary": "资产质量稳健，估值处于低位。",
                "reports": {"fundamentals_report": "招商银行 ROE 保持行业领先。"},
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

    # ---------- B4.1 条件引擎 / 解析 / 回测 / CRUD ----------

    def test_condition_evaluator_pure(self) -> None:
        df = pd.DataFrame(
            {
                "close": [100.0] * 29 + [100.8],
                "open": [100.0] * 30,
                "high": [101.0] * 30,
                "low": [99.0] * 30,
                "volume": [1000.0] * 29 + [400.0],
            }
        )
        ind = prepare_indicator_frame(df)
        ctx = build_context_at(ind, len(ind) - 1)
        cond = {"condition_type": "均线", "params": {"ma": "MA20", "direction": "接近", "tolerance": "±1.5%"}}
        ok, reasons = evaluate_condition(cond, ctx)
        self.assertTrue(ok, reasons)

        # AND 复合：接近 MA20 且缩量（400 < 前 5 日均量 1000 的 0.6 倍? vol_ma5=880, 400/880=0.45 <= 0.6）
        cond_and = {
            "condition_type": "均线",
            "params": {"ma": "MA20", "direction": "接近", "tolerance": "±1.5%"},
            "composite": {"logic": "AND", "conditions": [{"condition_type": "量能异动", "params": {"vol_ratio_max": 0.6}}]},
        }
        ok_and, _ = evaluate_condition(cond_and, ctx)
        self.assertTrue(ok_and)

        # OR 复合：价格 >= 200（不满足）或 MA20 接近（满足） -> True
        cond_or = {
            "logic": "OR",
            "conditions": [
                {"condition_type": "固定价格", "params": {"price": 200, "operator": ">="}},
                cond,
            ],
        }
        ok_or, _ = evaluate_condition(cond_or, ctx)
        self.assertTrue(ok_or)

    def test_backtest_pure_stats(self) -> None:
        df = pd.DataFrame(_sine_bars("600036.SH", 250))
        cond = {"condition_type": "均线", "params": {"ma": "MA20", "direction": "接近", "tolerance": "±1.5%"}}
        stats = compute_backtest_stats(df, cond)
        self.assertGreater(stats["trigger_count_1y"], 5)
        self.assertEqual(len(stats["distribution"]), stats["trigger_count_1y"])
        self.assertTrue(0 <= stats["win_rate_10d"] <= 100)

    async def test_alert_parse_and_backtest_endpoints(self) -> None:
        resp = await self.http.post("/api/v1/alerts/parse", json={"text": "招商银行接近 20 日线时叫我"})
        self.assertEqual(resp.status_code, 200)
        parsed = resp.json()
        self.assertEqual(parsed["condition_type"], "均线")
        self.assertEqual(parsed["params"]["ma"], "MA20")
        self.assertTrue(parsed["needs_confirmation"])
        self.assertIn("日均振幅", parsed["ai_suggestion"])
        self.assertIn("近一年", parsed["history_hint"])

        # 缩量复合条件解析
        resp = await self.http.post("/api/v1/alerts/parse", json={"text": "招商银行缩量回踩 20 日线 ±2% 时提醒我"})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNotNone(resp.json()["composite"])

        # 命中买卖指令 -> 422
        resp = await self.http.post("/api/v1/alerts/parse", json={"text": "跌破 20 日线帮我卖出"})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.json()["code"], "INTENT_REJECTED")

        # 缺少股票 -> 422
        resp = await self.http.post("/api/v1/alerts/parse", json={"text": "接近 20 日线时叫我"})
        self.assertEqual(resp.status_code, 422)

        # 历史胜率回测
        cond_json = json.dumps({"condition_type": "均线", "params": {"ma": "MA20", "direction": "接近", "tolerance": "±1.5%"}})
        resp = await self.http.get("/api/v1/alerts/backtest", params={"code": "600036.SH", "condition": cond_json})
        self.assertEqual(resp.status_code, 200)
        bt = resp.json()
        self.assertIn("非 AI", bt["stat_note"])
        self.assertGreater(bt["trigger_count_1y"], 5)
        self.assertEqual(len(bt["distribution"]), bt["trigger_count_1y"])

        # 非法 JSON -> 400
        resp = await self.http.get("/api/v1/alerts/backtest", params={"code": "600036.SH", "condition": "{bad"})
        self.assertEqual(resp.status_code, 400)

    async def test_alert_rule_crud_and_ownership(self) -> None:
        payload = {
            "code": "600036.SH",
            "condition_type": "均线",
            "params": {"ma": "MA20", "direction": "接近", "tolerance": "±1.5%"},
            "validity": "30 天",
            "action_on_trigger": "自动暂停",
            "trigger_limit": "5 次/日",
        }
        resp = await self.http.post("/api/v1/alerts", json=payload)
        self.assertEqual(resp.status_code, 201)
        rule = resp.json()
        self.assertTrue(rule["id"].startswith("a_"))
        self.assertIn("招商银行", rule["title"])
        alert_id = rule["id"]

        resp = await self.http.get("/api/v1/alerts")
        self.assertEqual(resp.json()["active"], 1)

        resp = await self.http.put(f"/api/v1/alerts/{alert_id}/toggle", json={"enabled": False})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["enabled"])
        resp = await self.http.get("/api/v1/alerts")
        self.assertEqual(resp.json()["active"], 0)

        # 越权访问
        self.app.dependency_overrides[get_current_user] = lambda: {"id": OTHER_USER_ID, "username": "other"}
        resp = await self.http.put(f"/api/v1/alerts/{alert_id}/toggle", json={"enabled": True})
        self.assertEqual(resp.status_code, 404)
        resp = await self.http.delete(f"/api/v1/alerts/{alert_id}")
        self.assertEqual(resp.status_code, 404)
        self.app.dependency_overrides[get_current_user] = lambda: {"id": TEST_USER_ID, "username": "tester"}

        resp = await self.http.delete(f"/api/v1/alerts/{alert_id}")
        self.assertEqual(resp.status_code, 204)
        resp = await self.http.delete(f"/api/v1/alerts/{alert_id}")
        self.assertEqual(resp.status_code, 404)

    async def test_alert_engine_quiet_hours_and_merge_push(self) -> None:
        hub = AlertWSHub()
        ws = FakeWS()
        await hub.register(ws, TEST_USER_ID)
        await hub.subscribe(ws, alert_ids=None)

        # 1. 静默时段（00:00-23:59）：触发写流水但不即时推送，且自动暂停
        await self.http.put(
            "/api/v1/notification/settings",
            json={"merge_push": True, "quiet_hours": "00:00-23:59", "smart_denoise": True, "daily_digest": False},
        )
        r1 = await create_rule(
            TEST_USER_ID,
            AlertRuleInput(
                code="600036.SH", condition_type="固定价格", params={"price": 10.0, "operator": ">="}, action_on_trigger="自动暂停"
            ),
        )
        with patch.object(alert_engine, "alert_ws_hub", hub):
            delivered = await alert_engine.scan_alerts(user_id=TEST_USER_ID)
        self.assertEqual(delivered, [])
        # 静默期内除 sub_ack 控制帧外，不应收到任何 alert.triggered 事件
        self.assertEqual([f for f in ws.frames if f.get("type") == "alert.triggered"], [])
        deferred = await self.db["alert_deferred"].find({"user_id": TEST_USER_ID}).to_list(10)
        self.assertEqual(len(deferred), 1)

        resp = await self.http.get("/api/v1/alerts/triggers")
        self.assertEqual(resp.json()["count"], 1)
        rule_after = await self.db["alert_rules"].find_one({"alert_id": r1.id})
        self.assertFalse(rule_after["enabled"])
        self.assertEqual(rule_after["status"], "已触发并自动暂停")

        # 2. 非静默时段 + 合并推送：同股两条同时触发合并为一帧
        # 静默窗口按「当前时间 + 2 小时」起 1 小时动态计算，避免真实时刻落在硬编码窗口（如午休 12:30-13:00）内时测试必挂
        quiet_start = (now_tz() + timedelta(hours=2)).strftime("%H:%M")
        quiet_end = (now_tz() + timedelta(hours=3)).strftime("%H:%M")
        await self.http.put(
            "/api/v1/notification/settings",
            json={"merge_push": True, "quiet_hours": f"{quiet_start}-{quiet_end}", "smart_denoise": True, "daily_digest": False},
        )
        for _ in range(2):
            await create_rule(
                TEST_USER_ID,
                AlertRuleInput(
                    code="600036.SH", condition_type="固定价格", params={"price": 10.0, "operator": ">="}, action_on_trigger="一键续设"
                ),
            )
        hub2 = AlertWSHub()
        ws2 = FakeWS()
        await hub2.register(ws2, TEST_USER_ID)
        await hub2.subscribe(ws2, alert_ids=None)
        with patch.object(alert_engine, "alert_ws_hub", hub2):
            delivered2 = await alert_engine.scan_alerts(user_id=TEST_USER_ID)
        # 1 条本轮合并推送 + 1 条静默结束自动补发的延迟事件
        self.assertEqual(len(delivered2), 2)
        merged_events = [e for e in delivered2 if e.get("merged")]
        deferred_events = [e for e in delivered2 if e.get("deferred")]
        self.assertEqual(len(merged_events), 1)
        self.assertEqual(len(merged_events[0]["alert_ids"]), 2)
        self.assertIn("你的备注「缩量回踩才接」", merged_events[0]["attribution"])
        self.assertEqual(len(deferred_events), 1)
        self.assertTrue(deferred_events[0]["quiet_hours_applied"])
        self.assertEqual(ws2.frames[-1]["type"], "alert.triggered")
        notifs = await self.db["notifications"].find({"user_id": TEST_USER_ID}).to_list(10)
        self.assertEqual(len(notifs), 2)

    # ---------- B4.2 技能审计 / 搜索 / 套件 ----------

    async def test_skills_search_and_audit_logs(self) -> None:
        resp = await self.http.get("/api/v1/skills/search", params={"q": "预警"})
        self.assertEqual(resp.status_code, 200)
        names = [i["name"] for i in resp.json()["results"]]
        self.assertIn("智能预警", names)

        resp = await self.http.get("/api/v1/skills/search")
        third_party = next(i for i in resp.json()["results"] if i["name"] == "网格交易助手")
        self.assertEqual(third_party["review_status"], "内测邀请中")
        self.assertEqual(third_party["rating"], 4.6)

        await record_skill_call(
            TEST_USER_ID, "tester", "stock_quick_read", "个股速读", "iFinD", "2026-11-20", success=True, latency_ms=900
        )
        resp = await self.http.get("/api/v1/skills/audit-logs", params={"skill_id": "stock_quick_read"})
        self.assertEqual(resp.status_code, 200)
        items = resp.json()["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["connector"], "iFinD")
        self.assertEqual(items[0]["result"], "成功")
        self.assertEqual(items[0]["latency_ms"], 900)

    async def test_bundles_install_restore_uninstall_and_rollback(self) -> None:
        resp = await self.http.get("/api/v1/bundles")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["items"]), 3)

        # 预先停用 smart_alert，安装后应启用，卸载后应恢复原停用状态
        await self.http.put("/api/v1/skills/smart_alert/toggle", json={"enabled": False})
        resp = await self.http.post("/api/v1/bundles/bundle_watch/install")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertEqual(len(body["steps"]), 5)
        self.assertTrue(all(s["status"] in {"ok", "skipped"} for s in body["steps"]))

        resp = await self.http.get("/api/v1/skills")
        smart = next(s for s in resp.json()["items"] if s["id"] == "smart_alert")
        self.assertTrue(smart["enabled"])

        # 卸载套件（204），恢复原状态且保留个人数据
        resp = await self.http.delete("/api/v1/bundles/bundle_watch")
        self.assertEqual(resp.status_code, 204)
        resp = await self.http.get("/api/v1/skills")
        smart = next(s for s in resp.json()["items"] if s["id"] == "smart_alert")
        self.assertFalse(smart["enabled"])
        watch_count = await self.db["watchlists"].count_documents({"user_id": TEST_USER_ID})
        self.assertEqual(watch_count, 1)

        # 失败整体回滚：清空免费源后注入含非法技能的套件，安装返回 422 且补偿移除新建的免费连接器与安装记录
        await self.db["connectors"].delete_many({"user_id": TEST_USER_ID})
        bundle_installer.BUNDLE_MAP["bundle_bad"] = {
            "id": "bundle_bad",
            "name": "异常套件",
            "skills": ["not_exist_skill"],
            "connectors": ["ashare_mcp"],
            "byok_guide": False,
        }
        try:
            resp = await self.http.post("/api/v1/bundles/bundle_bad/install")
            self.assertEqual(resp.status_code, 422)
            self.assertEqual(resp.json()["code"], "INTENT_REJECTED")
            free_conn = await self.db["connectors"].find_one({"user_id": TEST_USER_ID, "type": "ashare_mcp"})
            self.assertIsNone(free_conn)
            bad_record = await self.db["user_bundles"].find_one({"user_id": TEST_USER_ID, "bundle_id": "bundle_bad"})
            self.assertIsNone(bad_record)
        finally:
            bundle_installer.BUNDLE_MAP.pop("bundle_bad", None)

    # ---------- B4.3 复盘日报 ----------

    async def test_daily_overnight_and_weekly_reviews(self) -> None:
        now = now_tz()
        await self.db["alert_triggers"].insert_one(
            {
                "trigger_id": "trg_1",
                "alert_id": "a_1",
                "user_id": TEST_USER_ID,
                "code": "600036.SH",
                "title": "招商银行 · 接近 MA20 ±1.5%",
                "detail": "现价接近 MA20",
                "attribution": "量能萎缩",
                "verdict": "有效",
                "trigger_date": now.strftime("%Y-%m-%d"),
                "triggered_at": now,
            }
        )
        # 显式关闭 LLM：防开发机配置了 LLM 环境变量时测试真调外部 API（agent 化后 daily 也走 review_agent）
        with patch.object(daily_service, "resolve_llm_config", new=AsyncMock(return_value=None)):
            resp = await self.http.get("/api/v1/review/daily")
            self.assertEqual(resp.status_code, 200)
            daily = resp.json()
        for col in ("今日触发", "有效触发", "失效触发", "漏触发"):
            self.assertIn(col, daily["columns"])
        self.assertIn("招商银行", daily["columns"]["今日触发"])

        with patch.object(overnight_service, "resolve_llm_config", new=AsyncMock(return_value=None)):
            resp = await self.http.get("/api/v1/review/overnight", params={"market": "cn"})
        self.assertEqual(resp.status_code, 200)
        overnight = resp.json()
        for col in ("归因", "主线", "资金", "观察"):
            self.assertIn(col, overnight["columns"])

        resp = await self.http.post(
            "/api/v1/review/weekly/items",
            json={"report_id": "600036_20261126_100000", "note": "跟踪缩量回踩"},
        )
        self.assertEqual(resp.status_code, 201)
        self.assertTrue(resp.json()["added"])
        self.assertRegex(resp.json()["week"], r"^\d{4}-W\d{2}$")

    # ---------- WS / OpenAPI ----------

    def test_ws_alerts_endpoint(self) -> None:
        alert_ws_hub._lock = asyncio.Lock()
        alert_ws_hub.conn_user.clear()
        alert_ws_hub.conn_alert_ids.clear()

        token = AuthService.create_access_token(sub="tester")
        with TestClient(self.app) as client:
            with client.websocket_connect(f"/api/v1/ws/alerts?token={token}") as ws:
                ws.send_json({"op": "sub", "topic": "alerts"})
                ack = ws.receive_json()
                self.assertEqual(ack["op"], "sub_ack")
                ws.send_json({"op": "ping", "t": 7})
                self.assertEqual(ws.receive_json(), {"op": "pong", "t": 7})

                client.portal.call(
                    alert_ws_hub.emit_alert,
                    TEST_USER_ID,
                    {"alert_id": "a_102", "title": "招商银行 已回踩 20 日线", "merged": False},
                )
                frame = ws.receive_json()
                self.assertEqual(frame["type"], "alert.triggered")
                self.assertEqual(frame["payload"]["alert_id"], "a_102")

    def test_phase4_openapi_contract_coverage(self) -> None:
        from scripts.check_v1_contract import build_v1_openapi

        spec = build_v1_openapi()
        expected = {
            "/api/v1/alerts/parse": {"post"},
            "/api/v1/alerts/backtest": {"get"},
            "/api/v1/alerts": {"get", "post"},
            "/api/v1/alerts/{alertId}/toggle": {"put"},
            "/api/v1/alerts/{alertId}": {"delete"},
            "/api/v1/alerts/triggers": {"get"},
            "/api/v1/skills/audit-logs": {"get"},
            "/api/v1/skills/search": {"get"},
            "/api/v1/bundles": {"get"},
            "/api/v1/bundles/{bundleId}/install": {"post"},
            "/api/v1/bundles/{bundleId}": {"delete"},
            "/api/v1/review/daily": {"get"},
            "/api/v1/review/overnight": {"get"},
            "/api/v1/review/weekly/items": {"post"},
        }
        for path, methods in expected.items():
            self.assertIn(path, spec["paths"])
            for method in methods:
                self.assertIn(method, spec["paths"][path])
        self.assertIn("201", spec["paths"]["/api/v1/alerts"]["post"]["responses"])
        self.assertIn("204", spec["paths"]["/api/v1/alerts/{alertId}"]["delete"]["responses"])
        self.assertIn("201", spec["paths"]["/api/v1/review/weekly/items"]["post"]["responses"])


if __name__ == "__main__":
    unittest.main()
