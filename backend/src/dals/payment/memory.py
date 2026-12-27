"""In-memory charge storage."""

from src.models.payment import Charge


class InMemoryChargeRepository:
    """Demo storage. Contents are lost when the process stops.

    Atomic on one event loop because no method awaits between read and write.
    """

    def __init__(self) -> None:
        self._by_id: dict[str, Charge] = {}
        self._id_by_order: dict[str, str] = {}

    async def add_if_absent(self, charge: Charge) -> Charge:
        charge_id = self._id_by_order.setdefault(charge.order_id, charge.id)
        return self._by_id.setdefault(charge_id, charge).model_copy()

    async def get(self, charge_id: str) -> Charge | None:
        charge = self._by_id.get(charge_id)
        return charge.model_copy() if charge else None

    async def save(self, charge: Charge) -> None:
        self._by_id[charge.id] = charge.model_copy()
