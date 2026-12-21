"""
股票搜索服务：支持代码 / 拼音首字母 / 简称模糊匹配
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from cachetools import TTLCache

from app.core.database import get_mongo_db
from app.models.stock import StockSearchResponse, StockSearchResult
from app.services.market_data.pinyin_utils import pinyin_match_rank
from app.services.market_data.symbol_utils import normalize_stock_code

logger = logging.getLogger(__name__)

# 缓存股票基础信息列表（5500+ 只 A 股约 1MB 内存，5 分钟刷新，支撑 450ms 防抖搜索）
_SEARCH_CACHE: TTLCache = TTLCache(maxsize=4, ttl=300)


def clear_search_cache() -> None:
    """清空股票搜索缓存（供测试隔离与手动刷新使用，对齐 dashboard 的 clear_*_cache 模式）"""
    _SEARCH_CACHE.clear()


def _parse_list_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y%m%d", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:10] if fmt != "%Y%m%d" else text[:8], fmt).date()
        except ValueError:
            continue
    return None


def _calc_listed_years(list_date: Optional[date]) -> Optional[int]:
    if list_date is None:
        return None
    today = date.today()
    years = today.year - list_date.year - ((today.month, today.day) < (list_date.month, list_date.day))
    return max(0, years)


def _match_score(item: Dict[str, Any], query: str) -> int:
    """计算匹配优先级（0 最优，99 不匹配）"""
    q = query.strip()
    q_upper = q.upper()
    full_symbol = str(item.get("full_symbol") or "").upper()
    symbol = str(item.get("symbol") or "")
    name = str(item.get("name") or "")

    if full_symbol == q_upper or symbol == q:
        return 0
    if symbol.startswith(q) or (q_upper.isascii() and full_symbol.startswith(q_upper)):
        return 1
    if name == q:
        return 2
    if name.startswith(q):
        return 3
    if q in name:
        return 4

    # 美股/ETF 代码中间匹配
    if q_upper.isascii() and not q.isdigit() and q_upper in full_symbol:
        return 6

    # 拼音首字母匹配（仅对包含中文的名称计算）
    if any("\u4e00" <= ch <= "\u9fff" for ch in name):
        py_rank = pinyin_match_rank(name, q)
        if py_rank < 99:
            return 10 + py_rank

    return 99


async def _load_stock_universe() -> List[Dict[str, Any]]:
    cached = _SEARCH_CACHE.get("universe")
    if cached is not None:
        return cached

    db = get_mongo_db()
    projection = {
        "_id": 0,
        "code": 1,
        "symbol": 1,
        "full_symbol": 1,
        "name": 1,
        "industry": 1,
        "list_date": 1,
        "status": 1,
        "delist_date": 1,
        "category": 1,
    }
    docs = await db["stock_basic_info"].find({}, projection).to_list(length=20000)
    # 同一股票可能存在多数据源记录，按 full_symbol/symbol 去重
    dedup: Dict[str, Dict[str, Any]] = {}
    for doc in docs:
        key = str(doc.get("full_symbol") or doc.get("code") or doc.get("symbol") or "")
        if key and key not in dedup and doc.get("name"):
            dedup[key] = doc
    universe = list(dedup.values())
    _SEARCH_CACHE["universe"] = universe
    return universe


async def search_stocks(query: str, limit: int = 10) -> StockSearchResponse:
    q = (query or "").strip()
    if not q:
        return StockSearchResponse(count=0, source="本地行情库", results=[])

    universe = await _load_stock_universe()
    scored: List[tuple] = []
    for item in universe:
        score = _match_score(item, q)
        if score < 99:
            # 同分按总市值/代码稳定排序（基础信息通常无市值，按代码排序）
            scored.append((score, str(item.get("symbol") or ""), item))

    scored.sort(key=lambda x: (x[0], x[1]))
    top_items = [entry[2] for entry in scored[:limit]]
    if not top_items:
        return StockSearchResponse(count=0, source="本地行情库", results=[])

    # 批量检查行情缺失情况
    db = get_mongo_db()
    symbols = {str(item.get("symbol") or item.get("code") or "") for item in top_items}
    full_symbols = {str(item.get("full_symbol") or "") for item in top_items if item.get("full_symbol")}
    quote_docs = await db["market_quotes"].find(
        {"$or": [{"code": {"$in": list(symbols)}}, {"symbol": {"$in": list(symbols)}}, {"full_symbol": {"$in": list(full_symbols)}}]},
        {"_id": 0, "code": 1, "symbol": 1, "full_symbol": 1},
    ).to_list(length=limit * 3)

    quoted_keys = set()
    for qdoc in quote_docs:
        for field in ("code", "symbol", "full_symbol"):
            if qdoc.get(field):
                quoted_keys.add(str(qdoc[field]))

    results: List[StockSearchResult] = []
    for item in top_items:
        symbol = str(item.get("symbol") or item.get("code") or "")
        full_symbol = str(item.get("full_symbol") or "")
        try:
            code = normalize_stock_code(full_symbol or symbol).full_code
        except ValueError:
            code = full_symbol or symbol

        status = str(item.get("status") or "")
        category = str(item.get("category") or "")
        if "index" in category.lower():
            market_status = "主题指数"
        elif status == "D" or item.get("delist_date"):
            market_status = "未上市"
        else:
            market_status = "已上市"

        list_date = _parse_list_date(item.get("list_date"))
        results.append(
            StockSearchResult(
                code=code,
                name=str(item.get("name") or symbol),
                industry=item.get("industry") or None,
                market_status=market_status,
                listed_years=_calc_listed_years(list_date),
                quote_missing=(symbol not in quoted_keys and full_symbol not in quoted_keys),
            )
        )

    return StockSearchResponse(count=len(results), source="本地行情库", results=results)
