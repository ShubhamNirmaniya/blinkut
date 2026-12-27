# Payment webhook

Sent by the mock payment provider to `PAYMENT_WEBHOOK_URL` with `POST`.

## Headers

| Header | Value |
|--------|-------|
| `X-Signature` | `t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>` |
| `X-Correlation-ID` | Correlation ID of the charge request |

## Body (JSON Schema)

```json
{
  "type": "object",
  "required": ["event_id", "order_id", "status"],
  "properties": {
    "event_id": { "type": "string" },
    "order_id": { "type": "string" },
    "status": { "enum": ["SUCCEEDED", "FAILED"] }
  }
}
```

## Delivery

- Any non-2xx answer or connection error is retried with exponential backoff, up to
  `PAYMENT_MAX_ATTEMPTS`.
- Retries and duplicates keep the same `event_id` and body. Each is signed with a fresh timestamp.
- A charge can end with no webhook at all (timeout), so the receiver needs its own deadline.

## What checkout does with it

| Case | Answer | Effect |
|------|--------|--------|
| Signature missing, wrong or older than 5 minutes | `401` | None |
| Order or outcome cannot be determined | `422` | None |
| Unknown order | `404` | None; the provider retries |
| `event_id` already seen | `200` | None |
| `SUCCEEDED` for an undecided order | `200` | Stock confirmed, order `CONFIRMED` |
| `FAILED` for an undecided order | `200` | Stock released, order `FAILED` |
| `SUCCEEDED` for a `FAILED` order | `200` | Stays `FAILED`; refund recorded as due |

Also accepted: `eventId` or `id`, `orderId`, and `type` set to `payment.succeeded` or
`payment.failed` instead of `status`.

## Demo

From `backend/`, `python -m scripts.demo_payment` runs the provider against a stand-in receiver and
shows success, failure, timeout, retry, duplicate delivery and a forged signature.
