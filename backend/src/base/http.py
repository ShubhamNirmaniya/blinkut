"""Outbound HTTP delivery."""

from collections.abc import Mapping
from typing import Protocol

import httpx


class WebhookSender(Protocol):
    async def send(self, url: str, body: bytes, headers: Mapping[str, str]) -> bool:
        """Return True when the receiver accepted the request."""
        ...


class HttpxWebhookSender:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def send(self, url: str, body: bytes, headers: Mapping[str, str]) -> bool:
        try:
            response = await self._client.post(url, content=body, headers=dict(headers))
        except httpx.HTTPError:
            return False
        return response.is_success
