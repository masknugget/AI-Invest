"""
财务异常自检规则引擎（纯统计计算，非 LLM 生成）

输入逐期财务序列，输出「关注 / 正常」规则项，供报告详情页自检与一键转预警复用。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.core.database import get_mongo_client, get_mongo_db
from app.core.v1_response import data_unavailable
from app.models.report import FinancialCheckItem, FinancialChecksResponse
from app.services.market_data.daily_bars import to_float
from app.services.market_data.symbol_utils import normalize_stock_code

logger = logging.getLogger(__name__)


async def load_financial_series(code: str) -> List[Dict[str, Any]]:
    """读取最近若干期财务指标（升序），兼容 stock_db.stock_daily_basic 与 stock_financial_data"""
    norm = normalize_stock_code(code)
    candidates = [norm.symbol, norm.full_code, norm.full_code.replace(".SH", ".SS")]
    series: List[Dict[str, Any]] = []

    try:
        client = get_mongo_client()
        sdb = client["stock_db"]
        if "stock_daily_basic" in await sdb.list_collection_names():
            docs = await (
                sdb["stock_daily_basic"]
                .find({"symbol": {"$in": candidates}})
                .sort("trade_date", 1)
                .to_list(length=200)
            )
            for d in docs:
                series.append(
                    {
                        "period": str(d.get("trade_date"))[:10],
                        "roe": to_float(d.get("roe")),
                        "gross_margin": to_float(d.get("gross_margin")),
                        "net_margin": to_float(d.get("net_margin")),
                        "profit_yoy": to_float(d.get("profit_yoy")),
                        "revenue_yoy": to_float(d.get("revenue_yoy")),
                        "deducted_profit_yoy": to_float(d.get("deducted_profit_yoy") or d.get("dt_profit_yoy")),
                        "ocf_to_np": to_float(d.get("ocf_to_np")),
                        "eps": to_float(d.get("eps")),
                    }
                )
    except Exception as exc:
        logger.debug("读取 stock_daily_basic 失败: %s", exc)

    if not series:
        try:
            db = get_mongo_db()
            if "stock_financial_data" in await db.list_collection_names():
                docs = await (
                    db["stock_financial_data"]
                    .find({"code": {"$in": candidates}})
                    .sort("report_period", 1)
                    .to_list(length=50)
                )
                for d in docs:
                    series.append(
                        {
                            "period": str(d.get("report_period") or d.get("end_date") or "")[:10],
                            "roe": to_float(d.get("roe")),
                            "gross_margin": to_float(d.get("gross_margin")),
                            "net_margin": to_float(d.get("netprofit_margin") or d.get("net_margin")),
                            "profit_yoy": to_float(d.get("profit_yoy") or d.get("netprofit_yoy")),
                            "revenue_yoy": to_float(d.get("revenue_yoy") or d.get("tr_yoy")),
                            "deducted_profit_yoy": to_float(d.get("deducted_profit_yoy")),
                            "ocf_to_np": to_float(d.get("ocf_to_np")),
                            "eps": to_float(d.get("eps")),
                        }
                    )
        except Exception as exc:
            logger.debug("读取 stock_financial_data 失败: %s", exc)

    # 按 period 去重（保留最后一条）
    dedup: Dict[str, Dict[str, Any]] = {}
    for row in series:
        dedup[row["period"]] = row
    return [dedup[k] for k in sorted(dedup.keys())]


def _latest_pair(series: List[Dict[str, Any]], key: str) -> tuple[Optional[float], Optional[float]]:
    values = [r[key] for r in series if r.get(key) is not None]
    if not values:
        return None, None
    if len(values) == 1:
        return None, values[-1]
    return values[-2], values[-1]


def evaluate_financial_rules(series: List[Dict[str, Any]]) -> List[FinancialCheckItem]:
    """纯函数：对逐期财务序列执行异常自检规则"""
    items: List[FinancialCheckItem] = []
    if not series:
        return items
    latest = series[-1]

    # 规则 1：归母净利润增速 vs 扣非净利润增速（或营收增速）差异
    if latest.get("profit_yoy") is not None and latest.get("deducted_profit_yoy") is not None:
        gap = float(latest["profit_yoy"]) - float(latest["deducted_profit_yoy"])
        if gap >= 3.0:
            items.append(
                FinancialCheckItem(
                    rule=f"归母增速高于扣非 {gap:.1f}pct，需核查补助、理财收益等非经常性损益贡献",
                    status="关注",
                    action="设为预警条件",
                )
            )
        elif gap <= -10.0:
            items.append(
                FinancialCheckItem(
                    rule=f"扣非增速高于归母 {abs(gap):.1f}pct，主业改善但存在非经常性损失扰动",
                    status="关注",
                    action="设为预警条件",
                )
            )
        else:
            items.append(
                FinancialCheckItem(
                    rule=f"归母与扣非增速差 {gap:+.1f}pct，利润结构未见显著异常",
                    status="正常",
                    action="保持关注",
                )
            )
    elif latest.get("profit_yoy") is not None and latest.get("revenue_yoy") is not None:
        gap = float(latest["profit_yoy"]) - float(latest["revenue_yoy"])
        if abs(gap) >= 15.0:
            items.append(
                FinancialCheckItem(
                    rule=f"归母增速（{latest['profit_yoy']:+.1f}%）与营收增速（{latest['revenue_yoy']:+.1f}%）相差 {gap:+.1f}pct，核查非经常损益或成本波动",
                    status="关注",
                    action="设为预警条件",
                )
            )
        else:
            items.append(
                FinancialCheckItem(
                    rule=f"归母与营收增速差 {gap:+.1f}pct，利润与收入匹配度正常",
                    status="正常",
                    action="保持关注",
                )
            )

    # 规则 2：ROE 同比变化
    prev_roe, curr_roe = _latest_pair(series, "roe")
    if curr_roe is not None:
        if prev_roe is not None:
            delta = curr_roe - prev_roe
            if delta <= -3.0:
                items.append(
                    FinancialCheckItem(
                        rule=f"ROE 同比下降 {abs(delta):.1f}pct（{prev_roe:.1f}% → {curr_roe:.1f}%），盈利能力明显走弱",
                        status="关注",
                        action="设为预警条件",
                    )
                )
            else:
                items.append(
                    FinancialCheckItem(
                        rule=f"ROE 同比变动 {delta:+.1f}pct（{prev_roe:.1f}% → {curr_roe:.1f}%），盈利水平稳定",
                        status="正常",
                        action="保持关注",
                    )
                )
        else:
            items.append(
                FinancialCheckItem(
                    rule=f"最新报告期 ROE 为 {curr_roe:.1f}%（单期数据，暂无同比基期）",
                    status="正常",
                    action="保持关注",
                )
            )

    # 规则 3：毛利率与净利率变动背离
    prev_gm, curr_gm = _latest_pair(series, "gross_margin")
    prev_nm, curr_nm = _latest_pair(series, "net_margin")
    if curr_gm is not None and curr_nm is not None:
        if prev_gm is not None and prev_nm is not None:
            gm_delta = curr_gm - prev_gm
            nm_delta = curr_nm - prev_nm
            if gm_delta <= -3.0 or nm_delta <= -5.0:
                items.append(
                    FinancialCheckItem(
                        rule=f"毛利率变动 {gm_delta:+.1f}pct、净利率变动 {nm_delta:+.1f}pct，关注价格竞争与费用侵蚀",
                        status="关注",
                        action="设为预警条件",
                    )
                )
            else:
                items.append(
                    FinancialCheckItem(
                        rule=f"毛利率 {curr_gm:.1f}%（{gm_delta:+.1f}pct）、净利率 {curr_nm:.1f}%（{nm_delta:+.1f}pct），未见异常波动",
                        status="正常",
                        action="保持关注",
                    )
                )
        else:
            items.append(
                FinancialCheckItem(
                    rule=f"最新毛利率 {curr_gm:.1f}%、净利率 {curr_nm:.1f}%（单期数据，暂无同比基期）",
                    status="正常",
                    action="保持关注",
                )
            )

    # 规则 4：利润含金量（经营现金流 / 净利润，如有）
    if latest.get("ocf_to_np") is not None:
        ratio = float(latest["ocf_to_np"])
        if ratio < 0.7:
            items.append(
                FinancialCheckItem(
                    rule=f"经营现金流/净利润为 {ratio:.2f}，低于 0.7 阈值，利润含金量偏弱",
                    status="关注",
                    action="设为预警条件",
                )
            )
        else:
            items.append(
                FinancialCheckItem(
                    rule=f"经营现金流/净利润为 {ratio:.2f}，利润有现金流支撑",
                    status="正常",
                    action="保持关注",
                )
            )

    return items


async def run_financial_checks(code: str) -> FinancialChecksResponse:
    series = await load_financial_series(code)
    if not series:
        raise data_unavailable(f"{code} 暂无可用财务数据，无法执行财务异常自检。")
    items = evaluate_financial_rules(series)
    return FinancialChecksResponse(rules_total=len(items), items=items)
