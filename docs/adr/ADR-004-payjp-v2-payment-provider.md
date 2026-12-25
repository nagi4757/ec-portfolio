# ADR-004: PAY.JP API v2 as the Payment Provider (Contract Check and Design)

<!-- markdownlint-disable MD013 MD060 -->

- Status: Proposed. The direction (option 3, a two-step checkout decided by a server-side status lookup) was approved on 2026-12-12, and test mode confirmed what it relies on (below). Steps 1 to 4 of the delivery plan (#165, #166, #167, #168), the Cognito return fix for #169 (#194) and the drain with the admin re-check (#170) merged to main on 2026-12-16, and a local test-mode E2E of steps 1 to 3 (E1 to E7) passed on 2026-12-13. Step 4 (B5, B7) was verified against a stub, and since 2026-12-25 with real webhooks of payments on the Demo. The provider stays off by default. It starts in a local test setup (Configuration) and on the Demo, which runs it in test mode since `payjp_demo_stage=on` (docs/payjp-demo-activation.md). No live-mode call is made.
- Date: 2026-12-12 (revised the same day: the official OpenAPI specification, the safety contract B1 to B6; revised 2026-12-13: resume, local activation, card only, re-sends refused for the credentials, the local E2E, then B5 as implemented and B7, the call limits)
- Decision owners: Architect / Backend / Frontend
- Related: #163; README "計画"; `PaymentGateway`, `CheckoutCoordinator` (T1 to T4), `RefundCoordinator` (R1 to R3)

## Context

Checkout and refunds already run against a provider interface, with a deterministic mock behind it.

- `PaymentGateway.charge(amount, paymentMethodId, idempotencyKey)` is one server-side call that returns `SUCCESS`, `DECLINED`, `FAILED`, `TIMEOUT` or `DUPLICATE`.
- `CheckoutCoordinator` runs T1 (reserve: user lock, stock, order `PAYMENT_PENDING`, attempt `PENDING`), the charge outside any transaction, T2 (record the outcome), T3 (finalize the order) and T4 (cart cleanup).
- An unknown outcome keeps the stock held. The next request with the same checkout key re-drives `charge` with that key, relying on the provider replaying the original result with no time limit.
- `uk_payment_attempts_successful_order` (V13) allows one successful charge per order.
- A refund is always the full charged amount. `RefundCoordinator` re-drives an unknown refund with the key stored on the attempt, again relying on a replay.

## Sources (read 2026-12-12)

- The official OpenAPI specification: <https://docs.pay.jp/v2/openapi.json> (OpenAPI 3.1.0, `info.version` 2.0.0, sha256 `863d3d4f2c9a7a2063291c993cf6411f770158d6cfa7aa8f9d2215309d7e28f5`). It is what <https://docs.pay.jp/v2/api> renders.
- The v2 guide pages cited in the table, and the webhook guide <https://docs.pay.jp/v2/guide/developers/event-webhook> (read 2026-12-13 for B5).
- Read again on 2026-12-13 for B7 and the Demo design: [error-response](https://docs.pay.jp/v2/guide/developers/error-response), [error-handling](https://docs.pay.jp/v2/guide/developers/error-handling), [idempotency](https://docs.pay.jp/v2/guide/developers/idempotency) and the payments.js reference's CSP section ([paymentsjs-reference](https://docs.pay.jp/v2/guide/payments/paymentsjs-reference)). No v2 page on rate limits was found: `https://docs.pay.jp/v2/guide/developers/rate-limit` answers 404, and the v1 page `https://pay.jp/docs/rate-limit` redirects to a 404. v1 values are not assumed to hold for v2.
- A statement found in neither is marked "not stated". That does not mean the feature is missing: it is listed as an open question for test mode.

## What the specification and the guide say

| Topic | Statement | Source |
|---|---|---|
| Idempotency | `Idempotency-Key` on POST / PUT / PATCH, at most 255 characters of `A-Z a-z 0-9 - _`. Kept **at least 24 hours**; a new request needs a new key. Same key and parameters: the first response is returned, including a stored 400 / 402 / 404 / **500**. Different parameters: 409 `idempotency_conflict`. Still running: 409 `idempotency_timeout`. The specification itself does not mention the header | guide [idempotency](https://docs.pay.jp/v2/guide/developers/idempotency) |
| Unknown result | 500: completion unknown, check the object, then retry with a new key if needed. 502 / 503 / 504 and network errors: retry with the same key. 429: wait for `Retry-After` | guide [error-response](https://docs.pay.jp/v2/guide/developers/error-response), [error-handling](https://docs.pay.jp/v2/guide/developers/error-handling) |
| Payment Flow | `POST /v2/payment_flows` (required: `amount` 50 to 9,999,999, `currency` `jpy`; optional: `capture_method`, `metadata`, `customer_id`, `payment_method_id`, `payment_method_types` (any of `card`, `paypay`, `apple_pay`; omitted, PAY.JP offers the methods of the account's payment method configuration), `confirm`, `return_url` only with `confirm=true`, `redirect_options`). Fields: `id`, `livemode`, `amount`, `amount_received`, `amount_capturable`, `currency`, `capture_method`, `status`, `next_action`, `last_payment_error`, `client_secret`, `return_url`, `metadata`, `cancellation_reason`, `canceled_at`, `expired_at` (authorization expiry), `created_at` | spec `PaymentFlow` |
| Statuses | `requires_payment_method`, `requires_confirmation`, `requires_action`, `processing`, `requires_capture`, `succeeded`, `canceled` | spec `PaymentFlow.status` |
| `client_secret` | Returned by create **and by** `GET /v2/payment_flows/{id}`. "Do not show it to anyone but the paying customer; do not store it or write it to logs" | spec `PaymentFlow.client_secret` |
| Redirect | `redirect_options.include_client_secret`: whether `client_secret` is added to the `return_url` query; default `true` | spec `PaymentFlowCreateRequest`, `PaymentFlowUpdateRequest` |
| Where money moves | The browser confirms with payments.js (3-D Secure there). A server-side confirm needs a customer's saved payment method and can still end in `requires_action` | guide [paymentwidgets](https://docs.pay.jp/v2/guide/payments/paymentwidgets), [customer-payment](https://docs.pay.jp/v2/guide/payments/customer-payment); spec `PaymentFlowConfirmRequest` |
| No double charge per flow | An interrupted payment is invalidated, so a flow is never charged twice; re-confirming a processed flow returns `payment_flow_not_confirmable` | guide [payment-flow-lifecycle](https://docs.pay.jp/v2/guide/status-management/payment-flow-lifecycle) |
| Cancel | `POST /v2/payment_flows/{id}/cancel` (no body); error `payment_flow_not_cancelable`. `cancellation_reason` includes `abandoned`, `automatic`, `expired`, `duplicate`, `requested_by_customer`. Automatic expiry of an **unconfirmed** flow: not stated | spec |
| Lists | `GET /v2/payment_flows` (cursor `limit` ≤ 100 / `starting_after` / `ending_before`, filter `customer_id` only: no metadata or date filter); `GET /v2/payment_refunds` (cursor only); **`GET /v2/payment_flows/{id}/refunds`** (the refunds of one flow); `GET /v2/events` (filters `resource_id`, `object`, `type`). Envelope `object`, `url`, `has_more`, `data` | spec |
| Refunds | `POST /v2/payment_refunds` (required `payment_flow_id`; `amount` omitted = full; `reason`; **`metadata`**). Fields: `id`, `livemode`, `payment_flow_id`, `amount`, `status` (`succeeded`, `pending`, `requires_action`, `failed`, `canceled`), `metadata`. Errors `already_refunded`, `refund_exceeds_payment`. Card refunds within 180 days | spec `PaymentRefund`; guide [refund](https://docs.pay.jp/v2/guide/status-management/refund) |
| Webhooks | A static token in `X-Payjp-Webhook-Token` (no signature). 2xx within 10 seconds; 3 retries at 3-minute intervals, then delivery stops. Ordering and duplicates: not stated. An event has `id`, `livemode`, `type`, `data` (**the resource object**), `pending_webhooks`, `created_at` | guide [event-webhook](https://docs.pay.jp/v2/guide/developers/event-webhook); spec `Event` |
| Card data | Card fields live in a PAY.JP iframe; a card number from a server is refused (`card_number_not_allowed`). In test mode only, `POST /v2/payment_methods` accepts a card number | guide [card implementation](https://docs.pay.jp/v2/guide/payments/methods/card/implementation); spec |
| Test mode, SDKs, fees | `sk_test_` / `pk_test_`, no real payments, data separate from live, official test cards. Server SDKs for Python, PHP, Node.js, Ruby, Go (no Java / Kotlin). Card fee 3.0% or 3.6% in live mode | guide [testmode-livemode](https://docs.pay.jp/v2/guide/developers/testmode-livemode), [testcards](https://docs.pay.jp/v2/guide/developers/testcards), [sdk-codes](https://docs.pay.jp/v2/guide/sdk-codes), [card](https://docs.pay.jp/v2/guide/payments/methods/card) |

## Gaps against the current contract

1. **The charge is not a server call.** Money moves when the browser confirms a Payment Flow, with 3-D Secure in between. A drop-in `charge(paymentMethodId, key)` would need a server-side confirm that ignores `requires_action`, or a server request blocked on a browser step. Both are rejected.
2. **The replay is time-limited and does not resolve a 500.** "Re-drive with the same key" is not a recovery path. A lookup by a stored id, or a list scan matched on our metadata, is.
3. **Webhooks are a hint.** A static token, no stated ordering or de-duplication, three retries, and a payload that by schema carries the flow's `client_secret`.
4. **No Java / Kotlin SDK**: a REST client on Spring `RestClient`.
5. **Partial refunds** are not in the domain and stay out of scope.

## Options

1. **A drop-in `PaymentGateway.charge` adapter**: rejected (gaps 1 and 2).
2. **Checkout v2 (hosted page)**: not preferred. Completion is judged from the webhook only, and a lost event leaves no documented lookup for the session.
3. **Payment Flow with payments.js and a server-side status lookup**: **adopted** (approved 2026-12-12). The T1 / T2 / T3 split, the order lock, the stock hold and V13 stay.

## Design

### B1. Status mapping (one place, one table)

| Payment Flow status (from a server GET only) | Attempt | Stock | Order |
|---|---|---|---|
| `requires_payment_method` | `PENDING` (not terminal: the customer can confirm again with another card) | held | `PAYMENT_PENDING` |
| `requires_confirmation`, `requires_action`, `processing` | `PENDING` | held | `PAYMENT_PENDING` |
| `succeeded`, every B3 check passed | `SUCCESS` (T2), then T3 / T4 | sold | `PENDING` (paid) |
| `canceled`, every B3 check passed | `FAILED` (T2), then T3 compensation | restored | cancelled by the existing path |
| `requires_capture` | `PENDING`, flagged for an operator. Never captured automatically: the flows are created with `capture_method=automatic`, so this status means something unexpected | held | `PAYMENT_PENDING` |
| unknown status, GET timeout / 5xx / 429, a B3 mismatch | no change | held | no change |

Ending a checkout (a customer cancel, or an operator closing a stale attempt) never restores stock from the cancel answer:

1. `POST /v2/payment_flows/{id}/cancel`, whatever it answers (a confirm may be racing it: `payment_flow_not_cancelable` is expected then),
2. `GET /v2/payment_flows/{id}`, and apply the table above to that final status. Stock is restored only from `canceled`; a `succeeded` found here is recorded as `SUCCESS`.

While the attempt's flow can still be paid (any non-terminal status), no second flow is created for it and its stock is not restored.

### B2. Step 1: reserve and create the flow — `POST /api/user/checkout` (provider `payjp`)

New attempt columns (see Database): `provider`, `provider_request_key`, `provider_request_sent_at` (first send), `provider_request_state` (below), the flow id in the existing `external_payment_id`, and a closed marker for the PAY.JP path.

1. **T1, unchanged**: user lock, stock hold, order `PAYMENT_PENDING`, attempt `PENDING` with the client's checkout key and fingerprint.
2. **T1b, claim** (one conditional UPDATE): only an open attempt with no flow id, a send state of none or `RESENDABLE`, and a first send under 23 hours old is claimed. The claim writes `provider_request_key = ec-pa-<attemptId>-<random>` and `provider_request_sent_at` only if they are empty (never replaced), and sets the state to `SENT`. The key never comes from the request. A concurrent step 1 finds the attempt `SENT` and sends nothing, so at most one request is on the wire.
3. **Create, no transaction**: `POST /v2/payment_flows` with that key, `amount`, `currency=jpy`, `capture_method=automatic`, `payment_method_types=["card"]` (cards only: without it the payment form also offered PayPay in test mode), `redirect_options.include_client_secret=false`, metadata `order_id`, `attempt_id`, `request_key`.
4. **T2a, record** (attempt row lock):
   - attempt open, no flow id → store the flow id;
   - same flow id already stored → nothing to do;
   - another flow id stored → STOP for this attempt (logged for an operator; nothing returned);
   - attempt closed → nothing stored, nothing returned; the late flow is cancelled best effort (its `client_secret` never left the server).
5. **Respond only after T2a commits**, and only while the attempt is open with that flow id: `client_secret` from the create answer, never persisted or logged, `Cache-Control: no-store`.

A repeated step 1 for an open attempt with a stored flow id calls `GET /v2/payment_flows/{id}` and returns the `client_secret` from it (the specification forbids storing it).

**Resume — `POST /api/user/checkout/{orderId}/resume` (#167).** A reload of the payment page, its return after a failed 3-D Secure or a declined card, and the "pay again" button continue the same attempt. Only the order's owner may: another user's order answers 404 `ORDER_NOT_FOUND` before any PAY.JP call. No checkout key or request body is needed, because nothing new is bought.

- A settled attempt answers from the database, with no PAY.JP call.
- A stored flow goes through the same GET and hand-out fence as a repeated step 1, and its `client_secret` is handed out again while the flow can be paid.
- An attempt whose create answer was lost goes through the T1b claim.
- No second flow is created while the attempt's flow can be paid. The store keeps only the order id in `sessionStorage` and blocks a new checkout while that order waits for payment.

**Concurrency rules.** The row lock orders database writes; it does not make the HTTP response atomic with them. A response can still be on its way after the lock is released, so:

- Once T2a committed a flow id, that flow is treated as payable, whether or not its `client_secret` reached a browser.
- An attempt with a stored flow id is closed only by "cancel, then GET". Its stock is restored only when the GET shows `canceled`; `succeeded` is recorded as a payment.
- While that flow is not terminal, no new flow is created for the attempt.
- An attempt with no stored flow id can be closed, because no `client_secret` of it can have left: step 5 needs the stored id.

The implementation tests these races:

- two concurrent step 1 calls;
- a create answer arriving after the close;
- a close between T2a and the response;
- a close while a confirm is in progress (decided by the final GET).

**Unknown creation** (timeout, 5xx, connection error; no flow id):

- 429 / 502 / 503 / 504 / network / `idempotency_timeout`: the state goes from `SENT` to `RESENDABLE`, and a later step 1 re-sends with the same key while `provider_request_sent_at` is under 23 hours old (one hour short of PAY.JP's 24). Keys are never shared between operations: in test mode the same key on another endpoint was processed as a new request, and its stored answer would then be replayed for that endpoint.
- 500, `idempotency_conflict` and any other 409, or 23 hours passed: the state becomes `BLOCKED` and nothing leaves it, so no late answer, concurrent request or restart re-sends. A request that never recorded its answer stays `SENT`, which is not sendable either.
- Recovery is by lookup only: step 2 scans `GET /v2/payment_flows` newest first, at most 3 pages of 100, for `metadata.request_key` equal to the stored key; exactly one match that passes the B3 checks is stored through T2a (the status call never returns its `client_secret`). No match, or more than one, is left to an operator. A closed attempt is never looked up again.
- **Why closing such an attempt is safe**: a `client_secret` leaves the server only from step 5, and step 5 runs only after T2a confirmed, under the row lock, that the attempt is open with that flow id. Closing takes the same lock and marks the attempt closed. After that, a late create answer and a concurrent step 1 both stop at T2a, so no browser can hold a `client_secret` for a flow of this attempt. The server never creates a customer or a payment method, so it cannot confirm the flow itself. Only then is "no `client_secret` was handed out" a proof, and the attempt may become `FAILED` with its stock restored.

### B3. Step 2: verify — `POST /api/user/checkout/{orderId}/payment-status`

Called after the return, on reload, from "check again", by the webhook processor and by reconciliation. The server:

1. loads the order and attempt and checks ownership as `resume` does (another user's order answers 404 `ORDER_NOT_FOUND`);
2. takes the flow id from the attempt only; an id from the browser or a webhook is compared, never used;
3. `GET /v2/payment_flows/{id}` outside any transaction;
4. checks before any state change: `id` equals the stored id; `metadata.order_id` and `metadata.attempt_id` match; `amount` equals the attempt amount, and `amount_received` equals it for `succeeded`; `currency` is `jpy`; `capture_method` is `automatic`; `livemode` equals the configured mode (test: `false`); the provider of the attempt is `payjp`;
5. applies B1 through T2 / T3 / T4.

A browser callback or a webhook payload alone never marks a payment successful.

### B4. Refunds (full amount only)

- The refund goes to the provider stored on the charge, not the configured one. With the mock configured, R1 refuses a PAY.JP charge before the order changes, and an open PAY.JP refund is left as it is.
- R1 unchanged. The refund attempt gets the same send columns and states as B2 (`provider_request_key = ec-pr-<refundAttemptId>-<random>`, `provider_request_sent_at`, `provider_request_state`).
- Before sending, the flow is looked up and must pass the B3 checks and be `succeeded`: a refund object carries no currency, so the currency is checked here.
- The call is `POST /v2/payment_refunds` with the flow id, the full charged amount, that key, and metadata `order_id`, `payment_attempt_id`, `refund_attempt_id`, `request_key`. R2 stores the refund id.
- Known refund id → `GET /v2/payment_refunds/{id}`.
- Sent before, no refund id → `GET /v2/payment_flows/{id}/refunds`, matched on `metadata.refund_attempt_id`, before anything is sent again:
  - exactly one match → its status;
  - no match → re-send with the same key only when the state is `RESENDABLE` and under 23 hours; never after a 500 or a 409 (`BLOCKED`) and never after 23 hours;
  - more than one match, or a refund on the flow without our metadata that is not `failed` / `canceled` → ambiguous, operator;
  - the list cannot be read → unresolved.
- A refund object is used only if its id, flow id, amount, the four metadata values and `livemode` match.
- `succeeded` → `REFUNDED`. `pending` and `requires_action` are not success: the attempt stays unresolved with the refund id. `failed` / `canceled`, or a 4xx refusal of the original key, → `FAILED` and the order goes back to its status before the refund. This is the only way an unresolved refund becomes `FAILED`; time alone never does it.
- A refusal of a re-send says nothing about the original request, whose answer was lost, so the refund stays unresolved (`REFUND_UNKNOWN`, order `REFUND_PENDING`).
  - Refused for the credentials (401 / 403): the state becomes `BLOCKED`, because every send is refused alike until the credentials change. The lookups still run and recover the original refund if it was made; otherwise an operator resolves the attempt.
  - Any other refusal: the state stays `RESENDABLE`, within the 23 hours above.
- `already_refunded` / `refund_exceeds_payment` carry no refund id and are not success: the state becomes `BLOCKED`, the list lookup above runs, and an operator decides what it cannot.
- The existing operator reconcile path stays and runs the same lookups. No operator path sets a payment or refund outcome without provider evidence: the admin order status change refuses `PAYMENT_PENDING` and `REFUND_PENDING`.

### B5. Webhook, durable inbox and automatic reconciliation — `POST /api/webhooks/payjp` (#168)

A webhook only prompts a lookup. Payments and refunds are decided by the provider's answers to GET requests, through B3's and B4's checks and transactions. Recovery never depends on a webhook arriving.

Receipt (`PayjpWebhookController`, `PayjpWebhookReceiver`):

- The endpoint exists only with `app.payment.provider=payjp`; with the mock the path has no handler (404). Security lets only `POST` on this path through without a JWT.
- `X-Payjp-Webhook-Token` is checked before the body is read. The SHA-256 digests of both sides are compared with `MessageDigest.isEqual`, so neither the content nor the length of the token shows in the timing. A missing or wrong token, or no configured token, answers 401.
  - The PAY.JP guide describes one static token per account, with no signature and no rotation. The token is therefore a shared secret, kept in SSM (B6).
  - The documented source IPs are not used as the check: CloudFront is the origin's only client.
- The body is limited to 64 KiB, by `Content-Length` and by a bounded read; a larger body answers 413.
- Only `id`, `type`, `livemode` and `data.id` are read; an id or type outside `[A-Za-z0-9_]` / `[a-z0-9_.]` answers 400. **The payload is never stored or logged**: `data` is the resource, and a Payment Flow event carries its `client_secret` (seen in test mode).
- Types that can change something: `payment_flow.created`, `payment_flow.succeeded`, `payment_flow.canceled`, `refund.created`, `refund.updated` and `refund.failed` (the names of the guide; test mode sent `payment_refund.created` and `payment_refund.completed` on 2026-12-25, which are not taken yet). Other types, and a `livemode` other than the configured mode, are stored as `IGNORED` and never looked up.
- The event is committed to `payjp_webhook_events` (unique `event_id`), **then** 2xx is answered, with `Cache-Control: no-store`.
  - A failed commit answers 500, and PAY.JP sends the event again (every 3 minutes, at most 3 times, per its guide).
  - An event id already stored answers 200 and is stored once, so an answer lost after the commit costs nothing.
- Stored per event:
  - the id, type and mode;
  - `data.id`, as an untrusted hint;
  - the status (`PENDING`, `DONE`, `IGNORED`, `FAILED`), the attempt count and the next attempt time;
  - a short reason code, never a message;
  - the received and processed times.

Processing (`PayjpEventProcessor`, the inbox worker):

- The delivery is never evidence. Two cases need no call:
  - the hinted resource is held by a settled attempt (its order is only finalised, which needs no provider);
  - a `created` event names a flow an attempt already holds.
- Otherwise PAY.JP's own copy is read (`GET /v2/events/{id}`). An unknown id is `IGNORED` (`event_not_found`); a copy with another mode, type, object or resource than the delivery is `IGNORED` (`event_mismatch`, `livemode`). The resource id is taken from the copy.
- A flow:
  - The attempt holding it is decided by B3's lookup and checks; T2 and T3 are unchanged.
  - A flow no attempt holds is looked up and tied to an open attempt by the create key in its metadata, because the attempt id alone repeats across databases. It is stored through the fence a create answer goes through, never handed out, and never cancelled: a closed unpaid flow is left alone.
- A refund:
  - It is tied to the attempt holding its id, or else through the refund's metadata: the attempt id and the request key.
  - Then B4's lookups alone run: the refund by its id, or ours on the flow when a request was sent. **Nothing is sent, not even with the stored key.**
- Anything else, such as an unknown order or another database or test run, is `IGNORED` (`not_ours`).
- An undecided event stays `PENDING` and is retried 30 s × 2ⁿ after the attempt ends, up to 1 h. After 8 attempts it is `FAILED`, left for an operator, with an ERROR log.

Automatic reconciliation (`ReconciliationJobs.reconcileOpenAttempts`) runs whether or not any webhook arrived. Its candidates are PAY.JP attempts older than 2 minutes, with fewer than 12 checks, whose next check is due:

- open payment attempts (`PENDING`, `TIMEOUT`) holding a flow, or whose create was sent: `PAYMENT_PENDING`, an unknown create outcome, a flow id never stored;
- settled payment attempts whose order is still `PAYMENT_PENDING` (T3 failed after T2);
- unsettled refund attempts (`PENDING`, `UNKNOWN`) holding a refund id, or whose request was sent: `REFUND_PENDING`, `REFUND_UNKNOWN`;
- settled refund attempts, the newest of their order, whose order is still `REFUND_PENDING` (R3 failed after R2).

Rules for every check:

- GET only: a flow, the flow list for a lost create (`allowCancel=false`), a refund, or the refund list.
- No create, cancel or refund request, and no new idempotency key.
- Nothing is failed, and no stock is returned, because of elapsed time. A terminal attempt is only finalised, never reopened.
- An attempt never sent has nothing to find and is left to the customer's cancel or a person's request.
- After 12 checks (3 min × 2ⁿ apart, up to 6 h; about 1.5 days of runtime), the attempt is left for the customer or an operator. A WARN line names the attempt and its order before the last check, so a process that dies during it still leaves a record; an ERROR line follows when the last check leaves it undecided.

Claims and recovery:

- Every event and every check is claimed in the database before any work. A conditional `UPDATE` counts the attempt and moves the next time ahead, on the database clock, only if the count read is still current **and below the maximum**. The maximum is also in the query that picks due items, so no restart, stale copy or second task ever runs a 9th event attempt or a 13th check.
  - Of two API tasks during a Spot failover, one claims.
  - An inbox claim holds the event for a lease, `jobs.claim-lease` (3 min by default). Startup refuses a lease shorter than six provider calls at the HTTP timeouts (6 × (3 s + 10 s) = 78 s), so a live worker is never overtaken. A reconciliation claim holds its attempt until the next check (3 min × 2ⁿ, never below the lease).
  - An inbox event is finished, or its retry recorded, only by the claim that is still its latest (`attempts = claimed attempt`). A worker overtaken after its lease records nothing; what it did went through the same conditional writes as any other check, so no payment, refund or stock change happens twice.
  - A process that dies mid-work leaves the item to the next claim once the lease ends. If it held the last allowed claim, the event ends `FAILED` (`attempts_exhausted`) once that lease ends, with an ERROR line naming the event and its resource.
  - A refusal by the per-minute job limit comes before the claim and uses no attempt or check. A lookup refused by the shared lookup budget, or answered 429, is "unavailable": the check is used, and the item stays undecided, never failed.
  - Nothing loops.
- PAY.JP stops after 3 retries (about 9 minutes). A payment made during the nightly or weekend stop, or in a failover gap, is found by the reconciliation pass after the next start.
- The jobs run on Spring's single scheduler thread with a fixed delay: the inbox every 30 s, the reconciliation every 60 s, the first run 60 s after startup. `app.payment.payjp.jobs.enabled` switches them (on by default, off in tests).

Recovery after automation gives up (operator procedure):

- Nothing changes from elapsed time: an exhausted event or attempt leaves the order, payment, refund and stock as they are.
- A payment still `PAYMENT_PENDING`: `POST /api/admin/orders/{orderId}/payment/reconcile` (admin only, payjp only). It runs the reconciliation's lookup on request: GET only, `allowCancel=false`, no client secret in the answer, independent of the automatic check count, and counted against the order's operator limit. 200 settled, 202 still open or undecided, 402 failed (`PAYMENT_FAILED`), 404 no PAY.JP payment, 429 limit.
- A payment no lookup will settle, when a drain must finish (a flow left at `requires_payment_method`, an attempt never sent; #193): `POST /api/admin/orders/{orderId}/payment/cancel` (admin only, payjp only). It ends the checkout as the customer's cancel does (B1): an attempt without a flow is closed `FAILED`; a stored flow is cancelled, then decided by a GET, so a payment that completed first is recorded `SUCCESS` and stock comes back only from `canceled`. It creates nothing, returns no client secret, and is counted against the order's operator limit. 200 `CANCELLED` or `PAID`, 202 undecided, 404 no PAY.JP payment, 429 limit.
- A refund still `REFUND_PENDING` / unknown: the existing `POST /api/admin/orders/{orderId}/refund/reconcile` (B4), which sends only under B4's rules.
- A `FAILED` inbox event needs no action of its own: it only prompted a lookup that the two endpoints above repeat. The ERROR lines carry the event, attempt and order ids, so the operator starts from the log.
- The admin order page has a button for each: the refund reconcile, the payment reconcile (#170) and the close (#193, behind a confirmation).

### B6. Secrets

- `client_secret`: not stored, not logged, not put in a URL by us (`include_client_secret=false`), returned with `Cache-Control: no-store`, never sent back to our API. If a redirect still carries it, the return page removes the query with `history.replaceState` before rendering and sets `Referrer-Policy: no-referrer`. Today the Demo CloudFront has no access logging and the Store has no analytics; enabling either later must exclude this route's query.
- Secret key and webhook token: SSM SecureString referenced by the ECS task definition's `secrets` (the pattern already used for `APP_AUTH_JWT_SECRET` and `DB_PASSWORD`), names proposed `/ec-portfolio/demo/payjp/secret-key` and `/ec-portfolio/demo/payjp/webhook-token`. The adapter refuses to start if the key prefix does not match the configured mode (`sk_test_` for test). Creating them and the execution role grant need their own approval.
- Only the public key (`pk_`) is in the frontend build. Tests, logs, issues and PRs never contain a key, a token or a `client_secret`.

### B7. Provider call limits (#168)

Fixed windows in Valkey, shared by the API tasks that use the same Valkey: `INCR`, and `PEXPIRE` on the first count, in one Lua script, with the window in the key. On the Demo, Valkey is a sidecar in each host's API task and persists nothing (`--save ""`, `--appendonly no`), so every count and the pause are per host (see the scope note below the table).

| Limit | Counted per | Default | Window | Paths |
|---|---|---|---|---|
| Customer | user | 20 a minute | 1 min | checkout start, payment-status, resume, cancel, a customer's refund retry and reconcile |
| Operator | order | 6 a minute | 1 min | the admin refund reconcile, the admin payment reconcile and the admin close, together |
| Flow scan | attempt | 1 a minute | 1 min | the flow list scan for a lost create (3 pages at most) |
| Automatic | all API tasks on one Valkey | 15 items a minute | 1 min | the inbox worker and the reconciliation |
| Provider lookups | all API tasks on one Valkey | 120 GET a minute | 10 s, 20 per window | every PAY.JP GET: flow, flow list, refund, refund list, event |

- **Scope on the Demo.** The API and Valkey containers are both essential in one task, so a task restart, a Valkey restart and a Spot / On-Demand switch all start the counts and the pause from zero: at most one extra window of calls each time. While a Spot and an On-Demand host both serve (failover, failback), each has its own budget, so up to twice the totals can reach PAY.JP; a 429 then pauses only the host that got it. A budget shared across hosts would need a shared store (ElastiCache or the database), which the Demo's cost target does not justify: on 2026-12-13 it was decided not to add one and to accept this risk. PAY.JP's own 429 remains the outer limit. The database claims, leases and attempt limits (B5) do not depend on Valkey, so a reset never lets two workers handle one item.
- Any Valkey failure refuses the call (fail closed). A customer then gets 429 `TOO_MANY_REQUESTS`, which the store shows as its "unknown, check later" view; the jobs stop for that run. A Valkey restart loses the counters: at most one extra window of calls follows.
- **Window boundaries.** A fixed window lets up to twice its limit through around a boundary. For the shared lookup budget that would be 240 GET within seconds, so it counts in 10-second windows: at most 40 GET across a boundary. The per-subject limits stay at one minute: a boundary burst there is at most 40 calls of one customer, of which only the money-free lookups reach the shared budget.
- **PAY.JP's 429.** Any 429 from PAY.JP sets a shared pause in Valkey for its `Retry-After`. The value is read as seconds or as an HTTP date, because the guide does not say which. It is bounded to 1 s – 10 min, a minute when absent or unreadable, and a shorter value never cuts a running pause short. While it runs, every limited call on every task sharing that Valkey is refused: checkout start, payment-status, resume and cancel at the customer's entry, before anything is reserved or sent; a new refund records its attempt (R1) and sends nothing, because its pre-send flow lookup is refused, so a later retry or reconcile sends it with its own key. The webhook receipt is not limited: a delivery is still stored.
  - A 429 on a GET is "unavailable": nothing changes.
  - A 429 on a create, cancel or refund marks the send `RESENDABLE` (B2), and the next step re-sends with the same key while the key is valid. The guide does not say whether a 429 means "not processed"; either way the same key settles it, because a processed request is replayed. A refused re-send keeps the outcome unknown, and the lookups decide.
- **Money-moving requests.** Create, cancel and refund requests never count against the lookup budget: they are sent after their send claim. They are limited only at the customer's entry (20 a minute each). Many customers paying at once each send one create; a burst large enough to meet PAY.JP's own limit is answered 429, recovered as above, and pauses the jobs. A new refund request is not limited, because R1 opens one per order.
- One run handles at most 5 events, 5 payment attempts and 5 refund attempts, one at a time.

PAY.JP's documented limits, as checked on 2026-12-13:

| Point | The v2 documentation | Our handling |
|---|---|---|
| Numeric rate limit (test or live) | Not stated (no v2 page; the v1 page is gone) | Unknown; our budgets are our own, not PAY.JP's |
| 429 | `rate_limit_exceeded`, "too many requests in a short time"; retry after `Retry-After` (unit not stated) | Shared pause, as above |
| Whether a 429 was processed | Not stated | Same-key re-send for POST; lookups decide |
| 429 in the retryable list | Neither in the retryable (502/503/504, network) nor in the non-retryable list (400/401/402/404/422) | Treated as retryable with the same key, after the pause |
| GET vs POST, per endpoint, per key | Not stated | One shared lookup budget; POSTs limited per customer |
| payments.js (browser, public key) vs secret-key calls | Not stated | The browser's calls are outside our budgets; they use the customer's own connection |
| Test mode vs live mode | Not stated | Not assumed equal; no load test against the real API |

Expected PAY.JP calls (estimates, not measured under load):

| Case | Calls |
|---|---|
| A card payment | create 1, payment-status GET 1, resume GET 0 or 1 |
| Its webhook | none when the browser settled the payment first; otherwise event GET + flow GET = 2 |
| An admin refund | flow GET + refund POST = 2; its refund webhooks usually none |
| An admin close | flow cancel POST + flow GET = 2 (none for an attempt never sent) |
| An abandoned flow | at most 12 GETs, 3, 6, 12 ... minutes apart, up to 6 h |
| A lost create | up to 3 list pages per check, at most one scan per attempt a minute |
| The jobs at most | 15 items a minute × up to 6 calls, but never more than 20 GET per 10 s for all GETs together |

### Demo activation (design only; each step needs its own approval)

The design, the expected Terraform change scope and the runbook are in `docs/payjp-demo-activation.md`. In short:

- CloudFront: the API distribution has one default behavior for every path (all methods, `CachingDisabled`, the origin-verify header). The webhook reuses it; only `X-Payjp-Webhook-Token` is added to the origin request policy's header list. No new behavior, ALB, NAT Gateway, Lambda or SQS.
- The store's CSP: none exists today. If one is added, the payments.js reference states `script-src https://js.pay.jp` and `frame-src https://js.pay.jp` (`https://applepay.cdn-apple.com` only for Apple Pay, which the card-only flow does not use). It does not state `connect-src`, `img-src`, `style-src` or the 3-D Secure origins, so a CSP starts as Report-Only and is enforced only after the observed origins are reviewed.
- SSM SecureString `/ec-portfolio/demo/payjp/secret-key` and `/ec-portfolio/demo/payjp/webhook-token`, referenced by the task definition's `secrets`, with the execution role granted exactly these ARNs (B6).
- `PayjpProperties.checked` still refuses the `demo` profile. A Demo test-mode switch is a code change with its own review; `prod` and live mode stay refused.
- Falling back to the mock goes through a drain first (`app.payment.payjp.new-checkouts-enabled=false`, #170): new checkouts are refused before anything is reserved, and everything for open orders keeps running. The drain is complete only once the drained task revision serves on every host that can serve (no older revision left) and every serving task then logs that no PAY.JP attempt is open; only then does the provider switch to `mock`. Under the mock, a paid PAY.JP order is refused a refund (`REFUND_NOT_ELIGIBLE`, never the mock gateway), so a later refund needs PAY.JP switched back on with new checkouts kept off.
- With Cognito on, the full-page 3-D Secure return arrives signed out (tokens in memory); the payment page offers a sign-in that comes back to the same order (#169).
- The night and weekend stop and the Spot / On-Demand failover stay as they are. The reconciliation pass recovers what PAY.JP's retries miss.

### Configuration

- `app.payment.provider` stays `mock` in every profile; `payjp` only explicitly. A missing provider stays a startup failure.
- Until the delivery of the production settings (B6) is approved, `payjp` starts only in a local test setup (#167, `PayjpProperties.checked`). Every one of these must hold, or startup fails without naming a key:
  - the `local` profile, and neither `demo` nor `prod`;
  - `app.payment.payjp.local-test-enabled=true`;
  - mode `test`;
  - an `sk_test_` secret key and a `pk_test_` public key;
  - the default base URL `https://api.pay.jp`.
- The store shows PAY.JP only when its build has `VITE_PAYJP_LOCAL_TEST_ENABLED=true` and a `pk_test_` public key. The build refuses a `VITE_*` value that looks like a secret key or a live public key. The demo workflows set neither, so the demo build keeps the mock. The procedure is in `docs/payjp-local-test-mode.md` (#167).
- No new AWS infrastructure: no ALB, NAT Gateway, Lambda or extra database. The webhook reaches the existing API through the existing CloudFront distribution.

### Database

One migration per step: V16 for the attempt columns (#165), V17 for the refund attempt columns (#166), and V18 for the webhook inbox and the reconciliation columns (`reconcile_checks`, `reconcile_next_at`) (#168). Cognito's V14 and V15 are on main since 2026-12-16, and Flyway refuses an out-of-order version, so the three merge in this order.

## Open questions and their state

| # | Question | From the specification | Observed in test mode (2026-12-12) |
|---|---|---|---|
| 1 | Can a repeated step 1 get the `client_secret` back? | Yes: `GET` returns it; storing it is forbidden | `GET` returned the same `client_secret` as the create. List items carry it too |
| 2 | Do unconfirmed flows expire; is there a cancel? | Cancel exists; expiry of an unconfirmed flow not stated | Cancel of an unconfirmed flow and of a flow in `requires_action`: 200 `canceled` (`cancellation_reason` stayed `null`). A second cancel and a confirm after cancel: 400 `invalid_status`. Expiry was not waited for |
| 3 | Can an unknown refund be found without its id? | Yes: `GET /v2/payment_flows/{id}/refunds` and refund `metadata` | Yes. A full refund (`pyr_` id) succeeded at once; the same key replayed the same refund; the flow's refund list held exactly that refund with our `metadata`; a second full refund with a new key: 400 `already_refunded`. The flow itself stays `succeeded` with `amount_received` unchanged, so refunds are judged from refund objects only |
| 4 | Idempotency scope | Not in the specification | Same key and parameters: 200 with the same flow. Other parameters: 409 `idempotency_conflict`. The same key on `POST /v2/payment_refunds` was processed as a new request (400 `invalid_status`), so the key is scoped per endpoint at least |
| 5 | `next_action`, `last_payment_error`, status after a failed 3-D Secure | Free-form objects | A server confirm gave `requires_action` (`next_action.type` `card_three_d_secure`, a PAY.JP page with the public key, no `client_secret`). After the 3-D Secure screen: success → `succeeded`; failure → `requires_payment_method` (`three_d_secure_failed`); success with the card declined at payment → `requires_payment_method` (`card_declined`). A flow in `requires_payment_method` accepted a new confirm (back to `requires_action`), so it is not terminal. `last_payment_error` keeps the old error after the new confirm: the status decides, never this field. An abandoned 3-D Secure stayed `requires_action`. A flow cancelled while in `requires_action`, then authenticated in the browser, stayed `canceled` with no amount received and no later event |
| 6 | Webhook ordering, duplicates, payload | `Event.data` is the resource | Events `payment_flow.created` and `payment_flow.canceled` (newest first); `data` is the flow **with its `client_secret`**. Delivery not tested (needs a public URL) |
| 7 | The flow id prefix | Not fixed | `pfw_` + 28 hex (also `cus_`, `pm_`, `evnt_`) |
| 8 | `include_client_secret=false` on create (without `confirm`) | Allowed on create and update | Accepted on create, with and without `confirm`, and returned in `redirect_options` |

Also observed: `GET /v2/payment_flows` lists newest first with `metadata`, so the flows of one run were all found by matching `metadata`; the `customer_id` filter works. Every `livemode` value in the responses was `false` (53 requests in total, at most 30 per run, no polling or automatic retry).

Observed test-mode behaviour is recorded apart from what the documentation guarantees. The 24-hour retention is not tested by waiting.

**Local E2E of steps 1 to 3 (2026-12-13).** E1 to E7 passed against the build of `4649e8e`, with one flow and one attempt per order, one payment per paid flow and one refund on the refunded flow. The API made 23 PAY.JP calls in two sessions; read-only checks made 10 more, and the card-only check below 2 (create, cancel). Every `livemode` was `false`. The run, its counts and its checks are in `docs/payjp-local-test-mode.md`. It also showed:

- 3-D Secure was asked for the test card `4242 4242 4242 4242` too.
- Without `payment_method_types`, the payment form offered PayPay, and the flows listed `["card", "paypay", "apple_pay"]` (a field the `PaymentFlow` schema does not list). A flow created with `["card"]` listed only `card`. The create request now sends it (#165).
- A 3-D Secure start page reloaded after about two hours answered 400. Reopening the order's payment page (resume) paid the same flow.
- `last_payment_error` kept `three_d_secure_failed` or `card_declined` after the flow succeeded, as in question 5.

## Delivery plan (each a PR, after test mode; all merged on 2026-12-16)

1. Backend: the REST client, B2 step 1, B3 step 2, B1 mapping (mock path unchanged) — PR #165
2. Backend: B4 full refunds, and lookup-based recovery of unknown creates and refunds — PR #166
3. Frontend: payments.js, 3-D Secure return, duplicate-click guard, pending and reload recovery (resume), local test-mode activation — PR #167; local E2E E1 to E7 passed 2026-12-13
4. Webhook inbox and processing, the automatic reconciliation pass (B5), and the provider call limits (B7) — PR #168, with the retry bound, claim lease and fencing, the operator payment reconcile and the 429 pause

## Consequences

- The PAY.JP checkout gains a second step; the mock keeps today's single step, so existing clients and tests are unchanged.
- The existing safety contracts hold with a different mechanism: one flow per attempt, a fenced hand-out of the `client_secret`, and a server-side lookup instead of "re-drive with the same key".
- Some unknown outcomes (no match, ambiguous matches, a flow beyond the scanned pages, a request whose answer was never recorded) become operator tasks.
- Costs: no AWS cost. PAY.JP fees apply in live mode only.
