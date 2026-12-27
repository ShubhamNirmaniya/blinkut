# Research and Decisions: Flash Sale Core

Items marked *to verify* rest on general knowledge or need measuring; the rest were checked on
2026-12-26 or follow from the spec.

## R1. Runtime and libraries

- **Decision**: Python 3.12, FastAPI, Pydantic v2 and pydantic-settings, SQLAlchemy 2 (async) with
  asyncpg, Alembic, redis-py, aioboto3, httpx, PyJWT, prometheus-client. Pin exact versions in a
  lock file.
- **Rationale**: Async I/O suits many short, I/O-bound requests. FastAPI produces OpenAPI from the
  Pydantic contracts, which covers FR-002.
- **Alternatives**: Django (heavier, ORM models tend to leak into contracts); Celery for background
  work (needs its own broker semantics; simple asyncio loops are enough here).

## R2. No oversell (FR-006)

- **Decision**: PostgreSQL is the source of truth. A reservation is one statement that
  conditionally increments `held` only if `held + sold + qty <= total`, and inserts the reservation
  and outbox row from that result. A database `CHECK` constraint enforces the same rule. A Redis
  counter in front rejects obvious sold-out requests without touching the database.
- **Rationale**: The invariant holds even if Redis is wrong or empty. A counter that drifts can
  only cause false "sold out" answers, which a reconcile job corrects every few seconds.
- **Alternatives**: `SELECT ... FOR UPDATE` then update (longer lock); Redis as source of truth
  (losing it loses sales records); stock split into several rows (more throughput, more
  complexity; use only if load tests show the single row is the limit).

## R3. Outbox relay and ordering (FR-017 to FR-019)

- **Decision**: One relay per producing service, holding a database advisory lock, publishes outbox
  all unpublished rows, in id order, to SQS FIFO with message group `store_id:product_id`. Events carry a full stock
  snapshot and a per-stock `version`. Every change locks the stock row before inserting its outbox
  row.
- **Rationale**: The stock row lock serialises writes per product, so outbox order matches commit
  order for that product. Consumers apply an event only if its version is newer, which makes them
  idempotent and order-safe.
- **Alternatives**: Change data capture (more infrastructure); several relays with `SKIP LOCKED`
  (can reorder).

## R4. SQS throughput

- **Decision**: FIFO queues in high-throughput mode, batches of 10, one dead-letter queue per
  queue. Region `ap-south-1`.
- **Rationale**: The default FIFO quota is 300 calls per second per action. High-throughput mode
  is far higher; the latest Mumbai figure found was 4,500 calls per second, from
  [an AWS announcement in 2023](https://aws.amazon.com/about-aws/whats-new/2023/08/amazon-sqs-increased-throughput-quota-fifo-high-throughput-mode/).
  *To verify* in Service Quotas. Only successful stock changes emit events, so sold-out traffic
  adds no queue load.
- **Note**: One hot product is one message group and is consumed in sequence. The catalog applies
  only the newest version in each batch. *To verify* by measuring lag under load (SC-005).

## R5. Local SQS

- **Decision**: ElasticMQ in Docker for development and integration tests; real SQS in deployment.
- **Rationale**: LocalStack
  [now requires an auth token](https://blog.localstack.cloud/localstack-for-aws-release-2026-03-0/).
  ElasticMQ is free and supports FIFO queues (*to verify* against our queue settings).

## R6. Checkout saga (FR-010 to FR-016)

- **Decision**: An orchestrated saga stored on the order row, advanced by the request, the webhook
  and a recovery loop. Inventory is called over HTTP with timeouts; hold, confirm and release are
  idempotent by reservation id.
- **Rationale**: One place to reason about state and timeouts; survives restarts.
- **Alternatives**: Choreography over events (harder to trace and to time out); a workflow engine
  (too much for three steps).

## R7. Spike protection (FR-023 to FR-027)

- **Decision**: Token buckets and the waiting room are Redis Lua scripts used by service
  middleware. Each service caps in-flight requests and answers `429` with `Retry-After` when full.
  The catalog serves only from its Redis view plus a 1-second in-process cache, and serves the last
  cached copy if Redis fails.
- **Rationale**: The catalog has no runtime dependency on inventory, so FR-027 holds by design.

## R8. Gateway and authentication

- **Decision**: Caddy routes one public origin to the services and serves the built frontend.
  Shoppers use signed, expiring JWTs checked by each service; service-to-service calls use a
  separate service token on routes the gateway does not expose.
- **Rationale**: No lookup per request. Test setup can mint tokens without a user store.

## R9. Frontend

- **Decision**: Angular 21, standalone components, strict mode.
- **Rationale**: The installed Node 22.20 runs Angular 21. The latest, Angular 22, needs Node
  22.22.3 or newer.

## R10. Custom payment service

- **Decision**: Our own mock provider as a separate service: accepts charges and later sends signed
  webhooks that can be delayed, failed, dropped or duplicated, with per-charge demo overrides.
  Charges are kept in memory.
- **Rationale**: Requested for demonstration and required by FR-012. A lost charge after a restart
  is covered by the checkout payment deadline.

## R11. Observability and AI ops (FR-030 to FR-033)

- **Decision**: JSON logs to stdout, collected by Grafana Alloy into Loki; Prometheus metrics;
  Grafana dashboard; a read-only MCP server with tools to query error logs, metrics and a
  correlation id over a time window.
- **Rationale**: The brief accepts an MCP server, so no model API key is needed in the deployment.
  Alloy is used because Promtail is no longer maintained (*to verify*).

## R12. Load test

- **Decision**: k6, run from a machine separate from the deployment.
- **Rationale**: Locust would need many workers to generate 5,000 requests per second.

## R13. Deployment

- **Decision**: One AWS VM in `ap-south-1` running Docker Compose, with real SQS through an
  instance role limited to the project's queues.
- **Rationale**: Smallest setup that meets the brief, and next to the queues.
- **Alternatives**: ECS or Kubernetes (scales out, much more setup). Services are stateless apart
  from the data stores, so moving later needs no redesign.
- **Open**: VM size and cost are chosen after the first load test. SC-002 (5,000 requests per
  second) is *not proven* until measured.
