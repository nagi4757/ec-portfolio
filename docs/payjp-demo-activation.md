# PAY.JP on the Demo: activation design (test mode only)

<!-- markdownlint-configure-file { "MD013": { "tables": false } } -->

Status: **design only**. Nothing here has been applied. The Demo keeps the mock
provider. Every step below needs its own approval: the code changes, each
Terraform plan and apply, the SSM values, the PAY.JP dashboard, and the first
run. Live mode and the `prod` profile stay refused.

Read with [ADR-004](adr/ADR-004-payjp-v2-payment-provider.md) (B5 to B7) and the
local runbook [payjp-local-test-mode.md](payjp-local-test-mode.md). The facts
below were read from `infra/terraform/demo`, `infra/runtime/demo` and the
GitHub workflows at main `95ce286` (2026-12-13). No AWS call was made.

## Preconditions

- #165, #166, #167 and #168 merged in that order, each with CI SUCCESS on its
  own run against main (the stacked PRs have had no CI run yet).
- The Flyway numbers settled with Cognito: PAY.JP uses V16 to V18, and
  Cognito's open PRs use V14 and V15. Flyway refuses a lower version after a
  higher one has been applied, so the Demo database must not reach V16 before
  V14 and V15 exist on main. Either Cognito's migrations merge first, or the
  backend is not deployed between the two merges, or the PAY.JP migrations are
  renumbered when they merge.
- The local real E2E (E1 to E7) passed on 2026-12-13; it is not repeated here.

## What changes and what does not

| Area | Change | Not changed |
| --- | --- | --- |
| API code | A Demo test-mode switch (below) | Mock stays the default; live mode and `prod` refused |
| Store build | Two `VITE_*` values for PAY.JP test mode | The build guard against secret and live keys |
| SSM | 2 SecureString parameters | Existing parameters |
| ECS task definition | 2 `secrets`, a few `environment` values | Container names, users, host networking |
| Execution role | 2 parameter ARNs added to the existing read policy | No `ssm:*`, no `kms:Decrypt` (`alias/aws/ssm`) |
| CloudFront (API) | 1 header added to the origin request policy | Behaviors, cache policy, origin-verify header, geo restriction |
| Origin (nginx) | None | `X-Origin-Verify` check, proxy settings |
| Security groups | None | Outbound 443 already allows `api.pay.jp` |
| New AWS services | None | No ALB, NAT Gateway, Lambda or SQS |

## 1. Code changes before activation (one PR, its own review)

- **Demo test-mode switch.** `PayjpProperties.checked` today allows PAY.JP only
  with the `local` profile. Add an explicit switch for the `demo` profile that
  still requires mode `test`, `sk_test_` and `pk_test_` keys and the default
  base URL, and keeps refusing `prod` and any live key. The switch is off by
  default, so a merged build changes nothing.
- **Store switch.** The store shows PAY.JP only with
  `VITE_PAYJP_LOCAL_TEST_ENABLED=true` and a `pk_test_` key. A Demo build needs
  a switch of its own name, with the same guard: the build still refuses any
  `VITE_*` value that looks like a secret key or a live public key.
- **Drain switch** for the fallback in section 6: a setting that refuses new
  PAY.JP checkouts while the provider stays `payjp`, so that payment-status,
  resume, cancel, refunds, the webhook, the jobs and the admin reconciles keep
  working for the orders already open.
- **Admin button** for `POST /api/admin/orders/{orderId}/payment/reconcile`.
  The API exists (#168); the admin screen has a button for the refund
  reconcile only.
- **Cognito, if it is on.** Cognito keeps its tokens in memory, so the full-page
  3-D Secure round trip comes back signed out. The return page then gets 401
  and shows "unknown, check later" instead of a sign-in. The payment itself is
  safe (the server settles it), but the page must send the customer to sign in
  and back to `/checkout/payment/{orderId}`. Tracked in its own Issue (see the
  PR body).

## 2. Settings delivery

| Setting | Kind | Delivered as |
| --- | --- | --- |
| `APP_PAYMENT_PAYJP_SECRETKEY` | secret | SSM SecureString `/ec-portfolio/demo/payjp/secret-key`, task definition `secrets` |
| `APP_PAYMENT_PAYJP_WEBHOOKTOKEN` | secret | SSM SecureString `/ec-portfolio/demo/payjp/webhook-token`, task definition `secrets` |
| `APP_PAYMENT_PAYJP_PUBLICKEY` | public (`pk_test_`) | task definition `environment` |
| `APP_PAYMENT_PROVIDER`, mode, Demo switch | public | task definition `environment` |
| Store public key and switch | public | GitHub Actions variables on the store build step only |

- The parameters follow `auth_jwt_secret`: `type = "SecureString"`,
  `key_id = "alias/aws/ssm"`, `value_wo` with a `value_wo_version` variable, so
  no value enters the state or the plan.
- The task definition holds parameter ARNs, never values. The execution role
  policy `ecs_task_execution_runtime_secrets` gains exactly the two ARNs
  (`ssm:GetParameters`).
- The host deploy script (`deploy-api-from-ssm.sh`) reads the same application
  secrets with the host role (`ReadDemoApplicationSecrets`). If that path is
  still live at activation, it needs the same two parameters and two ARNs.
  Confirm which paths are live before the plan.
- The Access stack's apply role allows `ssm:PutParameter` on named parameters
  only. Creating the two parameters needs those ARNs in the Access policy
  first, as its own change and apply.
- The webhook token comes from the PAY.JP dashboard (test mode) and is entered
  only as a Terraform runtime variable. It is never printed, committed or
  pasted into a report.

## 3. CloudFront and the origin

The API has its own distribution (the API custom domain), with **one default
behavior** for every path:

- allowed methods include `POST`; cached methods `GET` and `HEAD`;
- the AWS-managed `CachingDisabled` cache policy, so nothing is cached and
  every request reaches the origin;
- the origin request policy `api` forwards a fixed header list (`Accept`,
  `Authorization`, `Content-Type`, `Idempotency-Key`, `Origin`,
  `X-Correlation-ID`, the CORS request headers), all cookies and query strings;
- the origin custom header `X-Origin-Verify`; nginx answers 403 without it.

So `POST /api/webhooks/payjp` already reaches the API through this behavior.
The only change is adding `X-Payjp-Webhook-Token` to the header list of
`aws_cloudfront_origin_request_policy.api` (an in-place update). Without it,
CloudFront drops the header and every delivery gets 401. No new behavior is
needed.

- nginx (`configure-origin.sh`) passes request headers through and strips only
  `X-Origin-Verify`. Its default body limit (1 MiB) is above the API's 64 KiB,
  and its 60 s read timeout is above PAY.JP's 10 s.
- The API answers webhooks with `Cache-Control: no-store`; with
  `CachingDisabled` nothing is stored at the edge.
- **Geo restriction.** The distribution allows JP and KR only. PAY.JP does not
  document where its webhook requests come from. The real-webhook E2E checks
  that deliveries arrive. If they are refused with 403 by the geo restriction,
  stop, and decide separately; do not widen it on the spot.
- `custom_error_response` keeps error TTLs at 0; webhook answers (200, 400, 401,
  413) are never cached either way.

## 4. Content Security Policy

The store distribution sets no CSP today (no response headers policy, no
`<meta>`). Adding one is optional hardening, not a requirement for PAY.JP.

- The payments.js reference states: `script-src https://js.pay.jp` and
  `frame-src https://js.pay.jp`; `https://applepay.cdn-apple.com` in
  `script-src` only for Apple Pay, which the card-only flow does not use.
- It does not state `connect-src`, `img-src`, `style-src`, or the origins of
  the 3-D Secure pages.
- The 3-D Secure step is a full-page navigation, not a frame.
- So a CSP starts as `Content-Security-Policy-Report-Only` in a response
  headers policy on the store behavior, with `'self'`, the API origin and the
  two stated PAY.JP sources. It is enforced only after a test-mode run shows no
  report for the payment pages. The admin site needs no PAY.JP source.

## 5. Turning it on (order)

Each numbered step is approved and checked on its own.

1. Merge the PRs (preconditions), and the code changes of section 1, with the
   switches off. The Demo behaves exactly as today.
2. Access: allow the two parameter names for the apply role. Plan, review,
   apply, convergence `No changes`.
3. Demo, plan A: the two parameters, the execution role ARNs, and the origin
   request policy header. Expected: 2 to add, 2 to change (the role policy and
   the origin request policy), 0 to destroy. Stop on anything else.
4. PAY.JP dashboard (test mode): set the webhook URL
   `https://<API custom domain>/api/webhooks/payjp` and copy its token into the
   parameter (step 3's variable).
5. Demo, plan B: the task definition's `secrets` and `environment` with the
   switch on. Expected: a new task definition revision and the service update
   the existing deploy flow already performs. Stop on anything else.
6. Store build with the two public `VITE_*` values, through the existing
   frontend workflow and its `demo-frontend` approval.
7. Real-webhook E2E (section 8).

## 6. Falling back to the mock

Switching `app.payment.provider` back to `mock` removes every PAY.JP bean: the
payment-status, resume and cancel endpoints, the webhook (404), the jobs and
the admin payment reconcile. The mock path refuses a PAY.JP attempt, and the
mock refund path refuses a PAY.JP charge, so no wrong refund or settlement can
happen. But orders already open on PAY.JP freeze: a customer who paid during
3-D Secure would stay `PAYMENT_PENDING` until PAY.JP is switched back on.

So the fallback is in two steps:

1. **Drain.** Turn the drain switch on (section 1): no new PAY.JP checkout;
   everything else keeps running. Wait until no PAY.JP attempt is open (the
   reconciliation's own query, or the admin reconcile for each remaining
   order).
2. **Switch.** Only then set the provider back to `mock` and remove the
   PAY.JP settings in a reviewed plan.

In an emergency (PAY.JP unreachable), step 1 alone stops new payments. Never
skip to step 2 while attempts are open. Elapsed time never fails a payment or
returns stock; frozen orders are resolved by switching back and reconciling.

## 7. Operating checks

The API logs, in the existing CloudWatch Logs group, carry these lines:

| Line (level) | Meaning | Action |
| --- | --- | --- |
| `PAY.JP event ... gave up after 8 attempts` (ERROR) | An event stayed undecided | Admin reconcile of the order (payment or refund) |
| `PAY.JP event ... used its 8 attempts without finishing` (ERROR) | The last claim's worker died | Same |
| `Last automatic check of ...` (WARN) | The 12th check starts | None yet |
| `... is still ... after 12 automatic checks` (ERROR) | Automation is done with the attempt | Admin reconcile of the order |
| `PAY.JP asked to slow down` (WARN) | PAY.JP answered 429; all limited calls pause | Watch; nothing to undo |
| `Provider call limit ... reached` (WARN) | Our own budget is used up | Check for a burst or a loop |

- Admin reconcile: payment `POST /api/admin/orders/{id}/payment/reconcile`
  (200 settled, 202 still open, 402 failed, 404 no PAY.JP payment, 429 limit);
  refund `POST /api/admin/orders/{id}/refund/reconcile`.
- A daily look at these lines during the trial is enough. An alarm (a metric
  filter on the ERROR lines to the existing alerts topic) is optional and
  costs about 0.10 USD a month per alarm.
- After an exhausted payment is settled by the admin reconcile, its automatic
  check count stays at 12; nothing retries it again.

## 8. Real-webhook E2E runbook

Run only when approved, in test mode, with the official test cards. Stop at
once on `livemode: true`, any key refusal, a verification mismatch, or a
delivery refused by CloudFront.

1. **Wrong token.** Send `POST /api/webhooks/payjp` with a dummy token and an
   empty body: 401. Without the header: 401. With the mock provider: 404.
2. **Payment with the browser open (E1).** One flow, one payment. The event
   rows are `DONE`, or skipped because the attempt was already settled. No
   extra create.
3. **Payment while the API is stopped.** Start a 3-D Secure payment, stop the
   API task before the return, finish 3-D Secure, start the API again. PAY.JP
   retries the delivery (every 3 minutes, at most 3 times), and the
   reconciliation settles the order within its next checks either way.
4. **Cancel (E5)** and **full refund (E7)**: the refund events end `DONE`; no
   second refund request is sent.
5. **Duplicate delivery.** If the dashboard offers a resend, resend one event:
   stored once, answered 200.
6. **Logs and storage.** No key, token, `client_secret` or card number in the
   API logs, the event table or the browser storage. `sessionStorage` holds
   only the order id and the checkout key while a payment is open.
7. **Counts.** Note the API to PAY.JP calls per scenario against ADR-004 B7's
   estimates.

Afterwards, either keep the switch on for the trial or take the fallback of
section 6. Remove the dashboard webhook URL when the trial ends.

## 9. Expected Terraform change scope

Demo root (`infra/terraform/demo`):

| File | Change | Kind |
| --- | --- | --- |
| `parameters.tf` | `aws_ssm_parameter.payjp_secret_key`, `aws_ssm_parameter.payjp_webhook_token` | 2 add |
| `variables.tf` | the two values (sensitive, write-only) and their versions | none in the plan |
| `ecs_application.tf` | `ecs_task_execution_runtime_secrets`: 2 ARNs | 1 in-place |
| `ecs_application.tf` | `ecs_api_secrets` +2, `ecs_api_environment` +3 or 4 | new task definition revision |
| `cloudfront.tf` | `aws_cloudfront_origin_request_policy.api`: +1 header | 1 in-place |
| `iam.tf` | host role: 2 ARNs, only if the host deploy path is live | 1 in-place, conditional |

- Access root (`infra/terraform/access`): a statement like `DemoDbParameter`
  (`ssm:PutParameter`, `GetParameter`, `AddTagsToResource`,
  `ListTagsForResource`) for the two names. 1 in-place.
- Workflows: the store build step's two `VITE_*` variables.
- Runtime scripts: `deploy-api-from-ssm.sh` only if the host path is live.

If the plan goes through `cold-standby-plan-gate`, its allowlists need the
new addresses first; otherwise the plan is reviewed by hand against this
table.

## 10. Cost

| Item | Monthly |
| --- | --- |
| 2 SSM Standard SecureString parameters (AWS managed key) | 0 USD |
| Origin request policy header | 0 USD |
| Webhook requests through CloudFront (a few per payment) | negligible |
| Extra log lines | negligible |
| Valkey, ECS, EC2, RDS | unchanged (existing) |
| PAY.JP test mode | 0 (no charge) |
| Optional ERROR alarm | about 0.10 USD each |

The existing cost target is not affected. The jobs make only GET calls, at
most 20 per 10 seconds, and only while the API runs (weekday daytime).

## 11. Remaining risks

- PAY.JP's own rate limits for v2 are not documented. Our budgets are guesses
  sized to the Demo. A 429 pauses every limited call; it is not avoided.
- The webhook sender's location is not documented; the JP/KR geo restriction
  may refuse deliveries. Recovery then relies on reconciliation alone, which
  works but is slower (first check 2 to 3 minutes after the payment starts,
  then 3, 6, 12 ... minutes apart).
- The webhook token is a static shared secret with no signature or documented
  rotation. If it leaks, a forged delivery can only prompt a lookup, because
  every event is confirmed with `GET /v2/events/{id}`; it costs lookup budget.
- During the nightly and weekend stop, PAY.JP's three retries (about 9 minutes)
  are lost. Reconciliation finds those payments after the next start.
- A Valkey outage refuses every limited call (customers see "check later").
  This is deliberate; it never becomes unlimited calls.
