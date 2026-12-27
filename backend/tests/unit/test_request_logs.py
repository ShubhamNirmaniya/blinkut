import logging
from collections.abc import Iterator

import httpx
import pytest
from fastapi import FastAPI

from src.base.errors import ApiError, install_error_handling
from src.base.logging import configure_logging


class Captured(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []
        self.ids: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        from src.base.logging import correlation_id

        self.records.append(record)
        self.ids.append(correlation_id.get())


@pytest.fixture
def logs() -> Iterator[Captured]:
    configure_logging("test", "INFO")
    handler = Captured()
    logging.getLogger("src").addHandler(handler)
    yield handler
    logging.getLogger("src").removeHandler(handler)


def app() -> FastAPI:
    api = FastAPI()
    install_error_handling(api, {})

    @api.get("/healthz")
    async def healthz() -> None:
        return None

    @api.get("/ok")
    async def ok() -> None:
        return None

    @api.get("/refused/{status}")
    async def refused(status: int) -> None:
        raise ApiError(status, "some_code", "no")

    @api.get("/broken")
    async def broken() -> None:
        raise RuntimeError("boom")

    return api


async def get(path: str, correlation: str = "abc") -> httpx.Response:
    transport = httpx.ASGITransport(app=app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path, headers={"X-Correlation-ID": correlation})


def requests_logged(logs: Captured) -> list[tuple[str, dict[str, object]]]:
    return [
        (record.levelname, record.__dict__["fields"])
        for record in logs.records
        if record.getMessage() == "request"
    ]


async def test_a_request_is_logged_once_with_its_outcome_and_id(logs: Captured) -> None:
    await get("/ok", "trace-1")

    [(level, fields)] = requests_logged(logs)
    assert level == "INFO"
    assert (fields["method"], fields["path"], fields["status"]) == ("GET", "/ok", 200)
    assert isinstance(fields["duration_ms"], float)
    assert logs.ids == ["trace-1"]


@pytest.mark.parametrize(
    ("path", "level"),
    [
        ("/refused/409", "INFO"),
        ("/refused/429", "INFO"),
        ("/refused/401", "WARNING"),
        ("/broken", "ERROR"),
    ],
)
async def test_the_level_follows_the_outcome(logs: Captured, path: str, level: str) -> None:
    await get(path)

    [(logged, fields)] = requests_logged(logs)
    assert logged == level
    assert fields["error"] == ("internal_error" if path == "/broken" else "some_code")


async def test_health_checks_stay_out_of_the_normal_log(logs: Captured) -> None:
    await get("/healthz")

    assert requests_logged(logs) == []


def test_the_level_is_configurable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    configure_logging("test")

    assert not logging.getLogger("src").isEnabledFor(logging.INFO)
