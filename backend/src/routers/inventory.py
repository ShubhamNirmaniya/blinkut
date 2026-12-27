"""Reservation API: public reserve, and saga steps for other services."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, status

from src.base.auth import CurrentUser, require_service_token
from src.base.errors import ApiError, ErrorResponse
from src.base.rate_limit import limit_shopper
from src.base.waiting_room import enter_waiting_room
from src.models.catalog import EventPage
from src.models.inventory import (
    ReserveRequest,
    ReserveResponse,
    SagaStepRequest,
    SagaStepResponse,
    StockKey,
    room_name,
)
from src.service.event_feed import EventFeedService
from src.service.inventory import InventoryService


async def get_inventory_service(request: Request) -> InventoryService:
    service: InventoryService = request.app.state.inventory
    return service


Service = Annotated[InventoryService, Depends(get_inventory_service)]

public = APIRouter(prefix="/api/cart", tags=["cart"])
internal = APIRouter(
    prefix="/internal/reservations",
    tags=["internal"],
    dependencies=[Depends(require_service_token)],
)


@public.post(
    "/reserve",
    dependencies=[Depends(limit_shopper)],
    responses={code: {"model": ErrorResponse} for code in (401, 404, 409, 422, 429)},
)
async def reserve(
    body: ReserveRequest, user_id: CurrentUser, service: Service, request: Request
) -> ReserveResponse:
    key = StockKey(body.store_id, body.product_id)
    await enter_waiting_room(request, room_name(key), user_id)
    return ReserveResponse(reservation_id=await service.reserve(user_id, key, body.qty))


@internal.post(
    "/{reservation_id}/{action}",
    responses={code: {"model": ErrorResponse} for code in (401, 404, 409, 422)},
)
async def saga_step(
    reservation_id: str,
    action: Literal["hold", "confirm", "release"],
    body: SagaStepRequest,
    service: Service,
) -> SagaStepResponse:
    if action == "confirm":
        return SagaStepResponse(qty=await service.confirm(reservation_id, body.user_id))
    if action == "release":
        return SagaStepResponse(qty=await service.release(reservation_id, body.user_id))
    if body.hold_until is None:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid_request", "hold_until is required"
        )
    qty = await service.hold(reservation_id, body.user_id, body.hold_until)
    return SagaStepResponse(qty=qty)


async def get_event_feed(request: Request) -> EventFeedService:
    feed: EventFeedService = request.app.state.event_feed
    return feed


events = APIRouter(
    prefix="/internal", tags=["internal"], dependencies=[Depends(require_service_token)]
)


@events.get("/events", responses={401: {"model": ErrorResponse}})
async def retained_events(
    feed: Annotated[EventFeedService, Depends(get_event_feed)],
    after_id: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> EventPage:
    return await feed.page(after_id, limit)
