"""One error shape for every API, and the correlation id middleware."""

import logging
import math
from collections.abc import Mapping
from uuid import uuid4

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.base.logging import CORRELATION_HEADER, correlation_id

logger = logging.getLogger(__name__)

MAX_CORRELATION_ID_LENGTH = 64


class ErrorResponse(BaseModel):
    error: str
    message: str


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers


ErrorMap = Mapping[type[Exception], tuple[int, str, str]]


def error_response(
    status_code: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    body = ErrorResponse(error=code, message=message)
    return JSONResponse(body.model_dump(), status_code=status_code, headers=headers)


class CorrelationMiddleware:
    """Plain ASGI middleware: sets the correlation id and turns crashes into ErrorResponse."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        incoming = Headers(scope=scope).get(CORRELATION_HEADER, "")
        value = incoming[:MAX_CORRELATION_ID_LENGTH] or uuid4().hex
        started = False

        async def send_with_id(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                MutableHeaders(scope=message)[CORRELATION_HEADER] = value
            await send(message)

        token = correlation_id.set(value)
        try:
            await self._app(scope, receive, send_with_id)
        except Exception:
            logger.exception("unhandled error")
            if started:
                raise
            crashed = error_response(
                status.HTTP_500_INTERNAL_SERVER_ERROR, "internal_error", "Unexpected error"
            )
            await crashed(scope, receive, send_with_id)
        finally:
            correlation_id.reset(token)


def install_error_handling(app: FastAPI, domain_errors: ErrorMap) -> None:
    """Attach the middleware and map framework and domain errors to ErrorResponse."""

    async def on_api_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ApiError)
        return error_response(exc.status_code, exc.code, exc.message, exc.headers)

    async def on_validation_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)
        details = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}" for item in exc.errors()
        )
        return error_response(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_request", details)

    async def on_http_error(_: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, HTTPException)
        return error_response(exc.status_code, "request_rejected", str(exc.detail), exc.headers)

    async def on_domain_error(_: Request, exc: Exception) -> JSONResponse:
        return error_response(*domain_errors[type(exc)])

    app.add_middleware(CorrelationMiddleware)
    app.add_exception_handler(ApiError, on_api_error)
    app.add_exception_handler(RequestValidationError, on_validation_error)
    app.add_exception_handler(HTTPException, on_http_error)
    for error_type in domain_errors:
        app.add_exception_handler(error_type, on_domain_error)


def busy(retry_after_seconds: float) -> ApiError:
    """The one answer for shed, rate limited and queued requests."""
    seconds = max(1, math.ceil(retry_after_seconds))
    return ApiError(
        status.HTTP_429_TOO_MANY_REQUESTS,
        "busy",
        "Too busy right now; try again shortly",
        {"Retry-After": str(seconds)},
    )
