# ADR-004: PAY.JP API v2 as the Payment Provider (Contract Check and Proposed Design)

<!-- markdownlint-disable MD013 MD060 -->

- Status: Proposed. Nothing in it is implemented. No PAY.JP API was called (test or live), and no SSM parameter, IAM or Terraform change is made. The mock gateway stays the only provider.
- Date: 2026-12-12
- Decision owners: Architect / Backend / Frontend
- Related: README "計画" (a real payment provider must offer either a replay guarantee for the same idempotency key or a status lookup); `PaymentGateway`, `CheckoutCoordinator` (T1 to T4), `RefundCoordinator` (R1 to R3)

## Context

Checkout and refunds already run against a provider interface, with a deterministic mock behind it.

- `PaymentGateway.charge(amount, paymentMethodId, idempotencyKey)` is one server-side call that returns `SUCCESS`, `DECLINED`, `FAILED`, `TIMEOUT` or `DUPLICATE`.
- `CheckoutCoordinator` runs T1 (reserve: user lock, stock, order, `PENDING` attempt), the charge outside any transaction, T2 (record the outcome), T3 (finalize the order) and T4 (cart cleanup).
- An unknown outcome (`TIMEOUT`, or `SUCCESS` without a provider id) keeps the stock held. The next request with the same checkout key re-drives `charge` with that key, and the code relies on the provider replaying the original result for it, with no time limit.
- `uk_payment_attempts_successful_order` (V13) allows one successful charge per order.
- A refund is always the full charged amount. `RefundCoordinator` re-drives an unknown refund with the idempotency key stored on the attempt, again relying on a replay.

Both re-drive paths carry a note that a real provider must be checked before an adapter is written. This ADR records that check for PAY.JP API v2, then proposes a design.

## What the official documentation says (checked 2026-12-12, API v2)

Only statements found on docs.pay.jp / help.pay.jp are listed. "Not stated" means the pages read did not say it. The API reference (`https://docs.pay.jp/v2/api`) did not render in a non-browser fetch, so endpoint details come from the guide pages.

| Topic | Statement | Source |
|---|---|---|
| Idempotency | `Idempotency-Key` header on POST / PUT / PATCH, at most 255 characters of `A-Z a-z 0-9 - _`. Keys are kept **at least 24 hours**; deletion after that is not guaranteed, so a new request needs a new key | [idempotency](https://docs.pay.jp/v2/guide/developers/idempotency) |
| Replay | Same key and parameters: the first response is returned, including a stored 400 / 402 / 404 / **500**. 422 and idempotency errors are not stored. Different parameters: 409 `idempotency_conflict`. First request still running: 409 `idempotency_timeout`, retry with the same key | [idempotency](https://docs.pay.jp/v2/guide/developers/idempotency) |
| Unknown result | 500: whether the request completed is unknown; check the object or the webhook, then retry with a **new** key if needed. 502 / 503 / 504 and network errors: retry with the same key. 429: wait for `Retry-After` | [error-response](https://docs.pay.jp/v2/guide/developers/error-response), [error-handling](https://docs.pay.jp/v2/guide/developers/error-handling) |
| Payment Flow | Created by the server (`amount`, `currency`, `capture_method` default `automatic`), returns `client_secret`. Statuses: `requires_payment_method`, `requires_confirmation`, `requires_action`, `processing`, `requires_capture`, `succeeded`, `canceled` (terminal) | [payment-flow-lifecycle](https://docs.pay.jp/v2/guide/status-management/payment-flow-lifecycle) |
| Where money moves | The browser confirms the flow with payments.js (`confirmPayment`); 3-D Secure runs there and returns to `return_url`. A server-side confirm is shown only for a customer's saved payment method, and it can still end in `requires_action` | [paymentwidgets](https://docs.pay.jp/v2/guide/payments/paymentwidgets), [customer-payment](https://docs.pay.jp/v2/guide/payments/customer-payment), [3ds](https://docs.pay.jp/v2/guide/payments/methods/card/3ds) |
| No double charge per flow | An interrupted authentication or payment is invalidated, so the flow is never charged twice; confirming an already processed flow returns 400 `payment_flow_not_confirmable` | [payment-flow-lifecycle](https://docs.pay.jp/v2/guide/status-management/payment-flow-lifecycle), [error-response](https://docs.pay.jp/v2/guide/developers/error-response) |
| Status lookup | `GET /v2/payment_flows/{id}`; after the 3-D Secure return the server must check that the flow is `succeeded` | [paymentwidgets](https://docs.pay.jp/v2/guide/payments/paymentwidgets), [3ds](https://docs.pay.jp/v2/guide/payments/methods/card/3ds) |
| Lookup by our order | Metadata exists (20 keys, 40-character keys, 500-character values). Searching flows by metadata, and a flow list endpoint with filters: not stated. Expiry or automatic cancel of an unconfirmed flow: not stated | [metadata](https://docs.pay.jp/v2/guide/developers/metadata) |
| Card data | Card fields live in a PAY.JP iframe and never pass the merchant page or server; a card number sent from a server is refused (`card_number_not_allowed`) | [card implementation](https://docs.pay.jp/v2/guide/payments/methods/card/implementation), [error-response](https://docs.pay.jp/v2/guide/developers/error-response) |
| Refunds | `POST /v2/payment_refunds` with `payment_flow`; no `amount` means a full refund. Partial refunds may not exceed `amount_received`; refunds after a full refund are errors (`already_refunded`, `refund_exceeds_payment`). Statuses `succeeded`, `pending`, `requires_action`, `failed`, `canceled`. `GET /v2/payment_refunds/{id}`. `Idempotency-Key` supported. Card refunds within 180 days. A refund list, or the refunded amount on a flow: not stated | [refund](https://docs.pay.jp/v2/guide/status-management/refund) |
| Webhooks | Authenticated by a **static token** in `X-Payjp-Webhook-Token` (no signature). Answer 2xx within 10 seconds; failed deliveries are retried 3 times at 3-minute intervals, then stop. Ordering and duplicate delivery: not stated. `GET /v2/events/{id}` exists. Source IPs are published | [event-webhook](https://docs.pay.jp/v2/guide/developers/event-webhook), [ips](https://docs.pay.jp/v2/guide/developers/ips) |
| Test mode | `pk_test_` / `sk_test_` keys, no real payments, data separate from live; test cards listed (success, declines, a 3-D Secure test screen that lets the tester pick the result) | [testmode-livemode](https://docs.pay.jp/v2/guide/developers/testmode-livemode), [testcards](https://docs.pay.jp/v2/guide/developers/testcards) |
| SDKs | Server SDKs for Python, PHP, Node.js, Ruby and Go; **no Java / Kotlin SDK**. Browser: `@payjp/payments-js` | [sdk-codes](https://docs.pay.jp/v2/guide/sdk-codes) |
| v1 / v2 | Same API keys; v2 objects are separate from v1 charges; long-term use of both is not intended | [v2-migration](https://docs.pay.jp/v2/guide/v2-migration), [help](https://help.pay.jp/ja/articles/12503327) |
| Fees | Card: 3.0% (goods and services) or 3.6% (digital content), set after review. API usage fees: not stated | [card](https://docs.pay.jp/v2/guide/payments/methods/card) |

## Gaps against the current contract

1. **The charge is not a server call.** Money moves when the browser confirms a Payment Flow, with 3-D Secure in between. `charge(paymentMethodId, key)` cannot be implemented without either confirming server-side with a saved card and ignoring `requires_action`, or blocking a server request on a browser step. Both are workarounds this ADR rejects.
2. **The replay is time-limited and does not resolve a 500.** A key is guaranteed for 24 hours only. A 500 is replayed under the same key, and the documentation says its outcome is unknown and must be found from the object. "Re-drive with the same key" is therefore not a recovery path for PAY.JP. A status lookup by a stored provider id is.
3. **An unknown refund has no documented lookup without its id.** If the refund response is lost (timeout, 500) the `pyr_` id is unknown. Within 24 hours the same key replays it. After that, no refund list and no refunded amount on the flow are documented. The current full-refund domain is protected by the provider rejecting a second full refund, but that does not tell us the refund id.
4. **Webhooks are a hint, not a source of truth.** A static token, unknown ordering and duplicates, and at most three retries.
5. **No Java / Kotlin SDK**, so the adapter is a REST client (Spring `RestClient`, already on the classpath).
6. **Partial refunds** do not exist in the current domain (a refund is the full charged amount). PAY.JP supports them; adding them is a domain change outside this ADR.

## Options

### 1. A drop-in `PaymentGateway.charge` adapter (rejected)

Satisfies neither gap 1 nor gap 2. It would rely on an idempotency guarantee PAY.JP does not give beyond 24 hours, and on a server-side confirm that cannot complete 3-D Secure.

### 2. Checkout v2 (PAY.JP-hosted page) (not preferred)

The documentation says payment completion is judged only once the webhook is received. With a static-token webhook and three retries, a lost event leaves no documented lookup for the session. Usable later as an external payment page, not as the first integration.

### 3. Payment Flow with payments.js, server-side status lookup (recommended)

The browser confirms; the server owns the record and decides only from `GET /v2/payment_flows/{id}`. The T1 / T2 / T3 split, the order lock, the stock hold and V13 stay as they are. The checkout gains a second step.

## Proposed design (option 3)

### Checkout, step 1: reserve and create the flow — `POST /api/user/checkout` (provider `payjp`)

1. T1, unchanged: user lock, stock hold, order `PAYMENT_PENDING`, attempt `PENDING` with the client's checkout key and fingerprint.
2. Outside any transaction: `POST /v2/payment_flows` with `amount`, `currency=jpy`, `capture_method=automatic`, `return_url`, metadata `order_id` and `attempt_id`, and an `Idempotency-Key` derived from the attempt (for example `ec-pa-<attemptId>`), never from the request.
3. T2a: store the flow id (`external_payment_id`) on the attempt, which stays `PENDING`. One attempt has at most one flow; a repeated step 1 with the same checkout key reuses it.
4. Return the `client_secret` to the browser in the response only. It is not logged. Whether it is persisted or fetched again for a repeated step 1 is an open question below.

If step 2 times out or fails with 5xx, the attempt stays `PENDING` without a flow id. Retrying with the same derived key within 24 hours replays the response. If no id is ever obtained, no `client_secret` reached a browser, so nobody can confirm that flow and no money can move. The attempt is then closed as `FAILED` and the stock released. This is the one place where a lost response is safe to abandon, and the reason is the browser confirm, not a guess.

### Browser

payments.js Payment Widgets with the `client_secret`, `confirmPayment` with `return_url`, 3-D Secure in the PAY.JP flow. The submit button is disabled while a confirm is in flight. Card number and CVC never reach our API, database or logs. Only the public key (`pk_`) is in the frontend build.

### Checkout, step 2: verify — `POST /api/user/checkout/{orderId}/payment-status`

Called after the `return_url` redirect, on a page reload, from "check again", and by the webhook handler. Steps:

1. Load the order and attempt, and check ownership exactly as `resume` does today. The flow id is taken from the attempt; any id in the request or URL is only compared, never trusted.
2. `GET /v2/payment_flows/{id}` outside any transaction.
3. Check `amount`, `currency` and `metadata.order_id` against the attempt. A mismatch is a STOP for that attempt: no state change, logged for an operator.
4. Map the status, then T2 and T3 as today:
   - `succeeded`: `SUCCESS`, order confirmed, T4 cleanup.
   - `requires_payment_method` after a failed confirm, or `canceled`: `DECLINED` / `FAILED`, stock released by the existing finalize path.
   - `requires_confirmation`, `requires_action`, `processing`: stays `PENDING`; stock stays held.
   - GET timeout, 5xx or 429: no state change (`PENDING_CONFIRMATION` to the client).

States only move forward, so repeated or reordered calls cannot undo a `SUCCESS`. V13 still rejects a second successful charge for the order.

### Webhook — `POST /api/webhooks/payjp`

- Compare `X-Payjp-Webhook-Token` in constant time against a value from SSM; reject with 401 otherwise.
- Record the event id (unique) to drop duplicates, answer 2xx quickly, and run step 2 for the flow it names. The payload is never applied directly, so ordering does not matter.
- Webhooks are additional, not required: a missed webhook leaves the attempt `PENDING` until the customer or an operator runs step 2.

### Refunds

- R1 and R3 unchanged. The provider call is `POST /v2/payment_refunds` with the flow id, the full charged amount, and the idempotency key stored on the refund attempt. R2 stores the `pyr_` id.
- An unknown refund is re-driven with the stored key within 24 hours of the first call. After 24 hours it is not re-driven automatically: the attempt stays `REFUND_UNKNOWN` for an operator, who checks the PAY.JP dashboard and reconciles with the existing admin reconcile path. This holds until a refund lookup by flow is confirmed (open question 3).
- A provider answer of `already_refunded` or `refund_exceeds_payment` is not treated as success, because it carries no refund id; it is also left to the operator.

### Configuration and secrets

- `app.payment.provider` stays `mock` in every profile. `payjp` is chosen only explicitly; the existing presence check keeps a missing provider a startup failure.
- The secret key and the webhook token come from SSM Parameter Store SecureString when the time comes (names proposed: `/ec-portfolio/demo/payjp/secret-key`, `/ec-portfolio/demo/payjp/webhook-token`), read the same way as the existing runtime secrets. Creating them, and the IAM read grant, need their own approval.
- No new AWS infrastructure: the webhook reaches the existing API through the existing CloudFront distribution. No ALB, NAT Gateway, Lambda or extra database.

### Database

The flow id fits the existing `external_payment_id`. The webhook event table (event id unique) and any new attempt column need a migration. Cognito's open PRs already take V14 and V15, and Flyway refuses an out-of-order version, so the merge order decides the number. The PAY.JP migration must come after whatever is merged first.

## Open questions (to verify in test mode, which needs its own approval)

1. Can a repeated step 1 get the `client_secret` back with `GET /v2/payment_flows/{id}`, or does it have to be stored (and then encrypted at rest)?
2. Do unconfirmed flows expire or need an explicit cancel? Is there a cancel endpoint?
3. Is there a refund list filtered by flow, or a refunded amount on the flow, to resolve an unknown refund after 24 hours?
4. Is the idempotency key scoped per API key and mode, and does the same key on another endpoint conflict?
5. Exact `next_action`, `last_payment_error` and status after a failed 3-D Secure, using the test authentication screen.
6. Webhook ordering and duplicates in practice, and the exact event payload shape.
7. The Payment Flow id prefix (`pfw_` in most examples, `pi_` in one error example).

## Consequences

- The checkout API gains a second step for the PAY.JP provider. The mock provider keeps today's single step, so existing clients and tests are unchanged.
- The existing safety contracts hold, with a different mechanism behind them: one flow per attempt and a server-side status lookup replace "re-drive with the same key".
- Unknown refunds older than 24 hours become an operator task until open question 3 is answered.
- Costs: no AWS cost. PAY.JP charges a per-payment fee in live mode only (3.0% or 3.6%); test mode moves no money.

## References

- PAY.JP v2 guide: <https://docs.pay.jp/v2/guide>
- Pages cited in the table above (all read 2026-12-12)
