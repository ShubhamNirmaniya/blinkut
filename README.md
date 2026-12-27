# blinkut

Flash sale core for 500 dark stores. Design documents are in
[specs/001-flash-sale-core](specs/001-flash-sale-core/).

## Status

| Part | State |
|------|-------|
| Reservation with no oversell, expiry, test setup hook | Working |
| Checkout saga, orders, signed payment webhook, mock payment provider | Working |
| Events through SQS (outbox), product list, notification, catalog replay | Working locally |
| Rate limits, waiting room for flash products, shedding, cached product list | Working locally |
| Observability, deployment | Not built |
| Angular app | Empty scaffold |

## Run the stack

Needs Docker. Copy `deploy/.env.example` to `deploy/.env` and set the values, then:

```bash
docker compose -f deploy/docker-compose.yml up -d --build --wait
```

The API is at `http://localhost:8080`, served by a gateway that exposes only the public routes.
Interactive docs are on each service: inventory at `http://localhost:8081/docs`, checkout at
`http://localhost:8082/docs`, catalog at `http://localhost:8083/docs`. The product list is
`GET /api/stores/{storeId}/products`. Set `EVAL_SETUP_ENABLED=true` to use `POST /api/eval/setup`.

Rebuild the product list from inventory's retained events (it stays readable meanwhile):

```bash
docker compose -f deploy/docker-compose.yml exec catalog-api python -m src.jobs.replay
```

## Spike protection

Excess requests get `429` with `Retry-After`. Limits are set in `deploy/.env` (see
`deploy/.env.example`). Every product is a flash product, with a waiting room, unless you turn it off (or back `on`):

```bash
docker compose -f deploy/docker-compose.yml exec inventory-api python -m src.jobs.set_flash <store_id> <product_id> off
```

## Develop and test

```bash
python -m venv .venv
.venv/Scripts/activate            # macOS/Linux: source .venv/bin/activate
pip install -e "backend[dev]"
docker compose -f deploy/docker-compose.data.yml up -d --wait
cd backend
pytest && ruff check . && mypy
python -m scripts.demo_payment    # mock payment demo
```

Tests expect the database password `local-only` (the data compose default); set `TEST_DB_PASSWORD`
if yours differs. Frontend: `cd frontend && npm ci && npm test && npm run build`.

## Debugging with logs

Every service writes JSON lines with `time`, `level`, `service`, `correlation_id` and `message`.
Each response carries an `X-Correlation-ID` header. Send your own to make a request easy to find.

```bash
# Everything that happened for one purchase, across services (on the server use
# `bash deploy/aws/compose.sh logs` in place of `docker compose -f ... logs`).
docker compose -f deploy/docker-compose.yml logs --no-log-prefix | grep '"correlation_id": "<id>"' | sort

# Only warnings and errors
docker compose -f deploy/docker-compose.yml logs --no-log-prefix --since 10m | grep -E '"level": "(WARNING|ERROR)"'
```

A reserve and a checkout are separate requests with separate ids. Search for the `reservation_id`
to link them, or send the same `X-Correlation-ID` on both.

| Level | Used for |
|---|---|
| `DEBUG` | Events published, health checks |
| `INFO` | Requests and business steps, including sold out, queued and rate limited |
| `WARNING` | Failed orders, rejected tokens or signatures, shed requests, other 4xx |
| `ERROR` | 5xx answers and failed jobs, with the stack trace |

Set `LOG_LEVEL` in `deploy/.env` (default `INFO`). Secrets and tokens are redacted.

## Deploy on AWS

Everything runs on one EC2 host, with AWS SQS for the queues. With a configured AWS CLI:

```bash
PAYMENT_WEBHOOK_SECRET=<value from the brief> bash deploy/aws/provision.sh
```

All secrets are kept in SSM Parameter Store under `/blinkut/`, never in the repository or in a\nfile on the host. The webhook secret is only needed on the first run. It creates the queues, an IAM role, a security group (ports 80 and 443 for the gateway, 8081 to 8083 for the APIs), the host and an Elastic
IP. Then run `deploy/aws/bootstrap.sh` on the host as root, through Systems Manager (there is no
SSH), with `SITE_ADDRESS` and `BRANCH` set. To update a running host, pull the branch in
`/opt/blinkut` and run `bash deploy/aws/compose.sh up -d --build`. Use that script for other
compose commands there too.

To remove it all: terminate the instance, release the Elastic IP, and delete the four SQS queues,
the `blinkut-web` security group and the `blinkut-ec2` role and instance profile.

## Load check

```bash
docker run --rm -i -e BASE_URL=http://host.docker.internal:8080 grafana/k6 run - < loadtest/reserve_only.js
```
