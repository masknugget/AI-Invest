"""
AI 隔夜复盘服务（归因 / 主线 / 资金 / 观察 四栏，按 us / hk / cn 生成）

复用看板真实行情/板块/情绪数据与新闻分析存储（insight_agg）/ 事件库，盘前预生成并缓存。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict

from app.core.database import get_mongo_client, get_mongo_db
from app.core.v1_response import data_unavailable
from app.models.review import DailyReview
from app.services.dashboard.market_service import MARKET_NAMES, get_market_overview
from app.services.dashboard.sector_service import get_sector_performance
from app.services.dashboard.sentiment_engine import get_market_sentiment
from app.services.llm.client import chat_completion, resolve_llm_config
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

OVERNIGHT_REVIEWS_COLLECTION = "overnight_reviews"


async def _load_recent_news(market: str, limit: int = 5) -> list[str]:
    titles: list[str] = []
    try:
        db = get_mongo_db()
        if "insight_agg" in await db.list_collection_names():
            async for doc in db["insight_agg"].find({}).sort("create_time", -1).limit(limit):
                align = doc.get("data_align") or {}
                title = align.get("title") or doc.get("title")
                if title:
                    titles.append(str(title))
    except Exception as exc:
        logger.debug("读取 insight_agg 失败: %s", exc)

    if not titles:
        try:
            client = get_mongo_client()
            sdb = client["stock_db"]
            if "stock_events" in await sdb.list_collection_names():
                async for ev in sdb["stock_events"].find({}).sort("trade_date", -1).limit(limit):
                    detail = ev.get("event_detail") or ev.get("event_type")
                    if detail:
                        titles.append(f"{ev.get('name') or ev.get('symbol')}: {str(detail)[:80]}")
        except Exception as exc:
            logger.debug("读取 stock_events 失败: %s", exc)
    return titles


async def get_overnight_review(user_id: str, market: str) -> DailyReview:
    market = market.lower()
    db = get_mongo_db()
    today = now_tz().strftime("%Y-%m-%d")
    cached = await db[OVERNIGHT_REVIEWS_COLLECTION].find_one({"user_id": user_id, "market": market, "review_date": today})
    if cached:
        return DailyReview(
            title=cached["title"],
            generated_at=cached["generated_at"],
            auto_generated=True,
            columns=cached["columns"],
            disclaimer=cached["disclaimer"],
        )

    overview = await get_market_overview(market, user_id)
    if overview.advance_count + overview.decline_count == 0 and not overview.indices:
        raise data_unavailable(f"{MARKET_NAMES.get(market, market)} 行情数据暂缺，无法生成隔夜复盘。")

    try:
        sentiment = await get_market_sentiment(market, user_id)
    except Exception:
        sentiment = None
    sectors = await get_sector_performance(market, user_id)
    news = await _load_recent_news(market)

    facts: Dict[str, Any] = {
        "market": MARKET_NAMES.get(market, market),
        "data_time": overview.data_time,
        "advance_count": overview.advance_count,
        "decline_count": overview.decline_count,
        "indices": [{"name": i.name, "value": i.value, "change_pct": round(i.change_pct * 100, 2)} for i in overview.indices],
        "sentiment": {"composite": sentiment.composite, "label": sentiment.label} if sentiment else None,
        "strongest_sector": sectors.strongest,
        "weakest_sector": sectors.weakest,
        "top_sectors": [{"name": s.name, "change_pct": round(s.change_pct * 100, 2)} for s in sectors.sectors[:5]],
        "recent_news": news,
    }

    columns: Dict[str, str] = {}
    if await resolve_llm_config():
        try:
            raw = await chat_completion(
                [
                    {
                        "role": "system",
                        "content": (
                            "你是市场复盘编辑。基于给定事实 JSON 输出 JSON 对象，键固定为「归因」「主线」「资金」「观察」，"
                            "每个键为 80–150 字中文复盘。只能引用 JSON 中的真实数据，缺数据写「暂无数据」，"
                            "不预测次日涨跌、不给买卖指令、不承诺收益。"
                        ),
                    },
                    {"role": "user", "content": json.dumps(facts, ensure_ascii=False)},
                ],
                temperature=0.3,
                max_tokens=1200,
            )
            parsed = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip())
            for key in ("归因", "主线", "资金", "观察"):
                if parsed.get(key):
                    columns[key] = str(parsed[key])
        except Exception as exc:
            logger.info("隔夜复盘 LLM 生成失败，使用事实模板: %s", exc)

    if not all(k in columns for k in ("归因", "主线", "资金", "观察")):
        breadth = f"上涨 {overview.advance_count} 家、下跌 {overview.decline_count} 家"
        idx_text = "；".join(f"{i['name']} {i['value']}（{i['change_pct']:+.2f}%）" for i in facts["indices"]) or "指数数据暂缺"
        columns = {
            "归因": f"{facts['market']}最近交易日呈现「{sentiment.label if sentiment else '震荡'}」格局（情绪 {sentiment.composite if sentiment else '暂无'} 分），市场广度为{breadth}。",
            "主线": f"领涨方向：{sectors.strongest or '暂无'}；领跌方向：{sectors.weakest or '暂无'}。近期事件/资讯：" + ("；".join(news[:3]) if news else "暂无新增重大事件入库"),
            "资金": f"全市场成交额约 {(overview.total_amount / 1e8):.0f} 亿元。" if overview.total_amount else "成交额数据暂缺。",
            "观察": f"指数表现：{idx_text}。后续观察领涨板块持续性、上涨广度变化与成交量配合情况。",
        }

    dt = now_tz()
    review = DailyReview(
        title=f"AI 隔夜复盘 · {MARKET_NAMES.get(market, market)} · {today[5:]}",
        generated_at=dt.strftime("%Y-%m-%d %H:%M"),
        auto_generated=True,
        columns=columns,
        disclaimer=f"数据时点 {overview.data_time}，仅供信息管理，不构成投资建议",
    )
    await db[OVERNIGHT_REVIEWS_COLLECTION].update_one(
        {"user_id": user_id, "market": market, "review_date": today},
        {"$set": {**review.model_dump(), "review_date": today, "updated_at": dt}},
        upsert=True,
    )
    return review
