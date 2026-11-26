"""把业务错误接进 FastAPI。

错误定义在 `wenmo.core.errors`（框架无关），这里只做 HTTP 序列化，
这样服务层无需依赖 FastAPI。

**任何**异常都收敛成 `{"code", "message", "context"}`：前端只认 `code`，
不会因为某个 500 返回的是 HTML 或裸文本而崩掉；同时不把 traceback 泄漏给客户端。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from wenmo.core.errors import ApiError, ErrorResponse, not_found, stale_revision, volume_not_found

logger = logging.getLogger(__name__)

CODE_BY_STATUS = {
    400: "BAD_REQUEST",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "INVALID_REQUEST",
}


def register_error_handlers(app: FastAPI) -> None:
    """挂 `ApiError` 处理器：响应体固定为 `{"code", "message", "context"}`。"""

    @app.exception_handler(ApiError)
    async def _api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
        payload = ErrorResponse(code=exc.code, message=exc.message, context=exc.context)
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        payload = ErrorResponse(
            code="INVALID_REQUEST",
            message="请求参数不合法",
            context={"errors": _jsonable(exc.errors())},
        )
        return JSONResponse(status_code=422, content=payload.model_dump())

    @app.exception_handler(StarletteHTTPException)
    async def _http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = CODE_BY_STATUS.get(exc.status_code, "HTTP_ERROR")
        payload = ErrorResponse(code=code, message=str(exc.detail), context={"path": request.url.path})
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump())

    @app.exception_handler(Exception)
    async def _unhandled_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("未预期错误：%s %s", request.method, request.url.path)
        payload = ErrorResponse(
            code="INTERNAL_ERROR",
            message="服务内部错误（详情已写入服务端日志）",
            context={"path": request.url.path},
        )
        return JSONResponse(status_code=500, content=payload.model_dump())


def _jsonable(errors: Sequence[Mapping[str, Any]]) -> list[dict[str, object]]:
    """`RequestValidationError.errors()` 里可能有不可 JSON 序列化的 `ctx`。"""
    cleaned: list[dict[str, object]] = []
    for error in errors:
        cleaned.append({key: str(value) for key, value in error.items() if key != "ctx"})
    return cleaned


__all__ = ["not_found", "register_error_handlers", "stale_revision", "volume_not_found"]
