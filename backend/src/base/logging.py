"""Structured JSON logging with a correlation ID and secret redaction."""

import json
import logging
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime

CORRELATION_HEADER = "X-Correlation-ID"
correlation_id: ContextVar[str] = ContextVar("correlation_id", default="-")


@contextmanager
def correlated(value: str) -> Iterator[None]:
    """Log, and call other services, under `value` until the block ends."""
    token = correlation_id.set(value)
    try:
        yield
    finally:
        correlation_id.reset(token)


REDACTED = "[redacted]"
_SENSITIVE_KEYS = ("secret", "token", "password", "authorization", "signature", "database_url")
_SENSITIVE_TEXT = re.compile(
    r"(Bearer\s+)\S+|\beyJ[\w-]+\.[\w-]+\.[\w-]+|\bwhsec_\w+|(://[^:/\s]+:)[^@\s]+(?=@)"
)


def _scrub(text: str) -> str:
    return _SENSITIVE_TEXT.sub(lambda m: (m.group(1) or m.group(2) or "") + REDACTED, text)


def redact(key: str, value: object) -> object:
    if any(marker in key.lower() for marker in _SENSITIVE_KEYS):
        return REDACTED
    return _scrub(value) if isinstance(value, str) else value


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str = "-") -> None:
        super().__init__()
        self._service = service

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self._service,
            "logger": record.name,
            "message": _scrub(record.getMessage()),
            "correlation_id": correlation_id.get(),
        }
        fields: dict[str, object] = getattr(record, "fields", {})
        entry.update({key: redact(key, value) for key, value in fields.items()})
        if record.exc_info:
            entry["exception"] = _scrub(self.formatException(record.exc_info))
        return json.dumps(entry, default=str)


def configure_logging(service: str = "-", level: str | None = None) -> None:
    """JSON lines for our own and the server's logs, at `level` or LOG_LEVEL."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(service))
    chosen = (level or os.getenv("LOG_LEVEL") or "INFO").upper()
    for name, threshold in (("src", chosen), ("uvicorn", "INFO"), ("uvicorn.error", "INFO")):
        logger = logging.getLogger(name)
        logger.handlers = [handler]
        logger.setLevel(threshold)
        logger.propagate = False
