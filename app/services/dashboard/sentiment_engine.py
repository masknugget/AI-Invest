"""
市场情绪雷达：六维规则算分引擎（0–100，纯统计非 LLM）

六大维度：赚钱效应 / 趋势强度 / 量能配合 / 波动水平 / 风险偏好 / 上涨广度。
纯函数 score_sentiment 可脱离数据库与网络独立单测。
"""

from __future__ import annotations

import statistics
import time
from typing import Any, Dict, List, Optional, Tuple

from app.core.v1_response import data_unavailable
from app.models.dashboard import DashboardSentimentResponse, SentimentDimensions
from app.services.dashboard.market_service import MARKET_NAMES
from app.services.dashboard.snapshot import load_market_quotes
from app.services.market_data.daily_bars import fetch_daily_bars, to_float
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.market_data.symbol_utils import parse_datetime
from app.utils.timezone import now_tz

_SENTIMENT_CACHE_TTL = 15.0
_sentiment_cache: Dict[str, Tuple[float, DashboardSentimentResponse]] = {}


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> int:
    return int(round(max(low, min(high, value))))


def label_for_score(composite: int) -> str:
    if composite >= 75:
        return "强势上行"
    if composite >= 60:
        return "偏多上行"
    if composite >= 45:
        return "震荡分化"
    if composite >= 30:
        return "偏弱调整"
    return "谨慎观望"


def score_sentiment(
    samples: List[Dict[str, Any]],
    above_ma20_ratio: Optional[float] = None,
    data_time: Optional[str] = None,
) -> DashboardSentimentResponse:
    """
    输入样本字段：pct_chg（百分数，如 1.5 表示 +1.5%）、turnover_rate（百分数）、volume_ratio。
    above_ma20_ratio：站上 MA20 的股票占比（0–1），缺省时用中位涨跌幅估算趋势强度。
    """
    valid = [s for s in samples if s.get("pct_chg") is not None]
    if not valid:
        raise data_unavailable("市场行情样本为空，无法计算情绪雷达。")

    pcts = [float(s["pct_chg"]) for s in valid]
    adv = sum(1 for p in pcts if p > 0)
    dec = sum(1 for p in pcts if p < 0)
    breadth = adv / max(1, adv + dec)

    # 1. 上涨广度
    advance_breadth = _clamp(breadth * 100.0)

    # 2. 赚钱效应：广度 + 平均涨幅
    mean_pct = statistics.fmean(pcts)
    profit_effect = _clamp(0.5 * (breadth * 100.0) + 0.5 * (50.0 + mean_pct * 12.0))

    # 3. 趋势强度：优先使用 MA20 上方占比，否则用中位涨跌幅
    if above_ma20_ratio is not None:
        trend_strength = _clamp(above_ma20_ratio * 100.0)
    else:
        median_pct = statistics.median(pcts)
        trend_strength = _clamp(50.0 + median_pct * 10.0)

    # 4. 量能配合：上涨股票中放量（量比 >= 1 或换手 >= 2%）的占比
    def _is_active(s: Dict[str, Any]) -> bool:
        vr = to_float(s.get("volume_ratio"))
        tr = to_float(s.get("turnover_rate"))
        return (vr is not None and vr >= 1.0) or (tr is not None and tr >= 2.0)

    up_samples = [s for s in valid if float(s["pct_chg"]) > 0]
    active_up = sum(1 for s in up_samples if _is_active(s))
    volume_cooperation = _clamp((active_up / len(up_samples)) * 100.0) if up_samples else 30

    # 5. 波动水平：平均绝对涨跌幅越温和得分越高（>1.5% 后每增加 1% 扣 15 分）
    mean_abs_pct = statistics.fmean(abs(p) for p in pcts)
    volatility_level = _clamp(100.0 - max(0.0, mean_abs_pct - 1.5) * 15.0)

    # 6. 风险偏好：强势股（>=5%）vs 弱势股（<=-5%）占比 + 高换手（>=3%）股票上涨占比
    strong = sum(1 for p in pcts if p >= 5.0)
    weak = sum(1 for p in pcts if p <= -5.0)
    extreme_score = (strong / max(1, strong + weak)) * 100.0 if (strong + weak) > 0 else 50.0
    high_turnover = [s for s in valid if (to_float(s.get("turnover_rate")) or 0.0) >= 3.0]
    if high_turnover:
        ht_up = sum(1 for s in high_turnover if float(s["pct_chg"]) > 0) / len(high_turnover)
        risk_appetite = _clamp(0.5 * extreme_score + 0.5 * ht_up * 100.0)
    else:
        risk_appetite = _clamp(extreme_score)

    dimensions = SentimentDimensions(
        profit_effect=profit_effect,
        trend_strength=trend_strength,
        volume_cooperation=volume_cooperation,
        volatility_level=volatility_level,
        risk_appetite=risk_appetite,
        advance_breadth=advance_breadth,
    )
    composite = _clamp(
        0.20 * profit_effect
        + 0.20 * trend_strength
        + 0.15 * volume_cooperation
        + 0.15 * volatility_level
        + 0.15 * risk_appetite
        + 0.15 * advance_breadth
    )
    return DashboardSentimentResponse(
        composite=composite,
        label=label_for_score(composite),
        dimensions=dimensions,
        data_time=data_time,
    )


async def get_market_sentiment(market: str, user_id: str) -> DashboardSentimentResponse:
    market = market.lower()
    now = time.monotonic()
    cached = _sentiment_cache.get(market)
    if cached and now - cached[0] < _SENTIMENT_CACHE_TTL:
        return cached[1]

    quotes = await load_market_quotes(market)
    if not quotes:
        raise data_unavailable(f"{MARKET_NAMES.get(market, market)} 行情数据暂缺，无法计算情绪雷达。")

    samples: List[Dict[str, Any]] = []
    latest_dt = None
    ranked_by_amount = sorted(quotes, key=lambda q: to_float(q.get("amount")) or 0.0, reverse=True)

    for q in quotes:
        pct = to_float(q.get("pct_chg") if q.get("pct_chg") is not None else q.get("change_percent"))
        samples.append(
            {
                "pct_chg": pct,
                "turnover_rate": to_float(q.get("turnover_rate")),
                "volume_ratio": to_float(q.get("volume_ratio")),
            }
        )
        dt = parse_datetime(q.get("updated_at") or q.get("last_sync") or q.get("trade_date"))
        if dt and (latest_dt is None or dt > latest_dt):
            latest_dt = dt

    # 抽取成交额最高的 200 只计算 MA20 上方占比（控制查询规模）
    sample_codes: List[str] = []
    for q in ranked_by_amount[:200]:
        try:
            sample_codes.append(normalize_stock_code(str(q.get("full_symbol") or q.get("code"))).full_code)
        except ValueError:
            continue
    above_ma20_ratio: Optional[float] = None
    if sample_codes:
        bars_map = await fetch_daily_bars(sample_codes, limit=20)
        above = 0
        total = 0
        for code, df in bars_map.items():
            if len(df) >= 5:
                ma20 = float(df["close"].tail(20).mean())
                if ma20 > 0:
                    total += 1
                    if float(df.iloc[-1]["close"]) >= ma20:
                        above += 1
        if total > 0:
            above_ma20_ratio = above / total

    data_time = latest_dt.isoformat() if latest_dt else now_tz().isoformat()
    result = score_sentiment(samples, above_ma20_ratio=above_ma20_ratio, data_time=data_time)
    _sentiment_cache[market] = (now, result)
    return result


def clear_sentiment_cache() -> None:
    _sentiment_cache.clear()
