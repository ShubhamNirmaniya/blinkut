# Flash Sale Core: Proposed Architecture (for review)

Companion to [spec.md](./spec.md). See [plan.md](./plan.md) for the plan.

**Chosen in planning, not set by the brief:** Angular demo app, Caddy, FastAPI, PostgreSQL, Redis, Prometheus, Loki, Grafana and an
MCP server for AI operations.

## Services

```mermaid
flowchart LR
    client["Angular demo app / load test"]
    provider["Payment service (our mock)"]

    subgraph edge["Edge"]
        gw["Caddy gateway<br/>one public address, routing"]
    end

    subgraph services["Services"]
        catalog["Catalog / read service"]
        inventory["Inventory service<br/>source of truth"]
        checkout["Checkout service<br/>saga orchestrator"]
        notify["Notification worker"]
    end

    subgraph data["Data"]
        redis[("Redis<br/>read model, cache,<br/>limits, queue")]
        invdb[("Inventory DB<br/>stock, reservations, outbox")]
        codb[("Checkout DB<br/>orders, saga, idempotency, outbox")]
    end

    subgraph bus["AWS SQS"]
        stockq[["inventory-events.fifo"]]
        orderq[["order-events.fifo"]]
        dlq[["dead-letter queues"]]
    end

    client --> gw
    gw -->|"GET products"| catalog
    gw -->|"reserve"| inventory
    gw -->|"checkout, orders"| checkout
    checkout -->|"hold, confirm, release"| inventory
    checkout -->|"charge"| provider
    provider -->|"signed webhook"| gw

    catalog --> redis
    inventory --> redis
    checkout --> redis
    inventory --> invdb
    checkout --> codb

    invdb -->|"outbox relay"| stockq
    codb -->|"outbox relay"| orderq
    stockq -->|"project and invalidate"| catalog
    orderq --> notify
    stockq -.-> dlq
    orderq -.-> dlq
```

The catalog never calls inventory synchronously, so browsing survives a slow inventory service.

## Checkout saga

```mermaid
sequenceDiagram
    participant S as Shopper
    participant C as Checkout
    participant I as Inventory
    participant P as Mock payment

    S->>I: POST /api/cart/reserve
    alt stock available
        I-->>S: reservation_id
    else sold out
        I-->>S: 409
    end
    S->>C: POST /api/checkout with Idempotency-Key
    C->>I: extend hold to payment deadline
    C->>C: save order PENDING
    C-->>S: order id, PENDING
    C->>P: charge
    alt success webhook
        P->>C: signed success
        C->>I: confirm
        C->>C: order CONFIRMED
    else failure webhook or deadline passed
        P-->>C: signed failure or silence
        C->>I: release
        C->>C: order FAILED
    end
    S->>C: GET /api/orders/:id
    C-->>S: status
```

If a success arrives after the order has failed, checkout records a refund as due.

## Observability and AI ops

```mermaid
flowchart LR
    svc["All services and workers"] -->|"JSON logs with correlation ID"| loki[("Loki")]
    svc -->|"RED metrics"| prom[("Prometheus")]
    loki --> graf["Grafana dashboard"]
    prom --> graf
    loki --> mcp["AI ops MCP server<br/>read only"]
    prom --> mcp
    op["Operator"] --> graf
    op -->|"why did errors spike at 20:03?"| mcp
```

## Code layout

```mermaid
flowchart LR
    web["frontend/src"] -->|"HTTP"| routers["routers/"] --> service["service/"]
    handlers["handlers/ (SQS)"] --> service
    jobs["jobs/ (expiry, outbox relay)"] --> service
    service --> ports["dals/ interfaces"]
    service --> models["models/ domain rules"]
    impl["dals/ implementations"] --> ports
    impl --> base["base/ (SQL, Redis, SQS)"]
```

Backend folders are under `backend/src`. One codebase; `main.py` starts the service selected by
configuration. Auth, rate limits, the waiting room and load shedding run inside the services.

## Points to review

1. **Hot-row contention.** One product at one store is a single row. A conditional decrement is
   simple and safe; the plan must load test it and decide whether a Redis admission counter is
   needed in front. The database stays the source of truth either way.
2. **SQS ordering.** FIFO queues with a message group per store and product give per-product
   ordering. FIFO throughput limits must be checked; consumers also compare a per-product version
   to drop stale events.
3. **Replay.** SQS deletes consumed messages, so replay reads from the retained outbox tables.
4. **Synchronous calls.** Checkout calls inventory over authenticated HTTP with timeouts and
   retries; all three operations are idempotent.
