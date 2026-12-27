"""Checkout, order and payment webhook API."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, status

from src.base import signing
from src.base.auth import CurrentUser
from src.base.errors import ApiError, ErrorResponse
from src.base.rate_limit import limit_shopper
from src.models.order import (
    ID_PATTERN,
    MAX_KEY_LENGTH,
    CheckoutRequest,
    Order,
    OrderResponse,
    WebhookAck,
)
from src.service.checkout import CheckoutService
from src.service.payment_webhook import PaymentWebhookService


async def get_checkout_service(request: Request) -> CheckoutService:
    service: CheckoutService = request.app.state.checkout
    return service


async def get_webhook_service(request: Request) -> PaymentWebhookService:
    service: PaymentWebhookService = request.app.state.payment_webhook
    return service


Service = Annotated[CheckoutService, Depends(get_checkout_service)]

router = APIRouter(prefix="/api")


def _errors(*codes: int) -> dict[int | str, dict[str, object]]:
    return {code: {"model": ErrorResponse} for code in codes}


def _to_response(order: Order) -> OrderResponse:
    return OrderResponse(id=order.id, status=order.status)


@router.post(
    "/checkout",
    tags=["checkout"],
    dependencies=[Depends(limit_shopper)],
    responses=_errors(400, 401, 409, 422, 429),
)
async def checkout(
    body: CheckoutRequest,
    user_id: CurrentUser,
    service: Service,
    idempotency_key: Annotated[str | None, Header(max_length=MAX_KEY_LENGTH)] = None,
) -> OrderResponse:
    # A NUL byte cannot be stored.
    if not idempotency_key or "\x00" in idempotency_key:
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "missing_idempotency_key",
            "An Idempotency-Key header is required",
        )
    return _to_response(await service.checkout(user_id, idempotency_key, body.reservation_id))


@router.get(
    "/orders/{order_id}",
    tags=["orders"],
    dependencies=[Depends(limit_shopper)],
    responses=_errors(401, 404, 422, 429),
)
async def get_order(
    order_id: Annotated[str, Path(pattern=ID_PATTERN)], user_id: CurrentUser, service: Service
) -> OrderResponse:
    return _to_response(await service.get_order(user_id, order_id))


@router.post("/payments/webhook", tags=["payments"], responses=_errors(401, 404, 422))
async def payment_webhook(
    request: Request,
    service: Annotated[PaymentWebhookService, Depends(get_webhook_service)],
    signature: Annotated[str, Header(alias=signing.SIGNATURE_HEADER)] = "",
) -> WebhookAck:
    await service.handle(await request.body(), signature)
    return WebhookAck()
