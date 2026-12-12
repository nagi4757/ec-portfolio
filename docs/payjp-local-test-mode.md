# PAY.JP test mode on a local machine

The store can pay with PAY.JP (ADR-004) **only on a developer machine, in test mode**.
Every other environment uses the mock provider, and the demo and production profiles
refuse to start with PAY.JP. Webhooks are not implemented yet (step 4): the server
decides every payment by asking PAY.JP for the flow.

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

- A live key, live mode, or a `demo` / `prod` profile always stops startup, whatever
  else is set. The test profiles (`test`, `integration-test`) may use a stub URL.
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
- The GitHub Actions workflows set no `VITE_PAYJP_*` variable, so the demo build never
  shows PAY.JP (`src/features/checkout/payjp/contract.test.ts`).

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
   The answer carries the flow's client secret once, with `Cache-Control: no-store`.
2. The store opens `/checkout/payment/{orderId}`. The client secret stays in memory.
   Only the order id is kept in `sessionStorage`, so a reload continues the same order.
3. PAY.JP's widget (`@payjp/payments-js`) takes the card in its own frames. The card
   number and CVC never reach this application.
4. `confirmPayment` either leaves for 3-D Secure, then the return page, or returns an
   error:
   - a declined card (`payment_error`) can be retried on the same flow;
   - any other error is followed by a status check.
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

## Real-API E2E (not run yet)

Run these only when approved, in one session, against test mode only. Use the official
test cards: https://docs.pay.jp/v2/guide/developers/testcards

Stop the session at once if any of these happen:
- an answer shows `livemode: true`;
- startup or any check refuses a key;
- the API logs a verification mismatch.

The first column counts calls the API makes to PAY.JP; this repository counts them
from its own code. The second estimates calls the PAY.JP script makes from the browser
(widget start-up and confirms), which this application does not make or log.

| # | Scenario | API → PAY.JP | Browser → PAY.JP (est.) |
| --- | --- | --- | --- |
| E1 | Normal payment, with a double click on Pay. Checks that only one confirm runs and the order becomes paid. | 2 (create, get) | 2–3 |
| E2 | 3-D Secure succeeds. Checks the return page, the stripped query, and the order becoming paid. | 2 (create, get) | 2–3 + 3-D Secure pages |
| E3 | 3-D Secure fails, then "pay again" with a normal card on the same flow. | 4 (create, get, get, get) | 4–6 + 3-D Secure pages |
| E4 | Declined card, then another card on the same flow without leaving the page. | 2 (create, get) | 3–4 |
| E5 | Cancel before paying. Checks that the stock comes back and the cart shows the items again. | 3 (create, cancel, get) | 1–2 |
| E6 | Reload on the payment page, then pay. Checks that the same order and flow continue. | 3 (create, get, get) | 3–5 |
| E7 | Full refund of E1 from the admin screen. A reconcile runs only if the refund stays pending. | 2–3 (get, refund, [get refund]) | 0 |
| | Total | 18–19 | about 15–25 |

Two checks need no further PAY.JP call:
- **Order ownership.** Open another customer's `/checkout/payment/{orderId}`. The API
  answers 404 before it asks PAY.JP.
- **Startup refusal.** Start the API with the `demo` profile and the same settings. It
  refuses before any call.

The following are covered by integration tests with a stubbed PAY.JP, not by the real
API:
- a confirm racing a cancel;
- a lost answer after payment;
- a lost answer to a create or refund, and its re-send rules;
- broken list pagination;
- the mock regression.

After the run, record:
- the flow and refund ids (test objects only);
- the order states;
- the bundle check counts;
- the number of calls made.

Leave nothing outside the test objects this run created.
