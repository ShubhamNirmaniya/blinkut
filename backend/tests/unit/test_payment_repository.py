from src.dals.payment.memory import InMemoryChargeRepository
from src.models.payment import Charge, ChargeStatus


async def test_one_charge_per_order() -> None:
    charges = InMemoryChargeRepository()
    first = await charges.add_if_absent(Charge(order_id="o1", amount_minor=1, currency="INR"))
    second = await charges.add_if_absent(Charge(order_id="o1", amount_minor=9, currency="INR"))
    assert second == first


async def test_reads_are_copies_until_saved() -> None:
    charges = InMemoryChargeRepository()
    stored = await charges.add_if_absent(Charge(order_id="o1", amount_minor=1, currency="INR"))
    stored.status = ChargeStatus.FAILED
    before = await charges.get(stored.id)
    assert before is not None and before.status is ChargeStatus.PENDING
    await charges.save(stored)
    after = await charges.get(stored.id)
    assert after is not None and after.status is ChargeStatus.FAILED
    assert await charges.get("missing") is None
