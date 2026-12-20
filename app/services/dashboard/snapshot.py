"""
看板共享行情快照加载（带短 TTL 内存缓存，避免 WS 高频刷新重复扫库）
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Tuple

from app.core.database import get_mongo_db

_CACHE_TTL_SECONDS = 15.0
_snapshot_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}

_QUOTE_PROJECTION = {
    "_id": 0,
    "code": 1,
    "symbol": 1,
    "full_symbol": 1,
    "name": 1,
    "current_price": 1,
    "price": 1,
    "close": 1,
    "pre_close": 1,
    "change": 1,
    "pct_chg": 1,
    "change_percent": 1,
    "amount": 1,
    "volume": 1,
    "turnover_rate": 1,
    "volume_ratio": 1,
    "pe_ttm": 1,
    "pb": 1,
    "total_mv": 1,
    "updated_at": 1,
    "last_sync": 1,
    "trade_date": 1,
    "market_info": 1,
}


def detect_doc_market(doc: Dict[str, Any]) -> str:
    info = doc.get("market_info")
    if isinstance(info, dict) and info.get("market_type"):
        mt = str(info["market_type"]).lower()
        if mt in {"cn", "hk", "us"}:
            return mt
    for key in ("full_symbol", "symbol", "code"):
        raw = str(doc.get(key) or "").strip().upper()
        if not raw:
            continue
        if raw.endswith(".HK") or raw.startswith("HK"):
            return "hk"
        if raw.endswith((".SH", ".SZ", ".BJ", ".SS")) or raw.startswith(("SH", "SZ", "BJ")):
            return "cn"
        if raw.isdigit() and len(raw) == 6:
            return "cn"
        if raw.isdigit() and 1 <= len(raw) <= 5:
            return "hk"
        if raw.endswith(".US"):
            return "us"
    for key in ("full_symbol", "symbol", "code"):
        raw = str(doc.get(key) or "").strip()
        if raw and raw.lstrip("^").replace(".", "").isalpha():
            return "us"
    return "cn"


_NAME_CACHE_TTL = 300.0
_name_cache: Tuple[float, Dict[str, str]] = (0.0, {})


async def _load_stock_names() -> Dict[str, str]:
    """加载 code -> 股票简称映射（部分行情源 name 字段为空或「股票000001」）"""
    global _name_cache
    now = time.monotonic()
    if _name_cache[1] and now - _name_cache[0] < _NAME_CACHE_TTL:
        return _name_cache[1]
    db = get_mongo_db()
    names: Dict[str, str] = {}
    async for doc in db["stock_basic_info"].find({}, {"_id": 0, "code": 1, "symbol": 1, "full_symbol": 1, "name": 1}):
        name = doc.get("name")
        if not name:
            continue
        for key in (doc.get("full_symbol"), doc.get("code"), doc.get("symbol")):
            if key:
                names[str(key)] = str(name)
    _name_cache = (now, names)
    return names


async def load_market_quotes(market: str, force_refresh: bool = False) -> List[Dict[str, Any]]:
    market = market.lower()
    now = time.monotonic()
    if not force_refresh and market in _snapshot_cache:
        ts, rows = _snapshot_cache[market]
        if now - ts < _CACHE_TTL_SECONDS:
            return rows

    db = get_mongo_db()
    # market_quotes 中可能存在部分文档 market_info 为空，统一全量投影后在内存按市场过滤
    all_rows = await db["market_quotes"].find({}, _QUOTE_PROJECTION).to_list(length=10000)
    rows = [r for r in all_rows if detect_doc_market(r) == market]

    # 补全缺失/占位的股票简称
    names = await _load_stock_names()
    if names:
        for r in rows:
            raw_name = str(r.get("name") or "")
            code = str(r.get("code") or r.get("symbol") or "")
            full = str(r.get("full_symbol") or "")
            if not raw_name or raw_name in {code, full} or raw_name.startswith("股票"):
                real_name = names.get(full) or names.get(code)
                if real_name:
                    r["name"] = real_name

    _snapshot_cache[market] = (now, rows)
    return rows


def clear_snapshot_cache() -> None:
    global _name_cache
    _snapshot_cache.clear()
    _name_cache = (0.0, {})
