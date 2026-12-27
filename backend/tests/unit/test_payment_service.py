import asyncio
import random

import pytest

from src.dals.payment.memory import InMemoryChargeRepository
from src.models.payment import Charge, ChargeRequest, Outcome
from src.service.payment_service import (
    ChargeConflictError,
    ChargeNotFoundError,
    OutcomePolicy,
    PaymentService,
)


class RecordingScheduler:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Outcome, float]] = []

    def schedule(self, charge: Charge, outcome: Outcome, delay_seconds: float) -> None:
        self.calls.append((charge.order_id, outcome, delay_seconds))


def build(
    failure_rate: float = 0, drop_rate: float = 0
) -> tuple[PaymentService, RecordingScheduler]:
    scheduler = RecordingScheduler()
    policy = OutcomePolicy(random.Random(1), failure_rate, drop_rate, 2, 2)
    return PaymentService(InMemoryChargeRepository(), scheduler, policy), scheduler


@pytest.mark.parametrize(
    ("failure_rate", "drop_rate", "expected"),
    [(0, 0, Outcome.SUCCESS), (1, 0, Outcome.FAILURE), (1, 1, Outcome.TIMEOUT)],
)
def test_policy_decides_outcome(failure_rate: float, drop_rate: float, expected: Outcome) -> None:
    service, scheduler = build(failure_rate, drop_rate)
    asyncio.run(service.create_charge(ChargeRequest(order_id="o1", amount_minor=100)))
    assert scheduler.calls == [("o1", expected, 2)]


def test_repeat_charge_is_scheduled_once() -> None:
    service, scheduler = build()
    request = ChargeRequest(order_id="o1", amount_minor=100)

    async def run() -> None:
        results = await asyncio.gather(*(service.create_charge(request) for _ in range(50)))
        assert len({charge.id for charge, _ in results}) == 1
        assert sum(created for _, created in results) == 1

    asyncio.run(run())
    assert len(scheduler.calls) == 1


def test_different_amount_for_same_order_conflicts() -> None:
    service, _ = build()

    async def run() -> None:
        await service.create_charge(ChargeRequest(order_id="o1", amount_minor=100))
        with pytest.raises(ChargeConflictError):
            await service.create_charge(ChargeRequest(order_id="o1", amount_minor=200))

    asyncio.run(run())


def test_unknown_charge_raises() -> None:
    service, _ = build()
    with pytest.raises(ChargeNotFoundError):
        asyncio.run(service.get_charge("missing"))
