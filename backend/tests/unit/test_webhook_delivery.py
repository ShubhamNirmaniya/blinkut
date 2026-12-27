import asyncio
import json
import random
from collections.abc import Mapping

import httpx
import pytest

from src.base import signing
from src.base.http import HttpxWebhookSender
from src.dals.payment.memory import InMemoryChargeRepository
from src.jobs.webhook_delivery import DeliveryOptions, WebhookDeliveryJob
from src.models.payment import Charge, ChargeStatus, Outcome

SECRET = "test-secret"
NOW = 1_700_000_000


class FakeSender:
    def __init__(self, results: list[bool]) -> None:
        self.results = results
        self.sent: list[tuple[bytes, Mapping[str, str]]] = []

    async def send(self, url: str, body: bytes, headers: Mapping[str, str]) -> bool:
        self.sent.append((body, headers))
        return self.results.pop(0) if self.results else True


def run_delivery(
    outcome: Outcome, results: list[bool], duplicate_rate: float = 0
) -> tuple[Charge, FakeSender, list[float]]:
    sender = FakeSender(results)
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    async def run() -> Charge:
        charges = InMemoryChargeRepository()
        charge = await charges.add_if_absent(
            Charge(order_id="o1", amount_minor=100, currency="INR")
        )
        job = WebhookDeliveryJob(
            charges,
            sender,
            DeliveryOptions("http://receiver", SECRET, 3, 1.0, duplicate_rate),
            random.Random(1),
            clock=lambda: NOW,
            sleep=fake_sleep,
        )
        await job.deliver(charge, outcome, 5)
        stored = await charges.get(charge.id)
        assert stored is not None
        return stored

    return asyncio.run(run()), sender, sleeps


@pytest.mark.parametrize(
    ("outcome", "status"),
    [(Outcome.SUCCESS, ChargeStatus.SUCCEEDED), (Outcome.FAILURE, ChargeStatus.FAILED)],
)
def test_sends_signed_event(outcome: Outcome, status: ChargeStatus) -> None:
    charge, sender, _ = run_delivery(outcome, [True])
    body, headers = sender.sent[0]
    assert signing.verify(SECRET, headers[signing.SIGNATURE_HEADER], body, NOW)
    assert json.loads(body)["status"] == status == charge.status
    assert charge.delivered


def test_timeout_sends_nothing() -> None:
    charge, sender, _ = run_delivery(Outcome.TIMEOUT, [])
    assert sender.sent == []
    assert charge.status is ChargeStatus.PENDING


def test_retries_with_backoff_keeping_the_event_id() -> None:
    charge, sender, sleeps = run_delivery(Outcome.SUCCESS, [False, False, True])
    assert charge.delivery_attempts == 3
    assert sleeps == [5, 1.0, 2.0]
    assert len({body for body, _ in sender.sent}) == 1


def test_gives_up_after_max_attempts() -> None:
    charge, sender, _ = run_delivery(Outcome.SUCCESS, [False] * 3, duplicate_rate=1)
    assert len(sender.sent) == 3
    assert not charge.delivered


def test_duplicate_delivery() -> None:
    _, sender, _ = run_delivery(Outcome.SUCCESS, [True], duplicate_rate=1)
    assert len(sender.sent) == 2
    assert sender.sent[0][0] == sender.sent[1][0]


@pytest.mark.parametrize(("status_code", "accepted"), [(200, True), (401, False), (503, False)])
def test_http_sender_maps_status(status_code: int, accepted: bool) -> None:
    async def run() -> bool:
        transport = httpx.MockTransport(lambda _: httpx.Response(status_code))
        async with httpx.AsyncClient(transport=transport) as client:
            return await HttpxWebhookSender(client).send("http://receiver", b"{}", {})

    assert asyncio.run(run()) is accepted


def test_http_sender_handles_connection_errors() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    async def run() -> bool:
        async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as client:
            return await HttpxWebhookSender(client).send("http://receiver", b"{}", {})

    assert asyncio.run(run()) is False
