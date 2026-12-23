# PAY.JP test mode on a local machine

This document covers PAY.JP (ADR-004) **on a developer machine, in test mode**. PAY.JP
runs in test mode only: the production profile refuses to start with it, and the demo
profile accepts it only through the reviewed Demo stages (`payjp_demo_stage`,
`docs/payjp-demo-activation.md`). Those stages are implemented but not applied, so the
Demo still uses the mock provider. The server decides every payment by asking PAY.JP
for the flow. Webhooks and the automatic reconciliation (step 4) only trigger
those same lookups; no webhook reaches a developer machine (see
[Webhooks and automatic reconciliation](#webhooks-and-automatic-reconciliation)).

## When PAY.JP is switched on

### API

`app.payment.provider` defaults to `mock`. With `payjp`, the application refuses to
start unless all of the following hold (`PayjpProperties.checked`):

| Setting | Required value |
| --- | --- |
| Active profiles | `local`, and neither `demo` nor `prod` |
| `app.payment.provider` | `payjp` |
| `app.payment.payjp.local-test-enabled` | `true` |
| `app.payment.payjp.mode` | `test` (the default) |
| `app.payment.payjp.secret-key` | `sk_test_` followed by letters and digits |
| `app.payment.payjp.public-key` | `pk_test_` followed by letters and digits |
| `app.payment.payjp.base-url` | `https://api.pay.jp` (the default) |

- A live key, live mode, or a `prod` profile always stops startup, whatever else is
  set; so does a `demo` profile beside `local`. The test profiles (`test`,
  `integration-test`) may use a stub URL.
- The error messages never include a key.
- With `payjp`, the API has no `PaymentGateway`: the mock checkout endpoint refuses to
  run, and a mock charge is not refunded through PAY.JP.

### Store web

The PAY.JP screens appear only when the build is given both of these. Otherwise the
store keeps the demo (mock) payment methods.

| Variable | Required value |
| --- | --- |
| `VITE_PAYJP_LOCAL_TEST_ENABLED` | `true` |
| `VITE_PAYJP_PUBLIC_KEY` | `pk_test_` followed by letters and digits |

- Every `VITE_*` value is built into the browser bundle. `vite.config.ts` refuses to
  build when a `VITE_*` value looks like a secret key (`sk_test_` / `sk_live_`) or a
  live public key (`pk_live_`). It names the variable, never the value.
- The GitHub Actions workflows never set `VITE_PAYJP_LOCAL_TEST_ENABLED`. The Demo build
  takes only `VITE_PAYJP_DEMO_TEST_ENABLED` and `VITE_PAYJP_PUBLIC_KEY`, two reviewed
  literals in `ci.yml`, in the store build step alone
  (`src/features/checkout/payjp/contract.test.ts`); at `'false'` and `''` it keeps the
  mock payment.

## Keys

Both test keys live outside the repository, in `~/.config/ec-portfolio/payjp-test.env`
(mode `600`), as `PAYJP_TEST_SECRET_KEY` and `PAYJP_TEST_PUBLIC_KEY`. They are never
written to the repository, a Docker image, GitHub, or a log. The commands below read
them in a subshell and pass them to the API or Vite under the names those expect. They
never print them.

- The API gets both keys. The store build gets the public key only.
- The secret key is removed from the environment before Vite starts.

## Starting it

The API runs on the host, not in Docker Compose, so the keys never enter a container
definition. Start only the database and Valkey with Compose:

```zsh
docker compose up -d mariadb redis
```

Flyway applies this branch's migrations at startup. If the Compose database also serves
other work, run a throwaway MariaDB and Valkey on other loopback ports instead, and
remove them afterwards.

API on `127.0.0.1:8081`, where the Vite proxy expects it:

```zsh
cd apps/api
(
  set -a; source ../../.env; source ~/.config/ec-portfolio/payjp-test.env; set +a
  export SPRING_PROFILES_ACTIVE=local SERVER_PORT=8081 \
    APP_PAYMENT_PROVIDER=payjp \
    APP_PAYMENT_PAYJP_LOCALTESTENABLED=true \
    APP_PAYMENT_PAYJP_SECRETKEY="$PAYJP_TEST_SECRET_KEY" \
    APP_PAYMENT_PAYJP_PUBLICKEY="$PAYJP_TEST_PUBLIC_KEY"
  unset PAYJP_TEST_SECRET_KEY PAYJP_TEST_PUBLIC_KEY
  exec ./gradlew bootRun
)
```

The environment variable names have no underscore inside a property name
(`LOCALTESTENABLED`, `SECRETKEY`). `PayjpConfigTest` binds exactly these names.

Store web, as a production build served by `vite preview` on `http://localhost:5174`
(the origin the local CORS setting allows):

```zsh
cd apps/store-web
(
  set -a; source ~/.config/ec-portfolio/payjp-test.env; set +a
  export VITE_PAYJP_LOCAL_TEST_ENABLED=true VITE_PAYJP_PUBLIC_KEY="$PAYJP_TEST_PUBLIC_KEY"
  unset PAYJP_TEST_SECRET_KEY PAYJP_TEST_PUBLIC_KEY
  npx vite build && exec npx vite preview --port 5174 --strictPort
)
```

`npm run dev` with the same variables also works. In development, React's StrictMode
runs the page's effects twice, so the payment page asks the API twice on every visit.
The E2E counts below assume the production build.

`dist/` is ignored by Git. It contains the public key, so delete it afterwards
(`rm -rf dist`).

### Checking the bundle

After the build, inside the same kind of subshell (counts only, no values):

```zsh
(
  set -a; source ~/.config/ec-portfolio/payjp-test.env; set +a
  echo "secret key:       $(grep -rlF -- "$PAYJP_TEST_SECRET_KEY" dist | wc -l)"   # expect 0
  echo "sk_/pk_live_:     $(grep -rlE 'sk_(test|live)_|pk_live_' dist | wc -l)"   # expect 0
  echo "public key files: $(grep -rlF -- "$PAYJP_TEST_PUBLIC_KEY" dist | wc -l)"  # expect 1
)
```

## How a payment runs

1. Checkout (`POST /api/user/checkout`) reserves the order and creates the payment flow.
   The flow offers cards only (`payment_method_types: ["card"]`). Without that list
   PAY.JP offers every method the account enables, PayPay and Apple Pay included.
   The answer carries the flow's client secret once, with `Cache-Control: no-store`.
2. The store opens `/checkout/payment/{orderId}`. The client secret stays in memory.
   Only the order id is kept in `sessionStorage`, so a reload continues the same order.
3. PAY.JP's widget (`@payjp/payments-js`) takes the card in its own frames. The card
   number and CVC never reach this application.
4. `confirmPayment` either leaves for 3-D Secure, then the return page, or returns an
   error:
   - a declined card (`payment_error`) can be retried on the same flow;
   - any other error is followed by a status check.

   In test mode, 3-D Secure was asked for `4242 4242 4242 4242` too. Its test screen
   lets you choose success or failure.
5. The return page (`/checkout/payment/{orderId}/return`):
   - removes PAY.JP's query from the address with `history.replaceState`;
   - sends no referrer while it is shown;
   - asks the API (`POST .../payment-status`).
6. Only the API's answer settles the order:
   - paid;
   - cancelled (the order is cancelled and its stock returned);
   - still payable (`requires_payment_method` after a decline or a failed 3-D Secure);
   - processing. While processing, the page checks again at most 5 times, 2 seconds
     apart. After that the customer re-checks with a button, one check per click.
     An unknown or processing payment is never shown as failed.
7. A reload, or the "pay again" button, calls `POST .../resume`. It hands out the same
   flow's client secret again, for the order's owner only. No new checkout key is made
   while the tab has an open payment.

## Webhooks and automatic reconciliation

Step 4 (ADR-004 B5 and B7). Nothing here is needed for a local payment.

- `POST /api/webhooks/payjp` accepts a delivery only with the token in
  `app.payment.payjp.webhook-token` (`APP_PAYMENT_PAYJP_WEBHOOK_TOKEN`). PAY.JP
  cannot reach a developer machine, and no public tunnel is used, so leave it
  unset: every delivery is then refused with 401. The token is never an API key,
  and it is never printed.
- The automatic jobs run locally too, 60 seconds after startup: the inbox every
  30 seconds and the reconciliation every 60 seconds. They only look up (flow,
  flow list, refund, refund list, event); they never create, cancel or refund.
  To keep a measured run's calls exact, set
  `APP_PAYMENT_PAYJP_JOBS_ENABLED=false`.
- An inbox event is tried at most 8 times. Each try first claims the event in
  the database for 3 minutes (`jobs.claim-lease`, longer than six calls at the
  HTTP timeouts). A worker that dies leaves the event to the next try once the
  claim ends; a worker that was overtaken records nothing, because only the
  latest claim may finish the event. After the 8th try, or when the 8th claim
  ended without a finish, the event is `FAILED` (`attempts_exhausted` for the
  latter). The limit holds across restarts: it is checked in the query and in
  the claim.
- Each open PAY.JP attempt older than 2 minutes is checked at most 12 times,
  3, 6, 12 ... minutes apart, up to 6 hours. A check claimed but lost to a
  crash, or answered "unavailable" because the shared lookup budget was used
  up, still counts. A refusal by the per-minute job limit happens before the
  claim and counts nothing.
- Call limits are counted in the `redis` service started above. A customer may
  send 20 requests a minute to the PAY.JP paths (checkout, status, resume,
  cancel, refund retry); more get 429, which the store shows as "unknown, check
  later". If the service is down, every limited request gets 429: the limits
  fail closed. When PAY.JP answers 429, every limited call on every API task
  that shares the service is refused for its `Retry-After` (1 second to 10
  minutes; a minute if absent). A checkout, resume or cancel is then refused at
  the door; a new refund records its attempt and sends nothing until a later
  retry or reconcile. Counts and the pause live only in that service: a restart
  of it, or another host with its own, starts from zero. The database claims
  above do not depend on it.

### When automation gives up

Nothing changes from time alone: an event or attempt that automation gave up on
leaves the order, payment, refund and stock as they are. The API logs an ERROR
with the event or attempt and its order. Then:

1. Payment still `PAYMENT_PENDING`: the admin order page's "決済状態を再確認"
   button, which calls `POST /api/admin/orders/{orderId}/payment/reconcile`.
   It looks up the flow, as the customer's status check does, and records the
   outcome. It never creates or cancels a flow, never returns a client secret,
   and offers no way to mark a payment paid or failed by hand. 6 calls a minute
   per order, shared with the refund reconcile.
2. Refund left `PENDING_CONFIRMATION`: `POST
   /api/admin/orders/{orderId}/refund/reconcile` (admin), as before.
3. Answer 202, or 429: check again later. Answer 404: the order has no PAY.JP
   payment.
4. A `FAILED` inbox event needs no action of its own: it only prompted a
   lookup that steps 1 and 2 repeat. To list them:
   `SELECT event_id, event_type, resource_id, attempts, last_error FROM
   payjp_webhook_events WHERE status = 'FAILED'`.

## Draining PAY.JP

To stop new PAY.JP payments without leaving the orders already open, set
`app.payment.payjp.new-checkouts-enabled=false`
(`APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED=false`) and restart the API. The
provider stays `payjp`.

- A checkout with a new idempotency key gets 503 `NEW_PAYMENTS_SUSPENDED`
  before anything is reserved; the store says payments are paused and keeps
  the key. A checkout whose key is already stored continues its own order.
- Everything for orders already open keeps working: payment status, resume,
  cancel, customer and operator refunds, both admin reconciles, the webhook and
  the automatic jobs.
- The three switches are independent: new checkouts (above), the jobs
  (`APP_PAYMENT_PAYJP_JOBS_ENABLED`) and the webhook (its token). A drain keeps
  the jobs and the webhook on.
- While draining, the reconciliation job logs the number of open PAY.JP
  payment and refund attempts each time it changes, and
  `PAY.JP drain: no open payment or refund attempt is left` when it reaches
  zero.

Switch `app.payment.provider` to `mock` only after that line, and only when
every API process that can serve runs with the switch off: each process logs
for itself, so a zero line while an older process still accepts checkouts
does not count (the Demo's conditions are in `docs/payjp-demo-activation.md`).
Open attempts include ones automation gave up on: settle those first, as
above. Started with the mock while PAY.JP attempts are still open, the API logs
an ERROR with their counts and changes nothing; switching back to `payjp`
resumes them. To undo a drain, set the switch back to `true` and restart.

Under the mock, a paid PAY.JP order cannot be refunded: the refund is refused
with 409 `REFUND_NOT_ELIGIBLE` before the order is touched, and a PAY.JP charge
never goes to the mock gateway. Such an order is settled, so the drain does
not count it. Refunding it later needs `payjp` switched back on (new checkouts
may stay off).

## Real-API E2E (run 2026-12-13)

Run these only when approved, against test mode only. Use the official test cards:
<https://docs.pay.jp/v2/guide/developers/testcards>

Stop the session at once if any of these happen:

- an answer shows `livemode: true`;
- startup or any check refuses a key;
- the API logs a verification mismatch.

The run used the build of `4649e8e` (step 3 before the card-only and refund-credentials
fixes), a throwaway MariaDB and Valkey on loopback, and E2E-only users and products.
"API → PAY.JP" was measured: the API ran with `-Dhttps.proxyHost=127.0.0.1
-Dhttps.proxyPort=<port> -Dhttp.keepAlive=false` through a loopback CONNECT proxy that
allowed `api.pay.jp:443` only and logged one line per connection, without decrypting
anything. Browser calls to PAY.JP were not measured.

| # | Scenario | API → PAY.JP planned | Measured | Result |
| --- | --- | --- | --- | --- |
| E1 | Normal payment, with a double click on Pay | 2 (create, get) | 4 | PASS: one 3-D Secure, one payment (`amount_received` = amount). The first 3-D Secure screen was left open for about two hours; reloading it then gave HTTP 400, so the order's payment page was reopened twice (two `resume`, the second after logging in again) and the same flow was paid |
| E2 | 3-D Secure succeeds | 2 (create, get) | 3 | PASS. The payment page was opened in a second tab, which adds one `resume` |
| E5 | Cancel before paying | 3 (create, cancel, get) | 3 | PASS: order cancelled, flow `canceled`, stock back, items back in the cart |
| E7 | Full refund of E1 from the admin screen | 2–3 | 2 (get, refund) | PASS: refund `succeeded` at once, the only refund on the flow, order cancelled, stock back |
| E3 | 3-D Secure fails, then "pay again" on the same flow | 4 (create, get, get, get) | 4 | PASS: one attempt and one flow for the order |
| E4 | Declined card, then another card | 2 (create, get) | 4 | PASS: one attempt and one flow for the order. The page took the "pay again" path (a status check, then `resume`), not the in-page decline notice. Whether 3-D Secure came before the decline, or the confirm error was not a `payment_error`, was not recorded |
| E6 | Reload on the payment page, then pay | 3 (create, get, get) | 3 | PASS: same order and flow after the reload |

Also checked, with no PAY.JP call:

- **Order ownership.** Another customer's `resume`, `payment-status` and `cancel` for a
  paid order all answered 404 `ORDER_NOT_FOUND`.
- **Open payment.** While an order waits for payment, the checkout page shows it and
  disables "place order".
- **Settled order.** Opening the payment page of a paid order calls no PAY.JP API, clears
  the tab's records and shows the order.
- **Startup refusal.** With `local,demo` and `local,prod` the built API refused to start
  (`IllegalStateException`, no key in the message).
- **Secrets.** The store bundle held the public key in one file and no secret key. The
  API, proxy, build and preview logs held no key, client secret, card number, bearer
  token or idempotency key. `sessionStorage` held only the order id and the checkout key
  while a payment was open, and nothing after it settled.

What the run showed:

- Before the card-only fix, the payment form offered PayPay, and the flows listed
  `["card", "paypay", "apple_pay"]`. A test-mode flow created afterwards with
  `["card"]` listed only `card`.
- A 3-D Secure screen left open for a long time cannot be resumed. Reopen the order's
  payment page instead: it pays the same flow.
- `last_payment_error` keeps the earlier failure (`three_d_secure_failed`,
  `card_declined`) after the flow succeeds; the status decides.
- Browser automation needs site access to the PAY.JP domains for the 3-D Secure screen.
  Without it, a person completes that screen.

The following are covered by integration tests with a stubbed PAY.JP, not by the real
API:

- a confirm racing a cancel;
- a lost answer after payment;
- a lost answer to a create or refund, and its re-send rules (a re-send refused with
  401 or 403 is not sent again);
- broken list pagination;
- the mock regression.

After a run, delete the throwaway database, Valkey and `dist/`, and leave nothing outside
the test objects the run created. The paid test orders of this run were left paid; test
mode moves no money.
