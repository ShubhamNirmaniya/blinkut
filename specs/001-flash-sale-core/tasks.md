# Tasks: Flash Sale Core Rebuild

**Input**: [plan.md](./plan.md), [spec.md](./spec.md), [research.md](./research.md),
[data-model.md](./data-model.md), [contracts/](./contracts/), [quickstart.md](./quickstart.md)

**Tests**: Included, because the constitution requires them. Within each story, write the tests
first and see them fail.

**Format**: `[ID] [P?] [Story?] Description`. `[P]` means it can run in parallel with its
neighbours: different files and no dependency between them.

## Phase 1: Setup

- [X] T001 Create the folder tree from plan.md under `backend/src/`, `backend/tests/{unit,contract,integration}/`, `backend/migrations/`, `deploy/`, `loadtest/`, with `__init__.py` files
- [X] T002 Move the untested draft from root `src/`, `tests/`, `scripts/`, `requirements*.txt`, `pytest.ini` and `.env.example` into `backend/`; delete the root copies (`.venv/` kept and reused, as the owner asked)
- [X] T003 Define dependencies with pinned versions in `backend/pyproject.toml` (research.md R1) and remove the draft `requirements*.txt` and `pytest.ini`
- [X] T004 Configure ruff, mypy (strict) and pytest in `backend/pyproject.toml`
- [X] T005 [P] Create the Angular 21 app (standalone, strict, routing) in `frontend/`
- [X] T006 [P] Create `deploy/docker-compose.data.yml` (PostgreSQL, Redis, ElasticMQ) and `deploy/elasticmq.conf` with both FIFO queues and dead-letter queues from contracts/events.md
- [X] T007 [P] Update `.gitignore` (Python, Node, `.env`) and write `deploy/.env.example` with every setting and placeholder secrets

## Phase 2: Foundational (blocks all stories)

- [X] T008 Implement per-service settings in `backend/src/base/config.py`, extending the draft
- [X] T009 [P] Extend JSON logging and correlation id propagation (HTTP headers and event envelope) in `backend/src/base/logging.py`, with secret redaction
- [X] T010 [P] Implement the error contract and exception handlers (contracts/openapi.yaml `Error`) in `backend/src/base/errors.py`
- [X] T011 [P] Implement async SQL engine, per-schema session and transaction helpers in `backend/src/base/sql.py`
- [X] T012 [P] Implement the Redis client and Lua script loader in `backend/src/base/redis.py`
- [X] T013 [P] Implement the SQS send, receive, delete and batch client in `backend/src/base/sqs.py`
- [X] T014 [P] Implement shopper JWT issue and verify, and service token check, in `backend/src/base/auth.py`
- [X] T015 [P] Define the event envelope and `stock.*` and `order.*` payloads from contracts/events.md in `backend/src/models/events.py`
- [X] T016 Implement `SERVICE_NAME` and `PROCESS_ROLE` (`api` or `worker`) selection, middleware, lifespan and `/healthz` in `backend/src/main.py`, and a worker runner in `backend/src/jobs/runner.py` that supervises the service's jobs and SQS consumers (plan.md processes table)
- [X] T017 Set up Alembic with one PostgreSQL schema and role per service in `backend/migrations/env.py`
- [X] T018 Add `backend/tests/conftest.py` fixtures for PostgreSQL, Redis and ElasticMQ, with isolation between tests
- [X] T019 [P] Write unit tests for auth, errors and logging redaction in `backend/tests/unit/test_base.py`
- [X] T020 Add `deploy/Dockerfile.backend` and `.github/workflows/ci.yml` running ruff, mypy and pytest, with `deploy/docker-compose.data.yml` started first

**Checkpoint**: an empty service starts, logs JSON and passes CI.

## Phase 3: US1 Reserve without overselling (P1) 🎯 MVP

**Goal**: shoppers reserve stock that can never be promised twice.

**Independent test**: seed 100 units, send 5,000 concurrent reservations; at most 100 succeed.

- [X] T021 [P] [US1] Contract tests for reserve and eval setup (200, 401, 404, 409, 422, flag off) in `backend/tests/contract/test_reserve_api.py`
- [X] T022 [P] [US1] Concurrency test asserting no oversell, including with a wrong or empty Redis counter, in `backend/tests/integration/test_oversell.py`
- [X] T023 [P] [US1] Tests for expiry and for confirm, release and expiry races in `backend/tests/integration/test_reservation_lifecycle.py`
- [X] T024 [P] [US1] Unit tests for the inventory SQL repository, admission counter (stubbed clients) and eval setup service, including counter reset on reseed, in `backend/tests/unit/test_inventory_repositories.py` and `test_eval_setup.py`
- [X] T025 [P] [US1] Domain rules for stock and reservation in `backend/src/models/inventory.py` (data-model.md `reservation.qty`, `reservation.status`, `stock.is_flash`)
- [X] T026 [US1] Migration for `stock`, `reservation` and `outbox` in `backend/migrations/versions/001_inventory.py` (data-model.md `stock.total`, `stock.held`, `stock.sold`, `stock.version`)
- [X] T027 [US1] Repository and admission counter interfaces in `backend/src/dals/inventory/interface.py`
- [X] T028 [US1] SQL implementation in `backend/src/dals/inventory/sql.py`: conditional reserve; idempotent hold (returns `qty`), confirm, release, expire. Every change locks the stock row before inserting its outbox row (research.md R3)
- [X] T029 [P] [US1] Redis implementation of the admission counter interface (research.md R2) in `backend/src/dals/inventory/admission.py`
- [X] T030 [US1] Reservation use cases with unit tests in `backend/src/service/inventory.py` and `backend/tests/unit/test_inventory_service.py`
- [X] T031 [US1] Public reserve route and internal hold, confirm, release routes in `backend/src/routers/inventory.py`
- [X] T032 [US1] Eval setup behind `EVAL_SETUP_ENABLED` (reseed, clear reservations, reset the admission counter to the new availability, emit `stock.seeded`, mint tokens) in `backend/src/service/eval_setup.py` and `backend/src/routers/eval.py`
- [X] T033 [P] [US1] Expiry job (within 10 seconds) in `backend/src/jobs/expiry.py`
- [X] T034 [P] [US1] Counter reconcile job in `backend/src/jobs/reconcile.py`
- [X] T035 [US1] Register expiry and reconcile in `backend/src/jobs/runner.py` and add inventory `api` and `worker` containers to `deploy/docker-compose.yml`

**Checkpoint**: run T022 repeatedly; then load test reserve alone to find the hot-row limit
before building further (plan.md, delivery order).

## Phase 4: US2 Pay and get a confirmed order (P1)

**Goal**: reservation → pending order → `CONFIRMED` or `FAILED`, using our own payment service.

**Independent test**: deliver success, failure and no webhook; check order status and stock.

### Custom payment service (demo)

- [X] T036 [US2] Fit the moved draft to `base/` (errors, logging, settings), split the repository interface from its implementation into `backend/src/dals/payment/{interface,memory}.py`, keep one charge per order (data-model.md `charge.order_id`), and get all payment tests passing, adding repository unit tests in `backend/tests/unit/test_payment_repository.py`
- [X] T037 [US2] Run and fix the demo (success, failure, timeout, retry, duplicate, forged) in `backend/scripts/demo_payment.py`, and document it in `docs/events/payment-webhook.md`

### Checkout

- [X] T038 [P] [US2] Contract tests for checkout, orders and webhook in `backend/tests/contract/test_checkout_api.py`
- [X] T039 [P] [US2] Saga tests (success, failure, timeout, late success, duplicate, bad and stale signature, restart, concurrent keys, other shopper) in `backend/tests/integration/test_saga.py`
- [X] T040 [P] [US2] Unit tests for the checkout repository (stubbed session) and webhook service, including late success before and after release and a refused hold, in `backend/tests/unit/test_checkout_repository.py` and `test_payment_webhook.py`
- [X] T041 [P] [US2] Order state machine in `backend/src/models/order.py` (data-model.md `order.status`, `order.step`)
- [X] T042 [US2] Migration for `order`, `idempotency_record`, `webhook_inbox`, `outbox` in `backend/migrations/versions/002_checkout.py` (data-model.md `order.reservation_id`, `idempotency_record.key`, `idempotency_record.request_hash`, `webhook_inbox.event_id`)
- [X] T043 [US2] Repository interface and SQL implementation in `backend/src/dals/checkout/interface.py` and `sql.py`
- [X] T044 [P] [US2] Inventory and payment HTTP clients with timeouts and retries behind interfaces in `backend/src/base/clients.py`
- [X] T045 [US2] Saga orchestrator with unit tests in `backend/src/service/checkout.py` and `backend/tests/unit/test_checkout_service.py`: amount is `CHECKOUT_UNIT_PRICE_MINOR` x `qty`; hold until deadline plus grace; a refused hold answers `409` on every repeat; store and restore `order.correlation_id`
- [X] T046 [US2] Webhook handling with alias parsing (spec.md External Contract) in `backend/src/service/payment_webhook.py`: success wins if it moves the order to `CONFIRMING` before recovery moves it to `RELEASING`; log under the order's correlation id
- [X] T047 [US2] Checkout, order and webhook routes in `backend/src/routers/checkout.py`
- [X] T048 [US2] Recovery job for deadlines and unfinished steps in `backend/src/jobs/saga_recovery.py`, registered in `backend/src/jobs/runner.py`
- [X] T049 [US2] Add checkout `api` and `worker` and the payment service to `deploy/docker-compose.yml`, with `deploy/Caddyfile` routing that hides internal and mock-payment paths

**Checkpoint**: reserve → checkout → `CONFIRMED` works end to end.

## Phase 5: US4 Stock matches the shelves (P2)

Comes before US3 because US3 needs the product list to exist.

**Goal**: the product list follows stock within 5 seconds, and shoppers are notified once.

**Independent test**: change stock and time the product list; replay and compare with inventory.

- [X] T050 [P] [US4] Contract test for the products endpoint in `backend/tests/contract/test_catalog_api.py`
- [X] T051 [P] [US4] Tests for duplicates, reordering, late-committing outbox rows, broker outage, dead-letter, single notification, replay with no empty catalog, and product list lag under 5 seconds, in `backend/tests/integration/test_events.py`
- [X] T052 [P] [US4] Unit tests for catalog and notification services and repositories (stubbed clients) in `backend/tests/unit/test_catalog.py` and `test_notification.py`
- [X] T053 [US4] Outbox relay with advisory lock and ordered FIFO batches, selecting all unpublished rows (never "after the last id"), in `backend/src/jobs/outbox_relay.py`, registered for inventory and checkout in `backend/src/jobs/runner.py`
- [X] T054 [P] [US4] Catalog view interface in `backend/src/dals/catalog/interface.py` and Redis implementation with version-checked updates and switchable namespaces in `backend/src/dals/catalog/redis.py` (data-model.md Catalog `version`)
- [X] T055 [US4] Catalog use cases and public route in `backend/src/service/catalog.py` and `backend/src/routers/catalog.py`
- [X] T056 [US4] Stock event consumer (newest version per batch, writes to the live and any rebuilding view) in `backend/src/handlers/stock_events.py`, registered in `backend/src/jobs/runner.py`
- [X] T057 [P] [US4] Migration for `sent` in `backend/migrations/versions/003_notification.py`, interface in `backend/src/dals/notification/interface.py` and implementation in `sql.py` (data-model.md `sent.event_id`)
- [X] T058 [US4] Notification service and consumer (records and logs) in `backend/src/service/notification.py` and `backend/src/handlers/order_events.py`, registered in `backend/src/jobs/runner.py`
- [X] T059 [US4] Replay: paged internal event feed in `backend/src/routers/inventory.py`, and a catalog command in `backend/src/jobs/replay.py` that builds a new view from it and then switches to it
- [X] T060 [US4] Add catalog and notification `api`/`worker` containers to `deploy/docker-compose.yml` and `deploy/Caddyfile`

## Phase 6: US3 Stay up through the spike (P2)

**Goal**: excess demand gets `429` with `Retry-After`, never a crash.

**Independent test**: exceed capacity and stop inventory; browsing still works.

- [X] T061 [P] [US3] Tests for rate limits, waiting-room order and place keeping, shedding in `backend/tests/integration/test_protection.py`
- [X] T062 [P] [US3] Test that browsing works with inventory down, and with Redis down from the last cached copy, in `backend/tests/integration/test_catalog_resilience.py`
- [X] T063 [P] [US3] Token-bucket limiter (per shopper, per address, overall) in `backend/src/base/rate_limit.py`
- [X] T064 [P] [US3] Waiting room, only for flash products (data-model.md `stock.is_flash`), in `backend/src/base/waiting_room.py`, with the flash setting command in `backend/src/jobs/set_flash.py`
- [X] T065 [P] [US3] In-flight cap and pool timeout shedding in `backend/src/base/backpressure.py`
- [X] T066 [US3] Wire the protections into `backend/src/main.py` and `backend/src/routers/inventory.py`; exempt the payment webhook and eval setup from rate limits and the waiting room; make every limit configurable; fail open if Redis is down
- [X] T067 [US3] Add the 1-second cache and stale fallback in `backend/src/service/catalog.py`

## Phase 7: US5 Explain an incident (P3)

**Goal**: dashboard plus a read-only assistant that answers from logs and metrics.

**Independent test**: inject a payment failure burst and ask why errors spiked.

- [ ] T068 [P] [US5] Tests for correlation id across services and events in `backend/tests/integration/test_tracing.py`
- [ ] T069 [P] [US5] Tests for MCP tools, including "no anomaly" and no secrets in output, in `backend/tests/unit/test_ai_ops.py`
- [ ] T070 [P] [US5] Incident test: inject a payment failure burst, call the MCP tools and assert the cause and evidence within 1 minute, in `backend/tests/integration/test_incident.py`
- [ ] T071 [US5] RED metrics and `/metrics` in `backend/src/base/metrics.py`, wired in `backend/src/main.py`
- [ ] T072 [P] [US5] Prometheus, Loki, Alloy and Grafana in `deploy/docker-compose.yml` and `deploy/observability/`
- [ ] T073 [P] [US5] RED dashboard in `deploy/observability/grafana/red-dashboard.json`
- [ ] T074 [US5] Read-only MCP server (errors in window, metric series, trace by correlation id, incident summary) in `backend/src/ai_ops/server.py`; document in `docs/ai-ops.md` how to connect it to the deployment over a private tunnel

## Phase 8: US6 Prove it under load (P3)

**Goal**: a deployed system with a repeatable load report.

**Independent test**: run the script against the deployment from a clean seed.

- [ ] T075 [US6] k6 script (20 products, 50,000 units, plus one-product hammer; reports req/s, p95, error rate, `oversell_count` and sampled product list lag) in `loadtest/flash_sale.js`
- [ ] T076 [P] [US6] Read-only oversell verification query in `loadtest/verify_oversell.sql`
- [ ] T077 [US6] Deployment files for one VM with real SQS (queues, dead-letter queues, least-privilege role) in `deploy/aws/`, documented in `docs/deployment.md`
- [ ] T078 [US6] Set `api` replica counts, connection pool sizes and Caddy upstream balancing in `deploy/docker-compose.yml`, keeping one `worker` per service and one payment process; scrape every replica in `deploy/observability/`
- [ ] T079 [US6] With the owner's approval (creates paid AWS resources), deploy with the webhook secret from spec.md, eval setup on, payment failure and drop rates 0 and rate limits raised for grading; record settings in `docs/deployment.md`
- [ ] T080 [US6] Run the load test from a separate machine and save results and tuning notes in `docs/load-test-report.md`

## Phase 9: Demo web app and polish

- [ ] T081 [P] API services, models, token interceptor and error handling, with tests, in `frontend/src/app/core/`
- [ ] T082 [P] Catalog screen with loading, empty and error states, with tests, in `frontend/src/app/features/catalog/`
- [ ] T083 Reserve and checkout screen (reactive form, waiting-room retry), with tests, in `frontend/src/app/features/checkout/`
- [ ] T084 [P] Order status screen, with tests, in `frontend/src/app/features/orders/`
- [ ] T085 Build the app into the gateway image in `deploy/Dockerfile.gateway`
- [ ] T086 [P] Publish final OpenAPI and event schemas in `docs/api/` and add a test that routes match them in `backend/tests/contract/test_openapi.py`
- [ ] T087 [P] Rewrite `README.md` and add `docs/architecture.md` with trade-offs
- [ ] T088 Security pass: secrets only from environment, eval off by default, internal routes unreachable; record in `docs/security.md`
- [ ] T089 Run every scenario in `specs/001-flash-sale-core/quickstart.md` and record results in `docs/validation.md`
- [ ] T090 Confirm the GitHub repository is public and created after the brief unlocked; note it in `README.md`

## Dependencies

```text
Setup → Foundational → US1 → US2 → US4 → US3 → US6
                                 └────→ US5 ─┘
Demo app: needs US1, US2, US4
```

- T036 and T037 (payment demo) need only Phase 2 (T008 to T016), so they can be done early.
- US5 can start once US2 exists; its event tracing test needs US4.

## Parallel examples

| Story | Can run together |
|-------|------------------|
| US1 | T021, T022, T023, T024, T025 |
| US2 | T038, T039, T041, T044 |
| US4 | T050, T051, T054, T057 |
| US3 | T061, T062, T063, T064, T065 |
| US5 | T068, T069, T072, T073 |
| US6 | T076 alongside T075 |

## Implementation strategy

1. **MVP**: Phases 1 to 3. Stop and prove zero oversell.
2. **Sellable flow**: add US2.
3. **Brief complete**: US4, US3, US5, US6. Deploy early to find limits.
4. **Demo app and polish** last; the graders test the API.

Commit after each task or small group.
