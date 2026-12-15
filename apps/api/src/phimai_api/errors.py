"""Structured error responses: stable code + request ID, never internal detail or secrets."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from phimai.core.contracts import ErrorBody, ErrorResponse
from phimai.core.errors import ErrorCode, PhimAIError, RetryableError

logger = logging.getLogger("phimai_api.errors")

_HTTP_CODES = {
    401: ErrorCode.UNAUTHENTICATED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    409: ErrorCode.CONFLICT,
    429: ErrorCode.RATE_LIMITED,
}
_HTTP_MESSAGES = {
    ErrorCode.UNAUTHENTICATED: "Authentication required.",
    ErrorCode.FORBIDDEN: "Forbidden.",
    ErrorCode.NOT_FOUND: "Resource not found.",
    ErrorCode.METHOD_NOT_ALLOWED: "Method not allowed.",
    ErrorCode.CONFLICT: "Request conflicts with current state.",
    ErrorCode.RATE_LIMITED: "Too many requests.",
    ErrorCode.INTERNAL: "Internal error.",
}


def error_response(request: Request, status: int, code: ErrorCode, message: str) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorBody(
            code=code, message=message, request_id=getattr(request.state, "request_id", None)
        )
    )
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"))


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(PhimAIError)
    async def _domain(request: Request, exc: PhimAIError) -> JSONResponse:
        if exc.http_status >= 500:
            logger.error("domain error", extra={"fields": {"code": exc.code, "detail": exc.detail}})
        elif exc.http_status in {401, 403}:
            # Reason stays server-side (never the token); the client sees only the stable code.
            logger.info("access denied", extra={"fields": {"code": exc.code, "detail": exc.detail}})
        response = error_response(request, exc.http_status, exc.code, exc.safe_message)
        if exc.http_status == 401:
            response.headers["WWW-Authenticate"] = "Bearer"
        if isinstance(exc, RetryableError):
            response.headers["Retry-After"] = str(exc.retry_after_seconds)
        return response

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Field locations only; submitted values are never echoed back.
        locations = sorted({".".join(str(p) for p in err.get("loc", ())) for err in exc.errors()})
        message = "Invalid request: " + ", ".join(locations)[:400]
        return error_response(request, 422, ErrorCode.VALIDATION, message)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code, ErrorCode.INTERNAL)
        response = error_response(request, exc.status_code, code, _HTTP_MESSAGES[code])
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error", exc_info=exc)
        return error_response(request, 500, ErrorCode.INTERNAL, _HTTP_MESSAGES[ErrorCode.INTERNAL])
