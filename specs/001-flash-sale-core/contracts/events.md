# Event Contracts

All events travel on SQS FIFO queues in this envelope:

```json
{
  "type": "object",
  "required": ["event_id", "type", "schema_version", "occurred_at", "correlation_id", "data"],
  "properties": {
    "event_id": { "type": "string", "format": "uuid" },
    "type": { "type": "string" },
    "schema_version": { "const": 1 },
    "occurred_at": { "type": "string", "format": "date-time" },
    "correlation_id": { "type": "string" },
    "data": { "type": "object" }
  }
}
```

| Queue | Message group | Producer | Consumer | Types |
|-------|---------------|----------|----------|-------|
| `inventory-events.fifo` | `store_id:product_id` | Inventory | Catalog | `stock.*` |
| `order-events.fifo` | `order_id` | Checkout | Notification | `order.*` |

The deduplication id is `event_id`; a replay run adds its own suffix. Each queue has a dead-letter
queue.

## `stock.*`

Types: `stock.seeded`, `stock.reserved`, `stock.confirmed`, `stock.released`, `stock.expired`,
`stock.updated` (the flash setting changed).
All share one `data` schema, a full snapshot, so a consumer needs only the newest version.

```json
{
  "type": "object",
  "required": ["store_id", "product_id", "name", "is_flash", "total", "held", "sold",
               "available", "version"],
  "properties": {
    "store_id": { "type": "string" },
    "product_id": { "type": "string" },
    "name": { "type": "string" },
    "is_flash": { "type": "boolean" },
    "total": { "type": "integer", "minimum": 0 },
    "held": { "type": "integer", "minimum": 0 },
    "sold": { "type": "integer", "minimum": 0 },
    "available": { "type": "integer", "minimum": 0 },
    "version": { "type": "integer", "minimum": 1 },
    "reservation_id": { "type": "string" }
  }
}
```

## `order.confirmed` and `order.failed`

```json
{
  "type": "object",
  "required": ["order_id", "user_id", "reservation_id", "status", "refund_due"],
  "properties": {
    "order_id": { "type": "string" },
    "user_id": { "type": "string" },
    "reservation_id": { "type": "string" },
    "status": { "enum": ["CONFIRMED", "FAILED"] },
    "refund_due": { "type": "boolean" },
    "failure_reason": {
      "enum": ["payment_failed", "payment_timeout", "reservation_lost", "charge_unavailable"]
    }
  }
}
```

The payment webhook is HTTP, not a queue event; see `PaymentEvent` in [openapi.yaml](./openapi.yaml).
