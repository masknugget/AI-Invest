"""
Phase 0 + Phase 1 接口单元/契约测试（标准库 unittest，无需额外依赖）

运行方式：
    .venv\\Scripts\\python.exe -m unittest tests.test_v1.test_phase1_v1 -v
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from typing import Any, Dict
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bson import ObjectId
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from httpx import ASGITransport, AsyncClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.v1_response import (
    V1Error,
    v1_error_handler,
    v1_http_exception_handler,
    v1_request_validation_handler,
)
from app.middleware.request_id import RequestIDMiddleware
from app.routers.auth_db import get_current_user
from app.routers.v1 import router as v1_router
from app.services.connectors.crypto import decrypt_credential, encrypt_credential, mask_credential
from app.services.market_data.pinyin_utils import to_pinyin_initials
from app.services.market_data.search_service import clear_search_cache
from app.services.market_data.symbol_utils import format_market_cap, normalize_stock_code

try:
    from .fakes import FakeDatabase, FakeRedis
except ImportError:  # 支持直接以文件路径运行 unittest
    from fakes import FakeDatabase, FakeRedis

TEST_USER_ID = str(ObjectId())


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


class Phase1V1TestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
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

        # 准备基础股票与行情数据
        await self.db["stock_basic_info"].insert_one(
            {
                "code": "600519",
                "symbol": "600519",
                "full_symbol": "600519.SH",
                "name": "贵州茅台",
                "industry": "白酒",
                "list_date": "20010827",
                "status": "L",
                "pe": 22.8,
                "pb": 8.9,
            }
        )
        await self.db["stock_basic_info"].insert_one(
            {
                "code": "600036",
                "symbol": "600036",
                "full_symbol": "600036.SH",
                "name": "招商银行",
                "industry": "银行",
                "list_date": "20020409",
                "status": "L",
            }
        )
        await self.db["stock_basic_info"].insert_one(
            {
                "code": "000001",
                "symbol": "000001",
                "full_symbol": "000001.SZ",
                "name": "平安银行",
                "industry": "银行",
                "list_date": "19910403",
                "status": "L",
            }
        )
        await self.db["market_quotes"].insert_one(
            {
                "code": "600519",
                "symbol": "600519",
                "full_symbol": "600519.SH",
                "name": "贵州茅台",
                "current_price": 1521.0,
                "close": 1521.0,
                "change": -6.41,
                "pct_chg": -0.42,
                "pe_ttm": 22.8,
                "pb": 8.9,
                "total_mv": 1910000000000.0,
                "trade_date": "2026-11-25",
            }
        )
        # 财务数据（stock_db.stock_daily_basic）
        stock_db = self.client_wrapper["stock_db"]
        await stock_db["stock_daily_basic"].insert_one(
            {
                "symbol": "600519.SH",
                "trade_date": "2024-12-31",
                "roe": 34.2,
                "gross_margin": 91.5,
                "net_margin": 52.1,
                "eps": 68.64,
                "bps": 200.1,
            }
        )
        await stock_db["stock_daily_basic"].insert_one(
            {
                "symbol": "600519.SH",
                "trade_date": "2023-12-31",
                "roe": 33.9,
                "gross_margin": 91.2,
                "net_margin": 51.8,
                "eps": 59.49,
                "bps": 175.0,
            }
        )
        await self.db["users"].insert_one(
            {
                "_id": ObjectId(TEST_USER_ID),
                "username": "tester",
                "favorite_stocks": [{"stock_code": "600519", "stock_name": "贵州茅台", "market": "A股"}],
                "preferences": {"default_analysts": ["市场分析师", "基本面分析师"], "language": "zh-CN"},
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
        clear_search_cache()

    # ---------- 工具函数 ----------

    def test_utils_pinyin_symbol_crypto(self) -> None:
        self.assertEqual(to_pinyin_initials("贵州茅台"), "GZMT")
        self.assertEqual(to_pinyin_initials("招商银行"), "ZSYH")
        self.assertEqual(to_pinyin_initials("平安银行"), "PAYH")

        self.assertEqual(normalize_stock_code("sh600519").full_code, "600519.SH")
        self.assertEqual(normalize_stock_code("700").full_code, "00700.HK")
        self.assertEqual(normalize_stock_code("NVDA").timezone, "America/New_York")
        self.assertEqual(format_market_cap(1910000000000), "1.91万亿")

        plain = "sk-test-secret-123456"
        token = encrypt_credential(plain)
        self.assertNotIn(plain, token)
        self.assertEqual(decrypt_credential(token), plain)
        self.assertEqual(mask_credential(plain), "sk-t...3456")

    # ---------- 鉴权与错误格式 ----------

    async def test_unauthorized_returns_contract_error(self) -> None:
        self.app.dependency_overrides.clear()
        resp = await self.http.get("/api/v1/skills")
        self.assertEqual(resp.status_code, 401)
        body = resp.json()
        self.assertEqual(body["code"], "UNAUTHORIZED")
        self.assertIn("trace_id", body)
        self.assertIn("X-Trace-ID", resp.headers)

    async def test_validation_error_returns_422_contract(self) -> None:
        resp = await self.http.get("/api/v1/stocks/search")
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.json()["code"], "INTENT_REJECTED")

    # ---------- 连接器（6 个接口） ----------

    async def test_connectors_lifecycle(self) -> None:
        # 1. 列表（含未配置项 + 免费兜底）
        resp = await self.http.get("/api/v1/connectors")
        self.assertEqual(resp.status_code, 200)
        items = resp.json()["items"]
        self.assertEqual(len(items), 4)
        ashare = next(i for i in items if i["type"] == "ashare_mcp")
        self.assertEqual(ashare["status"], "兜底")

        # 2. 添加 BYOK 连接器（201）
        resp = await self.http.post(
            "/api/v1/connectors",
            json={"type": "ifind_mcp", "credential": "sk-ifind-secret-abcdef", "auth_mode": "paste"},
        )
        self.assertEqual(resp.status_code, 201)
        connector = resp.json()
        self.assertEqual(connector["status"], "未配置")
        self.assertNotIn("credential", connector)
        cid = connector["id"]

        # 验证数据库中不落明文
        stored = await self.db["connectors"].find_one({"user_id": TEST_USER_ID, "type": "ifind_mcp"})
        self.assertIsNotNone(stored)
        self.assertNotIn("sk-ifind-secret-abcdef", stored["credential_encrypted"])

        # 3. 连接测试：未配置 MCP 地址时真实返回失败；连续 3 次后锁定 10 分钟
        with patch.dict(os.environ, {"IFIND_MCP_URL": ""}):
            for attempt in (1, 2, 3):
                resp = await self.http.post("/api/v1/connectors/test", json={"connector_id": cid})
                self.assertEqual(resp.status_code, 200)
                result = resp.json()
                self.assertFalse(result["ok"])
                self.assertEqual(result["failures_in_row"], attempt)

            # 第 4 次处于锁定状态
            resp = await self.http.post("/api/v1/connectors/test", json={"connector_id": cid})
            self.assertFalse(resp.json()["ok"])
            self.assertIn("暂停测试", resp.json()["quota_check"])

        # 免费兜底源测试成功
        resp = await self.http.post("/api/v1/connectors/test", json={"connector_id": "preset_ashare_mcp"})
        self.assertTrue(resp.json()["ok"])

        # 4. 今日数据质量
        resp = await self.http.get("/api/v1/connectors/quality")
        self.assertEqual(resp.status_code, 200)
        quality = resp.json()["items"]
        self.assertEqual(len(quality), 4)

        # 5. 数据源路由
        resp = await self.http.get("/api/v1/connectors/routing")
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(len(resp.json()["routes"]), 3)

        # 6. 撤销授权（204）
        resp = await self.http.delete(f"/api/v1/connectors/{cid}")
        self.assertEqual(resp.status_code, 204)
        resp = await self.http.delete(f"/api/v1/connectors/{cid}")
        self.assertEqual(resp.status_code, 404)

    # ---------- 行情数据（4 个接口） ----------

    async def test_stocks_search_and_quotes_and_fundamentals(self) -> None:
        # 代码搜索
        resp = await self.http.get("/api/v1/stocks/search", params={"q": "600519"})
        self.assertEqual(resp.status_code, 200)
        results = resp.json()["results"]
        self.assertEqual(results[0]["code"], "600519.SH")
        self.assertEqual(results[0]["name"], "贵州茅台")
        self.assertFalse(results[0]["quote_missing"])

        # 拼音首字母搜索
        resp = await self.http.get("/api/v1/stocks/search", params={"q": "zsyh"})
        self.assertEqual(resp.json()["results"][0]["code"], "600036.SH")

        # 简称搜索
        resp = await self.http.get("/api/v1/stocks/search", params={"q": "茅台"})
        self.assertEqual(resp.json()["results"][0]["code"], "600519.SH")

        # 批量行情快照
        resp = await self.http.get("/api/v1/quotes/batch", params={"codes": "600519.SH,600036.SH"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["timezone"], "Asia/Shanghai")
        self.assertEqual(len(body["quotes"]), 1)  # 600036 无行情记录
        self.assertAlmostEqual(body["quotes"][0]["change_pct"], -0.0042)

        # 单股行情详情
        resp = await self.http.get("/api/v1/stocks/600519/quote")
        self.assertEqual(resp.status_code, 200)
        detail = resp.json()
        self.assertEqual(detail["code"], "600519.SH")
        self.assertEqual(detail["market_cap"], "1.91万亿")
        self.assertTrue(detail["in_watchlist"])
        self.assertEqual(detail["reports_total"], 10)

        # 财务原始数据
        resp = await self.http.get("/api/v1/stocks/600519.SH/fundamentals")
        self.assertEqual(resp.status_code, 200)
        fin = resp.json()
        self.assertEqual(fin["periods"], ["2023", "2024"])
        roe_row = next(r for r in fin["rows"] if "ROE" in r["indicator"])
        self.assertEqual(roe_row["values"], [33.9, 34.2])

        # 无财务数据股票返回 424
        resp = await self.http.get("/api/v1/stocks/000001.SZ/fundamentals")
        self.assertEqual(resp.status_code, 424)
        self.assertEqual(resp.json()["code"], "DATA_UNAVAILABLE")
        self.assertEqual(resp.json()["guide"], "connector_setup")

    # ---------- 技能 / 通知设置 / 分析配置（6 个接口） ----------

    async def test_skills_toggle(self) -> None:
        resp = await self.http.get("/api/v1/skills")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["installed"], 8)
        self.assertEqual(len(resp.json()["items"]), 8)

        resp = await self.http.put("/api/v1/skills/smart_alert/toggle", json={"enabled": False})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["enabled"])

        resp = await self.http.get("/api/v1/skills")
        self.assertEqual(resp.json()["installed"], 7)

        resp = await self.http.put("/api/v1/skills/not_exist/toggle", json={"enabled": True})
        self.assertEqual(resp.status_code, 404)

    async def test_notification_settings(self) -> None:
        resp = await self.http.get("/api/v1/notification/settings")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["quiet_hours"], "12:30-15:00")

        payload = {"merge_push": False, "quiet_hours": "22:00-08:00", "smart_denoise": True, "daily_digest": True}
        resp = await self.http.put("/api/v1/notification/settings", json=payload)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["daily_digest"])

        resp = await self.http.get("/api/v1/notification/settings")
        self.assertEqual(resp.json()["quiet_hours"], "22:00-08:00")

        resp = await self.http.put("/api/v1/notification/settings", json={"quiet_hours": "25:00-26:00"})
        self.assertEqual(resp.status_code, 422)

    async def test_analysis_config(self) -> None:
        resp = await self.http.get("/api/v1/analysis/config")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["analyst_team"], ["市场分析师", "基本面分析师"])

        payload = {
            "code": "600036",
            "analysis_date": "2026-11-26",
            "language": "英文",
            "analyst_team": ["市场分析师", "新闻分析师"],
        }
        resp = await self.http.put("/api/v1/analysis/config", json=payload)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["language"], "英文")

        resp = await self.http.get("/api/v1/analysis/config")
        self.assertEqual(resp.json()["code"], "600036")
        self.assertEqual(resp.json()["analysis_date"], "2026-11-26")


if __name__ == "__main__":
    unittest.main()
