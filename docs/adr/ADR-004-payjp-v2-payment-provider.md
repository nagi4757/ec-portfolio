# ADR-004: PAY.JP API v2 as the Payment Provider (Contract Check and Design)

<!-- markdownlint-disable MD013 MD060 -->

- Status: Proposed. The direction (option 3, a two-step checkout decided by a server-side status lookup) was approved on 2026-12-12, and test mode confirmed what it relies on (below). Steps 1 to 3 of the delivery plan are stacked Draft PRs (#165, #166, #167), and a local test-mode E2E of them (E1 to E7) passed on 2026-12-13. The provider stays off by default and starts only in a local test setup (Configuration). Nothing is merged or deployed, no live-mode call is made, and no SSM parameter, IAM or Terraform change is made. The mock gateway stays the only provider outside a developer machine.
- Date: 2026-12-12 (revised the same day: the official OpenAPI specification, the safety contract B1 to B6; revised 2026-12-13: resume, local activation, card only, re-sends refused for the credentials, the local E2E)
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
- The v2 guide pages cited in the table.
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

### B5. Webhook — `POST /api/webhooks/payjp`

- Compare `X-Payjp-Webhook-Token` in constant time; 401 otherwise.
- Parse only `id`, `type`, `livemode`, `data.object`, `data.id`. **The raw payload is never stored or logged**: `data` is the resource, and a Payment Flow event carries its `client_secret` (seen in test mode). The same holds for flow lists.
- `livemode` must equal the configured mode; otherwise the event is recorded as ignored.
- Durable inbox in the existing database: `event_id` unique, `type`, `object`, `resource_id`, `livemode`, `received_at`, `processed_at`, `attempts`, `last_error`. Insert (an existing `event_id` is a no-op), commit, **then** answer 2xx.
- Processing runs after the commit: B3 for a flow, B4's lookup for a refund. De-duplication is on insert only, so an event whose processing failed stays unprocessed and is retried, never dropped as a duplicate.
- Processing is claimed per row (a claim time in the row) so two API tasks during a Spot failover do not both work on it.
- Recovery without webhooks: a bounded reconciliation pass over open PAY.JP attempts older than a few minutes (B3 by id), and `GET /v2/events?object=payment_flow` from the last processed event. Both use the existing backend and database; no new AWS service.

### B6. Secrets

- `client_secret`: not stored, not logged, not put in a URL by us (`include_client_secret=false`), returned with `Cache-Control: no-store`, never sent back to our API. If a redirect still carries it, the return page removes the query with `history.replaceState` before rendering and sets `Referrer-Policy: no-referrer`. Today the Demo CloudFront has no access logging and the Store has no analytics; enabling either later must exclude this route's query.
- Secret key and webhook token: SSM SecureString referenced by the ECS task definition's `secrets` (the pattern already used for `APP_AUTH_JWT_SECRET` and `DB_PASSWORD`), names proposed `/ec-portfolio/demo/payjp/secret-key` and `/ec-portfolio/demo/payjp/webhook-token`. The adapter refuses to start if the key prefix does not match the configured mode (`sk_test_` for test). Creating them and the execution role grant need their own approval.
- Only the public key (`pk_`) is in the frontend build. Tests, logs, issues and PRs never contain a key, a token or a `client_secret`.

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

One migration per step: V16 for the attempt columns (#165), V17 for the refund attempt columns (#166), and a later one for the webhook inbox. Cognito's open PRs take V14 and V15, and Flyway refuses an out-of-order version, so the numbers are confirmed when each is merged.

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

## Delivery plan (each a Draft PR, after test mode)

1. Backend: the REST client, B2 step 1, B3 step 2, B1 mapping (mock path unchanged) — Draft PR #165
2. Backend: B4 full refunds, and lookup-based recovery of unknown creates and refunds — Draft PR #166
3. Frontend: payments.js, 3-D Secure return, duplicate-click guard, pending and reload recovery (resume), local test-mode activation — Draft PR #167; local E2E E1 to E7 passed 2026-12-13
4. Webhook inbox and processing, and the periodic reconciliation pass (B5)

## Consequences

- The PAY.JP checkout gains a second step; the mock keeps today's single step, so existing clients and tests are unchanged.
- The existing safety contracts hold with a different mechanism: one flow per attempt, a fenced hand-out of the `client_secret`, and a server-side lookup instead of "re-drive with the same key".
- Some unknown outcomes (no match, ambiguous matches, a flow beyond the scanned pages, a request whose answer was never recorded) become operator tasks.
- Costs: no AWS cost. PAY.JP fees apply in live mode only.
