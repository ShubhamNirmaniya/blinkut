"""Catalog contracts and errors."""

from pydantic import BaseModel, ConfigDict, Field

from src.models.events import EventEnvelope


class Product(BaseModel):
    model_config = ConfigDict(frozen=True)

    product_id: str
    name: str
    available: int = Field(ge=0)
    is_flash: bool


class ProductList(BaseModel):
    store_id: str
    products: list[Product]


class EventPage(BaseModel):
    """A page of retained events, in the order they were recorded."""

    events: list[EventEnvelope]
    next_after_id: int


class RebuildInProgressError(Exception):
    pass


class CatalogUnavailableError(Exception):
    """The view cannot be read and there is no earlier copy to serve."""
