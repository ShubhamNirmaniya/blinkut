from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from pydantic import HttpUrl, SecretStr

from src.base.config import PaymentSettings
from src.main import create_payment_app

URL = "/api/mock-payments/charges"
AUTH = {"Authorization": "Bearer test-token"}
CHARGE = {"order_id": "o1", "amount_minor": 100, "outcome": "timeout", "delay_seconds": 0}


def settings(**overrides: float) -> PaymentSettings:
    return PaymentSettings(
        webhook_url=HttpUrl("http://receiver.invalid/hook"),
        webhook_secret=SecretStr("test-secret"),
        service_token=SecretStr("test-token"),
        **overrides,  # type: ignore[arg-type]
    )


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_payment_app(settings())) as test_client:
        yield test_client


def test_create_repeat_and_read(client: TestClient) -> None:
    first = client.post(URL, json=CHARGE, headers=AUTH)
    second = client.post(URL, json=CHARGE, headers=AUTH)
    assert (first.status_code, second.status_code) == (202, 200)
    assert first.json()["id"] == second.json()["id"]
    read = client.get(f"{URL}/{first.json()['id']}", headers=AUTH)
    assert read.json()["status"] == "PENDING"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
def test_requires_service_token(client: TestClient, headers: dict[str, str]) -> None:
    assert client.post(URL, json=CHARGE, headers=headers).status_code == 401


@pytest.mark.parametrize(
    "change",
    [
        {"amount_minor": 0},
        {"order_id": ""},
        {"delay_seconds": 601},
        {"currency": "rupees"},
        {"extra": 1},
    ],
)
def test_rejects_invalid_requests(client: TestClient, change: dict[str, object]) -> None:
    response = client.post(URL, json={**CHARGE, **change}, headers=AUTH)
    assert response.status_code == 422
    assert response.json()["error"] == "invalid_request"


def test_conflict_and_not_found(client: TestClient) -> None:
    client.post(URL, json=CHARGE, headers=AUTH)
    assert client.post(URL, json={**CHARGE, "amount_minor": 5}, headers=AUTH).status_code == 409
    assert client.get(f"{URL}/missing", headers=AUTH).status_code == 404


def test_correlation_id_is_echoed(client: TestClient) -> None:
    response = client.post(URL, json=CHARGE, headers={**AUTH, "X-Correlation-ID": "abc"})
    assert response.headers["X-Correlation-ID"] == "abc"


def test_delay_range_is_validated() -> None:
    with pytest.raises(ValueError):
        settings(min_delay_seconds=5, max_delay_seconds=1)
