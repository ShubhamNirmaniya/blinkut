# Implementation Plan: Flash Sale Core Rebuild

**Branch**: `001-flash-sale-core` | **Date**: 2026-12-26 | **Spec**: [spec.md](./spec.md)

## Summary

Five small Python services behind one gateway, plus an Angular demo app. PostgreSQL holds the truth
for stock and orders; a conditional update and a database constraint prevent oversell. Changes are
published through an outbox to SQS FIFO; the catalog serves a Redis read view. Checkout runs a
persisted saga against inventory and our own mock payment service. Decisions are in
[research.md](./research.md), diagrams in [architecture.md](./architecture.md).

## Technical Context

**Language/Version**: Python 3.12; TypeScript with Angular 21

**Primary Dependencies**: FastAPI, Pydantic v2, SQLAlchemy 2 (async), asyncpg, Alembic, redis-py,
aioboto3, httpx, PyJWT, prometheus-client, MCP Python SDK

**Storage**: PostgreSQL (one schema per service), Redis, AWS SQS FIFO (ElasticMQ locally)

**Testing**: pytest (unit, contract, integration against containers), Angular's default Vitest
runner, k6 for load

**Target Platform**: Linux containers; one AWS VM in `ap-south-1`

**Project Type**: Web application (backend services and frontend)

**Performance Goals**: 5,000 requests per second; p95 under 500 ms (reserve) and 200 ms (catalog);
read view within 5 seconds

**Constraints**: Zero oversell; fixed external contract; AWS SQS with outbox and CQRS

**Scale/Scope**: 500 stores; 20 flash products; 50,000 units; three demo screens

## Constitution Check

| Principle | How the plan satisfies it | Result |
|-----------|---------------------------|--------|
| I. Clean Architecture | routers/handlers/jobs → service → interfaces; `models/` has no infrastructure imports | Pass |
| II. Python standards | Type hints, lint and type check in CI, async for I/O | Pass |
| III. Pydantic contracts | Separate request, response, event and database shapes | Pass |
| IV. Repository pattern | Interfaces in `dals/`, implementations beside them, injected at startup | Pass |
| V. Angular standards | Standalone, strict, API services, reactive forms, error and empty states | Pass |
| VI. SOLID, KISS, YAGNI | No workflow engine, ORM entities or extra brokers | Pass, see below |
| VII. Testing | Unit, contract, integration, concurrency and Angular tests | Pass |
| VIII. Security | Signed tokens and webhooks, secrets from environment, eval off by default | Pass |

Re-checked after design: no change.

## Project Structure

### Documentation (this feature)

```text
specs/001-flash-sale-core/
├── spec.md  plan.md  research.md  data-model.md  quickstart.md  architecture.md
├── contracts/   openapi.yaml, events.md
└── tasks.md     # created by /speckit-tasks
```

### Source Code (repository root)

```text
backend/
├── src/
│   ├── main.py       # entry point; SERVICE_NAME selects which service starts
│   ├── models/       # domain rules and Pydantic contracts
│   ├── base/         # config, logging, SQL, Redis, SQS, auth, signing, limits
│   ├── dals/         # repository interfaces and implementations
│   ├── service/      # use cases: catalog, inventory, checkout, notification, payment
│   ├── routers/      # API controllers
│   ├── jobs/         # outbox relay, expiry, saga recovery, reconcile, replay, webhook delivery
│   ├── handlers/     # SQS consumers
│   └── ai_ops/       # read-only MCP server
├── tests/            # unit/  contract/  integration/
└── migrations/
frontend/
└── src/
    └── app/
        ├── core/     # API services, auth interceptor, error handling
        ├── shared/   # reusable components
        └── features/ # catalog/  checkout/  orders/
deploy/               # Dockerfiles, compose, Caddyfile, Prometheus, Loki, Grafana
loadtest/             # k6 scripts
docs/
```

**Structure Decision**: `backend/src` and `frontend/src` as requested, keeping the brief's backend
folders inside `backend/src`. Frontend tests sit beside their components, as Angular does by default.

| Service | `api` process (replicas allowed) | `worker` process (exactly one) |
|---------|----------------------------------|--------------------------------|
| catalog | products | consumes stock events |
| inventory | reserve, eval setup, internal saga and event feed | outbox relay, expiry, reconcile |
| checkout | checkout, orders, webhook | outbox relay, saga recovery |
| notification | health and metrics only | consumes order events |
| payment (mock) | charges and webhook delivery, one process only | none |

`SERVICE_NAME` and `PROCESS_ROLE` select what a container runs. Every process serves health and
metrics. Scale by adding `api` containers, each a single process.

Replay is an operator command in catalog: it reads inventory's event feed into a new view and then
switches to it. Browsing still never calls inventory.

## Delivery order

1. Skeleton, shared `base/`, compose and the payment service.
2. Inventory reserve with the oversell test, then eval setup.
3. Checkout saga and webhook.
4. Outbox, catalog view, notification, replay.
5. Spike protection.
6. Frontend demo.
7. Observability and MCP server.
8. Deployment and load test.

Run an early load test after step 3 to find the reservation limit before building on it.

## Existing draft code

A payment service draft was written to root-level `src/`, `tests/` and `scripts/` before this plan,
and the run was stopped during dependency installation. **It has never been executed or tested.**
Step 1 moves it under `backend/`, checks it and fixes what fails. It also changed `README.md`.

## Risks

- **Grader webhooks**: the body shape is a guess. Our mock may also answer first with a failure;
  set its failure and drop rates to 0 while graders run.
- **Rate limits**: per-shopper and per-address limits must be configurable high enough that the
  graders' test is not throttled.
- **Single VM**: a single point of failure and a throughput ceiling; 5,000 requests per second is
  unproven until measured.

## Complexity Tracking

| Choice | Why Needed | Simpler Alternative Rejected Because |
|--------|------------|--------------------------------------|
| Five deployables | Brief needs 3+ services and a worker; demo needs its own payment service | One app fails M1 and couples failures |
| One codebase and database server for all | Less setup and cost | Trade-off: services share releases and one outage; schemas and roles keep data separate |
| Redis counter in front of stock | Keeps sold-out traffic off the hot row | Database only would spend locks on rejections |
