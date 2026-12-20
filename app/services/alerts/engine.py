"""
盘中预警扫描与通知引擎

流程：扫描生效规则 → 共用条件引擎求值 → 写触发流水（alert_triggers）→ 更新触发计数/自动暂停或删除
→ 应用合并推送 / 静默时段 / 每日摘要 → /ws/alerts 推送归因摘要 + 站内通知（NotificationsService）。
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.core.database import get_mongo_db
from app.models.notification import NotificationCreate
from app.services.alerts.alert_ws_hub import alert_ws_hub
from app.services.alerts.backtest import compute_backtest_stats
from app.services.alerts.rule_service import ALERT_RULES_COLLECTION, ALERT_TRIGGERS_COLLECTION
from app.services.dashboard.sector_service import get_sector_performance
from app.services.market_data.daily_bars import fetch_daily_bars
from app.services.market_data.symbol_utils import normalize_stock_code
from app.services.notifications.settings_service import notification_settings_service
from app.services.notifications_service import get_notifications_service
from app.services.rules.condition_evaluator import (
    build_context_at,
    evaluate_condition,
    prepare_indicator_frame,
)
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)

ALERT_DEFERRED_COLLECTION = "alert_deferred"


def is_in_quiet_hours(quiet_hours: str, now: datetime) -> bool:
    """判断当前时间是否处于静默时段（支持 22:00-08:00 跨午夜）"""
    try:
        start_s, end_s = (quiet_hours or "").split("-", 1)
        sh, sm = map(int, start_s.strip().split(":"))
        eh, em = map(int, end_s.strip().split(":"))
    except (ValueError, AttributeError):
        return False
    cur = now.hour * 60 + now.minute
    start = sh * 60 + sm
    end = eh * 60 + em
    if start == end:
        return False
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end


async def _build_attribution(
    user_id: str,
    rule: Dict[str, Any],
    ctx: Dict[str, Any],
    reasons: List[str],
    df,
    sector_map: Dict[str, float],
) -> str:
    parts: List[str] = ["；".join(reasons)]
    vol, vma5 = ctx.get("volume"), ctx.get("vol_ma5")
    if vol is not None and vma5 and vma5 > 0:
        parts.append(f"成交量为 5 日均量的 {vol / vma5 * 100:.0f}%")

    code = str(rule["code"])
    try:
        market = normalize_stock_code(code).market.lower()
        sec_change = sector_map.get(market)
        industry = rule.get("industry")
        if sec_change is not None and industry:
            parts.append(f"所属{industry}板块今日 {sec_change * 100:+.2f}%")
    except Exception:
        pass

    db = get_mongo_db()
    watch = await db["watchlists"].find_one({"user_id": user_id, "code": code}, {"remark": 1})
    if watch and watch.get("remark"):
        parts.append(f"你的备注「{watch['remark']}」")

    if df is not None and len(df) >= 40:
        stats = compute_backtest_stats(df, {"condition_type": rule["condition_type"], "params": rule.get("params") or {}, "composite": rule.get("composite")})
        if stats["trigger_count_1y"] > 0:
            parts.append(f"近一年同类条件 10 日上涨概率 {stats['win_rate_10d']}%（历史统计，不代表未来表现）")

    return "；".join(parts) + "。条件触发的事实通知，不构成投资建议。"


async def _deliver_payloads(
    user_id: str,
    triggers: List[Dict[str, Any]],
    *,
    merge_push: bool,
    deferred: bool = False,
    quiet_applied: bool = False,
) -> List[Dict[str, Any]]:
    """按合并推送设置发送 WS 与站内通知"""
    delivered: List[Dict[str, Any]] = []
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for trg in triggers:
        groups.setdefault(str(trg["code"]), []).append(trg)

    notif_svc = get_notifications_service()
    for code, items in groups.items():
        merged = bool(merge_push and len(items) > 1)
        if merged:
            stock_name = items[0].get("stock_name") or code
            payload = {
                "alert_id": items[0]["alert_id"],
                "alert_ids": [i["alert_id"] for i in items],
                "trigger_id": items[0]["trigger_id"],
                "title": f"{stock_name} 同时触发 {len(items)} 条预警",
                "attribution": "；".join(i["attribution"] for i in items),
                "evidence": {
                    "snapshot_ref": items[0]["snapshot_ref"],
                    "note": "条件触发的事实通知，触发行情快照已存证",
                },
                "verdict": None,
                "merged": True,
                "deferred": deferred,
                "quiet_hours_applied": quiet_applied,
            }
            content = f"{stock_name} 合并触发 {len(items)} 条条件：" + "；".join(i["title"] for i in items)
        else:
            item = items[0]
            payload = {
                "alert_id": item["alert_id"],
                "trigger_id": item["trigger_id"],
                "title": item["title"],
                "attribution": item["attribution"],
                "evidence": {
                    "snapshot_ref": item["snapshot_ref"],
                    "note": "条件触发的事实通知，触发行情快照已存证",
                },
                "verdict": None,
                "merged": False,
                "deferred": deferred,
                "quiet_hours_applied": quiet_applied,
            }
            content = item["attribution"]

        await alert_ws_hub.emit_alert(user_id, payload)
        try:
            await notif_svc.create_and_publish(
                NotificationCreate(
                    user_id=user_id,
                    type="alert",
                    title=payload["title"],
                    content=content,
                    link=f"/stocks/{code}",
                    source="alert",
                    severity="warning",
                    metadata={"alert_id": payload["alert_id"], "trigger_id": payload["trigger_id"], "merged": merged},
                )
            )
        except Exception as exc:
            logger.warning("写入站内预警通知失败: %s", exc)
        delivered.append(payload)
    return delivered


async def flush_deferred(user_id: Optional[str] = None, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """静默时段结束或收盘摘要时，下发延迟事件"""
    now = now or now_tz()
    db = get_mongo_db()
    query: Dict[str, Any] = {"delivered": False}
    if user_id:
        query["user_id"] = user_id
    pending = await db[ALERT_DEFERRED_COLLECTION].find(query).to_list(length=500)
    if not pending:
        return []

    delivered_all: List[Dict[str, Any]] = []
    by_user: Dict[str, List[Dict[str, Any]]] = {}
    for doc in pending:
        by_user.setdefault(str(doc["user_id"]), []).append(doc)

    for uid, docs in by_user.items():
        settings = await notification_settings_service.get_settings(uid)
        normal_docs = [d for d in docs if d.get("kind") != "digest"]
        digest_docs = [d for d in docs if d.get("kind") == "digest"]
        if normal_docs and not is_in_quiet_hours(settings.quiet_hours, now):
            trgs = [d["trigger"] for d in normal_docs]
            delivered_all.extend(
                await _deliver_payloads(uid, trgs, merge_push=settings.merge_push, deferred=True, quiet_applied=True)
            )
            await db[ALERT_DEFERRED_COLLECTION].update_many(
                {"_id": {"$in": [d["_id"] for d in normal_docs]}},
                {"$set": {"delivered": True, "delivered_at": now}},
            )
        # 每日摘要在收盘后（>=15:00）或显式 flush_digest 时下发
        if digest_docs and (now.hour > 15 or (now.hour == 15 and now.minute >= 0)):
            trgs = [d["trigger"] for d in digest_docs]
            delivered_all.extend(
                await _deliver_payloads(uid, trgs, merge_push=True, deferred=True, quiet_applied=False)
            )
            await db[ALERT_DEFERRED_COLLECTION].update_many(
                {"_id": {"$in": [d["_id"] for d in digest_docs]}},
                {"$set": {"delivered": True, "delivered_at": now}},
            )
    return delivered_all


async def scan_alerts(user_id: Optional[str] = None, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """执行一轮预警扫描；返回本轮实际推送的事件列表"""
    now = now or now_tz()
    db = get_mongo_db()
    query: Dict[str, Any] = {"enabled": True}
    if user_id:
        query["user_id"] = user_id
    rules = await db[ALERT_RULES_COLLECTION].find(query).to_list(length=1000)
    if not rules:
        await flush_deferred(user_id=user_id, now=now)
        return []

    # 预取行情与板块
    codes = sorted({str(r["code"]) for r in rules})
    bars_map = await fetch_daily_bars(codes, limit=260)
    sector_cache: Dict[str, Dict[str, float]] = {}
    settings_cache: Dict[str, Any] = {}
    pending_by_user: Dict[str, List[Dict[str, Any]]] = {}
    delivered_all: List[Dict[str, Any]] = []
    today = now.strftime("%Y-%m-%d")

    for rule in rules:
        uid = str(rule["user_id"])
        exp = rule.get("expires_at")
        if exp is not None:
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=now.tzinfo)
            if exp < now:
                await db[ALERT_RULES_COLLECTION].update_one(
                    {"alert_id": rule["alert_id"]}, {"$set": {"enabled": False, "status": "已过期", "updated_at": now}}
                )
                continue

        today_count = int(rule.get("today_trigger_count", 0)) if rule.get("last_trigger_date") == today else 0
        if today_count >= int(rule.get("max_daily_triggers", 5)):
            continue

        code = str(rule["code"])
        df = bars_map.get(code)
        if df is None or len(df) < 20:
            continue
        ind_df = prepare_indicator_frame(df)
        ctx = build_context_at(ind_df, len(ind_df) - 1)
        condition = {
            "condition_type": rule["condition_type"],
            "params": rule.get("params") or {},
            "composite": rule.get("composite"),
        }
        matched, reasons = evaluate_condition(condition, ctx)
        if not matched:
            continue

        market = normalize_stock_code(code).market.lower()
        if market not in sector_cache:
            sec_res = await get_sector_performance(market, uid)
            sector_cache[market] = {s.name: s.change_pct for s in sec_res.sectors}

        attribution = await _build_attribution(uid, rule, ctx, reasons, df, sector_cache[market])
        trigger_id = f"trg_{uuid.uuid4().hex[:10]}"
        snapshot_ref = f"snap_{rule['alert_id']}_{now.strftime('%H%M%S')}"
        stock_name = rule.get("stock_name") or code
        trigger_doc = {
            "trigger_id": trigger_id,
            "alert_id": rule["alert_id"],
            "user_id": uid,
            "code": code,
            "stock_name": stock_name,
            "title": f"{stock_name} · {rule['title'].split(' · ', 1)[-1]}",
            "detail": "；".join(reasons),
            "attribution": attribution,
            "verdict": "观察中",
            "snapshot_ref": snapshot_ref,
            "trigger_date": today,
            "triggered_at": now,
            "created_at": now,
        }
        await db[ALERT_TRIGGERS_COLLECTION].insert_one(trigger_doc)

        # 更新规则状态与触发动作
        action = rule.get("action_on_trigger", "自动暂停")
        updates: Dict[str, Any] = {"today_trigger_count": today_count + 1, "last_trigger_date": today, "updated_at": now}
        if action == "自动删除":
            await db[ALERT_RULES_COLLECTION].delete_one({"alert_id": rule["alert_id"]})
        else:
            if action == "自动暂停" or rule.get("validity") == "单次":
                updates["enabled"] = False
                updates["status"] = "已触发并自动暂停"
            await db[ALERT_RULES_COLLECTION].update_one({"alert_id": rule["alert_id"]}, {"$set": updates})

        if uid not in settings_cache:
            settings_cache[uid] = await notification_settings_service.get_settings(uid)
        settings = settings_cache[uid]

        if settings.daily_digest:
            await db[ALERT_DEFERRED_COLLECTION].insert_one(
                {"user_id": uid, "kind": "digest", "trigger": trigger_doc, "delivered": False, "created_at": now}
            )
        elif is_in_quiet_hours(settings.quiet_hours, now):
            await db[ALERT_DEFERRED_COLLECTION].insert_one(
                {"user_id": uid, "kind": "quiet", "trigger": trigger_doc, "delivered": False, "created_at": now}
            )
        else:
            pending_by_user.setdefault(uid, []).append(trigger_doc)

    for uid, trgs in pending_by_user.items():
        settings = settings_cache[uid]
        delivered_all.extend(await _deliver_payloads(uid, trgs, merge_push=settings.merge_push))

    delivered_all.extend(await flush_deferred(user_id=user_id, now=now))
    return delivered_all
