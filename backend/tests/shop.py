"""A checkout test bench: real inventory and database, fake payment provider."""

import json
import time
from uuid import uuid4

import httpx
from sqlalchemy import text

from src.base import signing
from src.base.clients import HttpInventoryClient
from src.base.sql import Database
from src.models.order import DependencyUnavailableError, StepRefusedError
from src.service.checkout import CheckoutService
from tests.helpers import bearer, reserve, seed, stock_row

WEBHOOK_SECRET = "test-webhook-secret"
WEBHOOK_URL = "/api/payments/webhook"


class FakePayments:
    def __init__(self) -> None:
        self.charges: dict[str, int] = {}
        self.calls = 0
        self.down = False
        self.refuse = False

    async def create_charge(self, order_id: str, amount_minor: int) -> None:
        self.calls += 1
        if self.down:
            raise DependencyUnavailableError("payment")
        if self.refuse:
            raise StepRefusedError("payment")
        self.charges.setdefault(order_id, amount_minor)


class Shop:
    def __init__(
        self,
        inventory_api: httpx.AsyncClient,
        api: httpx.AsyncClient,
        owner: Database,
        service: CheckoutService,
        inventory: HttpInventoryClient,
        payments: FakePayments,
    ) -> None:
        self.inventory_api = inventory_api
        self.api = api
        self.owner = owner
        self.service = service
        self.inventory = inventory
        self.payments = payments
        self.tokens: list[str] = []

    async def reservation(self, stock: int = 5, qty: int = 1, users: int = 2) -> str:
        """Seed stock and reserve for the first shopper."""
        self.tokens = [user["token"] for user in await seed(self.inventory_api, stock, users)]
        response = await reserve(self.inventory_api, self.tokens[0], qty)
        return str(response.json()["reservation_id"])

    async def checkout(
        self, reservation_id: str, key: str = "key-1", shopper: int = 0
    ) -> httpx.Response:
        return await self.api.post(
            "/api/checkout",
            json={"reservation_id": reservation_id},
            headers=bearer(self.tokens[shopper]) | {"Idempotency-Key": key},
        )

    async def order(self, order_id: str, shopper: int = 0) -> httpx.Response:
        return await self.api.get(f"/api/orders/{order_id}", headers=bearer(self.tokens[shopper]))

    async def status(self, order_id: str) -> str:
        return str((await self.order(order_id)).json()["status"])

    async def webhook(
        self,
        order_id: str,
        outcome: str = "SUCCEEDED",
        event_id: str | None = None,
        secret: str = WEBHOOK_SECRET,
        age_seconds: int = 0,
    ) -> httpx.Response:
        body = json.dumps(
            {"event_id": event_id or uuid4().hex, "order_id": order_id, "status": outcome}
        ).encode()
        header = signing.sign(secret, int(time.time()) - age_seconds, body)
        return await self.api.post(
            WEBHOOK_URL, content=body, headers={signing.SIGNATURE_HEADER: header}
        )

    async def stock(self) -> tuple[int, int, int]:
        return await stock_row(self.owner)

    async def pass_deadline(self) -> None:
        async with self.owner.transaction() as connection:
            await connection.execute(
                text(
                    "UPDATE checkout.orders SET payment_deadline = now() - interval '1 second', "
                    "next_action_at = now()"
                )
            )

    async def make_due(self) -> None:
        async with self.owner.transaction() as connection:
            await connection.execute(text("UPDATE checkout.orders SET next_action_at = now()"))

    async def row(self, order_id: str) -> dict[str, object]:
        async with self.owner.transaction() as connection:
            result = await connection.execute(
                text("SELECT * FROM checkout.orders WHERE id = :id"), {"id": order_id}
            )
            return dict(result.mappings().one())

    async def events(self) -> list[str]:
        async with self.owner.transaction() as connection:
            rows = await connection.execute(text("SELECT type FROM checkout.outbox ORDER BY id"))
            return [str(row.type) for row in rows]
