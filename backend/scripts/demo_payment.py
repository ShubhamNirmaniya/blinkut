"""Demo the mock payment provider against a stand-in checkout receiver.

Run from backend/: python -m scripts.demo_payment
"""

import asyncio
import json
import secrets
import socket
import time

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response
from pydantic import HttpUrl, SecretStr

from src.base import signing
from src.base.config import PaymentSettings
from src.main import create_payment_app

HOST = "127.0.0.1"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return int(sock.getsockname()[1])


def create_receiver(secret: str) -> FastAPI:
    app = FastAPI()
    seen: set[str] = set()
    rejected_once: set[str] = set()

    @app.post("/api/payments/webhook")
    async def webhook(request: Request) -> Response:
        body = await request.body()
        header = request.headers.get(signing.SIGNATURE_HEADER, "")
        if not signing.verify(secret, header, body, time.time()):
            print("  receiver: bad signature -> 401")
            return Response(status_code=401)
        event = json.loads(body)
        order_id = event["order_id"]
        if order_id == "order-retry" and order_id not in rejected_once:
            rejected_once.add(order_id)
            print(f"  receiver: {order_id} busy -> 503, provider should retry")
            return Response(status_code=503)
        if event["event_id"] in seen:
            print(f"  receiver: {order_id} duplicate event ignored")
        else:
            seen.add(event["event_id"])
            print(f"  receiver: {order_id} {event['status']} (signature verified)")
        return Response(status_code=200)

    return app


async def start(app: FastAPI, port: int) -> tuple[uvicorn.Server, "asyncio.Task[None]"]:
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            raise RuntimeError(f"Server on port {port} failed to start")
        await asyncio.sleep(0.05)
    return server, task


async def main() -> None:
    secret, token = secrets.token_hex(16), secrets.token_hex(16)
    receiver_port, provider_port = free_port(), free_port()
    receiver_url = f"http://{HOST}:{receiver_port}/api/payments/webhook"
    settings = PaymentSettings(
        webhook_url=HttpUrl(receiver_url),
        webhook_secret=SecretStr(secret),
        service_token=SecretStr(token),
        duplicate_rate=1.0,
        retry_backoff_seconds=0.5,
    )
    servers = [
        await start(create_receiver(secret), receiver_port),
        await start(create_payment_app(settings), provider_port),
    ]
    scenarios = [
        ("order-success", "success"),
        ("order-failure", "failure"),
        ("order-timeout", "timeout"),
        ("order-retry", "success"),
    ]
    async with httpx.AsyncClient(
        base_url=f"http://{HOST}:{provider_port}/api/mock-payments",
        headers={"Authorization": f"Bearer {token}"},
    ) as client:
        charge_ids: dict[str, str] = {}
        for order_id, outcome in scenarios:
            payload = {
                "order_id": order_id,
                "amount_minor": 4999,
                "outcome": outcome,
                "delay_seconds": 1,
            }
            response = await client.post("/charges", json=payload)
            response.raise_for_status()
            charge_ids[order_id] = response.json()["id"]
            print(f"charge {order_id} ({outcome}) -> {response.status_code}")

        repeat = await client.post(
            "/charges", json={"order_id": "order-success", "amount_minor": 4999}
        )
        print(f"repeat order-success -> {repeat.status_code}, same charge returned")
        await asyncio.sleep(3)

        print("forged webhook:")
        async with httpx.AsyncClient() as attacker:
            forged = signing.sign("wrong-secret", int(time.time()), b"{}")
            await attacker.post(
                receiver_url, content=b"{}", headers={signing.SIGNATURE_HEADER: forged}
            )

        print("\nfinal charge state:")
        for order_id, charge_id in charge_ids.items():
            charge = (await client.get(f"/charges/{charge_id}")).json()
            print(f"  {order_id}: {charge['status']}, attempts={charge['delivery_attempts']}")

    for server, task in reversed(servers):
        server.should_exit = True
        await task


if __name__ == "__main__":
    asyncio.run(main())
