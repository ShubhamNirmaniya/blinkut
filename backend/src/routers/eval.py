"""Test hook. Registered only when EVAL_SETUP_ENABLED is true."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from src.models.inventory import EvalSetupRequest, EvalSetupResponse, StockKey
from src.service.eval_setup import EvalSetupService


async def get_eval_service(request: Request) -> EvalSetupService:
    service: EvalSetupService = request.app.state.eval_setup
    return service


router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.post("/setup")
async def setup(
    body: EvalSetupRequest, service: Annotated[EvalSetupService, Depends(get_eval_service)]
) -> EvalSetupResponse:
    key = StockKey(body.store_id, body.product_id)
    return EvalSetupResponse(users=await service.setup(key, body.stock, body.users))
