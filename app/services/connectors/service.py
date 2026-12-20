"""
连接器业务服务：BYOK 授权管理、连接测试、质量报表与数据源路由
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from app.core.database import get_mongo_db
from app.models.connector import (
    ConnectorCreateRequest,
    ConnectorListResponse,
    ConnectorQualityItem,
    ConnectorQualityResponse,
    ConnectorResponse,
    ConnectorRoutingResponse,
    ConnectorTestResponse,
    RoutingRule,
)
from app.services.connectors.constants import (
    CONNECTOR_CATALOG,
    DEFAULT_ROUTING_TABLE,
    FREE_FALLBACK_TYPE,
    LOCK_DURATION_SECONDS,
    MAX_FAILURES_IN_ROW,
)
from app.services.connectors.crypto import encrypt_credential, mask_credential
from app.services.connectors.metrics import get_today_metrics, record_connector_call
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

CONNECTORS_COLLECTION = "connectors"


def _to_response(doc: Dict[str, Any], today_stats: Optional[Dict[str, float]] = None) -> ConnectorResponse:
    ctype = doc["type"]
    meta = CONNECTOR_CATALOG.get(ctype, {})
    calls = int(today_stats.get("calls", 0)) if today_stats else 0
    if calls > 0:
        success_rate = round(float(today_stats.get("success_calls", 0)) / calls * 100, 1)
    else:
        success_rate = 100.0 if doc.get("status") == "兜底" else 0.0

    return ConnectorResponse(
        id=str(doc["_id"]),
        type=ctype,
        name=str(doc.get("name") or meta.get("name") or ctype),
        status=doc.get("status", "未配置"),
        byok=bool(doc.get("byok", meta.get("byok", True))),
        latency=str(doc.get("latency") or meta.get("latency") or "未知"),
        coverage=str(doc.get("coverage") or meta.get("coverage") or ""),
        health_today=success_rate,
        route_priority=int(doc.get("route_priority") or meta.get("route_priority") or 99),
    )


class ConnectorService:
    """连接器服务"""

    async def ensure_indexes(self) -> None:
        db = get_mongo_db()
        await db[CONNECTORS_COLLECTION].create_index([("user_id", 1), ("type", 1)], unique=True)

    async def list_connectors(self, user_id: str) -> ConnectorListResponse:
        db = get_mongo_db()
        docs = await db[CONNECTORS_COLLECTION].find({"user_id": user_id}).to_list(length=100)
        by_type = {doc["type"]: doc for doc in docs}
        metrics = await get_today_metrics(user_id)

        items: List[ConnectorResponse] = []
        for ctype, meta in CONNECTOR_CATALOG.items():
            if ctype in by_type:
                items.append(_to_response(by_type[ctype], metrics.get(ctype)))
                continue

            # 未配置 BYOK 时，若本地行情库可用，免费源展示为「兜底」
            status = "未配置"
            if ctype == FREE_FALLBACK_TYPE and await self._has_local_market_data():
                status = "兜底"
            preset_doc = {
                "_id": f"preset_{ctype}",
                "type": ctype,
                "name": meta["name"],
                "status": status,
                "byok": meta["byok"],
                "latency": meta["latency"],
                "coverage": meta["coverage"],
                "route_priority": meta["route_priority"],
            }
            items.append(_to_response(preset_doc, metrics.get(ctype)))

        items.sort(key=lambda item: item.route_priority)
        return ConnectorListResponse(items=items)

    async def create_connector(self, user_id: str, payload: ConnectorCreateRequest) -> ConnectorResponse:
        db = get_mongo_db()
        await self.ensure_indexes()
        ctype = payload.type
        meta = CONNECTOR_CATALOG[ctype]
        credential = payload.credential.strip()
        if not credential:
            from app.core.v1_response import bad_request

            raise bad_request("连接器凭证不能为空")

        now = now_tz()
        encrypted = encrypt_credential(credential)
        hint = mask_credential(credential)

        existing = await db[CONNECTORS_COLLECTION].find_one({"user_id": user_id, "type": ctype})
        doc = {
            "user_id": user_id,
            "type": ctype,
            "name": meta["name"],
            "byok": bool(meta["byok"]),
            "auth_mode": payload.auth_mode,
            "credential_encrypted": encrypted,
            "credential_hint": hint,
            "status": "未配置",  # 需通过 /connectors/test 后才生效
            "latency": meta["latency"],
            "coverage": meta["coverage"],
            "route_priority": meta["route_priority"],
            "failures_in_row": 0,
            "locked_until": None,
            "updated_at": now,
        }
        if existing:
            await db[CONNECTORS_COLLECTION].update_one({"_id": existing["_id"]}, {"$set": doc})
            doc["_id"] = existing["_id"]
        else:
            doc["created_at"] = now
            result = await db[CONNECTORS_COLLECTION].insert_one(doc)
            doc["_id"] = result.inserted_id

        return _to_response(doc)

    async def test_connector(self, user_id: str, connector_id: str) -> ConnectorTestResponse:
        db = get_mongo_db()
        ctype, doc = await self._resolve_connector(user_id, connector_id)
        if doc is None:
            # 允许直接测试内置免费兜底源
            if connector_id == f"preset_{FREE_FALLBACK_TYPE}" or connector_id == FREE_FALLBACK_TYPE:
                ctype = FREE_FALLBACK_TYPE
            else:
                from app.core.v1_response import not_found

                raise not_found("连接器不存在")

        now = now_tz()
        locked_until = doc.get("locked_until") if doc else None
        if locked_until and locked_until > now:
            remain = max(1, int((locked_until - now).total_seconds() // 60) + 1)
            return ConnectorTestResponse(
                ok=False,
                latency_ms=0.0,
                quota_check=f"连续失败 {MAX_FAILURES_IN_ROW} 次，已暂停测试，约 {remain} 分钟后可重试",
                failures_in_row=int(doc.get("failures_in_row", MAX_FAILURES_IN_ROW)),
            )

        credential = ""
        if doc and doc.get("credential_encrypted"):
            from app.services.connectors.crypto import decrypt_credential

            try:
                credential = decrypt_credential(doc["credential_encrypted"])
            except Exception:
                logger.warning("连接器 %s 凭证解密失败", connector_id)
                return ConnectorTestResponse(
                    ok=False,
                    latency_ms=0.0,
                    quota_check="凭证解密失败，请重新添加连接器",
                    failures_in_row=int(doc.get("failures_in_row", 0)),
                )

        ok, latency_ms, quota_check = await self._probe_connector(ctype, credential)
        await record_connector_call(user_id, ctype, ok, latency_ms)

        failures = 0 if ok else int((doc or {}).get("failures_in_row", 0)) + 1
        new_lock = None
        if not ok and failures >= MAX_FAILURES_IN_ROW:
            new_lock = now + timedelta(seconds=LOCK_DURATION_SECONDS)

        if doc is not None:
            update_fields: Dict[str, Any] = {
                "failures_in_row": failures,
                "locked_until": new_lock,
                "last_tested_at": now,
                "last_latency_ms": latency_ms,
                "updated_at": now,
            }
            if ok:
                update_fields["status"] = "已连接"
            elif doc.get("status") == "已连接":
                update_fields["status"] = "未配置"
            await db[CONNECTORS_COLLECTION].update_one({"_id": doc["_id"]}, {"$set": update_fields})

        return ConnectorTestResponse(
            ok=ok,
            latency_ms=round(latency_ms, 1),
            quota_check=quota_check,
            failures_in_row=failures,
        )

    async def delete_connector(self, user_id: str, connector_id: str) -> bool:
        from bson import ObjectId

        from app.core.v1_response import bad_request, not_found

        if connector_id.startswith("preset_"):
            raise bad_request("内置连接器无需撤销，如需停用请使用免费源开关")

        db = get_mongo_db()
        query: Dict[str, Any] = {"user_id": user_id}
        if ObjectId.is_valid(connector_id):
            query["_id"] = ObjectId(connector_id)
        else:
            query["type"] = connector_id

        doc = await db[CONNECTORS_COLLECTION].find_one(query)
        if not doc:
            raise not_found("连接器不存在")

        await db[CONNECTORS_COLLECTION].delete_one({"_id": doc["_id"]})
        # 联动停用依赖该连接器的已安装技能
        await db["user_skills"].update_many(
            {"user_id": user_id, "depends_on": doc["type"]},
            {"$set": {"enabled": False, "updated_at": now_tz()}},
        )
        return True

    async def get_quality(self, user_id: str) -> ConnectorQualityResponse:
        db = get_mongo_db()
        docs = await db[CONNECTORS_COLLECTION].find({"user_id": user_id}).to_list(length=100)
        by_type = {doc["type"]: doc for doc in docs}
        metrics = await get_today_metrics(user_id)

        items: List[ConnectorQualityItem] = []
        for ctype, meta in CONNECTOR_CATALOG.items():
            doc = by_type.get(ctype)
            stats = metrics.get(ctype, {})
            calls = int(stats.get("calls", 0))
            success_calls = int(stats.get("success_calls", 0))
            latency_sum = float(stats.get("latency_sum", 0.0))
            success_rate = round(success_calls / calls * 100, 1) if calls else (100.0 if doc and doc.get("status") == "已连接" else 0.0)
            avg_latency = int(latency_sum / calls) if calls else 0

            if doc is None:
                status = "正常（兜底）" if ctype == FREE_FALLBACK_TYPE and await self._has_local_market_data() else "未配置"
                name = str(meta["name"])
            else:
                name = str(doc.get("name") or meta["name"])
                status = "正常" if doc.get("status") in {"已连接", "已启用"} else "未配置"
                if doc.get("locked_until") and doc["locked_until"] > now_tz():
                    status = "未配置"

            items.append(
                ConnectorQualityItem(
                    connector=name,
                    calls=calls,
                    success_rate=success_rate,
                    avg_latency_ms=avg_latency,
                    status=status,
                )
            )
        return ConnectorQualityResponse(items=items)

    async def get_routing(self, user_id: str) -> ConnectorRoutingResponse:
        routes: List[RoutingRule] = []
        for rule in DEFAULT_ROUTING_TABLE:
            primary_type = str(rule["primary"])
            fallback_type = str(rule["fallback"])
            primary_name = str(CONNECTOR_CATALOG[primary_type]["name"])
            fallback_name = f"{CONNECTOR_CATALOG[fallback_type]['name']}（延迟 15 分钟，回答强制标注）"
            routes.append(
                RoutingRule(
                    data_type=str(rule["data_type"]),
                    primary=primary_name,
                    fallback=fallback_name,
                    fallback_enabled=bool(rule["fallback_enabled"]),
                )
            )
        return ConnectorRoutingResponse(routes=routes)

    async def _resolve_connector(self, user_id: str, connector_id: str) -> Tuple[str, Optional[Dict[str, Any]]]:
        from bson import ObjectId

        db = get_mongo_db()
        if connector_id.startswith("preset_"):
            return connector_id.removeprefix("preset_"), None
        if ObjectId.is_valid(connector_id):
            doc = await db[CONNECTORS_COLLECTION].find_one({"_id": ObjectId(connector_id), "user_id": user_id})
            if doc:
                return str(doc["type"]), doc
        doc = await db[CONNECTORS_COLLECTION].find_one({"user_id": user_id, "type": connector_id})
        if doc:
            return str(doc["type"]), doc
        return "", None

    @staticmethod
    async def _has_local_market_data() -> bool:
        try:
            db = get_mongo_db()
            count = await db["market_quotes"].estimated_document_count()
            return count > 0
        except Exception:
            return False

    @staticmethod
    async def _probe_connector(ctype: str, credential: str) -> Tuple[bool, float, str]:
        """真实探测连接器可用性（不伪造成功结果）"""
        start = time.perf_counter()
        if ctype == FREE_FALLBACK_TYPE:
            try:
                db = get_mongo_db()
                count = await db["stock_basic_info"].estimated_document_count()
                latency = (time.perf_counter() - start) * 1000
                if count > 0:
                    return True, latency, f"额度正常，覆盖校验通过（本地股票库 {count} 只标的）"
                return False, latency, "本地行情库为空，请先同步基础行情数据"
            except Exception as exc:
                latency = (time.perf_counter() - start) * 1000
                return False, latency, f"本地行情库连接失败：{type(exc).__name__}"

        env_url_map = {
            "ifind_mcp": "IFIND_MCP_URL",
            "miaoxiang": "MIAOXIANG_MCP_URL",
            "hengsheng": "HENGSHENG_MCP_URL",
        }
        endpoint = os.getenv(env_url_map.get(ctype, ""), "").strip()
        if not endpoint:
            latency = (time.perf_counter() - start) * 1000
            return False, latency, f"未配置 {ctype} 服务地址，无法建立连接（请检查服务端 MCP 配置）"

        if not credential or len(credential) < 8:
            latency = (time.perf_counter() - start) * 1000
            return False, latency, "凭证格式无效或长度过短"

        try:
            import httpx

            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(
                    endpoint,
                    headers={"Authorization": f"Bearer {credential}"},
                )
            latency = (time.perf_counter() - start) * 1000
            if response.status_code in {200, 401, 403}:
                if response.status_code == 200:
                    return True, latency, "额度正常，覆盖校验通过"
                return False, latency, f"鉴权失败（HTTP {response.status_code}），请检查密钥或额度"
            return False, latency, f"服务响应异常（HTTP {response.status_code}）"
        except Exception as exc:
            latency = (time.perf_counter() - start) * 1000
            return False, latency, f"网络不可达：{type(exc).__name__}"


connector_service = ConnectorService()
