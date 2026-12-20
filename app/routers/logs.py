"""
日志管理 API 路由
"""

from datetime import datetime, timedelta
from typing import Optional, List

from fastapi import APIRouter, Depends, Query, HTTPException, BackgroundTasks
from pydantic import BaseModel, Field

from app.services.logging import get_log_service, LogType, LogLevel
from app.services.auth.auth_service import get_current_admin_user
from app.models.user import User

router = APIRouter(prefix="/api/logs", tags=["日志管理"])


# ========== 请求/响应模型 ==========

class LogQueryRequest(BaseModel):
    """日志查询请求"""
    log_type: Optional[str] = Field(None, description="日志类型")
    level: Optional[str] = Field(None, description="日志级别")
    user_id: Optional[str] = Field(None, description="用户ID")
    action: Optional[str] = Field(None, description="动作")
    start_date: Optional[str] = Field(None, description="开始日期 (ISO格式)")
    end_date: Optional[str] = Field(None, description="结束日期 (ISO格式)")
    days: int = Field(7, ge=1, le=365, description="查询最近N天")
    limit: int = Field(100, ge=1, le=1000, description="限制数量")
    offset: int = Field(0, ge=0, description="偏移量")


class LogExportRequest(BaseModel):
    """日志导出请求"""
    format: str = Field("csv", description="导出格式: csv/json/excel")
    days: int = Field(7, ge=1, le=365, description="导出最近N天")
    log_type: Optional[str] = Field(None, description="日志类型")
    user_id: Optional[str] = Field(None, description="用户ID")


class ArchiveRequest(BaseModel):
    """归档请求"""
    log_type: Optional[str] = Field(None, description="指定日志类型归档，空则全部")
    days: int = Field(90, ge=1, description="归档N天前的日志")


class UserAnalysisRequest(BaseModel):
    """用户分析请求"""
    user_id: str = Field(..., description="用户ID")
    days: int = Field(30, ge=1, le=365, description="分析周期天数")


# ========== API 路由 ==========

@router.post("/query", summary="查询日志")
async def query_logs(
    request: LogQueryRequest,
    current_user: User = Depends(get_current_admin_user)
):
    """
    查询日志列表
    
    支持按类型、级别、用户、时间等条件筛选
    """
    service = get_log_service()
    
    # 解析日期
    start_time = None
    end_time = None
    
    if request.start_date:
        start_time = datetime.fromisoformat(request.start_date.replace('Z', '+00:00'))
    if request.end_date:
        end_time = datetime.fromisoformat(request.end_date.replace('Z', '+00:00'))
    
    # 如果没指定日期，使用days参数
    if not start_time and not end_time:
        start_time = datetime.utcnow() - timedelta(days=request.days)
    
    logs = await service.storage.query(
        log_type=request.log_type,
        level=request.level,
        user_id=request.user_id,
        start_time=start_time,
        end_time=end_time,
        limit=request.limit,
        offset=request.offset
    )
    
    total = await service.storage.count(
        log_type=request.log_type,
        level=request.level,
        user_id=request.user_id,
        start_time=start_time,
        end_time=end_time
    )
    
    return {
        "success": True,
        "data": {
            "logs": logs,
            "total": total,
            "limit": request.limit,
            "offset": request.offset
        }
    }


@router.get("/query", summary="查询日志 (GET)")
async def query_logs_get(
    log_type: Optional[str] = Query(None),
    level: Optional[str] = Query(None),
    user_id: Optional[str] = Query(None),
    action: Optional[str] = Query(None),
    days: int = Query(7, ge=1, le=365),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_admin_user)
):
    """GET方式查询日志"""
    request = LogQueryRequest(
        log_type=log_type,
        level=level,
        user_id=user_id,
        action=action,
        days=days,
        limit=limit,
        offset=offset
    )
    return await query_logs(request, current_user)


@router.get("/{log_id}", summary="获取单条日志详情")
async def get_log_detail(
    log_id: str,
    current_user: User = Depends(get_current_admin_user)
):
    """获取单条日志详情"""
    service = get_log_service()
    log = await service.get_log_by_id(log_id)
    
    if not log:
        raise HTTPException(status_code=404, detail="日志不存在")
    
    return {
        "success": True,
        "data": log
    }


@router.post("/export", summary="导出日志")
async def export_logs(
    request: LogExportRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_admin_user)
):
    """
    导出日志为文件
    
    支持 CSV、JSON、Excel 格式
    """
    service = get_log_service()
    
    result = await service.export_logs(
        format=request.format,
        days=request.days,
        log_type=request.log_type,
        user_id=request.user_id
    )
    
    if not result.success:
        raise HTTPException(status_code=500, detail=result.message)
    
    return {
        "success": True,
        "data": {
            "file_path": result.file_path,
            "file_name": result.file_name,
            "file_size_bytes": result.file_size_bytes,
            "record_count": result.record_count,
            "format": result.format,
            "created_at": result.created_at
        }
    }


@router.get("/exports/list", summary="列出导出文件")
async def list_exports(
    current_user: User = Depends(get_current_admin_user)
):
    """列出所有可用的导出文件"""
    service = get_log_service()
    
    exports = []
    exports.extend(service.csv_exporter.list_exports())
    exports.extend(service.json_exporter.list_exports())
    exports.extend(service.excel_exporter.list_exports())
    
    # 去重并排序
    seen = set()
    unique_exports = []
    for exp in sorted(exports, key=lambda x: x["created_at"], reverse=True):
        if exp["filename"] not in seen:
            seen.add(exp["filename"])
            unique_exports.append(exp)
    
    return {
        "success": True,
        "data": unique_exports
    }


# ========== 统计分析 ==========

@router.get("/stats/overview", summary="日志统计概览")
async def get_stats_overview(
    days: int = Query(7, ge=1, le=365),
    current_user: User = Depends(get_current_admin_user)
):
    """获取日志统计概览"""
    service = get_log_service()
    
    # 各类日志数量
    type_counts = {}
    for log_type in LogType:
        count = await service.count_logs(log_type=log_type.value, days=days)
        type_counts[log_type.value] = count
    
    # 级别分布
    level_counts = {}
    for level in LogLevel:
        count = await service.count_logs(level=level.value, days=days)
        level_counts[level.value] = count
    
    # 处理器统计
    processor_stats = service.get_processor_stats()
    
    return {
        "success": True,
        "data": {
            "period_days": days,
            "type_distribution": type_counts,
            "level_distribution": level_counts,
            "processor_stats": processor_stats
        }
    }


@router.post("/analytics/user", summary="用户行为分析")
async def analyze_user(
    request: UserAnalysisRequest,
    current_user: User = Depends(get_current_admin_user)
):
    """
    分析指定用户的行为模式
    
    包括活动统计、偏好分析、异常检测等
    """
    service = get_log_service()
    
    stats = await service.analyze_user_activity(
        user_id=request.user_id,
        days=request.days
    )
    
    return {
        "success": True,
        "data": stats.model_dump()
    }


@router.get("/analytics/user/{user_id}", summary="用户行为分析 (GET)")
async def analyze_user_get(
    user_id: str,
    days: int = Query(30, ge=1, le=365),
    current_user: User = Depends(get_current_admin_user)
):
    """GET方式用户分析"""
    return await analyze_user(
        UserAnalysisRequest(user_id=user_id, days=days),
        current_user
    )


@router.get("/analytics/security", summary="安全分析")
async def analyze_security(
    hours: int = Query(24, ge=1, le=168),
    current_user: User = Depends(get_current_admin_user)
):
    """
    安全分析
    
    检测威胁、攻击模式、异常行为等
    """
    service = get_log_service()
    
    stats = await service.analyze_security(hours=hours)
    
    return {
        "success": True,
        "data": stats.model_dump()
    }


@router.get("/analytics/health", summary="系统健康分析")
async def analyze_health(
    hours: int = Query(24, ge=1, le=168),
    current_user: User = Depends(get_current_admin_user)
):
    """
    系统健康分析
    
    响应时间、错误率、吞吐量等性能指标
    """
    service = get_log_service()
    
    stats = await service.analyze_system_health(hours=hours)
    
    return {
        "success": True,
        "data": stats.model_dump()
    }


@router.get("/analytics/anomalies", summary="异常检测")
async def detect_anomalies(
    user_id: Optional[str] = Query(None),
    hours: int = Query(24, ge=1, le=168),
    current_user: User = Depends(get_current_admin_user)
):
    """
    检测异常行为
    
    基于统计和机器学习检测异常
    """
    service = get_log_service()
    
    anomalies = await service.detect_anomalies(
        user_id=user_id,
        hours=hours
    )
    
    return {
        "success": True,
        "data": {
            "count": len(anomalies),
            "anomalies": anomalies
        }
    }


@router.get("/analytics/active-users", summary="活跃用户统计")
async def get_active_users(
    days: int = Query(7, ge=1, le=30),
    min_actions: int = Query(1, ge=1),
    current_user: User = Depends(get_current_admin_user)
):
    """获取活跃用户列表"""
    service = get_log_service()
    
    users = await service.user_analyzer.get_active_users(
        days=days,
        min_actions=min_actions
    )
    
    return {
        "success": True,
        "data": {
            "total": len(users),
            "users": users
        }
    }


# ========== 归档管理 ==========

@router.post("/archive", summary="归档旧日志")
async def archive_logs(
    request: ArchiveRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_admin_user)
):
    """
    手动触发日志归档
    
    将旧日志归档到冷存储
    """
    service = get_log_service()
    
    if request.log_type:
        result = await service.rotator.rotate(request.log_type) if service.rotator else {}
    else:
        result = await service.archive_old_logs()
    
    return {
        "success": True,
        "data": result
    }


@router.get("/archive/stats", summary="归档统计")
async def get_archive_stats(
    current_user: User = Depends(get_current_admin_user)
):
    """获取归档统计信息"""
    service = get_log_service()
    
    stats = await service.get_archive_stats()
    
    return {
        "success": True,
        "data": stats
    }


# ========== 管理操作 ==========

@router.get("/management/stats", summary="服务统计")
async def get_service_stats(
    current_user: User = Depends(get_current_admin_user)
):
    """获取日志服务内部统计"""
    service = get_log_service()
    
    return {
        "success": True,
        "data": {
            "processor": service.get_processor_stats(),
            "storage": await service.get_storage_stats(),
            "archive": await service.get_archive_stats()
        }
    }


@router.post("/management/cleanup", summary="清理日志")
async def cleanup_logs(
    days: int = Query(365, ge=30, description="删除N天前的日志"),
    log_type: Optional[str] = Query(None, description="指定日志类型"),
    current_user: User = Depends(get_current_admin_user)
):
    """
    清理过期日志
    
    永久删除指定日期之前的日志（谨慎操作）
    """
    service = get_log_service()
    
    before = datetime.utcnow() - timedelta(days=days)
    
    deleted_count = await service.storage.delete(
        log_type=log_type,
        before=before
    )
    
    return {
        "success": True,
        "data": {
            "deleted_count": deleted_count,
            "before": before.isoformat(),
            "log_type": log_type
        }
    }


# ========== 日志类型和级别枚举 ==========

@router.get("/enums/types", summary="获取日志类型")
async def get_log_types():
    """获取支持的日志类型"""
    return {
        "success": True,
        "data": [
            {"value": t.value, "label": t.name}
            for t in LogType
        ]
    }


@router.get("/enums/levels", summary="获取日志级别")
async def get_log_levels():
    """获取支持的日志级别"""
    return {
        "success": True,
        "data": [
            {"value": l.value, "label": l.name}
            for l in LogLevel
        ]
    }
