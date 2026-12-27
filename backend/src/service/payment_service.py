"""Charge use cases."""

import logging
import random
from typing import Protocol

from src.dals.payment.interface import ChargeRepository
from src.models.payment import Charge, ChargeRequest, Outcome

logger = logging.getLogger(__name__)


class ChargeConflictError(Exception):
    """The order already has a charge for a different amount or currency."""


class ChargeNotFoundError(Exception):
    pass


class DeliveryScheduler(Protocol):
    def schedule(self, charge: Charge, outcome: Outcome, delay_seconds: float) -> None: ...


class OutcomePolicy:
    """Picks outcome and delay when the caller does not force them."""

    def __init__(
        self,
        rng: random.Random,
        failure_rate: float,
        drop_rate: float,
        min_delay_seconds: float,
        max_delay_seconds: float,
    ) -> None:
        self._rng = rng
        self._failure_rate = failure_rate
        self._drop_rate = drop_rate
        self._delay_range = (min_delay_seconds, max_delay_seconds)

    def outcome(self) -> Outcome:
        if self._rng.random() < self._drop_rate:
            return Outcome.TIMEOUT
        if self._rng.random() < self._failure_rate:
            return Outcome.FAILURE
        return Outcome.SUCCESS

    def delay_seconds(self) -> float:
        return self._rng.uniform(*self._delay_range)


class PaymentService:
    def __init__(
        self,
        charges: ChargeRepository,
        scheduler: DeliveryScheduler,
        policy: OutcomePolicy,
    ) -> None:
        self._charges = charges
        self._scheduler = scheduler
        self._policy = policy

    async def create_charge(self, request: ChargeRequest) -> tuple[Charge, bool]:
        """Return the order's charge and whether this call created it."""
        candidate = Charge(
            order_id=request.order_id,
            amount_minor=request.amount_minor,
            currency=request.currency,
        )
        charge = await self._charges.add_if_absent(candidate)
        if charge.id != candidate.id:
            if (charge.amount_minor, charge.currency) != (
                request.amount_minor,
                request.currency,
            ):
                raise ChargeConflictError(request.order_id)
            return charge, False

        outcome = request.outcome or self._policy.outcome()
        delay = request.delay_seconds
        if delay is None:
            delay = self._policy.delay_seconds()
        self._scheduler.schedule(charge, outcome, delay)
        logger.info(
            "charge accepted",
            extra={"fields": {"charge_id": charge.id, "order_id": charge.order_id}},
        )
        return charge, True

    async def get_charge(self, charge_id: str) -> Charge:
        charge = await self._charges.get(charge_id)
        if charge is None:
            raise ChargeNotFoundError(charge_id)
        return charge
