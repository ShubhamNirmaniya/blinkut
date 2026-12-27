"""What the payment use cases need from storage."""

from typing import Protocol

from src.models.payment import Charge


class ChargeRepository(Protocol):
    async def add_if_absent(self, charge: Charge) -> Charge:
        """Store the charge unless its order already has one; return the stored one."""
        ...

    async def get(self, charge_id: str) -> Charge | None: ...

    async def save(self, charge: Charge) -> None: ...
