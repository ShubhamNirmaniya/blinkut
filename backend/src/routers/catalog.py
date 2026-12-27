"""Public product list."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from src.base.errors import ErrorResponse, busy
from src.base.rate_limit import limit_address
from src.models.catalog import CatalogUnavailableError, ProductList
from src.models.order import ID_PATTERN
from src.service.catalog import CatalogService


async def get_catalog_service(request: Request) -> CatalogService:
    service: CatalogService = request.app.state.catalog
    return service


router = APIRouter(prefix="/api/stores", tags=["catalog"])


@router.get(
    "/{storeId}/products",
    dependencies=[Depends(limit_address)],
    responses={code: {"model": ErrorResponse} for code in (422, 429)},
)
async def products(
    store_id: Annotated[str, Path(alias="storeId", pattern=ID_PATTERN)],
    service: Annotated[CatalogService, Depends(get_catalog_service)],
) -> ProductList:
    try:
        return await service.products(store_id)
    except CatalogUnavailableError as error:
        raise busy(1) from error
