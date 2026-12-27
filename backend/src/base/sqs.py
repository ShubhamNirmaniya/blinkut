"""Minimal SQS FIFO client."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any, Protocol

import aioboto3
from botocore.config import Config  # type: ignore[import-untyped]
from pydantic import BaseModel

MAX_BATCH = 10
MAX_WAIT_SECONDS = 20
CONNECT_TIMEOUT_SECONDS = 2
READ_TIMEOUT_SECONDS = MAX_WAIT_SECONDS + 5


class OutgoingMessage(BaseModel):
    body: str
    group_id: str
    deduplication_id: str


class IncomingMessage(BaseModel):
    body: str
    receipt_handle: str


class MessageQueue(Protocol):
    async def send_batch(self, messages: Sequence[OutgoingMessage]) -> list[int]: ...

    async def receive(self, wait_seconds: int) -> list[IncomingMessage]: ...

    async def delete_batch(self, receipt_handles: Sequence[str]) -> None: ...


class SqsQueue:
    """The queue URL is looked up on first use, so a process can start while SQS is down."""

    def __init__(self, client: Any, queue_name: str) -> None:
        self._client = client
        self._name = queue_name
        self._url: str | None = None

    async def _queue_url(self) -> str:
        if self._url is None:
            response = await self._client.get_queue_url(QueueName=self._name)
            self._url = str(response["QueueUrl"])
        return self._url

    async def send_batch(self, messages: Sequence[OutgoingMessage]) -> list[int]:
        """Send up to MAX_BATCH messages; return the indexes that were accepted."""
        response = await self._client.send_message_batch(
            QueueUrl=await self._queue_url(),
            Entries=[
                {
                    "Id": str(index),
                    "MessageBody": message.body,
                    "MessageGroupId": message.group_id,
                    "MessageDeduplicationId": message.deduplication_id,
                }
                for index, message in enumerate(messages)
            ],
        )
        return sorted(int(item["Id"]) for item in response.get("Successful", []))

    async def receive(self, wait_seconds: int) -> list[IncomingMessage]:
        response = await self._client.receive_message(
            QueueUrl=await self._queue_url(),
            MaxNumberOfMessages=MAX_BATCH,
            WaitTimeSeconds=wait_seconds,
        )
        return [
            IncomingMessage(body=item["Body"], receipt_handle=item["ReceiptHandle"])
            for item in response.get("Messages", [])
        ]

    async def delete_batch(self, receipt_handles: Sequence[str]) -> None:
        await self._client.delete_message_batch(
            QueueUrl=await self._queue_url(),
            Entries=[
                {"Id": str(index), "ReceiptHandle": handle}
                for index, handle in enumerate(receipt_handles)
            ],
        )


@asynccontextmanager
async def open_queue(
    queue_name: str, region: str, endpoint_url: str | None = None
) -> AsyncIterator[SqsQueue]:
    """Open a queue by name. `endpoint_url` points at ElasticMQ locally."""
    config = Config(connect_timeout=CONNECT_TIMEOUT_SECONDS, read_timeout=READ_TIMEOUT_SECONDS)
    async with aioboto3.Session().client(
        "sqs", region_name=region, endpoint_url=endpoint_url, config=config
    ) as client:
        yield SqsQueue(client, queue_name)
