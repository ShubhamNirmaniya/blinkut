from datetime import UTC, datetime

import httpx
import pytest

from src.base.clients import HttpInventoryClient, HttpPaymentClient
from src.base.logging import correlated
from src.models.order import DependencyUnavailableError, StepRefusedError


def client(*statuses: int) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(statuses[min(len(seen), len(statuses)) - 1], json={"qty": 3})

    transport = httpx.MockTransport(answer)
    return httpx.AsyncClient(transport=transport, base_url="http://other"), seen


async def test_sends_the_service_token_and_correlation_id() -> None:
    http, seen = client(200)
    with correlated("corr-9"):
        qty = await HttpInventoryClient(http, "tok").hold("rsv_1", "u1", datetime.now(UTC))
    assert qty == 3
    assert seen[0].url.path == "/internal/reservations/rsv_1/hold"
    assert seen[0].headers["Authorization"] == "Bearer tok"
    assert seen[0].headers["X-Correlation-ID"] == "corr-9"


@pytest.mark.parametrize("status", [404, 409, 422])
async def test_a_refusal_is_not_retried(status: int) -> None:
    http, seen = client(status)
    with pytest.raises(StepRefusedError):
        await HttpInventoryClient(http, "tok").confirm("rsv_1", "u1")
    assert len(seen) == 1


async def test_retries_once_then_succeeds() -> None:
    http, seen = client(503, 202)
    await HttpPaymentClient(http, "tok").create_charge("ord_1", 100)
    assert len(seen) == 2


@pytest.mark.parametrize("status", [401, 429, 500])
async def test_gives_up_as_unavailable(status: int) -> None:
    http, seen = client(status)
    with pytest.raises(DependencyUnavailableError):
        await HttpInventoryClient(http, "tok").release("rsv_1", "u1")
    assert len(seen) == 2
