"""
看板五指标预计算落库与「集合优先」读取

- scheduler job（scheduler/jobs/dashboard.py，每市场 60s）调用 precompute_market 计算并 upsert 到
  dashboard_metrics 集合（唯一键 (market, metric)，全表恒 15 条，覆盖写无膨胀）。
- API 路由与 WS build_dashboard_cards 通过 load_card 读取：文档新鲜（computed_at 距今 ≤ 120s）
  直接 model_validate 返回；过期/缺失/损坏一律回退既有实时计算函数，行为退化为改造前，保底不断供。
- 口径零漂移：计算直接复用五个既有服务函数，不在本模块重写任何指标公式。

注意：
- computed_at 存 epoch float 而非 datetime——motor 未开 tz_aware，BSON datetime 回读为 naive，
  与 now_tz()（aware）比较会 TypeError。
- precompute_market 逐指标捕获异常、永不向上抛业务异常：scheduler/retry.py 将 424 视为可重试，
  若 sentiment 的 data_unavailable 冒泡会触发重试→DLQ→告警风暴。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Awaitable, Callable, Dict, Tuple, Type

from pydantic import BaseModel

from app.core.database import get_mongo_db
from app.models.dashboard import (
    DashboardHotResponse,
    DashboardMarketsResponse,
    DashboardMovesResponse,
    DashboardSectorsResponse,
    DashboardSentimentResponse,
)
from app.services.dashboard.hot_service import clear_hot_cache, get_hot_stocks
from app.services.dashboard.market_service import get_market_overview
from app.services.dashboard.moves_service import get_intraday_moves
from app.services.dashboard.sector_service import get_sector_performance
from app.services.dashboard.sentiment_engine import get_market_sentiment
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

DASHBOARD_METRICS_COLLECTION = "dashboard_metrics"
FRESH_WINDOW_SECONDS = 120.0  # 60s 预计算周期 × 2，容忍一个周期 miss
SYSTEM_USER = "system"  # 五个服务函数均不使用 user_id，仅形参占位，不写入文档
PRECOMPUTE_MARKETS: Tuple[str, ...] = ("cn", "hk", "us")
METRICS: Tuple[str, ...] = ("markets", "sectors", "sentiment", "moves", "hot")

METRIC_MODELS: Dict[str, Type[BaseModel]] = {
    "markets": DashboardMarketsResponse,
    "sectors": DashboardSectorsResponse,
    "sentiment": DashboardSentimentResponse,
    "moves": DashboardMovesResponse,
    "hot": DashboardHotResponse,
}

METRIC_FUNCS: Dict[str, Callable[[str, str], Awaitable[BaseModel]]] = {
    "markets": get_market_overview,
    "sectors": get_sector_performance,
    "sentiment": get_market_sentiment,
    "moves": get_intraday_moves,
    "hot": get_hot_stocks,
}

_indexes_ensured = False


async def ensure_indexes() -> None:
    global _indexes_ensured
    if _indexes_ensured:
        return
    db = get_mongo_db()
    await db[DASHBOARD_METRICS_COLLECTION].create_index([("market", 1), ("metric", 1)], unique=True)
    _indexes_ensured = True


def _is_fresh(doc: Dict[str, Any]) -> bool:
    """新鲜度判断：|now - computed_at| ≤ 窗口；下界防主机时钟超前"""
    ts = doc.get("computed_at")
    if not isinstance(ts, (int, float)):
        return False
    age = time.time() - float(ts)
    return -FRESH_WINDOW_SECONDS <= age <= FRESH_WINDOW_SECONDS


async def load_card(market: str, metric: str, user_id: str) -> Any:
    """
    集合优先读取单个卡片指标。

    新鲜文档 → model_validate 返回（与实时计算不可区分的模型实例）；
    过期/缺失/损坏 → 回退调用原服务函数（其 V1Error 等异常原样冒泡，
    router 与 ws_hub 的既有 except 语义零改动）。回退路径刻意不写库，
    避免 scheduler 宕机时多 web 进程写竞态。
    """
    market = str(market).lower()
    try:
        db = get_mongo_db()
        doc = await db[DASHBOARD_METRICS_COLLECTION].find_one({"market": market, "metric": metric})
        if doc and _is_fresh(doc):
            return METRIC_MODELS[metric].model_validate(doc.get("payload"))
    except Exception as exc:  # 仅包集合读 + validate，绝不包原函数调用
        logger.debug("读取 %s 失败，回退实时计算 %s/%s: %s", DASHBOARD_METRICS_COLLECTION, market, metric, exc)
    return await METRIC_FUNCS[metric](market, user_id)


async def compute_and_store_metric(market: str, metric: str) -> None:
    """计算单指标并 upsert 落库；计算失败直接抛出，由 precompute_market 兜底"""
    model = await METRIC_FUNCS[metric](market, SYSTEM_USER)
    payload = model.model_dump(mode="json")  # 按字段名存储（populate_by_name 保证可回读）
    db = get_mongo_db()
    await db[DASHBOARD_METRICS_COLLECTION].update_one(
        {"market": market, "metric": metric},
        {
            "$set": {
                "payload": payload,
                "computed_at": time.time(),
                "computed_at_iso": now_tz().isoformat(),
                "data_time": payload.get("data_time"),
            },
            "$setOnInsert": {"created_at": now_tz()},
        },
        upsert=True,
    )


async def precompute_market(market: str) -> Dict[str, Any]:
    """
    job handler 主体：串行预计算一个市场的五个指标。

    - 串行以共享 snapshot 15s 缓存：一次 market_quotes 全表扫喂五个指标；
    - 轮首清 hot 缓存，防止其 60s TTL 与 job 周期重叠导致数据跨轮老化；
    - 单指标失败（如空市场 sentiment 424）log 后继续，不写不覆盖旧文档，
      返回摘要进 job_runs 留痕，永不抛业务异常。
    """
    market = str(market).lower()
    await ensure_indexes()
    clear_hot_cache()

    written: list[str] = []
    failed: Dict[str, str] = {}
    for metric in METRICS:
        try:
            await compute_and_store_metric(market, metric)
            written.append(metric)
        except Exception as exc:
            failed[metric] = f"{type(exc).__name__}: {exc}"[:200]
            logger.warning("看板预计算 %s/%s 失败（保留旧文档）: %s", market, metric, exc)
    return {"market": market, "written": written, "failed": failed}
