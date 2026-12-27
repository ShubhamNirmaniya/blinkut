# Feature Specification: Flash Sale Core Rebuild

**Feature Branch**: `001-flash-sale-core`

**Created**: 2026-12-26

**Status**: Draft

**Input**: User description: "Blinkut runs 500 dark stores. At 8 PM on a festival night it drops
50,000 units of 20 hot products. Last year it oversold 9%, checkout fell over at 3,000 requests
per second, and stock in the app lagged the shelves by minutes. Rebuild the core so it survives
the spike." The full brief's contract, mandatory requirements (M1–M7) and constraints are captured
below.

**Related**: [Architecture diagram (for review)](./architecture.md)

## Clarifications

### Session 2026-12-26

- Q: What JSON body will the payment webhook carry when the graders' tests call it? → A: Unknown. Define `{"event_id", "order_id", "status": "SUCCEEDED" or "FAILED"}` and also accept common variants such as `orderId` or `type: "payment.succeeded"`.
- Q: Should a product seeded through `/api/eval/setup` go through the waiting room? → A: No. The waiting room is off for seeded products unless a separate flash setting turns it on. (Replaced 2026-12-27: every product is a flash product by default, seeded ones included, unless the flash setting turns it off.)
- Q: Must shoppers present a token to browse a store's product list? → A: No. Browsing is public but rate limited; reserve, checkout and order reads need a token.
- Q: If payment succeeds after the order has already timed out and stock is still available, what happens? → A: The order stays closed and a refund is recorded as due.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Reserve a hot product without overselling (Priority: P1)

A shopper taps "add to cart" on a flash product. The stock is held for them for a limited time, or
they are told at once that it is sold out.

**Why this priority**: Overselling (9% last year) caused cancelled orders and angry customers.
Nothing else matters if stock can be promised twice.

**Independent Test**: Seed a known stock for one product at one store, send far more simultaneous
reservation requests than there are units, and count the successes.

**Acceptance Scenarios**:

1. **Given** 100 units in stock, **When** 5,000 shoppers each try to reserve 1 unit at the same
   moment, **Then** no more than 100 reservations succeed and every other request gets a clear
   "sold out" or "try again later" answer.
2. **Given** a sold-out product, **When** a shopper tries to reserve it, **Then** they are told it
   is sold out and no stock changes.
3. **Given** an unpaid reservation, **When** its hold time expires, **Then** the units become
   available to other shoppers.
4. **Given** a request without valid credentials, **When** a reservation is attempted, **Then** it
   is refused.

---

### User Story 2 - Pay for a reservation and get a confirmed order (Priority: P1)

A shopper checks out their reservation. They immediately receive an order, and the order becomes
confirmed once the payment provider reports success. If payment fails or never arrives, the order
is closed and the stock is freed.

**Why this priority**: Reserved stock has no value until it becomes a paid order.

**Independent Test**: Check out a reservation, deliver a success, failure or no payment
notification, and verify the order status and the stock level each time.

**Acceptance Scenarios**:

1. **Given** a live reservation, **When** the shopper checks out, **Then** they receive an order
   with an identifier and a pending status.
2. **Given** a pending order, **When** a validly signed success notification arrives, **Then** the
   order is confirmed and the units are permanently sold.
3. **Given** a pending order, **When** a validly signed failure notification arrives or the payment
   deadline passes, **Then** the order becomes `FAILED` and the units are released once.
4. **Given** a completed checkout, **When** the same request is repeated with the same idempotency
   key, **Then** the same order is returned and nothing is charged or reserved again.
5. **Given** a payment notification already processed, **When** it arrives again, **Then** nothing
   changes.
6. **Given** a notification with a missing, wrong or stale signature, **When** it arrives, **Then**
   it is rejected and no order changes.
7. **Given** an order closed as timed out, **When** a late success notification arrives, **Then**
   the order stays closed even if stock is available, no stock changes, and a refund is recorded
   as due.

---

### User Story 3 - Stay up through the 8 PM spike (Priority: P2)

Shoppers keep browsing and buying while demand far exceeds normal levels. When the system cannot
take more, it turns requests away politely and says when to retry.

**Why this priority**: Checkout collapsing under load lost the whole event last year.

**Independent Test**: Run a load test above last year's peak, then repeat it while stock handling
is deliberately slowed.

**Acceptance Scenarios**:

1. **Given** demand above capacity, **When** a shopper's request cannot be served, **Then** they
   receive a "busy" answer with a retry delay, not a crash or a timeout.
2. **Given** a flash product in high demand, **When** shoppers arrive faster than they can be
   served, **Then** they wait in a queue, are admitted in arrival order, and keep their place when
   they retry.
3. **Given** a shopper or client exceeding its allowed request rate, **When** it sends more,
   **Then** the extra requests are refused with a retry delay.
4. **Given** stock handling is slow or unavailable, **When** shoppers browse a store, **Then** the
   product list still loads.

---

### User Story 4 - See stock that matches the shelves (Priority: P2)

A shopper browsing a store sees product availability that reflects sales and releases within
seconds.

**Why this priority**: Minutes of lag led shoppers to chase stock that no longer existed.

**Independent Test**: Change the stock of a product and time how long the store's product list
takes to reflect it.

**Acceptance Scenarios**:

1. **Given** a reservation, sale, release or restock, **When** 5 seconds have passed, **Then** the
   store's product list shows the new availability.
2. **Given** the same stock change delivered twice or out of order, **When** it is applied, **Then**
   the displayed stock is still correct.
3. **Given** a lost or corrupted product list view, **When** an operator replays the recorded
   events, **Then** the view is rebuilt to match the current stock.
4. **Given** an order reaches a final status, **When** the change is recorded, **Then** the shopper
   is notified exactly once.

---

### User Story 5 - Explain an incident quickly (Priority: P3)

During or after the event, an operator looks at a dashboard and asks in plain language, for
example "why did checkout errors spike at 20:03?", and gets an answer backed by evidence.

**Why this priority**: It shortens incidents but does not itself sell or protect stock.

**Independent Test**: Cause a known failure during a load run, then ask what happened at that time.

**Acceptance Scenarios**:

1. **Given** a single shopper request, **When** an operator searches by its correlation identifier,
   **Then** they see its path through every service, including background processing.
2. **Given** live traffic, **When** the operator opens the dashboard, **Then** request rate, error
   rate and response time are shown for each service.
3. **Given** an injected payment failure burst, **When** the operator asks why checkout errors
   spiked at that time, **Then** the answer names that cause and cites the supporting log entries
   and metrics.
4. **Given** no anomaly in the asked time window, **When** the operator asks, **Then** the answer
   says so and does not invent a cause.

---

### User Story 6 - Prove it under load (Priority: P3)

A reviewer seeds test stock, runs the load test against the live deployment, and reads a report.

**Why this priority**: It is how the result is graded, and it depends on the stories above.

**Independent Test**: Run the load script against the deployment from a clean start.

**Acceptance Scenarios**:

1. **Given** test mode is enabled, **When** the setup call is made, **Then** the requested stock is
   seeded and the requested number of test shoppers with access tokens is returned.
2. **Given** test mode is disabled, **When** the setup call is made, **Then** it is refused and
   nothing changes.
3. **Given** a finished load run, **When** the report is produced, **Then** it shows requests per
   second, 95th percentile response time, error rate and oversell count.

### Edge Cases

- A reservation expires at the same moment the shopper checks out: exactly one outcome wins.
- Payment success arrives at the same moment the payment deadline fires: the units are either sold
  or released, never both.
- A payment notification arrives before the checkout response has reached the shopper, or for an
  unknown order.
- Two checkouts for one reservation with different idempotency keys: only one order is created.
- The same idempotency key is reused for a different reservation: the request is rejected.
- Two identical checkouts arrive simultaneously: one order is created.
- A shopper tries to check out or read another shopper's reservation or order.
- Quantity is zero, negative, huge, or larger than the remaining stock.
- The store or product does not exist.
- The message broker is unavailable: stock changes are still accepted and published later.
- A message keeps failing to process: it is set aside for inspection without blocking other
  products indefinitely or losing the correct order for its product.
- The cache is emptied during the peak: the catalog does not overwhelm its data source.
- Test setup is called again for a product already seeded.

## Requirements *(mandatory)*

### Functional Requirements

**Services, contracts and access (M1)**

- **FR-001**: The system MUST consist of at least three independently deployable services plus a
  message broker, covering catalog reads, inventory, checkout and notification.
- **FR-002**: Every client operation and every event MUST have a published, machine-readable or
  written schema that matches actual behaviour.
- **FR-003**: Reserving, checking out and reading orders MUST require a valid credential. Browsing a
  store's product list is public but rate limited. Calls between services MUST be authenticated.
- **FR-004**: A shopper MUST only be able to act on their own reservations and orders.

**Inventory (M2)**

- **FR-005**: Inventory MUST be the single source of truth for stock per store and product.
- **FR-006**: For each store and product, held plus sold units MUST NEVER exceed the stock
  supplied, under any level of concurrency, retry or failure.
- **FR-007**: Shoppers MUST be able to reserve a quantity; the reservation MUST expire after a
  configurable hold time (default 5 minutes).
- **FR-008**: The system MUST support confirming and releasing a reservation, and repeating either
  action MUST have no further effect.
- **FR-009**: Expired reservations MUST be released automatically, within 10 seconds of expiry.

**Checkout and payment (M3)**

- **FR-010**: Checkout MUST follow the sequence reserve, pay, confirm, and MUST undo completed
  steps when a later step fails or times out.
- **FR-011**: Checkout MUST require an idempotency key and return the same order for repeats.
- **FR-012**: The system MUST include a mock payment provider that sends signed notifications with
  configurable delay, failure rate and duplicate delivery.
- **FR-013**: Payment notifications MUST be accepted only with a valid signature and a timestamp
  within 5 minutes of current time, and MUST be processed at most once in effect.
- **FR-014**: A pending order MUST reach a final status within a configurable payment deadline
  (default 2 minutes), and no order may stay pending indefinitely, including after a restart. A success
  received before the order has started to fail is honoured, even just after the deadline. A
  final status MUST NOT change; a success received for a `FAILED` order records a refund as due.
- **FR-015**: Stock held for a pending payment MUST NOT expire before that payment's deadline.
- **FR-016**: Every operation that changes state MUST be safe to retry.

**Events and read view (M4)**

- **FR-017**: A state change and the event announcing it MUST be recorded together, so that neither
  can exist without the other.
- **FR-018**: Event consumers MUST tolerate duplicate delivery without duplicate effects.
- **FR-019**: Events for the same product at the same store MUST take effect in the order they
  happened.
- **FR-020**: The store product list MUST be served from a separate read view that reflects stock
  changes within 5 seconds.
- **FR-021**: Operators MUST be able to rebuild the read view by replaying retained events.
- **FR-022**: Shoppers MUST be notified once when an order reaches a final status.

**Spike protection (M5)**

- **FR-023**: The system MUST limit request rates per shopper and overall, with configurable limits.
- **FR-024**: Products marked as flash products MUST be fronted by a waiting room that admits
  shoppers in arrival order at a controlled rate. Flash marking is a separate setting; test setup
  MUST NOT turn it on. Rate limits and load shedding apply whether or not it is on.
- **FR-025**: When overloaded, the system MUST refuse excess work early with a retry delay instead
  of queueing without bound.
- **FR-026**: Catalog reads MUST be cached, and cached stock MUST be refreshed or discarded when
  stock changes.
- **FR-027**: Catalog browsing MUST keep working when inventory is slow or down.

**Load test (M6)**

- **FR-028**: A repeatable load test script MUST run against the deployment and report requests per
  second, 95th percentile response time, error rate and oversell count.
- **FR-029**: The test MUST include a scenario hammering one product at one store.

**Observability and AI operations (M7)**

- **FR-030**: All services MUST write structured logs carrying a correlation identifier that follows
  a request across services and background processing.
- **FR-031**: Each service MUST expose request rate, error rate and duration metrics, shown on a
  dashboard.
- **FR-032**: An AI operations assistant MUST answer natural-language questions about incidents
  using the system's own logs and metrics, cite its evidence, and have no ability to change the
  system.
- **FR-033**: Logs and assistant answers MUST NOT contain credentials or signing secrets.

### External Contract *(fixed by the brief; graded by automated tests)*

These names and behaviours MUST be implemented exactly.

| Operation | Request | Response |
|-----------|---------|----------|
| `GET /api/stores/:storeId/products` | none; no credential needed | Products at the store with availability |
| `POST /api/cart/reserve` | `{"store_id", "product_id", "qty"}` | `{"reservation_id"}`; `409` sold out; `429` with `Retry-After` when shedding load |
| `POST /api/checkout` | `{"reservation_id"}` and an `Idempotency-Key` header | Order with `id` and `status` |
| `POST /api/payments/webhook` | Signed payment notification | Acknowledgement |
| `GET /api/orders/:id` | none | Order with `status`; `CONFIRMED` once paid |
| `POST /api/eval/setup` | `{"store_id", "product_id", "stock", "users"}` | `{"users": [{"id", "token"}]}` |

- The setup operation is available only when an environment flag on the deployment enables it.
- Webhook signature header: `X-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`.
- Webhook body: `{"event_id", "order_id", "status"}`, where `status` is `SUCCEEDED` or `FAILED`.
  Common variants are also accepted (`eventId`, `orderId`, `type: "payment.succeeded"` or
  `"payment.failed"`). The brief does not fix this shape. A validly signed body whose order or
  outcome cannot be determined is rejected and changes nothing.
- The deployment's webhook secret is the value given in the brief (kept out of the repository, in
  AWS SSM Parameter Store), supplied through deployment
  configuration and not written into application source.

### Mandated Constraints *(fixed by the brief and the project owner)*

- The event backbone is AWS SQS, using the outbox pattern. Catalog reads use a CQRS read model.
- The source repository is public on GitHub and created after the brief unlocked.
- The requested source layout, with request flow routers → services → data access:

```text
frontend/src/  # demo web app
backend/src/
  main.py      # entry point and routing
  models/      # data models
  base/        # shared database and SQS access foundations
  dals/        # repositories / data access layers
  service/     # business logic behind each router
  routers/     # all API controllers
  jobs/        # background / Celery jobs
  handlers/    # SQS message handlers
backend/tests/ # all backend tests
```

- The [project constitution](../../.specify/memory/constitution.md) also applies. To satisfy it
  within this layout, `models/` holds domain rules that depend on no infrastructure, and services
  depend on repository interfaces, not on concrete data access.

### Key Entities

- **Store**: One of 500 dark stores.
- **Product**: A sellable item; may be marked as a flash product.
- **Stock Record**: Stock of one product at one store: supplied, held and sold units.
- **Reservation**: A shopper's time-limited hold on a quantity; held, confirmed, released or
  expired.
- **Order**: Created from one reservation; `PENDING`, then `CONFIRMED` or `FAILED`. Both are
  final.
- **Payment**: The attempt to pay for an order, including provider notifications and any refund due.
- **Idempotency Record**: Links an idempotency key to the request and the result it produced.
- **Domain Event**: A recorded fact about a change, ordered per store and product.
- **Catalog View**: The browse-optimised copy of products and availability per store.
- **Shopper**: An authenticated customer.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: The oversell count is 0 in every load run, including 50,000 units across 20 products
  and a single-product hammer test.
- **SC-002**: The system sustains at least 5,000 requests per second during the spike (last year it
  failed at 3,000).
- **SC-003**: Excluding intended "sold out" and "busy" answers, fewer than 1% of requests fail.
- **SC-004**: 95% of reservation requests are answered within 500 ms and 95% of product list
  requests within 200 ms at peak.
- **SC-005**: 99% of stock changes appear in the product list within 5 seconds.
- **SC-006**: 100% of orders reach a final status, and no units remain held after all deadlines
  have passed.
- **SC-007**: With stock handling slowed or stopped, at least 99% of product list requests succeed.
- **SC-008**: For an injected incident, the assistant names the correct cause, with evidence,
  within 1 minute.

## Assumptions

- Scope is the backend core plus a small demo web app (browse, reserve and check out, order
  status), added at planning time. It is not a production storefront.
- The brief lists only mandatory requirements (M1–M7); no optional or bonus items are in scope.
- The numeric targets and timeouts above are chosen defaults, since the brief gives none.
- One reservation covers one product, and one order covers one reservation.
- Payment is mocked; no real money, payment provider or refund processing is involved. A refund is
  recorded as due.
- Notifications are recorded or logged; no real email, SMS or push delivery.
- Shopper identity is token-based. Registration and login are out of scope; tokens come from test
  setup.
- `users` in the setup request is the number of test shoppers to create.
- Setup replaces the stock and clears reservations for that store and product, and makes the
  product visible in that store's product list. A new product is a flash product; setting up an
  existing one keeps its flash setting.
- Waiting-room shoppers receive the same `429` with `Retry-After` answer and keep their place by
  retrying with the same credential.
- The services may share one codebase and be deployed as separate processes from it.
- A deployment environment with access to AWS SQS is available.
