"""
股票代码标准化与市场/时区识别工具
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

CN_TZ = "Asia/Shanghai"
US_TZ = "America/New_York"


@dataclass(frozen=True)
class NormalizedSymbol:
    """标准化股票标识"""

    full_code: str  # 对外标准代码，如 600519.SH / 00700.HK / NVDA
    symbol: str  # 本地库常用代码，如 600519 / 00700 / NVDA
    market: str  # CN / HK / US
    timezone: str


def normalize_stock_code(raw: str, default_market: Optional[str] = None) -> NormalizedSymbol:
    """
    将用户输入或数据库中的股票代码标准化。

    支持格式：
    - A股：600519、600519.SH、sh600519、000001.SZ、830799.BJ
    - 港股：00700、700、00700.HK、hk00700
    - 美股：NVDA、AAPL、BRK.B
    """
    text = (raw or "").strip().upper()
    if not text:
        raise ValueError("股票代码不能为空")

    # 去掉常见前缀 sh/sz/bj/hk/us
    prefix_match = re.match(r"^(SH|SZ|BJ|HK|US)[.\-_]?(.+)$", text)
    prefix_market = None
    if prefix_match:
        prefix = prefix_match.group(1)
        text = prefix_match.group(2)
        prefix_market = {"SH": "CN", "SZ": "CN", "BJ": "CN", "HK": "HK", "US": "US"}[prefix]

    suffix_market = None
    suffix_exchange = None
    if "." in text:
        base, suffix = text.rsplit(".", 1)
        if suffix in {"SH", "SS", "SZ", "BJ", "HK", "US"}:
            text = base
            suffix_exchange = "SH" if suffix == "SS" else suffix
            suffix_market = "HK" if suffix == "HK" else ("US" if suffix == "US" else "CN")

    market = suffix_market or prefix_market or (default_market.upper() if default_market else None)

    if text.isdigit():
        if len(text) == 6:
            market = market or "CN"
        elif len(text) <= 5:
            market = market or "HK"
            text = text.zfill(5)
        else:
            raise ValueError(f"无法识别的数字股票代码: {raw}")

    if market == "CN":
        if suffix_exchange:
            exchange = suffix_exchange
        elif text.startswith(("6", "9")):
            exchange = "SH"
        elif text.startswith(("4", "8")):
            exchange = "BJ"
        else:
            exchange = "SZ"
        return NormalizedSymbol(f"{text}.{exchange}", text, "CN", CN_TZ)

    if market == "HK":
        return NormalizedSymbol(f"{text}.HK", text, "HK", CN_TZ)

    if not re.match(r"^[A-Z0-9][A-Z0-9.\-_]*$", text):
        raise ValueError(f"无法识别的股票代码: {raw}")
    return NormalizedSymbol(text, text, "US", US_TZ)


def build_db_code_filter(norm: NormalizedSymbol) -> dict:
    """构造匹配本地 stock_basic_info / market_quotes 的 MongoDB 过滤条件"""
    candidates = {norm.symbol, norm.full_code, norm.full_code.replace(".SH", ".SS")}
    return {"$or": [{"code": {"$in": list(candidates)}}, {"full_symbol": {"$in": list(candidates)}}, {"symbol": {"$in": list(candidates)}}]}


def parse_datetime(value: object, tz_name: str = CN_TZ) -> Optional[datetime]:
    """解析数据库中的时间字段（兼容 datetime / ISO 字符串 / 空格分隔字符串）"""
    if value is None:
        return None
    tz = ZoneInfo(tz_name)
    if isinstance(value, datetime):
        return value.replace(tzinfo=tz) if value.tzinfo is None else value.astimezone(tz)
    if isinstance(value, str) and value.strip():
        text = value.strip().replace("Z", "+00:00")
        for parser in (datetime.fromisoformat,):
            try:
                dt = parser(text)
                return dt.replace(tzinfo=tz) if dt.tzinfo is None else dt.astimezone(tz)
            except ValueError:
                continue
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y%m%d"):
            try:
                dt = datetime.strptime(value.strip(), fmt)
                return dt.replace(tzinfo=tz)
            except ValueError:
                continue
    return None


def format_market_cap(total_mv: Optional[float]) -> Optional[str]:
    """将总市值格式化为易读字符串（自动兼容元/万元/亿元量级）"""
    if total_mv is None or total_mv <= 0:
        return None
    value = float(total_mv)
    # 若数值小于 1e7，通常数据源本身以“亿元”存储；否则按“元”换算
    yi = value if value < 1e7 else value / 1e8
    if yi >= 10000:
        return f"{yi / 10000:.2f}万亿"
    if yi >= 1:
        return f"{yi:.2f}亿"
    return f"{yi * 10000:.2f}万"
