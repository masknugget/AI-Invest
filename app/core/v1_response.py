"""
/api/v1 接口统一错误响应与异常定义

契约约定：
- 成功响应直接返回业务 Schema，不包裹 success/data/message。
- 错误响应统一为 {"code", "message", "guide", "trace_id"}。
- 仅对 /api/v1 路径生效；非 /api/v1 路径保持 FastAPI 原有默认错误格式，确保旧接口行为不变。
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

V1_PREFIX = "/api/v1"

# 契约定义的标准错误码
DATA_UNAVAILABLE = "DATA_UNAVAILABLE"
QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
INTENT_REJECTED = "INTENT_REJECTED"
VALIDATION_ERROR = "VALIDATION_ERROR"
UNAUTHORIZED = "UNAUTHORIZED"
FORBIDDEN = "FORBIDDEN"
NOT_FOUND = "NOT_FOUND"
CONFLICT = "CONFLICT"
INTERNAL_SERVER_ERROR = "INTERNAL_SERVER_ERROR"


class V1Error(Exception):
    """/api/v1 业务异常"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        guide: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.guide = guide


def data_unavailable(
    message: str = "行情或财务数据不可用，取不到数据时不回答。请前往「技能中心 · 连接器」检查连接器配置。",
    guide: Optional[str] = "connector_setup",
) -> V1Error:
    """424：数据不可用（连接器未配置 / 额度不足 / 数据缺失）"""
    return V1Error(status_code=424, code=DATA_UNAVAILABLE, message=message, guide=guide)


def quota_exceeded(
    message: str = "批量分析最多 10 只/天，今日额度已用完。请明日再试。",
    guide: Optional[str] = None,
) -> V1Error:
    """429：超出配额"""
    return V1Error(status_code=429, code=QUOTA_EXCEEDED, message=message, guide=guide)


def intent_rejected(
    message: str = "输入命中禁区或无法解析为有效条件，请调整为事实查询或条件式描述。",
    guide: Optional[str] = None,
) -> V1Error:
    """422：意图被拒绝（命中禁区或无法解析）"""
    return V1Error(status_code=422, code=INTENT_REJECTED, message=message, guide=guide)


def not_found(message: str = "资源不存在", guide: Optional[str] = None) -> V1Error:
    """404：资源不存在"""
    return V1Error(status_code=404, code=NOT_FOUND, message=message, guide=guide)


def bad_request(message: str, guide: Optional[str] = None) -> V1Error:
    """400：请求参数或业务状态不合法"""
    return V1Error(status_code=400, code=VALIDATION_ERROR, message=message, guide=guide)


def _get_trace_id(request: Request) -> Optional[str]:
    """从请求上下文获取 trace_id（兼容 request_id）"""
    return getattr(request.state, "trace_id", None) or getattr(request.state, "request_id", None)


def _is_v1_request(request: Request) -> bool:
    return request.url.path.startswith(V1_PREFIX)


def _build_error_content(request: Request, code: str, message: str, guide: Optional[str]) -> dict:
    return {
        "code": code,
        "message": message,
        "guide": guide,
        "trace_id": _get_trace_id(request),
    }


async def v1_error_handler(request: Request, exc: V1Error) -> JSONResponse:
    """处理 V1Error 业务异常"""
    return JSONResponse(
        status_code=exc.status_code,
        content=_build_error_content(request, exc.code, exc.message, exc.guide),
    )


async def v1_http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """
    处理 HTTPException（如鉴权失败 401、路由不存在 404）。
    /api/v1 路径返回契约错误格式；其他路径保持 FastAPI 默认 {"detail": ...} 格式。
    """
    if not _is_v1_request(request):
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=getattr(exc, "headers", None),
        )

    status_to_code = {
        400: VALIDATION_ERROR,
        401: UNAUTHORIZED,
        403: FORBIDDEN,
        404: NOT_FOUND,
        409: CONFLICT,
        422: INTENT_REJECTED,
        424: DATA_UNAVAILABLE,
        429: QUOTA_EXCEEDED,
    }
    code = status_to_code.get(exc.status_code, INTERNAL_SERVER_ERROR)
    detail = exc.detail
    if isinstance(detail, dict):
        message = str(detail.get("message") or detail.get("detail") or detail)
        guide = detail.get("guide")
        code = str(detail.get("code") or code)
    else:
        message = str(detail)
        guide = "connector_setup" if exc.status_code == 424 else None

    return JSONResponse(
        status_code=exc.status_code,
        content=_build_error_content(request, code, message, guide),
        headers=getattr(exc, "headers", None),
    )


async def v1_request_validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """
    处理请求参数校验异常（422）。
    /api/v1 路径返回契约错误格式；其他路径保持 FastAPI 默认格式。
    """
    if not _is_v1_request(request):
        return JSONResponse(status_code=422, content={"detail": exc.errors()})

    errors = exc.errors()
    first = errors[0] if errors else {}
    loc = ".".join(str(part) for part in first.get("loc", []) if part != "body")
    msg = first.get("msg", "请求参数校验失败")
    message = f"参数 {loc} 校验失败：{msg}" if loc else msg

    return JSONResponse(
        status_code=422,
        content=_build_error_content(request, INTENT_REJECTED, message, None),
    )
