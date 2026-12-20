"""
AI 盘后预警复盘服务（收盘自动生成：今日触发 / 有效触发 / 失效触发 / 漏触发 四栏）
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from app.core.database import get_mongo_db
from app.models.review import DailyReview
from app.services.alerts.rule_service import ALERT_RULES_COLLECTION, ALERT_TRIGGERS_COLLECTION
from app.services.market_data.daily_bars import to_float
from app.services.watchlist.service import WATCHLISTS_COLLECTION
from app.utils.timezone import now_tz

DAILY_REVIEWS_COLLECTION = "daily_reviews"


async def get_daily_review(user_id: str, target_date: Optional[date] = None) -> DailyReview:
    db = get_mongo_db()
    date_str = (target_date or now_tz().date()).isoformat()
    cached = await db[DAILY_REVIEWS_COLLECTION].find_one({"user_id": user_id, "review_date": date_str})
    if cached:
        return DailyReview(
            title=cached["title"],
            generated_at=cached["generated_at"],
            auto_generated=True,
            columns=cached["columns"],
            disclaimer=cached["disclaimer"],
        )

    triggers = await (
        db[ALERT_TRIGGERS_COLLECTION]
        .find({"user_id": user_id, "trigger_date": date_str})
        .sort("triggered_at", 1)
        .to_list(length=200)
    )
    valid = [t for t in triggers if t.get("verdict") == "有效"]
    invalid = [t for t in triggers if t.get("verdict") == "失效"]
    watching = [t for t in triggers if t.get("verdict") == "观察中"]
    triggered_codes = {str(t.get("code")) for t in triggers}

    def _fmt_trigger(t: dict) -> str:
        dt = t.get("triggered_at")
        hhmm = dt.strftime("%H:%M") if hasattr(dt, "strftime") else str(dt or "")[11:16]
        return f"- {hhmm} {t.get('title', '')}：{t.get('detail', '')}"

    today_col = "\n".join(_fmt_trigger(t) for t in triggers) if triggers else "今日无预警触发记录。"
    valid_col = "\n".join(_fmt_trigger(t) for t in valid) if valid else "暂无判定为「有效」的触发（有效判定将在收盘后结合后续走势更新）。"
    invalid_col = "\n".join(_fmt_trigger(t) for t in invalid) if invalid else "暂无判定为「失效」的触发。"

    # 漏触发扫描：自选股中当日 |涨跌幅| >= 5% 或量比 >= 2.5，但未产生预警触发
    watch_docs = await db[WATCHLISTS_COLLECTION].find({"user_id": user_id}).to_list(length=500)
    enabled_rules = await db[ALERT_RULES_COLLECTION].find({"user_id": user_id, "enabled": True}).to_list(length=500)
    watched_codes = {str(d.get("code")) for d in watch_docs}
    symbols = [str(d.get("symbol") or "") for d in watch_docs if d.get("symbol")]

    missed: list[str] = []
    if watched_codes:
        async for q in db["market_quotes"].find(
            {"$or": [{"full_symbol": {"$in": list(watched_codes)}}, {"code": {"$in": symbols}}]}
        ):
            full = str(q.get("full_symbol") or q.get("code"))
            if full in triggered_codes:
                continue
            pct = to_float(q.get("pct_chg") if q.get("pct_chg") is not None else q.get("change_percent"))
            vr = to_float(q.get("volume_ratio"))
            if (pct is not None and abs(pct) >= 5.0) or (vr is not None and vr >= 2.5):
                has_rule = any(r.get("code") == full for r in enabled_rules)
                reason = "已有规则但未达阈值" if has_rule else "未配置预警规则"
                missed.append(f"- {q.get('name') or full}（{full}）涨跌 {pct or 0:+.2f}%、量比 {vr or 0:.1f}：{reason}")

    missed_col = "\n".join(missed) if missed else "未发现自选股出现大幅异动而漏触发的情况。"
    dt = now_tz()
    review = DailyReview(
        title=f"AI 盘后预警复盘 · {date_str[5:]}",
        generated_at=dt.strftime("%Y-%m-%d %H:%M"),
        auto_generated=True,
        columns={
            "今日触发": today_col,
            "有效触发": valid_col,
            "失效触发": invalid_col + (f"\n观察中 {len(watching)} 条。" if watching else ""),
            "漏触发": missed_col,
        },
        disclaimer=f"数据时点 {date_str} 收盘，仅供信息管理，不构成投资建议",
    )
    await db[DAILY_REVIEWS_COLLECTION].update_one(
        {"user_id": user_id, "review_date": date_str},
        {"$set": {**review.model_dump(), "review_date": date_str, "updated_at": dt}},
        upsert=True,
    )
    return review
