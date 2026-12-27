import pytest

from src.dals.inventory.interface import Freed
from src.models.inventory import InvalidQuantityError, SoldOutError, StockKey
from src.service.inventory import InventoryService
from tests.unit.fakes import FakeCounter, FakeRepository

KEY = StockKey("s1", "p1")


def build(admit: bool = True) -> tuple[InventoryService, FakeRepository, FakeCounter]:
    repository, counter = FakeRepository(), FakeCounter(admit)
    return InventoryService(repository, counter, ttl_seconds=60, max_qty=3), repository, counter


async def test_reserve_passes_the_configured_hold_time() -> None:
    service, repository, _ = build()
    rid = await service.reserve("u1", KEY, 3)
    assert (repository.reserved[0].reservation_id, repository.reserved[0].ttl_seconds) == (rid, 60)


@pytest.mark.parametrize("qty", [0, -1, 4])
async def test_quantity_limits(qty: int) -> None:
    service, repository, _ = build()
    with pytest.raises(InvalidQuantityError):
        await service.reserve("u1", KEY, qty)
    assert not repository.reserved


async def test_counter_refusal_never_reaches_the_database() -> None:
    service, repository, _ = build(admit=False)
    with pytest.raises(SoldOutError):
        await service.reserve("u1", KEY, 1)
    assert not repository.reserved


async def test_unexpected_failure_gives_the_units_back() -> None:
    service, repository, counter = build()
    repository.fail_with = RuntimeError("database down")
    with pytest.raises(RuntimeError):
        await service.reserve("u1", KEY, 2)
    assert counter.returned == [(KEY, 2)]


async def test_release_and_expiry_return_units_confirm_does_not() -> None:
    service, repository, counter = build()
    repository.expired = [Freed(KEY, 5)]
    await service.confirm("r", "u1")
    await service.release("r", "u1")
    await service.expire_due()
    assert counter.returned == [(KEY, 2), (KEY, 5)]


async def test_reconcile_copies_availability_to_the_counter() -> None:
    service, repository, counter = build()
    repository.stock = [(KEY, 7)]
    await service.reconcile()
    assert counter.values == {KEY: 7}
