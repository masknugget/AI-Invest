"""
市场页签指数卡片与跨市场速览服务

严格从本地行情库读取指数与全市场涨跌家数/成交额，不使用模型记忆编造指数点位。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.core.database import get_mongo_db
from app.models.dashboard import CrossMarketItem, DashboardMarketsResponse, IndexCard
from app.services.dashboard.snapshot import load_market_quotes
from app.services.market_data.daily_bars import to_float
from app.services.market_data.symbol_utils import CN_TZ, US_TZ, parse_datetime
from app.utils.timezone import now_tz

# 指数精确候选代码（注意：绝不能把 000001.SH 匹配到平安银行 000001.SZ）
INDEX_DEFINITIONS: Dict[str, List[tuple]] = {
    "cn": [
        ("sh000001", "上证指数", ["000001.SH", "000001.SS", "sh000001", "1A0001"]),
        ("sz399001", "深证成指", ["399001.SZ", "sz399001"]),
        ("sz399006", "创业板指", ["399006.SZ", "sz399006"]),
        ("sh000300", "沪深 300", ["000300.SH", "sh000300"]),
    ],
    "hk": [
        ("hsi", "恒生指数", ["HSI", "HSI.HK", "^HSI", "hkHSI"]),
        ("hstech", "恒生科技指数", ["HSTECH", "HSTECH.HK", "^HSTECH"]),
    ],
    "us": [
        ("spx", "标普 500", ["^GSPC", "SPX", "SPX.US"]),
        ("ixic", "纳斯达克综合指数", ["^IXIC", "IXIC", "IXIC.US"]),
        ("dji", "道琼斯工业指数", ["^DJI", "DJI", "DJI.US"]),
        ("hxc", "纳斯达克中国金龙指数", ["^HXC", "HXC"]),
        ("vix", "VIX", ["^VIX", "VIX"]),
    ],
}

MARKET_NAMES = {"cn": "A股", "hk": "港股", "us": "美股"}


def _extract_change_pct_decimal(doc: Dict[str, Any]) -> float:
    pct = to_float(doc.get("pct_chg") if doc.get("pct_chg") is not None else doc.get("change_percent"))
    if pct is None:
        return 0.0
    return round(pct / 100.0, 6)


async def _find_index_doc(candidates: List[str]) -> Optional[Dict[str, Any]]:
    db = get_mongo_db()
    return await db["market_quotes"].find_one(
        {"$or": [{"full_symbol": {"$in": candidates}}, {"symbol": {"$in": candidates}}, {"code": {"$in": candidates}}]}
    )


async def _build_index_cards(market: str) -> List[IndexCard]:
    cards: List[IndexCard] = []
    for card_id, name, candidates in INDEX_DEFINITIONS.get(market, []):
        doc = await _find_index_doc(candidates)
        if not doc:
            continue
        price = to_float(doc.get("current_price") or doc.get("price") or doc.get("close"))
        if price is None:
            continue
        cards.append(
            IndexCard(
                id=card_id,
                name=str(doc.get("name") or name) if str(doc.get("name") or "") not in candidates else name,
                value=price,
                change_pct=_extract_change_pct_decimal(doc),
                amount=to_float(doc.get("amount")),
            )
        )
    return cards


async def get_market_overview(market: str, user_id: str) -> DashboardMarketsResponse:
    market = market.lower()
    tz_name = US_TZ if market == "us" else CN_TZ
    quotes = await load_market_quotes(market)
    indices = await _build_index_cards(market)

    advance = decline = flat = 0
    total_amount = 0.0
    has_amount = False
    latest_dt = None

    for q in quotes:
        pct = to_float(q.get("pct_chg") if q.get("pct_chg") is not None else q.get("change_percent"))
        if pct is not None:
            if pct > 0:
                advance += 1
            elif pct < 0:
                decline += 1
            else:
                flat += 1
        amt = to_float(q.get("amount"))
        if amt is not None and amt > 0:
            total_amount += amt
            has_amount = True
        dt = parse_datetime(q.get("updated_at") or q.get("last_sync") or q.get("trade_date"), tz_name)
        if dt and (latest_dt is None or dt > latest_dt):
            latest_dt = dt

    for idx in indices:
        if idx.amount:
            total_amount += idx.amount
            has_amount = True

    data_time = (latest_dt or now_tz()).astimezone(ZoneInfo(tz_name)).isoformat()

    # 跨市场速览：取其他市场首个可用指数，或该市场涨跌家数概况
    cross_market: List[CrossMarketItem] = []
    for other in ("cn", "hk", "us"):
        if other == market:
            continue
        other_indices = await _build_index_cards(other)
        if other_indices:
            first = other_indices[0]
            cross_market.append(
                CrossMarketItem(market=other, name=first.name, value=first.value, change_pct=first.change_pct)
            )
        else:
            other_quotes = await load_market_quotes(other)
            if other_quotes:
                up = sum(
                    1 for q in other_quotes if (to_float(q.get("pct_chg") if q.get("pct_chg") is not None else q.get("change_percent")) or 0) > 0
                )
                cross_market.append(
                    CrossMarketItem(market=other, name=f"{MARKET_NAMES[other]}上涨家数", value=float(up), change_pct=None)
                )

    return DashboardMarketsResponse(
        data_time=data_time,
        timezone=tz_name,
        indices=indices,
        advance_count=advance,
        decline_count=decline,
        flat_count=flat,
        total_amount=round(total_amount, 2) if has_amount else None,
        cross_market=cross_market,
    )
