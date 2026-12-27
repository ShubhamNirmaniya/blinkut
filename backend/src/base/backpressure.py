"""Refuses work a process cannot take, early and with a retry delay."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.types import ASGIApp, Receive, Scope, Send

from src.base.errors import ApiError, busy, error_response

# Health checks, saga steps and payment notifications finish work already accepted.
EXEMPT_PREFIXES = ("/healthz", "/internal/", "/api/payments/webhook", "/api/eval/")


def _refusal(error: ApiError) -> JSONResponse:
    return error_response(error.status_code, error.code, error.message, error.headers)


class InFlightCap:
    def __init__(self, app: ASGIApp, limit: int, retry_after_seconds: int) -> None:
        self._app = app
        self._limit = limit
        self._retry_after = retry_after_seconds
        self._in_flight = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith(EXEMPT_PREFIXES):
            await self._app(scope, receive, send)
            return
        if self._in_flight >= self._limit:
            await _refusal(busy(self._retry_after))(scope, receive, send)
            return
        self._in_flight += 1
        try:
            await self._app(scope, receive, send)
        finally:
            self._in_flight -= 1


def install_backpressure(app: FastAPI, max_in_flight: int, retry_after_seconds: int) -> None:
    """Cap requests in progress, and answer busy when no database connection comes free."""

    async def on_pool_timeout(_: Request, __: Exception) -> JSONResponse:
        return _refusal(busy(retry_after_seconds))

    app.add_exception_handler(PoolTimeoutError, on_pool_timeout)
    app.add_middleware(InFlightCap, limit=max_in_flight, retry_after_seconds=retry_after_seconds)
