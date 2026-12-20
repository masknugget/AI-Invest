"""
连接器调用质量统计

优先使用 Redis 记录当日滚动指标；当 Redis 未启动/不可用时自动降级到 MongoDB 聚合，
保证本地开发环境无 Redis 时接口依然可用。
"""

from __future__ import annotations

import logging
from typing import Dict

from app.core.database import get_mongo_db, get_redis_client
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

_METRICS_COLLECTION = "connector_call_metrics"


def _today_key() -> str:
    return now_tz().strftime("%Y%m%d")


def _redis_key(user_id: str) -> str:
    return f"connector:metrics:{_today_key()}:{user_id}"


async def record_connector_call(
    user_id: str,
    connector_type: str,
    success: bool,
    latency_ms: float,
) -> None:
    """记录一次连接器调用（异常静默降级，不影响主流程）"""
    day = _today_key()
    try:
        redis = get_redis_client()
        key = _redis_key(user_id)
        field = f"{connector_type}:{'ok' if success else 'fail'}"
        pipe = redis.pipeline()
        pipe.hincrby(key, field, 1)
        pipe.hincrbyfloat(key, f"{connector_type}:latency_sum", round(latency_ms, 2))
        pipe.expire(key, 3 * 86400)
        await pipe.execute()
        return
    except Exception as exc:
        logger.debug("Redis 记录连接器指标不可用，降级 MongoDB: %s", type(exc).__name__)

    try:
        db = get_mongo_db()
        await db[_METRICS_COLLECTION].update_one(
            {"day": day, "user_id": user_id, "connector_type": connector_type},
            {
                "$inc": {
                    "calls": 1,
                    "success_calls": 1 if success else 0,
                    "latency_sum": float(latency_ms),
                },
                "$set": {"updated_at": now_tz()},
            },
            upsert=True,
        )
    except Exception as exc:
        logger.warning("记录连接器指标失败: %s", exc)


async def get_today_metrics(user_id: str) -> Dict[str, Dict[str, float]]:
    """获取当前用户今日各连接器的调用量、成功率与平均延迟"""
    day = _today_key()
    result: Dict[str, Dict[str, float]] = {}

    try:
        redis = get_redis_client()
        raw = await redis.hgetall(_redis_key(user_id))
        if raw:
            for field, value in raw.items():
                if ":" not in field:
                    continue
                ctype, metric = field.rsplit(":", 1)
                bucket = result.setdefault(ctype, {"calls": 0, "success_calls": 0, "latency_sum": 0.0})
                if metric in {"ok", "fail"}:
                    bucket["calls"] += int(value)
                    if metric == "ok":
                        bucket["success_calls"] += int(value)
                elif metric == "latency_sum":
                    bucket["latency_sum"] += float(value)
            return result
    except Exception:
        pass

    try:
        db = get_mongo_db()
        cursor = db[_METRICS_COLLECTION].find({"day": day, "user_id": user_id})
        async for doc in cursor:
            calls = int(doc.get("calls", 0))
            if calls > 0:
                result[doc["connector_type"]] = {
                    "calls": calls,
                    "success_calls": int(doc.get("success_calls", 0)),
                    "latency_sum": float(doc.get("latency_sum", 0.0)),
                }
    except Exception as exc:
        logger.warning("读取连接器指标失败: %s", exc)

    return result
