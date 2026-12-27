# Data Model

Each service owns its own PostgreSQL schema and database role. No service reads another's schema.
All times are UTC.

## Inventory (`inventory` schema)

**stock** (key: `store_id`, `product_id`)

| Field | Rule |
|-------|------|
| `total`, `held`, `sold` | Integers >= 0; `CHECK (held + sold <= total)` |
| `version` | Increases on every change; never reset, including by test setup |
| `name`, `is_flash` | Product details carried to the catalog; `is_flash` defaults to true |

Available = `total - held - sold`.

**reservation**: `id`, `store_id`, `product_id`, `user_id`, `qty` (1 to 10, configurable),
`status`, `expires_at`, `created_at`.

```text
HELD ── confirm ──> CONFIRMED
HELD ── release ──> RELEASED
HELD ── expiry  ──> EXPIRED
```

Every transition is `UPDATE ... WHERE status = 'HELD'`, so only one of confirm, release and expiry
can win. Repeating the winning action returns success without changing stock.

**outbox**: `id` (sequence), `event_id`, `type`, `group_key`, `payload`, `correlation_id`,
`created_at`, `published_at`. Rows are kept for replay.

## Checkout (`checkout` schema)

**order**

| Field | Rule |
|-------|------|
| `id`, `user_id` | |
| `reservation_id` | Unique together with `user_id`: one order per reservation. Scoped to the shopper so that another shopper cannot claim a reservation id first; only the owner can hold it |
| `amount_minor` | Configured unit price x reserved `qty` |
| `correlation_id` | From the checkout request; reused by the webhook and recovery loop |
| `status` | `PENDING`, `CONFIRMED`, `FAILED`; the last two are final |
| `step` | `HOLDING`, `CHARGING`, `AWAITING_PAYMENT`, `CONFIRMING`, `RELEASING`, `DONE` |
| `payment_deadline`, `next_action_at`, `attempts` | Drive the recovery loop |
| `refund_due`, `failure_reason` | |

```text
HOLDING -> CHARGING -> AWAITING_PAYMENT -> CONFIRMING -> DONE (CONFIRMED)
   |           |               |
   └───────────┴───────────────┴──────────> RELEASING  -> DONE (FAILED)
```

- Success webhook and recovery loop both use a conditional update from `AWAITING_PAYMENT`; whichever
  wins decides, even if the deadline has just passed. From `CONFIRMING` the order cannot time out.
- The hold lasts until the payment deadline plus a grace period (default 30 seconds).
- If the first hold is refused, the order is `FAILED` with `reservation_unavailable`, publishes no
  event, and every repeat of the request answers `409`.
- If confirm is permanently refused, the order becomes `FAILED` with `refund_due`.
- A success for a `FAILED` or `RELEASING` order only sets `refund_due`.

**idempotency_record**: key (`user_id`, `key`), `request_hash`, `order_id`. Same key and hash
returns the order; same key with another hash is rejected.

**webhook_inbox**: `event_id` (unique), `received_at`.

**outbox**: same shape as inventory's.

## Notification (`notification` schema)

**sent**: `event_id` (unique), `order_id`, `user_id`, `channel`, `sent_at`.

## Catalog (Redis, rebuildable from events)

- `catalog:current`: the live view generation. A replay builds a new generation and then switches.
- `catalog:{generation}:{store_id}`: hash of `product_id` → `{name, available, is_flash, version}`. An update
  applies only if its version is greater.

## Short-lived Redis data

Rate-limit buckets, waiting-room order per flash product, and the admission counter per stock row.
All can be lost without affecting correctness. Test setup resets the admission counter.

## Payment provider (in memory)

**charge**: `id`, `order_id` (unique), `amount_minor`, `currency`, `status`
(`PENDING`, `SUCCEEDED`, `FAILED`), `delivery_attempts`, `delivered`.
