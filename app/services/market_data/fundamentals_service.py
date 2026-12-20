"""
财务原始数据服务（供报告数字回溯）

严格遵循「数据面与智能面分离」：仅返回数据库/连接器中真实存在的逐期财务指标；
无可用数据时返回 424 DATA_UNAVAILABLE，禁止编造或使用模型记忆补答。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.core.database import get_mongo_client, get_mongo_db
from app.core.v1_response import data_unavailable, not_found
from app.models.stock import FundamentalsResponse, FundamentalsRow
from app.services.connectors.metrics import record_connector_call
from app.services.market_data.quote_service import _to_float
from app.services.market_data.symbol_utils import build_db_code_filter, normalize_stock_code

logger = logging.getLogger(__name__)

# 17 项标准财务指标目录：(指标码, 展示名, 单位, 候选数据库字段)
FUNDAMENTAL_INDICATORS: List[tuple] = [
    ("roe", "ROE（摊薄）", "%", ["roe", "roe_diluted", "roe_avg"]),
    ("roa", "ROA（总资产收益率）", "%", ["roa"]),
    ("gross_margin", "销售毛利率", "%", ["gross_margin", "grossprofit_margin"]),
    ("net_margin", "销售净利率", "%", ["net_margin", "netprofit_margin"]),
    ("revenue_yoy", "营业收入同比", "%", ["revenue_yoy", "tr_yoy", "or_yoy"]),
    ("profit_yoy", "归母净利润同比", "%", ["profit_yoy", "netprofit_yoy", "np_yoy"]),
    ("eps", "每股收益（基本）", "元", ["eps", "basic_eps"]),
    ("bps", "每股净资产", "元", ["bps"]),
    ("ocf_to_np", "经营现金流/净利润", "倍", ["ocf_to_np", "ocf_np_ratio"]),
    ("debt_ratio", "资产负债率", "%", ["debt_ratio", "debt_to_assets", "debt_asset_ratio"]),
    ("current_ratio", "流动比率", "倍", ["current_ratio"]),
    ("quick_ratio", "速动比率", "倍", ["quick_ratio"]),
    ("inventory_turnover", "存货周转率", "次", ["inventory_turnover", "inv_turn"]),
    ("ar_turnover", "应收账款周转率", "次", ["ar_turnover", "ar_turn"]),
    ("dividend_payout", "股息支付率", "%", ["dividend_payout", "dv_payout"]),
    ("fcf", "自由现金流", "亿元", ["fcf", "free_cash_flow"]),
    ("roe_deducted", "扣非 ROE", "%", ["roe_deducted", "roe_dt"]),
]


def _normalize_period(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    # 兼容 20251231 / 2025-12-31 / 2025-12-31 00:00:00 → 2025
    digits = "".join(ch for ch in text[:10] if ch.isdigit())
    if len(digits) >= 4:
        return digits[:4]
    return text[:4]


async def get_fundamentals(
    code: str,
    user_id: str,
    source: str = "f10",
    indicators: Optional[str] = None,
    periods: Optional[str] = None,
) -> FundamentalsResponse:
    try:
        norm = normalize_stock_code(code)
    except ValueError as exc:
        raise not_found(str(exc)) from exc

    db = get_mongo_db()
    basic = await db["stock_basic_info"].find_one(build_db_code_filter(norm), {"name": 1})
    if basic is None:
        raise not_found(f"股票 {code} 不存在")

    # 1. 优先查询标准财务集合 stock_financial_data
    period_map: Dict[str, Dict[str, Any]] = {}
    data_source_label = "东方财富 F10 财务三表"
    fin_docs = await db["stock_financial_data"].find(build_db_code_filter(norm)).sort("report_period", -1).to_list(length=40)
    for doc in fin_docs:
        period = _normalize_period(doc.get("report_period") or doc.get("end_date"))
        if period:
            period_map[period] = doc

    # 2. 回退查询 stock_db.stock_daily_basic（含 ROE/毛利率/净利率/EPS/BPS/同比等真实财务字段）
    try:
        client = get_mongo_client()
    except RuntimeError:
        client = None

    if not period_map and client is not None:
        try:
            sdb = client["stock_db"]
            cursor = sdb["stock_daily_basic"].find(
                {"$or": [{"symbol": {"$in": [norm.full_code, norm.symbol]}}, {"code": {"$in": [norm.full_code, norm.symbol]}}]}
            ).sort("trade_date", -1)
            async for doc in cursor:
                period = _normalize_period(doc.get("report_period") or doc.get("trade_date"))
                if period and period not in period_map:
                    period_map[period] = doc
            if period_map:
                data_source_label = "本地财务基本面库（F10 快照）"
        except Exception as exc:
            logger.debug("查询 stock_daily_basic 失败: %s", exc)

    if not period_map:
        await record_connector_call(user_id, "ifind_mcp", False, 0.0)
        raise data_unavailable(
            f"{basic.get('name', norm.symbol)} 财务三表数据暂缺，无法提供数字回溯。请配置 iFinD / 恒生聚源连接器后重试。"
        )

    # 期间筛选与排序（默认最近 5 期，按年份升序）
    sorted_periods = sorted(period_map.keys(), reverse=True)
    if periods:
        requested = [p.strip()[:4] for p in periods.split(",") if p.strip()]
        selected_periods = [p for p in sorted_periods if p in requested]
    else:
        selected_periods = sorted_periods[:5]
    selected_periods.sort()

    if not selected_periods:
        raise data_unavailable("指定期间内无财务数据，请调整期间范围或检查财务连接器。")

    requested_indicators = {i.strip() for i in indicators.split(",") if i.strip()} if indicators else None
    rows: List[FundamentalsRow] = []
    for ind_code, label, unit, candidates in FUNDAMENTAL_INDICATORS:
        if requested_indicators and ind_code not in requested_indicators:
            continue
        values: List[Optional[float]] = []
        has_value = False
        for period in selected_periods:
            doc = period_map[period]
            val = None
            for field in candidates:
                if doc.get(field) is not None:
                    val = _to_float(doc.get(field))
                    if val is not None:
                        break
            if val is not None:
                has_value = True
            values.append(val)
        if has_value:
            rows.append(FundamentalsRow(indicator=label, unit=unit, values=values))

    if not rows:
        raise data_unavailable("未查询到可用的财务指标数据，请检查指标代码或财务连接器配置。")

    await record_connector_call(user_id, "ashare_mcp", True, 10.0)
    latest_period = selected_periods[-1]
    return FundamentalsResponse(
        source=data_source_label,
        data_time=f"{latest_period} 报告期",
        indicator_count=len(rows),
        periods=selected_periods,
        rows=rows,
    )
