# Quickstart and Validation

These commands describe the finished system. They do not work until the tasks are implemented.

## Prerequisites

Docker Desktop running, Python 3.12, Node 22.20 or newer, and for deployment an AWS account.

## Run locally

```bash
cp deploy/.env.example deploy/.env      # set secrets; EVAL_SETUP_ENABLED=true for tests
docker compose -f deploy/docker-compose.yml up --build
```

The app and API are served at `http://localhost:8080`. Locally, ElasticMQ replaces SQS.

## Test

```bash
cd backend && pytest            # unit, contract, integration (needs the data containers)
cd frontend && npm test
```

## Validation scenarios

Contracts: [openapi.yaml](./contracts/openapi.yaml), [events.md](./contracts/events.md).

| # | Do | Expect |
|---|----|--------|
| 1 | Seed 100 units with 1,000 users, then reserve concurrently | At most 100 successes; the rest `409` or `429` |
| 2 | Reserve, check out with a key, repeat the call | Same order id both times |
| 3 | Deliver a success webhook | `CONFIRMED` |
| 4 | Charge with `failure`, then with `timeout` | `FAILED`; units available again |
| 5 | Send a success after a timeout | Stays `FAILED`; `refund_due` recorded |
| 6 | Send a badly signed or stale webhook | `401`; nothing changes |
| 7 | Watch the product list after a reservation | New availability within 5 seconds |
| 8 | Stop the inventory container, browse | Product list still loads |
| 9 | Stop SQS, reserve, restart it | Reservation succeeds; events arrive afterwards |
| 10 | Run the replay job | Product list matches inventory |
| 11 | Ask the MCP server about an injected failure | Correct cause, with log and metric evidence |

## Load test

```bash
k6 run -e BASE_URL=https://<deployment> loadtest/flash_sale.js
```

The report must show requests per second, p95, error rate and `oversell_count: 0`.
