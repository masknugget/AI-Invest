"""
分析任务与配置路由（/api/v1/analysis*）

Phase 1 提供 /analysis/config 读写；Phase 3 提供 /analysis/tasks 任务队列与配额控制。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.models.analysis_config import AnalysisConfig
from app.models.analysis_task import (
    AnalysisTaskCancelResponse,
    AnalysisTaskCreateRequest,
    AnalysisTaskListResponse,
    AnalysisTaskResponse,
    TaskStatus,
)
from app.routers.auth_db import get_current_user
from app.services.analysis.config_service import analysis_config_service
from app.services.analysis.task_orchestrator import cancel_task, create_task, get_task, list_tasks

router = APIRouter()


@router.get("/analysis/config", response_model=AnalysisConfig, summary="读取分析配置")
async def get_analysis_config(user: dict = Depends(get_current_user)) -> AnalysisConfig:
    return await analysis_config_service.get_config(user["id"])


@router.put("/analysis/config", response_model=AnalysisConfig, summary="修改分析配置")
async def save_analysis_config(
    payload: AnalysisConfig,
    user: dict = Depends(get_current_user),
) -> AnalysisConfig:
    return await analysis_config_service.save_config(user["id"], payload)


@router.post("/analysis/tasks", response_model=AnalysisTaskResponse, status_code=202, summary="创建分析任务（10 只/天配额）")
async def create_analysis_task(
    payload: AnalysisTaskCreateRequest,
    user: dict = Depends(get_current_user),
) -> AnalysisTaskResponse:
    return await create_task(user["id"], payload)


@router.get("/analysis/tasks", response_model=AnalysisTaskListResponse, summary="任务列表（轮询兜底）")
async def list_analysis_tasks(
    code: Optional[str] = Query(default=None, description="按股票代码过滤"),
    status: Optional[TaskStatus] = Query(default=None, description="按状态过滤"),
    user: dict = Depends(get_current_user),
) -> AnalysisTaskListResponse:
    return await list_tasks(user["id"], code=code, status=status)


@router.get("/analysis/tasks/{taskId}", response_model=AnalysisTaskResponse, summary="任务详情（含进度与 ETA）")
async def get_analysis_task(
    taskId: str,
    user: dict = Depends(get_current_user),
) -> AnalysisTaskResponse:
    return await get_task(user["id"], taskId)


@router.post("/analysis/tasks/{taskId}", response_model=AnalysisTaskCancelResponse, summary="取消排队中的任务")
async def cancel_analysis_task(
    taskId: str,
    user: dict = Depends(get_current_user),
) -> AnalysisTaskCancelResponse:
    return await cancel_task(user["id"], taskId)
