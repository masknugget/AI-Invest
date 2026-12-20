"""
套件事务式安装与卸载（安装状态机 + 逆向补偿 Saga，兼容单机 MongoDB）

安装顺序：启用免费行情源 → 校验技能 Schema/依赖 → 依赖预检 → 启用套件技能 → 记录安装与 BYOK 引导。
任一步失败即按逆序执行补偿（恢复技能原启停状态、移除本次新建的兜底源、删除安装记录），不留半成品。
卸载套件仅停用套件技能并删除安装记录，保留用户预警、复盘、自选与持仓等个人数据。
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Dict, List

from app.core.database import get_mongo_db
from app.core.v1_response import intent_rejected, not_found
from app.models.bundle import BundleInstallResponse, BundleInstallStep
from app.services.bundles.registry import BUNDLE_MAP, CONNECTORS_COLLECTION, USER_BUNDLES_COLLECTION
from app.services.connectors.constants import CONNECTOR_CATALOG, FREE_FALLBACK_TYPE
from app.services.skills.registry import USER_SKILLS_COLLECTION, _SKILL_MAP
from app.utils.timezone import now_tz

logger = logging.getLogger(__name__)


async def install_bundle(user_id: str, bundle_id: str) -> BundleInstallResponse:
    spec = BUNDLE_MAP.get(bundle_id)
    if spec is None:
        raise not_found(f"套件 {bundle_id} 不存在")

    db = get_mongo_db()
    steps: List[BundleInstallStep] = []
    compensations: List[Callable[[], Awaitable[None]]] = []

    async def _rollback(failed_step: str, reason: str) -> None:
        steps.append(BundleInstallStep(step=failed_step, status="failed", detail=reason))
        for undo in reversed(compensations):
            try:
                await undo()
            except Exception as exc:
                logger.warning("套件回滚补偿执行失败: %s", exc)
        steps.append(BundleInstallStep(step="逆向补偿回滚", status="rolled_back", detail="已恢复安装前状态，不留半成品"))
        raise intent_rejected(f"套件「{spec['name']}」安装失败，已全部回滚：{reason}")

    # Step 1: 启用免费行情源
    existing_free = await db[CONNECTORS_COLLECTION].find_one({"user_id": user_id, "type": FREE_FALLBACK_TYPE})
    if existing_free is None:
        now = now_tz()
        await db[CONNECTORS_COLLECTION].insert_one(
            {
                "user_id": user_id,
                "type": FREE_FALLBACK_TYPE,
                "name": CONNECTOR_CATALOG[FREE_FALLBACK_TYPE]["name"],
                "byok": False,
                "status": "兜底",
                "latency": CONNECTOR_CATALOG[FREE_FALLBACK_TYPE]["latency"],
                "coverage": CONNECTOR_CATALOG[FREE_FALLBACK_TYPE]["coverage"],
                "route_priority": CONNECTOR_CATALOG[FREE_FALLBACK_TYPE]["route_priority"],
                "created_at": now,
                "updated_at": now,
            }
        )

        async def _undo_free() -> None:
            await db[CONNECTORS_COLLECTION].delete_one({"user_id": user_id, "type": FREE_FALLBACK_TYPE})

        compensations.append(_undo_free)
        steps.append(BundleInstallStep(step="启用免费行情源", status="ok", detail="ashare-mcp 免费源已就绪"))
    else:
        steps.append(BundleInstallStep(step="启用免费行情源", status="skipped", detail="免费行情源已存在"))

    # Step 2: 校验技能 Schema / 依赖 / 能力声明
    try:
        for sid in spec["skills"]:
            skill = _SKILL_MAP.get(sid)
            if not skill or not skill.get("name") or not isinstance(skill.get("depends_on"), list):
                raise ValueError(f"技能 {sid} Schema 校验失败")
            for dep in skill["depends_on"]:
                if dep not in CONNECTOR_CATALOG:
                    raise ValueError(f"技能 {sid} 声明了未知连接器依赖 {dep}")
    except Exception as exc:
        await _rollback("校验技能 Schema 与依赖", str(exc))

    steps.append(BundleInstallStep(step="校验技能 Schema 与依赖", status="ok", detail=f"{len(spec['skills'])} 个技能校验通过"))

    # Step 3: 依赖预检（缺失 BYOK 生成配置引导，不阻塞免费源可用能力）
    active_conns = {
        d["type"]
        for d in await db[CONNECTORS_COLLECTION].find({"user_id": user_id}).to_list(length=50)
        if d.get("status") in {"已连接", "已启用", "兜底"}
    }
    missing_byok = [c for c in spec["connectors"] if c != FREE_FALLBACK_TYPE and c not in active_conns]
    precheck_detail = (
        f"待配置 BYOK：{', '.join(CONNECTOR_CATALOG[c]['name'] for c in missing_byok)}（免费源兜底可用）"
        if missing_byok
        else "全部依赖连接器已就绪"
    )
    steps.append(BundleInstallStep(step="依赖预检", status="ok", detail=precheck_detail))

    # Step 4: 逐个启用套件技能（记录原状态用于补偿/卸载恢复）
    previous_states: Dict[str, Any] = {}
    try:
        for sid in spec["skills"]:
            prev = await db[USER_SKILLS_COLLECTION].find_one({"user_id": user_id, "skill_id": sid})
            previous_states[sid] = None if prev is None else bool(prev.get("enabled", True))
            await db[USER_SKILLS_COLLECTION].update_one(
                {"user_id": user_id, "skill_id": sid},
                {
                    "$set": {"enabled": True, "updated_at": now_tz()},
                    "$setOnInsert": {"created_at": now_tz()},
                },
                upsert=True,
            )
    except Exception as exc:
        await _rollback("启用套件技能", str(exc))

    async def _restore_skills() -> None:
        for sid, prev_enabled in previous_states.items():
            if prev_enabled is None:
                await db[USER_SKILLS_COLLECTION].delete_one({"user_id": user_id, "skill_id": sid})
            else:
                await db[USER_SKILLS_COLLECTION].update_one(
                    {"user_id": user_id, "skill_id": sid},
                    {"$set": {"enabled": prev_enabled, "updated_at": now_tz()}},
                    upsert=True,
                )

    compensations.append(_restore_skills)
    steps.append(BundleInstallStep(step="启用套件技能", status="ok", detail=f"已启用 {len(spec['skills'])} 个技能"))

    # Step 5: 写入安装记录与 BYOK 引导标记
    try:
        await db[USER_BUNDLES_COLLECTION].update_one(
            {"user_id": user_id, "bundle_id": bundle_id},
            {
                "$set": {
                    "previous_states": previous_states,
                    "missing_byok": missing_byok,
                    "updated_at": now_tz(),
                },
                "$setOnInsert": {"installed_at": now_tz()},
            },
            upsert=True,
        )
    except Exception as exc:
        await _rollback("记录套件安装", str(exc))

    steps.append(
        BundleInstallStep(
            step="生成 BYOK 配置引导" if missing_byok else "完成安装",
            status="ok",
            detail=precheck_detail,
        )
    )
    return BundleInstallResponse(success=True, steps=steps)


async def uninstall_bundle(user_id: str, bundle_id: str) -> None:
    """卸载套件：恢复/停用套件技能，保留用户预警、复盘、自选、持仓等个人数据"""
    spec = BUNDLE_MAP.get(bundle_id)
    if spec is None:
        raise not_found(f"套件 {bundle_id} 不存在")

    db = get_mongo_db()
    doc = await db[USER_BUNDLES_COLLECTION].find_one({"user_id": user_id, "bundle_id": bundle_id})
    if doc is None:
        raise not_found("套件未安装")

    other_installed = await db[USER_BUNDLES_COLLECTION].find(
        {"user_id": user_id, "bundle_id": {"$ne": bundle_id}}
    ).to_list(length=50)
    still_needed = set()
    for other in other_installed:
        other_spec = BUNDLE_MAP.get(other["bundle_id"])
        if other_spec:
            still_needed.update(other_spec["skills"])

    previous_states = doc.get("previous_states") or {}
    for sid in spec["skills"]:
        if sid in still_needed:
            continue
        prev = previous_states.get(sid)
        if prev is None:
            # 安装前未显式配置过 -> 恢复为停用，避免卸载后仍后台运行
            await db[USER_SKILLS_COLLECTION].update_one(
                {"user_id": user_id, "skill_id": sid},
                {"$set": {"enabled": False, "updated_at": now_tz()}},
                upsert=True,
            )
        else:
            await db[USER_SKILLS_COLLECTION].update_one(
                {"user_id": user_id, "skill_id": sid},
                {"$set": {"enabled": bool(prev), "updated_at": now_tz()}},
                upsert=True,
            )

    await db[USER_BUNDLES_COLLECTION].delete_one({"user_id": user_id, "bundle_id": bundle_id})
