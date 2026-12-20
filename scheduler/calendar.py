"""
交易日历与交易时段判断

优先使用可选依赖 exchange_calendars（若已安装，自动处理节假日/调休/夏令时）；
未安装时降级为「周一至周五 + 内置休市日表 + 市场交易时段」，保证零依赖可用。
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Optional, Set
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

# 市场 -> (交易所代码, 时区, 日内连续竞价时段[(开始分钟, 结束分钟)])
MARKET_SESSIONS = {
    "XSHG": ("XSHG", "Asia/Shanghai", [(9 * 60 + 30, 11 * 60 + 30), (13 * 60, 15 * 60)]),
    "XSHE": ("XSHE", "Asia/Shanghai", [(9 * 60 + 30, 11 * 60 + 30), (13 * 60, 15 * 60)]),
    "XHKG": ("XHKG", "Asia/Shanghai", [(9 * 60 + 30, 12 * 60), (13 * 60, 16 * 60)]),
    "XNYS": ("XNYS", "America/New_York", [(9 * 60 + 30, 16 * 60)]),
    "XNAD": ("XNYS", "America/New_York", [(9 * 60 + 30, 16 * 60)]),
}

# 常见固定休市日（MM-DD，未安装 exchange_calendars 时的兜底，可按需扩充）
_FALLBACK_HOLIDAYS: Set[str] = {
    "01-01",  # 元旦
    "12-25",  # 美股/港股圣诞
}

try:
    import exchange_calendars as _xcals  # type: ignore

    _HAS_XCALS = True
except ImportError:
    _xcals = None
    _HAS_XCALS = False


def is_trading_day(calendar_name: str, day: Optional[date] = None, tz_name: str = "Asia/Shanghai") -> bool:
    """判断指定交易所日历在 day 是否开市"""
    day = day or datetime.now(ZoneInfo(tz_name)).date()
    if _HAS_XCALS and calendar_name in MARKET_SESSIONS:
        try:
            cal = _xcals.get_calendar(MARKET_SESSIONS[calendar_name][0])
            return bool(cal.is_session(day.isoformat()))
        except Exception as exc:
            logger.debug("exchange_calendars 查询失败，降级本地日历: %s", exc)

    if day.weekday() >= 5:
        return False
    mmdd = day.strftime("%m-%d")
    if mmdd in _FALLBACK_HOLIDAYS:
        return False
    # 中国农历春节/国庆等浮动节假日可通过 scheduled_jobs 或环境变量 EXTRA_MARKET_HOLIDAYS 补充
    import os

    extra = {d.strip() for d in os.getenv("EXTRA_MARKET_HOLIDAYS", "").split(",") if d.strip()}
    return day.isoformat() not in extra


def is_market_open(calendar_name: str, now: Optional[datetime] = None) -> bool:
    """判断当前是否处于该市场的连续竞价时段"""
    if calendar_name not in MARKET_SESSIONS:
        return True
    _, tz_name, windows = MARKET_SESSIONS[calendar_name]
    now = now or datetime.now(ZoneInfo(tz_name))
    local_now = now.astimezone(ZoneInfo(tz_name))
    if not is_trading_day(calendar_name, local_now.date(), tz_name):
        return False
    minutes = local_now.hour * 60 + local_now.minute
    return any(start <= minutes <= end for start, end in windows)
