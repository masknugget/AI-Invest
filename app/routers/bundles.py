"""
场景套件路由（/api/v1/bundles*）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from app.models.bundle import BundleInstallResponse, BundleListResponse
from app.routers.auth_db import get_current_user
from app.services.bundles.installer import install_bundle, uninstall_bundle
from app.services.bundles.registry import list_bundles

router = APIRouter()


@router.get("/bundles", response_model=BundleListResponse, summary="套件列表")
async def get_bundles(user: dict = Depends(get_current_user)) -> BundleListResponse:
    return await list_bundles(user["id"])


@router.post("/bundles/{bundleId}/install", response_model=BundleInstallResponse, summary="一键安装套件（失败整体回滚）")
async def install_bundle_endpoint(
    bundleId: str,
    user: dict = Depends(get_current_user),
) -> BundleInstallResponse:
    return await install_bundle(user["id"], bundleId)


@router.delete("/bundles/{bundleId}", status_code=204, summary="卸载套件（保留个人数据）")
async def uninstall_bundle_endpoint(
    bundleId: str,
    user: dict = Depends(get_current_user),
) -> Response:
    await uninstall_bundle(user["id"], bundleId)
    return Response(status_code=204)
