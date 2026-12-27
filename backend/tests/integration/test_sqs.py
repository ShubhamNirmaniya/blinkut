"""SqsQueue against ElasticMQ."""

from src.base.sqs import OutgoingMessage, open_queue
from tests.queues import ENDPOINT, REGION, temporary_queue


async def test_send_receive_delete_keeps_group_order() -> None:
    async with temporary_queue() as names, open_queue(names.main, REGION, ENDPOINT) as queue:
        sent = await queue.send_batch(
            [OutgoingMessage(body=str(n), group_id="g", deduplication_id=str(n)) for n in range(3)]
        )
        received = await queue.receive(wait_seconds=2)
        await queue.delete_batch([message.receipt_handle for message in received])

    assert sent == [0, 1, 2]
    assert [message.body for message in received] == ["0", "1", "2"]
