"""One correlation id follows a purchase, and each step of it is logged."""

import logging
from collections.abc import Iterator

import pytest

from src.base.logging import correlation_id
from tests.helpers import bearer, reserve
from tests.shop import Shop


class Steps(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.seen: list[tuple[str, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.seen.append((record.getMessage(), correlation_id.get()))

    def ids(self, message: str) -> set[str]:
        return {value for text, value in self.seen if text == message}


@pytest.fixture
def steps(shop: Shop) -> Iterator[Steps]:
    handler = Steps()
    logging.getLogger("src").addHandler(handler)
    yield handler
    logging.getLogger("src").removeHandler(handler)


async def test_a_purchase_can_be_followed_in_the_logs(shop: Shop, steps: Steps) -> None:
    reservation_id = await shop.reservation(stock=1)
    response = await shop.api.post(
        "/api/checkout",
        json={"reservation_id": reservation_id},
        headers=bearer(shop.tokens[0])
        | {"Idempotency-Key": "key-1", "X-Correlation-ID": "purchase-1"},
    )
    await shop.webhook(response.json()["id"])
    await reserve(shop.inventory_api, shop.tokens[1])

    assert steps.ids("stock seeded")
    assert steps.ids("stock reserved")
    assert steps.ids("sold out")
    for message in ("order created", "hold extended", "payment notification", "order finished"):
        assert steps.ids(message) == {"purchase-1"}, message
    assert steps.ids("reservation confirmed") == {"purchase-1"}
