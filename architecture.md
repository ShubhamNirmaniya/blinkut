# Blinkut Flash Sale Core: Architecture and Flows

This document describes **what is built today**. The design it was built from is in
[specs/001-flash-sale-core](specs/001-flash-sale-core/plan.md).

## 1. The problem and the answer

| Last year | What handles it now |
|---|---|
| 9% oversell | Stock is changed by one conditional database update, backed by a database constraint |
| Checkout fell over under load | Rate limits, a waiting room and load shedding refuse extra work early |
| App stock lagged the shelves | Every stock change is published as an event that updates the product list |

## 2. System overview

```mermaid
flowchart LR
    client["Client / load test"]
    gw["Caddy gateway<br/>port 8080"]

    client --> gw
    gw -->|"products"| catalog["Catalog API"]
    gw -->|"reserve"| inventory["Inventory API"]
    gw -->|"checkout, orders, webhook"| checkout["Checkout API"]

    checkout -->|"hold, confirm, release"| inventory
    checkout -->|"charge"| payment["Mock payment provider"]
    payment -->|"signed webhook"| checkout

    inventory --> pg[("PostgreSQL")]
    checkout --> pg
    inventory --> redis[("Redis")]
    checkout --> redis
    catalog --> redis

    invw["Inventory worker"] --> pg
    invw -->|"stock events"| q1[["inventory-events.fifo"]]
    chkw["Checkout worker"] --> pg
    chkw -->|"order events"| q2[["order-events.fifo"]]

    q1 --> catw["Catalog worker"]
    catw --> redis
    q2 --> notw["Notification worker"]
    notw --> pg
```

### What each process does

| Service | API process | Worker process |
|---|---|---|
| Inventory | Reserve; internal hold, confirm, release; event feed | Expire reservations, publish events, correct the sold-out counter, sync flash products |
| Checkout | Checkout, order status, payment webhook | Finish or time out orders, publish events |
| Catalog | Product list | Apply stock events to the product list |
| Notification | Health check only | Notify the shopper of the order result |
| Payment (mock) | Create and read charges, send webhooks | None |

All services share one codebase. `SERVICE_NAME` and `PROCESS_ROLE` decide what a process runs
([backend/src/main.py](backend/src/main.py)).

### Where data lives

| Store | Contents | Owner |
|---|---|---|
| PostgreSQL, schema `inventory` | `stock`, `reservation`, `outbox` | Inventory |
| PostgreSQL, schema `checkout` | `orders`, `idempotency_record`, `webhook_inbox`, `outbox` | Checkout |
| PostgreSQL, schema `notification` | `sent` | Notification |
| Redis | Product list, sold-out counters, rate limit buckets, waiting room | Rebuildable or temporary |
| Payment provider memory | Charges (lost on restart) | Mock payment |

Each service has its own database user and schema. Services never read each other's tables.

### Code layers

```mermaid
flowchart LR
    routers["routers/<br/>HTTP"] --> service["service/<br/>use cases"]
    handlers["handlers/<br/>queue consumers"] --> service
    jobs["jobs/<br/>background loops"] --> service
    service --> ports["dals/ interfaces"]
    service --> models["models/<br/>rules and contracts"]
    impl["dals/ SQL and Redis code"] --> ports
    impl --> base["base/<br/>connections, auth, limits"]
```

## 3. Public API

| Method and path | Auth | Main responses |
|---|---|---|
| `GET /api/stores/{storeId}/products` | None | 200, 429 |
| `POST /api/cart/reserve` | Shopper token | 200, 404, 409 sold out, 422, 429 |
| `POST /api/checkout` + `Idempotency-Key` | Shopper token | 200, 400, 409, 422, 429 |
| `GET /api/orders/{id}` | Shopper token | 200, 404, 429 |
| `POST /api/payments/webhook` | HMAC signature | 200, 401, 404, 422 |
| `POST /api/eval/setup` | None, exists only when `EVAL_SETUP_ENABLED=true` | 200 |

Missing or bad tokens get 401. Internal routes (`/internal/...`) need a service token and are not
reachable through the gateway.

## 4. Flows

### 4.1 Test setup

`POST /api/eval/setup` with `{store_id, product_id, stock, users}`:

1. Set the product's total stock, reset held and sold to zero, delete its old reservations.
2. Write a `stock.seeded` event in the same transaction.
3. Set the Redis sold-out counter and register the product's waiting room.
4. Return new shopper ids with signed tokens.

### 4.2 Browse products

```mermaid
flowchart TD
    A["GET products"] --> B{"Within address<br/>and overall limits?"}
    B -->|No| X["429 with Retry-After"]
    B -->|Yes| C{"Copy in process memory<br/>younger than 1 s?"}
    C -->|Yes| D["Return it"]
    C -->|No| E{"Redis readable?"}
    E -->|Yes| F["Read, cache, return"]
    E -->|No| G{"Any older copy?"}
    G -->|Yes| H["Return the older copy"]
    G -->|No| X
```

The catalog never calls inventory here, so browsing keeps working when inventory is slow or down.
The counts shown can be slightly old. Reserving is what decides.

### 4.3 Reserve stock

```mermaid
sequenceDiagram
    participant S as Shopper
    participant I as Inventory API
    participant R as Redis
    participant DB as PostgreSQL

    S->>I: POST /api/cart/reserve
    I->>I: check token
    I->>R: take a rate limit token
    I->>R: if flash product, is it my turn?
    Note over I,R: Over limit or still queued gives 429
    I->>R: sold-out counter has enough?
    alt counter says no
        I-->>S: 409 sold out
    else counter says yes
        I->>DB: one statement: hold units, add reservation, add event
        alt enough stock
            I-->>S: 200 reservation_id
        else not enough
            I-->>S: 409 sold out
        end
    end
```

**Why it cannot oversell:**

- The update only applies when `held + sold + qty <= total`. Concurrent requests queue on the row,
  and each one sees the result of the one before.
- The table also has a `CHECK (held + sold <= total)` constraint.
- The Redis counter only turns away requests early. If it is wrong or missing, the database still
  decides. A job corrects it every 5 s.

A request may ask for 1 to 10 units by default.

### 4.4 Reservation lifecycle

```mermaid
stateDiagram-v2
    [*] --> HELD: reserve
    HELD --> CONFIRMED: payment succeeded
    HELD --> RELEASED: payment failed or order timed out
    HELD --> EXPIRED: hold time passed
    CONFIRMED --> [*]
    RELEASED --> [*]
    EXPIRED --> [*]
```

A hold lasts 5 minutes by default. The expiry job runs every second and returns unpaid units to
stock. Checkout changes the hold time to cover its payment deadline plus 30 s, if that is later.
Repeating a confirm or release does nothing the second time.

### 4.5 Checkout saga (successful payment)

```mermaid
sequenceDiagram
    participant S as Shopper
    participant C as Checkout
    participant I as Inventory
    participant P as Mock payment

    S->>C: POST /api/checkout with Idempotency-Key
    C->>C: save order PENDING, step HOLDING
    C->>I: hold until payment deadline plus grace
    I-->>C: quantity
    C->>C: step CHARGING, amount = quantity x price
    C->>P: create charge
    P-->>C: accepted
    C->>C: step AWAITING_PAYMENT
    C-->>S: order id, PENDING
    P->>C: signed success webhook, after 1 to 5 s
    C->>C: check signature, record event, step CONFIRMING
    C->>I: confirm reservation
    C->>C: order CONFIRMED and add order.confirmed event
    S->>C: GET /api/orders/id
    C-->>S: CONFIRMED
```

The order row stores the next step. A request, a webhook or the recovery job can each continue it.
Every step change is conditional, so only one of them wins.

```mermaid
stateDiagram-v2
    [*] --> HOLDING
    HOLDING --> CHARGING: stock held
    HOLDING --> DONE: reservation unusable (FAILED)
    CHARGING --> AWAITING_PAYMENT: charge accepted
    CHARGING --> RELEASING: charge refused or too late
    HOLDING --> RELEASING: deadline passed
    AWAITING_PAYMENT --> CONFIRMING: success webhook
    AWAITING_PAYMENT --> RELEASING: failure webhook or deadline
    CONFIRMING --> DONE: CONFIRMED, or FAILED with refund due
    RELEASING --> DONE: FAILED
```

A webhook that arrives early, during HOLDING or CHARGING, also moves the order on.

### 4.6 What happens when things go wrong

| Situation | Result |
|---|---|
| Payment fails | Units released, order `FAILED` (`payment_failed`) |
| No webhook within 120 s | Units released, order `FAILED` (`payment_timeout`) |
| Payment provider or inventory not answering | Order stays `PENDING`, recovery retries with growing pauses (up to 30 s) |
| Checkout process crashes mid-order | Recovery job resumes from the saved step |
| Reservation already expired at checkout | 409 `reservation_unavailable` |
| Paid, but the reservation is gone | Order `FAILED`, marked `refund_due` |
| Success arrives after the order failed | Marked `refund_due` |

`refund_due` is only recorded. No refund is made, and if it is set after the order has finished, no
new event is published.

### 4.7 Idempotency (safe retries)

| Repeat | Result |
|---|---|
| Same key, same reservation | Same order returned |
| Same key, different reservation | 422 `idempotency_key_reused` |
| New key, reservation that already has an order | Same order returned |
| Same webhook delivered twice | Recorded once in `webhook_inbox`, applied once |
| Same charge requested twice | Same charge returned |
| Same order event consumed twice | Recorded once in `notification.sent` |
| Old or repeated stock event | Ignored because its version is not newer |

### 4.8 Payment webhook security

The header is `X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`.
A missing, wrong or older than 300 s signature gets 401. The secret comes from configuration
(`PAYMENT_WEBHOOK_SECRET` in `deploy/.env`), not from the source code.

The mock provider can delay, fail, drop or duplicate webhooks, and retries undelivered ones.
The rates are set by the `PAYMENT_*` variables.

### 4.9 Events: from database to consumers

```mermaid
sequenceDiagram
    participant S as Service
    participant DB as PostgreSQL
    participant W as Outbox relay
    participant Q as SQS FIFO
    participant C as Consumer

    S->>DB: change data and insert outbox row, one transaction
    W->>DB: read unpublished rows in order
    W->>Q: send batch
    W->>DB: mark published
    C->>Q: receive
    C->>C: apply, ignoring duplicates and old versions
    C->>Q: delete
```

- **No lost events:** the change and its event are saved together. If the queue is down, rows wait.
- **At least once:** an event can be sent twice, so consumers are idempotent.
- **Order per product:** stock events are grouped by `store:product`.
- **Bad messages:** after 5 failed receives a message moves to a dead-letter queue.

| Event | Published when | Consumer |
|---|---|---|
| `stock.seeded` | Test setup | Catalog |
| `stock.reserved` | Units held | Catalog |
| `stock.confirmed` | Units sold | Catalog |
| `stock.released` | Hold released | Catalog |
| `stock.expired` | Hold timed out | Catalog |
| `stock.updated` | Flash setting changed | Catalog |
| `order.confirmed` | Order paid | Notification |
| `order.failed` | Order failed (not for an unusable reservation) | Notification |

Schemas are in [events.md](specs/001-flash-sale-core/contracts/events.md). The notification is a
log line. No email or SMS is sent.

### 4.10 Rebuild the product list (replay)

Run `python -m src.jobs.replay` in a catalog container.

1. Start a new, empty copy of the product list.
2. Read all retained inventory events page by page from `GET /internal/events`.
3. Apply them to the new copy. Live events go to both copies meanwhile.
4. Switch readers to the new copy and delete the old one.

The old list keeps serving until the switch. If the rebuild fails, nothing changes.

### 4.11 Spike protection

A request passes these checks in order:

| Check | Default | Applies to | When exceeded |
|---|---|---|---|
| Requests in progress, per process | 500 | Product list, reserve, checkout, orders | 429 |
| Overall rate, per service | 8,000 per s | Same | 429 |
| Rate per client address | 5,000 per s | Same | 429 |
| Rate per shopper | 20 per s, burst 40 | Reserve, checkout, orders | 429 |
| Waiting room (every product unless turned off) | 200 per s per product | Reserve | 429 with queue wait |
| Wait for a database connection | 2 s | Any database request | 429 |

Every 429 carries `Retry-After`. Health checks, internal calls, the webhook and test setup are not
capped or rate limited, so accepted orders can still finish.

**Waiting room:** a shopper gets a numbered ticket on first arrival and keeps it when retrying, so
shoppers are admitted in arrival order. Every product is a flash product by default, including
ones created by test setup. Turn a product's waiting room off (or back `on`) with:

```bash
docker compose -f deploy/docker-compose.yml exec inventory-api python -m src.jobs.set_flash <store_id> <product_id> off
```

If Redis is down, rate limits and the waiting room let requests through.

### 4.12 Background jobs

| Job | Runs in | How often | Purpose |
|---|---|---|---|
| Expiry | Inventory worker | 1 s | Return expired holds to stock |
| Reconcile | Inventory worker | 5 s | Correct the sold-out counters |
| Flash sync | Inventory worker | 5 s | Restore the flash product list in Redis |
| Saga recovery | Checkout worker | 1 s | Time out and resume orders |
| Outbox relay | Inventory and checkout workers | 0.2 s | Publish events |

### 4.13 Logging and tracing

Logs are JSON lines. Each request gets an `X-Correlation-ID` (or keeps the caller's), which follows
it to other services, the order, its events and the consumers. Secrets and tokens are redacted.

## 5. Running it locally

```bash
docker compose -f deploy/docker-compose.yml up --build
```

Settings come from `deploy/.env` (see [deploy/.env.example](deploy/.env.example)). The gateway is at
`http://localhost:8080`. See [README.md](README.md) for more.

## 6. Status and known limits

**Built:** reservations, checkout saga, mock payments, events and replay, product list,
notifications, spike protection.

**Deployed:** all services on one EC2 host with AWS SQS, behind HTTPS (see the README).

**Not built yet:** metrics, dashboard, AI ops assistant, demo web app, and a load test on the
deployment.

**Known limits:**

- On a local machine, one inventory process handled about 500 to 660 reservations per second in
  recent runs, with p95 of 1 to 1.9 s. This is far below the 5,000 per second and 500 ms targets.
- The hot-product run sold exactly the stock available, but 0.2% to 1.8% of requests got 429.
- Events use ElasticMQ locally and AWS SQS on the deployment.
- The deployment is a single host: if it stops, everything stops, and the database is on its disk
  with no backup.
- Charges in the mock payment provider are lost on restart. The order then times out.
