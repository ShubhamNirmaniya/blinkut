"""Calls to other services, behind interfaces the use cases depend on."""

import asyncio
import logging
from datetime import datetime
from typing import Any, Protocol

import httpx

from src.base.logging import CORRELATION_HEADER, correlation_id
from src.models.catalog import EventPage
from src.models.order import DependencyUnavailableError, StepRefusedError

logger = logging.getLogger(__name__)

ATTEMPTS = 2
RETRY_PAUSE_SECONDS = 0.1
REFUSALS = (httpx.codes.NOT_FOUND, httpx.codes.CONFLICT, httpx.codes.UNPROCESSABLE_ENTITY)


class InventoryClient(Protocol):
    """Idempotent saga steps. Raise StepRefusedError or DependencyUnavailableError."""

    async def hold(self, reservation_id: str, user_id: str, until: datetime) -> int:
        """Keep the units until `until`; return the quantity."""
        ...

    async def confirm(self, reservation_id: str, user_id: str) -> None: ...

    async def release(self, reservation_id: str, user_id: str) -> None: ...


class PaymentClient(Protocol):
    async def create_charge(self, order_id: str, amount_minor: int) -> None:
        """Idempotent per order. Raise StepRefusedError or DependencyUnavailableError."""
        ...


async def _post(
    client: httpx.AsyncClient, path: str, token: str, payload: dict[str, Any]
) -> httpx.Response:
    """Only idempotent operations may use this: a timed-out request is sent again."""
    headers = {
        "Authorization": f"Bearer {token}",
        CORRELATION_HEADER: correlation_id.get(),
    }
    problem = ""
    for attempt in range(ATTEMPTS):
        if attempt:
            await asyncio.sleep(RETRY_PAUSE_SECONDS)
        try:
            response = await client.post(path, json=payload, headers=headers)
        except httpx.HTTPError as error:
            problem = type(error).__name__
            continue
        if response.is_success:
            return response
        if response.status_code in REFUSALS:
            raise StepRefusedError(response.status_code)
        problem = f"HTTP {response.status_code}"
    logger.warning("call failed", extra={"fields": {"path": path, "problem": problem}})
    raise DependencyUnavailableError(problem)


class HttpInventoryClient:
    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self._client = client
        self._token = token

    async def _step(
        self, reservation_id: str, action: str, payload: dict[str, Any]
    ) -> httpx.Response:
        path = f"/internal/reservations/{reservation_id}/{action}"
        return await _post(self._client, path, self._token, payload)

    async def hold(self, reservation_id: str, user_id: str, until: datetime) -> int:
        payload = {"user_id": user_id, "hold_until": until.isoformat()}
        response = await self._step(reservation_id, "hold", payload)
        return int(response.json()["qty"])

    async def confirm(self, reservation_id: str, user_id: str) -> None:
        await self._step(reservation_id, "confirm", {"user_id": user_id})

    async def release(self, reservation_id: str, user_id: str) -> None:
        await self._step(reservation_id, "release", {"user_id": user_id})


class HttpPaymentClient:
    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self._client = client
        self._token = token

    async def create_charge(self, order_id: str, amount_minor: int) -> None:
        payload = {"order_id": order_id, "amount_minor": amount_minor}
        await _post(self._client, "/api/mock-payments/charges", self._token, payload)


class HttpEventFeed:
    """Inventory's retained events, read page by page for a catalog replay."""

    def __init__(self, client: httpx.AsyncClient, token: str) -> None:
        self._client = client
        self._token = token

    async def page(self, after_id: int, limit: int) -> EventPage:
        response = await self._client.get(
            "/internal/events",
            params={"after_id": after_id, "limit": limit},
            headers={
                "Authorization": f"Bearer {self._token}",
                CORRELATION_HEADER: correlation_id.get(),
            },
        )
        response.raise_for_status()
        return EventPage.model_validate(response.json())
