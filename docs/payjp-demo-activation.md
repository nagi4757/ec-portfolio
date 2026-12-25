# PAY.JP on the Demo: activation design (test mode only)

<!-- markdownlint-configure-file { "MD013": { "tables": false } } -->

Status: **stage `on`**. The API and the Store of the Demo use PAY.JP in test mode since
2026-12-25 at 18:56 JST. Of section 8, checks 1, 2 and 4 were made that evening, read
from the API log and the screens: three payments with 3-D Secure, one full refund, one
cancellation before payment, every webhook answered 200. The refund events came as
`payment_refund.created` and `payment_refund.completed`, not as the `refund.*` of the
guide, and were recorded as `IGNORED`; the answer to the request had decided the refund.
Of check 6 only the API log was read (no secret in it). Not done: 3 (a payment while the
API is stopped), 5 (a delivery sent twice), 7 (the count of calls), 8 (Cognito is off)
and 9 (drain). Every later step (drain, back) still needs its own approval. Live mode
and the `prod` profile stay refused.

Read with [ADR-004](adr/ADR-004-payjp-v2-payment-provider.md) (B5 to B7) and the
local runbook [payjp-local-test-mode.md](payjp-local-test-mode.md). The facts
below were read from `infra/terraform/demo`, `infra/runtime/demo` and the
GitHub workflows at main `95ce286` (2026-12-13). No AWS call was made.

## Preconditions

- Merge order (designed 2026-12-13, done 2026-12-16): Cognito #142, #143,
  #147, #148, #144, #149 (with #164; flags off); then PAY.JP #162, #165, #166,
  #167, #168; then the #169 fix (#194, cut from main once both #144 and #167
  were in); then #170 (drain and admin button). Each merged on its own CI run
  against the latest main. All of it is deployed to the Demo since 2026-12-25. The activation
  code of section 1 is #179; its default stage `off` changes nothing on AWS.
- The Flyway numbers settled with Cognito: PAY.JP uses V16 to V18, and
  Cognito's V14 and V15 are on main since 2026-12-16. Flyway refuses a lower
  version after a higher one has been applied, so the PAY.JP migrations keep
  V16 (#165), V17 (#166) and V18 (#168) and merge in that order.
- The local real E2E (E1 to E7) passed on 2026-12-13; it is not repeated here.

## Activation conditions

All must hold before step 1 of section 5. Any one missing is a stop.

- Test mode only: an `sk_test_` secret key and a `pk_test_` public key; the
  API refuses any other prefix, live mode and the `prod` profile at startup,
  before any PAY.JP call.
- The merges above are on main, and the Demo runs a backend built from it
  (met since 2026-12-25).
- The fallback works before it is needed: the drain switch (#170) is merged,
  and its behaviour was checked locally (refused before reserving; open orders
  keep paying, cancelling and refunding).
- If Cognito is on for the store, the #169 fix (#194) is merged, so the
  3-D Secure return can sign in again to the same order.
- #192 is fixed: signing out clears the client secret handed to the payment
  page and the tab's open order, so the next member in the same tab cannot
  open them.
- #193 is resolved: a drain can finish even with flows left at
  `requires_payment_method` and attempts never sent.
- The API release workflow owns the image and the revision of the service
  (`api_release.tf`, adopted and used once). An apply of this document changes the
  task template only; a **settings release** brings it to the service.
- #196 and #217 are fixed: the On-Demand standby takes the payment settings from
  the revision the API service runs, replaces its API container when they differ,
  and stops when it cannot read them, instead of taking that for the mock. The
  fixed scripts are installed in step 4 of section 5, never later than step 6.
- #195 is fixed: the store's PAY.JP switch reaches a Demo build through a
  reviewed change that starts the store release, and the API refuses a
  checkout whose payment method does not match the provider before it
  reserves anything.
- Every local plan and apply wrapper supplies the stage and the two secrets.
  Once `payjp_demo_stage` is not `off`, every plan of the Demo root needs
  `payjp_secret_key` and `payjp_webhook_token` (their validation refuses them
  unset), the cold standby, bundle and convergence plans included, and must
  state the applied stage: a plan left at the default `off` deletes what the
  stage created.
- No secret enters the Terraform state, a plan or a log (section 2).
- The night and weekend stop and the Spot / On-Demand failover are unchanged. A
  merge to `main` deploys by itself (since 2026-12-25), so the order of the
  merges is what keeps the Store behind the API (step 7 of section 5).
- An approval for each Terraform plan and apply, the SSM values, the PAY.JP
  dashboard and the first run, given one at a time.

## What changes and what does not

| Area | Change | Not changed |
| --- | --- | --- |
| API code | A Demo test-mode switch (below) | Mock stays the default; live mode and `prod` refused |
| Store build | Two `VITE_*` values for PAY.JP test mode | The build guard against secret and live keys |
| SSM | 2 SecureString parameters | Existing parameters |
| ECS task template | 2 `secrets`, a few `environment` values; the service gets them with a settings release | Container names, users, host networking, the image |
| On-Demand standby (host deploy path) | Host role: 2 ARNs; the two deploy scripts take the other values from the revision the service runs | The desired / last-known-good image parameters and their owners |
| Execution role | 2 parameter ARNs added to the existing read policy | No `ssm:*`, no `kms:Decrypt` (`alias/aws/ssm`) |
| CloudFront (API) | 1 header added to the origin request policy | Behaviors, cache policy, origin-verify header, geo restriction |
| Origin (nginx) | None | `X-Origin-Verify` check, proxy settings |
| Security groups | None | Outbound 443 already allows `api.pay.jp` |
| New AWS services | None | No ALB, NAT Gateway, Lambda or SQS |

## 1. Code changes before activation (one PR, its own review)

- **Demo test-mode switch** (#179). `PayjpProperties.checked` allowed PAY.JP
  only with the `local` profile. #179 adds an explicit switch for the `demo`
  profile that still requires mode `test`, `sk_test_` and `pk_test_` keys and
  the default base URL, and keeps refusing `prod` and any live key. The switch
  is off by default, so a merged build changes nothing.
- **Store switch** (#179). Locally the store shows PAY.JP only with
  `VITE_PAYJP_LOCAL_TEST_ENABLED=true` and a `pk_test_` key. The Demo build has
  a switch of its own name, `VITE_PAYJP_DEMO_TEST_ENABLED`, with the same guard:
  the build still refuses any `VITE_*` value that looks like a secret key or a
  live public key. The switch reaches a Demo build as two reviewed literals in
  the store build step of `ci.yml`; changing them is a change of that file,
  so its push starts the store release (#195).
- **Drain switch** for the fallback in section 6 (#170):
  `app.payment.payjp.new-checkouts-enabled=false` refuses new PAY.JP checkouts
  while the provider stays `payjp`, so that payment-status, resume, cancel,
  refunds, the webhook, the jobs and the admin reconciles keep working for the
  orders already open.
- **Admin button** for `POST /api/admin/orders/{orderId}/payment/reconcile`
  (implemented in #170): "決済状態を再確認" on the order page of a
  `PAYMENT_PENDING` order. It shows the provider's answer and offers no manual
  paid or failed decision.
- **Admin close** for `POST /api/admin/orders/{orderId}/payment/cancel`
  (#193): "未完了の決済を閉じる" next to it, behind a confirmation. It ends
  the checkout as the customer's cancel does: the flow is cancelled at PAY.JP
  and decided by a GET, so a payment that completed first stays paid.
- **Cognito, if it is on** (#169; fixed by PR #194, cut from main once #144 and
  #167 were merged; the check with a real User Pool and 3-D Secure is step 8 of
  section 8 and has not run). Cognito keeps its tokens in memory, so the
  full-page 3-D Secure round trip, or a reload, comes
  back signed out. Without the fix the page shows "login required" with a plain
  link to `/login`, and the sign-in comes back to the home page. The payment
  itself is safe (the server settles it). With the fix the page says the order
  is kept and offers a sign-in whose `returnTo` is the payment path alone
  (`/checkout/payment/{orderId}` or `/return`); after it, the page asks the
  server for the same order. The legacy form that stays below the Cognito
  sign-in, for members who are not linked yet, comes back to the same path.
  Only a click starts the sign-in, so a failed sign-in cannot loop. A Cognito
  401 while the page is open already ends the session and sends the customer to
  sign in with the same path.

## 2. Settings delivery

| Setting | Kind | Delivered as |
| --- | --- | --- |
| `APP_PAYMENT_PAYJP_SECRETKEY` | secret | SSM SecureString `/ec-portfolio/demo/payjp/secret-key`, task definition `secrets` |
| `APP_PAYMENT_PAYJP_WEBHOOKTOKEN` | secret | SSM SecureString `/ec-portfolio/demo/payjp/webhook-token`, task definition `secrets` |
| `APP_PAYMENT_PAYJP_PUBLICKEY` | public (`pk_test_`) | task definition `environment` |
| `APP_PAYMENT_PROVIDER`, mode, Demo switch | public | task definition `environment` |
| Store public key and switch | public | two reviewed literals in `ci.yml`, on the store build step only (#195) |

### Keeping secrets out of the state and the plan

- The parameters follow `auth_jwt_secret`: `type = "SecureString"`,
  `tier = "Standard"`, `key_id = "alias/aws/ssm"`, and `value_wo` with a
  `value_wo_version` variable. The two value variables are declared
  `sensitive = true` and `ephemeral = true`, as `auth_jwt_secret` is. A
  write-only argument is never stored in the state, and an ephemeral variable
  is never written to a plan file; the plan shows the argument as write-only.
- A new value is delivered by raising `value_wo_version` by 1, in a plan that
  changes nothing else; the value itself is supplied at apply time only, from a
  local file outside the repository, never on the command line, in a log, or in
  a workflow. A running API keeps the value it started with, and the On-Demand
  standby keeps it across a stop and start. The steps, and what to restart at
  stage `parameters` and at stage `on`, are in "A new secret key or webhook
  token" of `infra/terraform/demo/README.md`.
- Before the apply, check the reviewed plan for the two resources: `value_wo`
  only, no `value`, and no `insecure_value`. After it, check that the state
  holds no value for either (the check reports a count, never the value).
- The task definition holds parameter ARNs, never values. Its `environment`
  carries only public values (provider, mode, the Demo switch, the `pk_test_`
  key and, when used, the drain switch).

### Execution role (least privilege)

- `ecs_task_execution_runtime_secrets` gains exactly the two parameter ARNs,
  with the action it already has (`ssm:GetParameters`): no wildcard, no
  `ssm:GetParametersByPath`, no `ssm:*`.
- No `kms:Decrypt` statement: the parameters use the AWS-managed `aws/ssm`
  key, as the existing ones do.
- The task role gets nothing: the application never calls SSM; ECS injects the
  values at container start.
- The measurement task (`ecs_measurement.tf`) derives its containers from the
  production ones, but never gets these settings and secrets: it stays on the
  mock provider, its execution role reads neither secret, and no step changes
  it.
- The On-Demand standby host does not run the ECS task. It runs the API
  through the host deploy path: `deploy-api-from-ssm.sh` reads the desired
  image SHA (`/ec-portfolio/demo/deploy/desired-image-sha`), the runtime
  parameters (`runtime_parameters.tf`) and the settings of the revision the API
  service runs (`ecs:DescribeServices`, `ecs:DescribeTaskDefinition`), and
  `deploy-api.sh` reads the application secrets with the host role
  (`ReadDemoApplicationSecrets`) and writes them to the container's env file
  (`write_runtime_environment`, a fixed list of variables). This path is live:
  it serves the origin after every failover. So the host role needs the same
  two ARNs, from the same stage as the execution role.
- The other settings have one source, the revision in service. They are never a
  parameter of their own: a parameter changes with the apply, the service only
  with the release after it, and a failover in between would move the customers
  to another payment provider (section 5, "Between an apply and its release").
- The Access stack's apply role allows `ssm:PutParameter` on named parameters
  only. Creating the two parameters needs those ARNs in the Access policy
  first, as its own change and apply.
- The webhook token is one per PAY.JP account, shown in the account settings of
  the dashboard; it does not depend on a webhook URL. It is stored in that
  local file before step 3 of section 5 and entered only as the ephemeral
  Terraform variable above. It is never printed, committed or pasted into a
  report. PAY.JP does not say whether test and live mode share it, so it is
  kept like a key.

### The store's public key

- The store build takes its PAY.JP switch and `pk_test_` key from two literals
  in `ci.yml` (they are public, so not secrets), set only in the store build
  step's `env` and changed by a reviewed PR, which starts the store release
  (#195). The admin build gets neither.
- The build guard stays: any `VITE_*` value that looks like a secret key or a
  live public key fails the build. The published bundle carries the `pk_test_`
  key and nothing else of PAY.JP.
- The secret key never reaches the store: it exists only in SSM and in the API
  container's environment.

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

- The token header is not logged on the way: neither distribution has access
  logging, nginx logs only the method, the path without its query, the status
  and timings, and the API never logs the token (an integration test checks
  the logs and the event table).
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
2. Access: allow the two SecureStrings (`payjp/secret-key`,
   `payjp/webhook-token`), each by its exact ARN.
   - Apply role: `ssm:PutParameter`, `ssm:GetParameter`,
     `ssm:AddTagsToResource` and `ssm:ListTagsForResource`. No
     `ssm:DeleteParameter`.
   - Plan role: `ssm:ListTagsForResource`, which every refresh makes once a
     parameter exists. Its other reads of these names are granted already.

   Review, apply, convergence `No changes`.
3. Demo, plan A (`off` -> `parameters`): the two secrets, their ARNs in the
   policies of the execution role and of the host role, and the origin request
   policy header. Both values must be in the local file first, the webhook token
   included (section 2). Expected: 2 to add, 3 to change (two role policies and
   the origin request policy), 0 to destroy. Stop on anything else. The template
   does not change, so there is nothing to release.
4. Standby scripts: install the reviewed `deploy-api-from-ssm.sh` and
   `deploy-api.sh` on the On-Demand standby (section 9). They need the host
   role's two ECS reads, which come with the plan of `api_storage.tf`: installed
   before it, they stop every convergence of the standby, and it can take no
   failover. They have to be there before step 6: the scripts they replace know
   nothing of PAY.JP and would serve the mock after a failover. Then check one
   convergence: it logs the revision it took the settings from and `The Demo uses
   the mock payment provider.`, and succeeds.
5. PAY.JP dashboard: set the webhook URL
   `https://<API custom domain>/api/webhooks/payjp`, for test mode. The token
   is stored already and does not change here. The API still runs the mock, so
   a test event sent from the dashboard is answered with 404; a 403 is a stop
   (geo restriction, section 3).
6. PAY.JP on, in two approvals on the same weekday, 08:05 to 21:30:
   1. Demo, plan B (`parameters` -> `on`): the template's `secrets` and
      `environment`. Expected: 1 to add, 0 to change, 1 to destroy (the template
      is replaced). Stop on anything else, a change of the service included.
      Nothing a customer sees changes yet.
   2. A settings release (`Run workflow`, `settings`) of the same image. The
      workflow registers a revision from the template, puts it on the service and
      checks it. The API is away for one to two minutes. `RELEASED` is the only
      result to go on with; after `ROLLED_BACK` the Demo is on the mock again, on
      both hosts.

   The settings go live with this release, not with the store's change: a change
   of the store releases no API (step 7), and `api-release` refuses new code
   while settings wait.
7. Store build with the two public `VITE_*` values. **Merge that pull request only
   after `RELEASED`**: the merge deploys the Store, no approval follows, and a
   store on PAY.JP before the API is refused at every checkout (#195). The change
   touches nothing the API image is built from, so there is no API release and no
   interruption.
8. Real-webhook E2E (section 8).

### Between an apply and its release

The template can be ahead of the service: after an apply that is not released yet,
and after a release that was taken back. Both hosts keep the payment provider the
service has, because the standby reads the revision in service and never the
template:

| Moment | Spot | On-Demand standby after a failover |
| --- | --- | --- |
| Applied, not released | the revision before | the same revision |
| The release runs | the new revision, being checked | cannot start: both workflows hold the same lock. A release that loses its Spot host sets the revision before on the service, then gives the lock up |
| `RELEASED` | the new revision | the new revision |
| `ROLLED_BACK` | the revision before | the same revision |
| The service or its revision cannot be read | - | the convergence stops; no host serves another provider |

- **New code cannot take unreleased settings along.** One release changes the
  image or the settings, never both. While the template is ahead, a release of
  another image, a rollback to an earlier one included, ends `SETTINGS_PENDING`
  and changes nothing. The settings release comes first, then the same job again.
- **After `ROLLED_BACK` new code waits too**, until the same settings are released
  after all or the opposite plan puts the template back.
- While the standby serves, a release answers `NOT_NOW` and changes nothing. The
  setting waits for the next morning on Spot.
- The step after an unreleased one is refused: `payjp-plan-gate.py` reads the
  revision in service and wants it equal to the template before or after its step.

## 6. Falling back to the mock

Switching `app.payment.provider` back to `mock` removes every PAY.JP bean: the
payment-status, resume and cancel endpoints, the webhook (404), the jobs and
the admin payment reconcile. The mock path refuses a PAY.JP attempt, and the
mock refund path refuses a PAY.JP charge, so no wrong refund or settlement can
happen. But orders already open on PAY.JP freeze: a customer who paid during
3-D Secure would stay `PAYMENT_PENDING` until PAY.JP is switched back on.

So the fallback is in two steps (#170):

1. **Drain.** Set `APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED=false` in the task
   template (a reviewed plan: 1 / 0 / 1), then a settings release. New checkouts
   stop with the release, not with the apply. The standby takes the setting at its
   next convergence, from the revision the service runs: it compares the settings
   digest of its API container and replaces the container when it differs (#196).
   - A checkout with a new key gets 503 `NEW_PAYMENTS_SUSPENDED` before
     anything is reserved; the store says payments are paused. A checkout whose
     key is stored continues its own order.
   - Payment-status, resume, cancel, customer and operator refunds, both admin
     reconciles, the webhook and the jobs keep running. Keep the jobs and the
     webhook on: they are separate switches (`APP_PAYMENT_PAYJP_JOBS_ENABLED`
     and the token), and the drain needs both.
   - While draining, the reconciliation job logs
     `PAY.JP drain: N payment and M refund attempts are still open` when the
     counts change. The counts come from the database, so every host reports
     the same numbers. Each API process logs for itself and knows nothing of
     other hosts or revisions: its zero line alone does not end the drain.
2. **Drain complete.** Judge it only after the drained setting serves
   everywhere, in this order:
   - **The rollout is finished.** The API service (DAEMON) has one deployment,
     on the drained task definition revision, with its rollout completed;
     every running task of the service runs that revision; no task of an older
     revision is still running or stopping. Read-only checks with
     `ec-portfolio-plan`: `aws ecs describe-services`, `list-tasks`,
     `describe-tasks`.
   - **On every host that can serve.** Two paths deliver the setting:
     - Spot hosts run the ECS task. A Spot instance started later gets the
       service's current revision, so it is drained too. Only `api-release` sets
       the revision, from the template, so a later release keeps the setting. Its
       own rollback goes one revision back: a release that starts from the drained
       revision returns to it.
     - The On-Demand standby runs the host deploy path, not the task. Its API
       container carries the digest of the settings it was created with
       (label `ec-portfolio.config-digest`, #196). `deploy-api-from-ssm.sh`
       reads the revision in service at every convergence, boot included, and
       replaces a container whose digest differs, so a stopped standby takes
       the drained setting when it starts, before od-readiness accepts it.
       A release needs the standby not to be serving, so after `RELEASED` it
       counts as drained: its next convergence comes before its next customer.
   - **Then the counts.** The latest drain line of every serving task is
     `PAY.JP drain: no open payment or refund attempt is left`, logged at least
     one reconcile interval (60 s) after the last task of an older revision
     stopped. A new task logs its counts at its first run (60 s after start),
     and any task logs again when the database count changes, so a checkout
     that an older revision accepted before it stopped shows up here.
   - Exhausted attempts are included: they stay open until an admin reconcile
     settles them (section 7).
   - Two kinds never end on their own and need the admin close (#193): a flow
     the customer left at `requires_payment_method` (the checks see it as still
     payable), and an attempt never sent (T1 committed, the send never
     claimed: nothing to look up). For each order still open, press
     "決済状態を再確認" first; if it stays open, press "未完了の決済を閉じる".
     It cancels the flow at PAY.JP and records what the flow then says: 200
     `CANCELLED` with the stock returned, or `PAID` if the customer paid first
     (kept as paid; refund it as usual if needed). Nothing is decided by hand.
3. **Switch.** Only then take the PAY.JP settings out of the template in a
   reviewed plan (`on` -> `parameters`, 1 / 0 / 1), and release it: both hosts are
   on the mock from that release on. The secrets and their grants stay, because
   the service runs PAY.JP until then. Remove the dashboard webhook URL right
   before the release, so PAY.JP stops delivering to a path that will answer 404.

**Refunds after the switch.** Under the mock, a paid PAY.JP order can no
longer be refunded. The drain counts do not include these orders: they are
settled, not open. Their order stays `PENDING` or `PREPARING`, and a refund
request (customer or admin) is refused before the order is touched: 409
`REFUND_NOT_ELIGIBLE`, with WARN `Order ... was paid with PAYJP, which is not
configured; refund refused`. The admin page shows its "cannot be refunded"
message.

A PAY.JP charge never goes to the mock gateway, which would report a refund
without returning any money (`RefundRouting`; integration test
`with PAY_JP not configured, a PAY_JP charge is never refunded through the mock
gateway`).

So a later refund of such an order needs PAY.JP switched back on, as a
reviewed plan and a settings release: provider `payjp` with its settings, new
checkouts kept off (`APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED=false`), the jobs on. Refund through the
admin page, then drain and switch again as above. Before the switch, settle
the refunds already asked for. The list of paid PAY.JP orders that are still
refundable comes from a read-only query:
`SELECT o.id, o.status FROM orders o JOIN payment_attempts a ON a.order_id =
o.id WHERE a.provider = 'payjp' AND a.status = 'SUCCESS' AND o.status IN
('PENDING', 'PREPARING')`. How long PAY.JP itself accepts a refund after the
payment was not checked.

If the mock starts while PAY.JP attempts are still open, the API logs
`... PAY.JP payment and ... refund attempts are open while the provider is the
mock` (ERROR) and changes nothing; switch back to `payjp` and drain again.

**Undoing a drain:** set the switch back to `true` (the same plan the other way,
and its release). No data changes in either direction.

In an emergency (PAY.JP unreachable), step 1 alone stops new payments, once its
release is `RELEASED`. While the standby serves, no release runs and the store is not
deployed either: the drain waits until the Spot serves again, and until then only
stopping the Demo stops new payments. Never
skip to step 3 while attempts are open. Elapsed time never fails a payment or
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
| `PAY.JP drain: ... still open` (INFO) | Draining; open attempts left | Wait; settle exhausted ones by admin reconcile, and close abandoned or never-sent ones by the admin close (#193) |
| `PAY.JP drain: no open payment or refund attempt is left` (INFO) | Drain complete | The mock switch may be planned |
| `... attempts are open while the provider is the mock` (ERROR) | The mock was started too early | Switch back to `payjp` and drain |

- Admin reconcile: payment through the order page's "決済状態を再確認" button
  (`POST /api/admin/orders/{id}/payment/reconcile`: 200 settled, 202 still
  open, 402 failed, 404 no PAY.JP payment, 429 limit; the button shows each);
  closing an abandoned payment through "未完了の決済を閉じる"
  (`POST /api/admin/orders/{id}/payment/cancel`: 200 `CANCELLED` or `PAID`,
  202 undecided, 404, 429; same limit);
  refund through the page's refund re-check
  (`POST /api/admin/orders/{id}/refund/reconcile`).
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
8. **Cognito sign-in, 3-D Secure, sign-in again, same order** (only when
   Cognito is on; needs the User Pool and the #169 fix):
   1. Sign in with Cognito, check out one item, and complete 3-D Secure with a
      test card.
   2. The return page arrives signed out: it shows the sign-in prompt, makes
      no API call, and its address bar has no PAY.JP query.
   3. The sign-in link is `/login?returnTo=/checkout/payment/{id}/return`,
      with nothing else in `returnTo`.
   4. Sign in. The callback comes back to the same order; the page checks the
      status and shows the result.
   5. Afterwards: one order, one attempt, one flow for that checkout (no new
      create in the API log); `sessionStorage` holds no token.
   6. Repeat 1 to 4 as a member who is not linked yet, signed out before the
      return: the legacy form on the same sign-in page also comes back to the
      same order.
   7. Signing in as another member on that link shows "not found" for the
      order. A cancelled or failed sign-in stays on the sign-in page; nothing
      redirects by itself.
9. **Drain** (only if the fallback is rehearsed): with the switch off, a new
   checkout gets the paused message and no order; an open order still pays or
   cancels; the job logs the open counts and then zero.

Afterwards, either keep the switch on for the trial or take the fallback of
section 6. Remove the dashboard webhook URL when the trial ends.

## 9. Expected Terraform change scope

The code for this is #179 (`payjp.tf`). Its default is `off`, so merging it
changes nothing on AWS. `payjp_demo_stage` moves
`off` -> `parameters` -> `on`,
and each step is its own approved saved plan and apply, with a settings release
after every one that changes the template
(`infra/terraform/demo/README.md`, "PAY.JP test mode"). Until a step is
applied, the Demo runs stage `off` with the mock provider.

Demo root (`infra/terraform/demo`):

| File | Change | From stage |
| --- | --- | --- |
| `payjp.tf` | `aws_ssm_parameter.payjp_secret_key`, `aws_ssm_parameter.payjp_webhook_token` (SecureString, `alias/aws/ssm`, values write-only) | `parameters` |
| `variables.tf` | `payjp_demo_stage` (default `off`), `payjp_public_key`, `payjp_new_checkouts_enabled`, the two secrets (`sensitive`, `ephemeral`, used only by `value_wo`) and their versions | none in the plan |
| `ecs_application.tf` | `ecs_task_execution_runtime_secrets`: the 2 secret ARNs | `parameters` |
| `cloudfront.tf` | `aws_cloudfront_origin_request_policy.api`: `X-Payjp-Webhook-Token` | `parameters` |
| `iam.tf` | host role, `ec2_runtime_deployment`: the 2 secret ARNs | `parameters` |
| `ecs_application.tf` | `ecs_api_environment` +5 (provider, mode, the Demo switch, public key, new-checkout switch) and `ecs_api_secrets` +2: a new revision of the template | `on` |
| `ecs_application.tf` | the template waits for the grants of both roles (`depends_on`) | none in the plan |

Every saved plan of a step must pass `scripts/payjp-plan-gate.py`, which
judges the step from the prior state and `payjp_demo_stage` and refuses
`off` -> `on` and `on` -> `off` in one plan:

| Step | add / change / destroy | Settings release after it |
| --- | --- | --- |
| `off` -> `parameters` | 2 / 3 / 0 | no |
| `parameters` -> `on` | 1 / 0 / 1 | yes |
| drain (`payjp_new_checkouts_enabled=false`) and back | 1 / 0 / 1 | yes |
| a new secret key or webhook token at `parameters` or `on` (both: 0 / 2 / 0) | 0 / 1 / 0 | no: a release of an unchanged template restarts nothing |
| `on` -> `parameters` | 1 / 0 / 1 | yes |
| `parameters` -> `off` | 0 / 3 / 2 | no |

The Apply role may delete no PAY.JP parameter (#216). Only `parameters` -> `off`
deletes any, the two secrets. It is an administrator's separate operation,
approved on its own, and possible only once the service runs a revision without
PAY.JP; the plan gate checks that.

Outside the Demo root:

- Access (#216): the Apply role's grants for the two parameter names go into
  a new version of its existing customer managed policy
  `ECPortfolioTerraformApplyPhase5F2a`, written by an administrator. The Apply
  inline policy has no room left, and a new policy would take the last of the
  20 managed policy slots the role may have. Then the Plan role's tag read of
  the same names, in the Access root. Not part of #179.
- Workflows: the store build step sets `VITE_PAYJP_DEMO_TEST_ENABLED` and
  `VITE_PAYJP_PUBLIC_KEY` as literals in `ci.yml` (`'false'` and `''`), changed
  in a reviewed PR only after stage `on` is released. A change of `ci.yml` starts the store
  release (#195), and no API release: nothing in the image changes.
- Runtime scripts: `deploy-api-from-ssm.sh` reads and validates the settings of
  the revision in service; `deploy-api.sh` reads the two secrets with the host role
  and adds the variables to the env file. A service or revision that cannot be
  read, a provider that is neither `mock` nor `payjp`, or PAY.JP outside the test
  mode stops the run: the API container and the last known good image stay as they
  are, and od-readiness refuses the standby (#217). No CI job delivers these
  scripts to the standby; installing them on the host is its own reviewed
  operation, before stage `on` (section 5, step 4).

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
- The webhook token is a static shared secret with no signature, and PAY.JP
  documents no way to reissue it. If it leaks, a forged delivery can only
  prompt a lookup, because every event is confirmed with
  `GET /v2/events/{id}`; it costs lookup budget.
- During the nightly and weekend stop, PAY.JP's three retries (about 9 minutes)
  are lost. Reconciliation finds those payments after the next start.
- A Valkey outage refuses every limited call (customers see "check later").
  This is deliberate; it never becomes unlimited calls.
- Valkey is per host on the Demo (a sidecar persisting nothing). Budgets and
  PAY.JP's 429 pause are per host and restart from zero on a task restart or a
  Spot / On-Demand switch; during an overlap of two hosts, up to twice the
  totals can reach PAY.JP. The database claims keep each item to one worker
  regardless. Decided on 2026-12-13: no ElastiCache or other shared store for
  the budget; this risk is accepted, and PAY.JP's own 429 stays the outer
  limit.
- While the On-Demand standby serves, no setting can change: `api-release`
  answers `NOT_NOW`. A drain waits until the Spot serves again (section 6).
- After a drain and the switch to the mock, paid PAY.JP orders can be
  refunded only after PAY.JP is switched back on (section 6).
