"""Throwaway ElasticMQ queues, so tests never share a queue with a running stack."""

import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import uuid4

import aioboto3

from src.base.config import SqsSettings

ENDPOINT = os.getenv("TEST_SQS_ENDPOINT", "http://127.0.0.1:59324")
REGION = "ap-south-1"


@dataclass(frozen=True)
class QueueNames:
    main: str
    dead: str


@asynccontextmanager
async def temporary_queue(
    visibility_seconds: int = 30, max_receives: int = 5
) -> AsyncIterator[QueueNames]:
    names = QueueNames(f"test-{uuid4().hex}.fifo", f"test-{uuid4().hex}-dlq.fifo")
    async with aioboto3.Session().client("sqs", region_name=REGION, endpoint_url=ENDPOINT) as sqs:
        dead = await sqs.create_queue(QueueName=names.dead, Attributes={"FifoQueue": "true"})
        arn = await sqs.get_queue_attributes(QueueUrl=dead["QueueUrl"], AttributeNames=["QueueArn"])
        redrive = {
            "deadLetterTargetArn": arn["Attributes"]["QueueArn"],
            "maxReceiveCount": max_receives,
        }
        main = await sqs.create_queue(
            QueueName=names.main,
            Attributes={
                "FifoQueue": "true",
                "VisibilityTimeout": str(visibility_seconds),
                "RedrivePolicy": json.dumps(redrive),
            },
        )
        try:
            yield names
        finally:
            await sqs.delete_queue(QueueUrl=main["QueueUrl"])
            await sqs.delete_queue(QueueUrl=dead["QueueUrl"])


def sqs_settings() -> SqsSettings:
    return SqsSettings(aws_region=REGION, sqs_endpoint_url=ENDPOINT)
