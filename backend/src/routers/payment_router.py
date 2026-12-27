"""Mock payment provider API."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from src.base.auth import require_service_token
from src.base.errors import ErrorResponse
from src.models.payment import Charge, ChargeRequest, ChargeResponse
from src.service.payment_service import PaymentService


async def get_payment_service(request: Request) -> PaymentService:
    service: PaymentService = request.app.state.payment_service
    return service


ServiceDependency = Annotated[PaymentService, Depends(get_payment_service)]

router = APIRouter(
    prefix="/api/mock-payments",
    tags=["mock payments"],
    dependencies=[Depends(require_service_token)],
    responses={401: {"model": ErrorResponse}},
)


def _to_response(charge: Charge) -> ChargeResponse:
    return ChargeResponse.model_validate(charge.model_dump())


@router.post(
    "/charges",
    status_code=status.HTTP_202_ACCEPTED,
    responses={200: {"model": ChargeResponse}, 409: {"model": ErrorResponse}},
)
async def create_charge(
    body: ChargeRequest, response: Response, service: ServiceDependency
) -> ChargeResponse:
    charge, created = await service.create_charge(body)
    if not created:
        response.status_code = status.HTTP_200_OK
    return _to_response(charge)


@router.get("/charges/{charge_id}", responses={404: {"model": ErrorResponse}})
async def get_charge(charge_id: str, service: ServiceDependency) -> ChargeResponse:
    return _to_response(await service.get_charge(charge_id))
