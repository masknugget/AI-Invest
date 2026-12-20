"""
盘中异动监控服务：基于收盘/快照扫描大单异动与急涨急跌
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.models.dashboard import DashboardMovesResponse, MoveItem
from app.services.dashboard.snapshot import load_market_quotes
from app.services.market_data.daily_bars import to_float
from app.services.market_data.symbol_utils import normalize_stock_code, parse_datetime


def _format_amount(amount: float) -> str:
    if amount >= 1e8:
        return f"{amount / 1e8:.2f} 亿"
    if amount >= 1e4:
        return f"{amount / 1e4:.0f} 万"
    return f"{amount:.0f}"


def _move_time(doc: Dict[str, Any]) -> str:
    dt = parse_datetime(doc.get("updated_at") or doc.get("last_sync") or doc.get("trade_date"))
    return dt.strftime("%H:%M") if dt else "--:--"


async def get_intraday_moves(market: str, user_id: str) -> DashboardMovesResponse:
    quotes = await load_market_quotes(market.lower())
    candidates: Dict[str, tuple] = {}

    for q in quotes:
        pct = to_float(q.get("pct_chg") if q.get("pct_chg") is not None else q.get("change_percent"))
        price = to_float(q.get("current_price") or q.get("price") or q.get("close"))
        amount = to_float(q.get("amount")) or 0.0
        vr = to_float(q.get("volume_ratio"))
        tr = to_float(q.get("turnover_rate"))
        code = str(q.get("full_symbol") or q.get("code") or q.get("symbol") or "")
        if not code or pct is None:
            continue
        name = str(q.get("name") or code)
        if name in {code, str(q.get("code") or ""), str(q.get("symbol") or "")}:
            try:
                name = normalize_stock_code(code).full_code
            except ValueError:
                name = f"{name} {code}" if market == "us" else name
        time_str = _move_time(q)

        # 1. 急涨急跌（|涨跌幅| >= 5%）
        if abs(pct) >= 5.0:
            direction = "急涨" if pct > 0 else "急跌"
            tr_text = f"，换手率 {tr:.1f}%" if tr is not None else ""
            price_text = f"，现价 {price:.2f}" if price is not None else ""
            detail = f"{direction} {pct:+.2f}%{price_text}{tr_text}"
            candidates[code] = (abs(pct), MoveItem(time=time_str, name=name, type="急涨急跌", detail=detail, code=code))

        # 2. 大单异动（成交额靠前且 |涨跌幅| >= 2% 或 量比 >= 2）
        if amount > 0 and (abs(pct) >= 2.0 or (vr is not None and vr >= 2.0)):
            vr_text = f"，量比 {vr:.1f}" if vr is not None else ""
            detail = f"成交额 {_format_amount(amount)}{vr_text}，涨跌 {pct:+.2f}%"
            score = min(amount / 1e8, 100.0) + abs(pct)
            existing = candidates.get(code)
            if existing is None or score > existing[0]:
                candidates[code] = (score, MoveItem(time=time_str, name=name, type="大单异动", detail=detail, code=code))

    ordered = sorted(candidates.values(), key=lambda pair: pair[0], reverse=True)
    items: List[MoveItem] = [m for _, m in ordered[:30]]
    return DashboardMovesResponse(count=len(items), items=items)
