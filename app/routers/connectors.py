"""
连接器管理路由（/api/v1/connectors*）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from app.models.connector import (
    ConnectorCreateRequest,
    ConnectorListResponse,
    ConnectorQualityResponse,
    ConnectorResponse,
    ConnectorRoutingResponse,
    ConnectorTestRequest,
    ConnectorTestResponse,
)
from app.routers.auth_db import get_current_user
from app.services.connectors.service import connector_service

router = APIRouter()


@router.get("/connectors", response_model=ConnectorListResponse, summary="连接器列表")
async def list_connectors(user: dict = Depends(get_current_user)) -> ConnectorListResponse:
    return await connector_service.list_connectors(user["id"])


@router.post("/connectors", response_model=ConnectorResponse, status_code=201, summary="添加连接器（BYOK）")
async def create_connector(
    payload: ConnectorCreateRequest,
    user: dict = Depends(get_current_user),
) -> ConnectorResponse:
    return await connector_service.create_connector(user["id"], payload)


@router.post("/connectors/test", response_model=ConnectorTestResponse, summary="连接测试")
async def test_connector(
    payload: ConnectorTestRequest,
    user: dict = Depends(get_current_user),
) -> ConnectorTestResponse:
    return await connector_service.test_connector(user["id"], payload.connector_id)


@router.get("/connectors/quality", response_model=ConnectorQualityResponse, summary="今日数据质量")
async def get_connector_quality(user: dict = Depends(get_current_user)) -> ConnectorQualityResponse:
    return await connector_service.get_quality(user["id"])


@router.get("/connectors/routing", response_model=ConnectorRoutingResponse, summary="数据源路由优先级")
async def get_connector_routing(user: dict = Depends(get_current_user)) -> ConnectorRoutingResponse:
    return await connector_service.get_routing(user["id"])


@router.delete("/connectors/{connectorId}", status_code=204, summary="撤销授权")
async def delete_connector(
    connectorId: str,
    user: dict = Depends(get_current_user),
) -> Response:
    await connector_service.delete_connector(user["id"], connectorId)
    return Response(status_code=204)
