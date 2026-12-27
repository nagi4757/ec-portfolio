# EC Portfolio

[日本語](../README.md) | [한국어](README.ko.md) | **English**

![Kotlin](https://img.shields.io/badge/Kotlin-2.0-7F52FF?logo=kotlin&logoColor=white) ![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.5-6DB33F?logo=springboot&logoColor=white) ![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black) ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white) ![MariaDB](https://img.shields.io/badge/MariaDB-10.11-003545?logo=mariadb&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white) ![AWS](https://img.shields.io/badge/AWS-232F3E?logo=amazonwebservices&logoColor=white) ![Terraform](https://img.shields.io/badge/Terraform-844FBA?logo=terraform&logoColor=white) ![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

## Contents

1. [Overview](#overview)
2. [Live demo](#live-demo)
3. [Features and screens](#features-and-screens)
4. [Technical highlights](#technical-highlights)
5. [System architecture](#system-architecture)
6. [Backend design](#backend-design)
7. [Infrastructure automation](#infrastructure-automation)
8. [CI/CD and security](#cicd-and-security)
9. [Tech stack](#tech-stack)
10. [Local development](#local-development)
11. [Status and roadmap](#status-and-roadmap)
12. [Documentation](#documentation)

## Overview

An e-commerce portfolio built with Kotlin / Spring Boot and React / TypeScript. Beyond CRUD for products, carts and orders, its subject is **how to design flows that include external calls that can fail — payments and refunds — safely**. What if the payment gateway's response is lost, what if the same request arrives twice, may a release with a DB migration deploy automatically: these decisions are implemented as transaction boundaries, idempotency, row locks and a release guard.

The infrastructure is managed with Terraform, and GitHub Actions reaches AWS through OIDC. The API origin runs on **ECS on EC2 Spot**, with a **stopped On-Demand EC2 host as a cold standby**. Step Functions and DynamoDB start, watch, switch and stop the runtime on weekdays, 08:00–22:00 JST. To keep a personal portfolio's monthly cost low, there is no ALB and no NAT Gateway.

This README keeps these states apart:

| Label | Meaning |
|---|---|
| In production | Applied to the AWS Demo environment and seen working in real operation |
| Not applied | Merged to main but not yet applied to AWS |
| Not yet seen in production | Applied or implemented and verified by offline tests, but the case has not happened in real operation |
| In progress / planned | Being designed or not started |

## Live demo

| | URL |
|---|---|
| Store | <https://demo.yoonec.dev> |
| Admin | <https://admin.yoonec.dev> |
| API | <https://api.yoonec.dev> |

- **Hours**: the API runs on weekdays, 08:00–22:00 JST, and is stopped at night and on weekends. The Store and Admin are served from S3 + CloudFront and always load, but they cannot fetch data while the API is stopped.
- **Language**: the UI defaults to Japanese; both the Store and Admin switch between Japanese and Korean. Every on-screen string comes from the ja / ko translation resources, and tests check that the keys match and that no text is hardcoded. Amounts are formatted by their currency (JPY), not by the display language, so the Korean UI also shows yen (for example 1,200円 / 1,200엔).
- **Domains**: the three CloudFront distributions have custom domains. The default CloudFront domains (`*.cloudfront.net`) stay valid; the frontends call the API and the runtime end-to-end checks run through them.
- **Release timing**: a DB migration that could change existing data is released only after a person has checked it, so the Demo can lag behind main.

## Features and screens

Implemented on the main branch:

| Area | Store | Admin |
|---|---|---|
| Auth | Sign-up / login (JWT) | Admin login, route guard on `ROLE_ADMIN` |
| Products | List, detail, keyword search, price range filter, sorting, pagination | CRUD, stock and visibility |
| Categories | Filter | CRUD |
| Cart | Kept in DynamoDB (made to outlive a host replacement and the night stop; not yet seen in production). Add / change quantity / remove / clear | — |
| Checkout | Creates an order from the cart and charges it. The server computes the amount from the cart | — |
| Orders | List / detail, receipt PDF (Japanese, Korean), cancel an unpaid legacy order | List / detail, status changes along a server-side transition table |
| Refunds | Request a refund, resume an unsettled refund (reconcile) | Process refunds, including customer-initiated ones, and reconcile |

Demo screens (captured 2026-12-25):

| Store (Japanese) | Store (Korean) |
|---|---|
| ![Store product list (Japanese)](images/demo-store-products-ja.jpg) | ![Store product list (Korean)](images/demo-store-products-ko.jpg) |

![Admin product management (Japanese)](images/demo-admin-products-ja.jpg)

The account shown in the Admin header is masked, and the picture is cut after the first seven rows. The 11 products include one deactivated test product (ID 4); since 2026-12-08 it is not shown in the Store or through the public API ([Demo test product runbook](demo-e2e-catalog.md)).

## Technical highlights

- **Checkout with split transaction boundaries** — the external gateway call runs outside any DB transaction; reserve, record and finalize are separate transactions
- **Refund orchestration and recovery** — under the order row lock, the current refund attempt is checked, so a replay of an old attempt cannot break a newer refund
- **Idempotency and concurrency control** — idempotency keys, request fingerprints, `SELECT ... FOR UPDATE` and conditional state transitions that keep stock restoration from running twice
- **Fail-closed releases that judge their migrations** — a Flyway migration that only adds is released automatically; any other, and any the check cannot read, stops and waits for a person
- **ECS on EC2 Spot with a Valkey sidecar** — one ECS task on a Spot host runs Spring Boot and Valkey; the origin works without an ALB or a NAT Gateway
- **On-Demand cold standby with automatic failover and failback** — when Spot is unavailable or interrupted, the stopped On-Demand host is started automatically and the Elastic IP moves to it; when a healthy Spot host is back, the origin returns to Spot
- **Runtime automation with Step Functions and DynamoDB** — five state machines start, watch, switch and stop the runtime. A DynamoDB lease (token, expiry and fenced conditional writes) lets only one workflow change the runtime at a time
- **A merge is the release** — after a merge to main, CI stores the image, and Step Functions replaces the task and goes back to the previous image by itself when the checks fail. The same run goes on to deploy the screens. The plan gate's mutation test runs in parallel across 8 shards, which cut the full-mutation CI from 260.1 to 7.9–9.9 minutes (about 96–97%, measured on 2026-12-07 with 397 mutants)

## System architecture

![System architecture (Demo environment)](diagrams/architecture.en.svg)

Solid lines are the normal request path, dashed orange lines the failover path and the dotted line the control by the runtime automation. Requests go through CloudFront: the Store and Admin come from S3, the API from the host that holds the Elastic IP. Normally the ECS on EC2 Spot host holds it; only when Spot cannot serve is the stopped On-Demand host started and the Elastic IP moved to it. The diagrams are generated by [`docs/diagrams/build_diagrams.py`](diagrams/build_diagrams.py) with the official AWS icons.

| Component | Role |
|---|---|
| CloudFront | Separate distributions for the Store, Admin and API, with custom domains and ACM certificates (us-east-1, DNS validation), TLS termination and a geo restriction allowing only Japan and Korea. The API distribution forwards only the headers the API needs and adds `X-Origin-Verify` |
| S3 | Static files of the Store and Admin (private buckets with OAC), and the origin TLS state (Let's Encrypt certificate and ACME account, in a versioned private bucket), and the receipt PDFs (private bucket, deleted after 7 days and made again when needed) |
| Elastic IP / Route 53 | `demo`, `admin` and `api.yoonec.dev` are Route 53 aliases to the distributions; `origin-demo.yoonec.dev` points to the fixed Elastic IP. Switching the origin only moves the Elastic IP; DNS and CloudFront stay unchanged |
| ECS on EC2 Spot | An Auto Scaling group of Spot hosts (t3a.medium or t3.medium, 0–2) runs an ECS service (DAEMON). One task runs the Spring Boot API and Valkey (host network, Valkey on 127.0.0.1 only); Nginx on the host terminates TLS and checks `X-Origin-Verify` |
| On-Demand EC2 | The cold standby (t3a.medium). Normally stopped; a workflow starts it only when Spot cannot serve, and it runs the same API with Docker |
| DynamoDB | The members' carts: one item per product, on demand, expired by TTL, read and written only by the API's own IAM role |
| RDS | MariaDB 10.11 (db.t4g.micro, Single-AZ) in private subnets, encrypted, no public access. The API connects with `sslMode=verify-full`. Stopped at night and on weekends |
| ECR / Parameter Store | API images tagged with the full Git SHA, immutable. Parameter Store holds the runtime settings, SecureString secrets such as the DB password and JWT secret, and the release state |

### Why this architecture

- **No ALB, no NAT Gateway** — for a low-traffic demo the fixed cost outweighs the value, so the hosts sit in a public subnet and the security group allows only the CloudFront prefix list. A security group cannot force the path by itself, so Nginx also checks a shared secret header. RDS stays private.
- **Spot active, On-Demand as a cold standby** — Spot lowers the compute cost, and the stopped On-Demand host, billed only for its EBS volume while stopped, covers the times Spot is unavailable or interrupted.
- **Switch the origin with the Elastic IP** — the CloudFront origin name and DNS stay fixed; only the address association moves. No DNS TTL to wait for and no distribution update.
- **Operations as state machines and a lease** — starting, switching and stopping are Step Functions workflows rather than cron scripts, so the decisions and failure states are written down as definitions. Even when several workflows run at once, the DynamoDB lease and fencing let only one of them write.
- **Persistent origin TLS state** — Spot hosts are replaced, so the Let's Encrypt certificate and ACME account live in private S3 and are restored at boot; issuing at every boot would hit the duplicate-certificate rate limit.
- **Immutable release artifacts** — image tags are full Git SHAs and `latest` is forbidden, so a running image always maps to one commit.
- **No secrets in images** — settings arrive as runtime environment variables, with values from Parameter Store SecureStrings. CI checks that no image contains a secret.

### Cost

- Spot (t3a.medium or t3.medium) serves; the On-Demand host waits stopped (billed only for EBS)
- ECS, the On-Demand host and RDS are stopped outside weekdays 08:00–22:00 JST
- No ALB, NAT Gateway, WAF, Multi-AZ or ElastiCache; Valkey is a sidecar
- ECS logs are kept in CloudWatch Logs for 7 days
- A monthly Budget (30.30 USD including tax) alerts at 70 / 90 / 100% actual and 90% forecast

The actual bill has not been reviewed yet. The estimate from list prices and the configuration is about 36 USD a month including tax, assuming 6 hours of On-Demand failover a month; Step Functions is projected at about 55,000 transitions a month (about 1.3 USD). Both are estimates, and the total is expected to exceed the 30.30 USD Budget. The breakdown and assumptions are in [aws-demo.md](architecture/aws-demo.md#cost). A production-shaped reference design with ALB, ECS/Fargate and Multi-AZ (not built) is in [aws-production.md](architecture/aws-production.md).

## Backend design

### Checkout and refund orchestration

Calling the payment gateway inside a DB transaction would hold locks for the whole network wait. The external call therefore runs outside any transaction, with independent transactions before and after it, so a later failure never rolls back a fact already confirmed. Each stage is its own Spring bean, because a call inside the same class bypasses the proxy and loses its `@Transactional` boundary.

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Coordinator
    participant DB as MariaDB
    participant G as Payment Gateway
    Note over S,DB: T1 / R1 — reserve (row lock)
    C->>S: POST /checkout or /refund (Idempotency-Key)
    S->>DB: lock row, check eligibility, persist attempt
    DB-->>S: attempt (PENDING)
    Note over S,G: external call — no transaction
    S->>G: charge / refund (persisted idempotency key)
    G-->>S: SUCCESS / FAILED / UNKNOWN
    Note over S,DB: T2 / R2 — record
    S->>DB: persist outcome (conditional update)
    Note over S,DB: T3 / R3 — finalize
    S->>DB: confirm or restore order, restore stock
    S-->>C: order + outcome
```

### Idempotency, concurrency and recovery

- **Idempotency key and request fingerprint** — a retry with the same key replays the original result. The same key with different content (amount or target charge) is rejected, fail-closed.
- **Row lock** — when a customer and an operator act on the same order at once, they contend for the same order row lock, so only one refund starts.
- **Protection from stale attempts** — refund finalization asks the database for the current attempt under the order row lock. A replay of an older, rejected attempt cannot release the `REFUND_PENDING` that a newer refund holds.
- **No double stock restoration** — only the transaction whose conditional UPDATE actually changed the state restores stock. Running the same step again adds nothing.
- **Unknown outcomes** — when the gateway returns no result, the order is neither cancelled nor released but held, so stock is never restored for an unconfirmed refund and a possibly refunded order is never made shippable again.
- **Server-side reconcile** — a client that lost its idempotency key can resume with the key stored with the attempt on the server. The stored key is never returned to the client, and a new key is never bound to an existing attempt.
- **Known trade-off** — clearing the cart, the last step of checkout, is best-effort. If the process dies after payment, order and stock are confirmed but before the cart is cleared, the purchased lines can stay in the cart. This follows from splitting the transactions on purpose, and it is safer than re-reading the cart on every retry and deleting what the customer added since.

### Database and migration safety

- **Forward-only Flyway migrations** — no down scripts.
- **Invariants in database constraints** — a CHECK on the order status, a provider reference required on refunded attempts, at most one successful charge per order: the database enforces them, not the application.
- **Upgrades tested on existing data** — Testcontainers runs the migrations against a real MariaDB with data, because empty tables cannot reveal an ordering mistake in a data-changing migration.
- **One statement per DDL change** — MariaDB does not roll back DDL, so replacing a CHECK constraint is a single `ALTER TABLE`, never a separate `DROP` and `ADD` that could fail halfway and leave no constraint.

## Infrastructure automation

![Weekday automation and failover](diagrams/operations.en.svg)

EventBridge Scheduler and EventBridge start five Step Functions workflows; a DynamoDB control table holds the only runtime state.

| Workflow | Started by | What it does |
|---|---|---|
| day-open | Weekdays 07:15 | Starts RDS and scales Spot out to 1. If Spot is not ready in time, starts the On-Demand host through od-standby |
| ready-check | Weekdays 08:00 | Checks the origin and readiness at opening time |
| origin-guard | Every 30 min, weekdays 08:00–21:30, and EventBridge signals | Reacts to Spot interruption warnings, rebalance recommendations and ASG, ECS task and On-Demand host changes; reconciles the origin and starts a failover or failback when needed |
| od-standby | From day-open / origin-guard | Starts the On-Demand host, verifies it end to end, then moves the Elastic IP (failover). One hour after On-Demand became active, with one healthy Spot host, returns to Spot (failback, at most twice a day) |
| day-close | Weekdays 22:00 | Scales ECS to 0, stops the On-Demand host and parks the Elastic IP. RDS stops at 22:30 |

- **Only one writer** — the running workflow holds a DynamoDB lease (owner, token, expiry) and checks the token with a conditional write right before each change to the runtime (fencing). An execution that lost its lease cannot change anything.
- **Fail-closed** — when the input or the prior state is not what a workflow expects, it stops without writing; a failure midway raises an SNS alert. Normal state changes that are not failures do not fail a workflow.
- **Night backstops** — so a failed workflow cannot leave costs running, a schedule that scales Spot to 0 and a schedule that stops the On-Demand host run hourly from 22:15 to 06:15, independently.

The state list, each workflow's decisions and the detailed operations record are in [aws-demo.md](architecture/aws-demo.md#runtime-automation).

### Production record

- **Scheduled operation**: the 2026-12-07 22:00 day-close and 22:30 RDS stop, and the 2026-12-08 07:15 day-open and 08:00 ready-check, succeeded without a manual step. The very first scheduled start (2026-12-07) stopped without changing anything because the workflows' input validation rejected an escaping defect in the Scheduler input; the fix has been applied.
- **Automatic failover and failback**: on 2026-12-07, a start at a time when Spot could not be waited for brought up the On-Demand host as the origin automatically, and from the 11:00 tick one hour later the runtime returned to Spot without a manual step.
- **First Spot interruption in production (2026-12-08)**: after the 10:01 interruption warning, the On-Demand host was started and became the origin when the Elastic IP moved at 10:05; the origin returned to a new Spot host at 11:30–11:34. No step was manual. The Elastic IP had no association for at least 52 seconds (observed), about 1.5 minutes (estimated); the effect on users was not measured. Five nearby executions ended `FAILED` and alerted; their fix was applied to AWS at 18:08 the same day, and the convergence plan at 19:39 reported `No changes` (see [Status and roadmap](#status-and-roadmap)).
- **Second Spot interruption in production (2026-12-08 18:08)**: the interruption warning came at 18:08:31, right after the #115 apply (18:08:22–18:08:30). The On-Demand host was started and became the origin when the Elastic IP moved at 18:11; from the 19:30 tick, the origin returned to a new Spot host at 19:31–19:32. No step was manual, and every execution from 18:00 to the convergence plan ended `SUCCEEDED`. The apply and the interruption overlap in time; no causal relation was examined. The time the Elastic IP had no association and the effect on users were not measured.
- **Third Spot interruption in production (2026-12-09)**: after the 09:19:12 interruption warning, the On-Demand host was started and became the origin when the Elastic IP moved at 09:21:50; from the 10:30 tick, the origin returned to a new Spot host at 10:31:41 (the On-Demand host stopped at 10:32:37). No step was manual, and every `origin-guard` / `od-standby` execution of the day up to 12:01 ended `SUCCEEDED`. The replacement Spot launch failed once for lack of capacity and succeeded on the retry 7 seconds later. The Elastic IP had no association for about 35 seconds (measured). Because the Spot host's draining stopped the API task right after the warning, the API was absent for about 2 min 33 s (estimated). The failback switched only by reassociating the Elastic IP. No external HTTP probe was run, so the actual outage seen by users was not measured ([record](architecture/aws-demo.md#2026-12-09)).
- **Fourth Spot interruption in production (2026-12-09 13:21)**: the failover's Elastic IP association overlapped with the removal of the terminating Spot host's network interface and failed once. It was not retried, and `origin-guard` and `od-standby` ended `FAILED` and alerted. Recovery completed at 13:33 with no manual step, but late: the recovery from `degraded` stopped the On-Demand host, which had already passed its readiness, and started it again. The Elastic IP had no association for about 9 minutes (measured), and the API was absent for about 12 minutes (estimated). The fix (a retry limited to the observed error, and reuse of the ready On-Demand host) was applied to AWS on 2026-12-10 ([#138](https://github.com/nagi4757/ec-portfolio/issues/138), [record](architecture/aws-demo.md#2026-12-09)).

## CI/CD and security

![CI/CD and release](diagrams/cicd.en.svg)

- **Automatic backend releases** — a merge to main goes through the tests, the image and the release in one run. The merge is all a person does. Nothing is released when the API has not changed. The Step Functions workflow `api-release` does the release: it replaces the task, checks it through the origin, and goes back to the previous revision by itself when that fails. It runs on weekdays from 08:05 to 21:30 JST while the Spot host serves. A merge at any other time changes nothing, and the release is repeated by itself in the next service hours. A release that failed its checks is not repeated. The API is expected to be away for about 1 to 2 minutes during the replacement (an estimate, not measured).
- **Production image checks** — CI checks that the runtime image holds no build output other than the JAR, that the RDS CA bundle is present with the right permissions, and that no secret appears in the environment or layer history.
- **Migrations are judged** — a new Flyway migration is judged statement by statement. One that only adds, and cannot fail on existing rows, is released automatically. Any other, and any the check cannot read, waits for a person, who releases it with `Run workflow`. In both cases CI checks that the API in service works on the new schema, and right before the release the database must have a restore point no older than 15 minutes. A pull request that changes a migration file already applied fails.
- **A record of the image in service** — its SHA lives in Parameter Store. `api-release` writes it after its checks passed; CI only reads it. The image and the settings never change together: while settings changed in Terraform are not in service yet, a new image is refused. So is a release whose previous image is no longer in ECR.
- **Frontend after backend** — the screens never go out before the API they call. Store and Admin are deployed only when the API has nothing to release or its release succeeded, and only when they changed since their last deployment. A stopped, refused or failed API release keeps them back.
- **The merge is the approval** — the GitHub Environments `demo-backend` and `demo-frontend` admit only main and have no reviewer (since 2026-12-25). The Demo has no real users, so the pull request's CI and the decision to merge are where a change is checked. A person starts a Terraform apply, a migration that needs a review, a release of changed settings and a rollback to an earlier image. The role that stores images cannot release.
- **Same container definitions for production and measurement** — the measurement ECS stack, used to size the Spot hosts, builds its container definitions from the same Terraform locals as production.
- **Faster CI** — the runtime plan gate proves its own detection power with mutants (their number grows as the gate changes). Each mutant runs in a forked process in parallel, and the mutants are split into 8 shards that run as parallel jobs; the shard reports are merged to confirm that every mutant was killed exactly once. Without dropping mutants or weakening the check, the full-mutation CI went from 260.1 to 7.9–9.9 minutes (about 96–97%, measured on 2026-12-07 with the 397 mutants of that time). Changes the gate provably does not read skip the mutation; an application-only change takes about 3 minutes (measured). Each mutant is now judged first by its recorded killer test run alone, and only a mutant that this does not kill is judged by the whole suite. The per-mutant verdicts are the same as before, and they matched in the two runs compared. The full-mutation cold standby path (from the start of the first cold standby job to the end of the last) went from 36.4 to 3.1 minutes, the slowest shard from 1974 to 166 seconds, and the runner time of the cold standby jobs from 189.3 to 17.8 minutes (measured on 2026-12-15 with the same 650 mutants, one main push run against one PR run). A gate change that adds mutants records them in the same change: a mutant with no record is judged by the whole suite, so on 2026-12-19, with 177 of the 827 mutants unrecorded, the cold standby path was back at 28.2 minutes (measured). With all 827 recorded again (#201), the cold standby path took 4.2 minutes in the PR run and 4.1 minutes in the main push run, the slowest shard 3.8 and 3.5 minutes, and every one of the 827 mutants was killed by its recorded killer alone (measured on 2026-12-21). With 1,200 mutants, the whole full-mutation CI took 6.1 minutes (measured on 2026-12-23 in the run of PR #225).

| Area | Implementation |
|---|---|
| Authentication / authorization | JWT. `/api/admin/**` requires `ROLE_ADMIN`; users can act only on their own orders |
| Information leakage | An action on someone else's order answers "not found", not "forbidden", so IDs cannot be probed |
| Database connection | `sslMode=verify-full` with the RDS Tokyo CA bundle; no fallback to the system trust store |
| Cache connection | In the Demo, Valkey is never exposed and is reachable only from Spring Boot on the same host (bound to 127.0.0.1 on the ECS host, a private Docker network on the On-Demand host). Running it without TLS and authentication is an explicit Demo-only exception; the production profile requires Valkey TLS and a username / password |
| Secrets | Never in the image; read from Parameter Store SecureStrings |
| IMDS | On the ECS host, processes other than root cannot reach IMDS, so a container on the host network cannot read the instance role credentials |
| Containers | Multi-stage build, non-root user |
| API docs | The OpenAPI UI is disabled by default in the production profile |
| Network | RDS is private. Direct access to the hosts is blocked by security groups, and Nginx checks the origin header |
| AWS authentication | GitHub Actions uses only short-lived OIDC credentials; no static access key is stored. The operations workflows' roles are limited to their resources by ARN |

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Kotlin 2.0, Spring Boot 3.5, Java 21 |
| Persistence | MariaDB 10.11, MyBatis, Flyway |
| Cache / Session | Valkey (Redis protocol) |
| Frontend | React 19, TypeScript, Vite, React Router, i18next |
| Infrastructure | AWS (CloudFront, S3, ECS on EC2 Spot, EC2, RDS, ECR, Step Functions, DynamoDB, EventBridge, SSM, SNS, Route 53, ACM), Terraform |
| CI/CD | GitHub Actions, GitHub OIDC |
| Runtime | Amazon ECS, Docker, Nginx |
| Testing | JUnit 5, Testcontainers, Vitest |

## Local development

You need Docker Desktop and Node.js 22; Java 21 only to run the backend directly.

```zsh
git clone git@github.com:nagi4757/ec-portfolio.git
cd ec-portfolio
npm install
cp .env.example .env            # set local DB / JWT values

docker compose up -d            # API + MariaDB + Valkey
npm run dev:store               # Store
npm run dev:admin               # Admin
```

Flyway migrations run at startup. To run the backend directly with Java 21:

```zsh
cd apps/api
set -a && source ../../.env && set +a
./gradlew bootRun
```

### Tests

```zsh
cd apps/api
./gradlew test                  # unit
./gradlew integrationTest       # Testcontainers (starts MariaDB and Redis 7)

npm run test  --workspace=store-web
npm run lint  --workspace=store-web
npm run build --workspace=store-web
```

`integrationTest` covers the checkout / refund orchestration, concurrency, database constraints and migration upgrades. The deployment scripts have their own suites in `infra/runtime/demo/*.test.sh`, and the Step Functions definitions and the Terraform plan gate have theirs, mutation tests included, in `infra/terraform/demo/scripts`; CI runs them all.

### Repository layout

```
apps/api          Kotlin / Spring Boot API (domain / application / infra / presentation)
apps/store-web    Store frontend (React + TypeScript)
apps/admin-web    Admin frontend (React + TypeScript)
packages          shared workspace packages (contracts / i18n / ui / config)
infra/terraform   Terraform for the AWS Demo environment (Step Functions definitions included) and IAM permissions
infra/runtime     deployment, convergence and host setup scripts with their test suites
docs              architecture, ADRs and diagrams
```

Deployment and operations: [infra/runtime/demo/README.md](../infra/runtime/demo/README.md). Infrastructure: [infra/terraform/demo/README.md](../infra/terraform/demo/README.md).

## Status and roadmap

### In production

- Auth, products, categories, search, cart, orders, checkout with payment orchestration, refund orchestration with server-side reconcile
- The AWS Demo environment in Terraform, GitHub OIDC, build-only CI, the migration guard and release state
- ECS on EC2 Spot with the Valkey sidecar, and the origin TLS state persisted in S3
- The On-Demand cold standby and the runtime control with Step Functions / DynamoDB (five workflows). Scheduled operation, automatic failover and failback, and recovery from real Spot interruptions (22 from 2026-12-08 to 12-23, with a failover in the 18 where Spot was serving) have been seen in production ([Production record](#production-record))
- Custom domains (`demo.yoonec.dev` / `admin.yoonec.dev` / `api.yoonec.dev`): applied on 2026-12-07; HTTPS, API responses and CORS confirmed
- Shared container definitions for the measurement ECS stack and production (2026-12-08)
- Japanese and Korean Store / Admin UI: deployed to the Demo on 2026-12-09; on the live site, seven Store and seven Admin screens show no text in the other language ([#117](https://github.com/nagi4757/ec-portfolio/issues/117))
- Amount and postal code display ([#133](https://github.com/nagi4757/ec-portfolio/issues/133)): deployed to the Demo on 2026-12-09; on the live site, amounts in the Store product list and detail and the order history and detail read ja `円` / ko `엔`, and the postal code in the order detail reads ja `〒` / ko `우편번호`. The Admin amounts were checked only against a local mock
- During a Spot interruption failover, when recording a failed periodic refresh of the leaving Spot host overlaps with the prepare moving the mode to `failover-prep`, `od-standby` ends `refresh-superseded` instead of `FAILED` ([#152](https://github.com/nagi4757/ec-portfolio/issues/152), applied to AWS at 20:40 on 2026-12-10; the convergence plan at 21:40 reported `No changes`). In the interruption of 2026-12-14 at 11:05 JST this path ran in production and ended `SUCCEEDED`
- The fix of the launch loop breaker for replacement Spot hosts (`CoolSpot`) ([#154](https://github.com/nagi4757/ec-portfolio/issues/154), P3-c3, applied to AWS on 2026-12-11 at 09:40 JST; the convergence plan on 2026-12-14 at 09:11 showed `No changes`): it counted successful launches like failures and terminated healthy Spot hosts, and its 60-minute cooldown was 90 minutes in practice. It now counts only the failures after the last success, and launches resume at the first tick 60 minutes or more after the last failure. In the interruption of 2026-12-14 at 11:05, after 14 launch failures for lack of capacity, the 11:30 tick started the cooldown, the 12:30 tick resumed launches, and the 13:30 tick started the return to Spot. Not yet seen in production: the 50-minute grace for a host's readiness after InService, a cooldown called off by the second check under the lease (`CooldownSuperseded`), a cooldown for a reason other than launch failures, and a resume held back by the daily limits
- A shorter wait before the failover moves the Elastic IP ([#124](https://github.com/nagi4757/ec-portfolio/issues/124), P3-c5): promote-od's 60 s stability wait is skipped only when an interruption notice or terminate hook is recorded, the API task has stopped, and the On-Demand host is ready from this start (applied to AWS on 2026-12-16 at 21:10 JST; the convergence plan at 21:40 showed `No changes`). It ran in the seven failovers from 2026-12-18 to 12-23: from the start of the promotion to the association took 6.6 to 6.8 s (measured in the four with a saved history). The API absence went from 152–157 s before it (six failovers) to 91–95 s (seven), as the difference of AWS record times, some of them computed from the end of the execution. The time the Elastic IP had no association was not observed continuously, and the effect on users was not measured ([record](architecture/aws-demo.md#every-spot-interruption-2026-12-08-to-2026-12-23))
- Diversifying the Spot capacity ([#155](https://github.com/nagi4757/ec-portfolio/issues/155) Stage 1): the Spot Auto Scaling group moves, in the same subnet (ap-northeast-1a), to a MixedInstancesPolicy of `t3a.medium` and `t3.medium` (`price-capacity-optimized`, 0% On-Demand), to reduce replacement launches that fail for lack of capacity. The On-Demand cold standby is unchanged. applied to AWS on 2026-12-15 at 23:25 JST, and the convergence plan at 00:25 on 2026-12-16 showed `No changes`; the next morning's day-open launched its Spot (`t3a.medium`) from the new launch template (version 6). Stage 2 (another Availability Zone) will not be done (decided on 2026-12-23)
- Per-viewer limits in the origin Nginx ([#121](https://github.com/nagi4757/ec-portfolio/issues/121)): per viewer address that CloudFront appends, the whole API at 10 requests per second (burst 40) and 20 in progress, and password sign-in and sign-up also at 10 per minute (burst 5); a refused request gets `429` in the API's error shape with `Retry-After`. The runtime bundle with this configuration was applied to AWS on 2026-12-22 at 09:09 JST (Spot launch template version 7), and the convergence plan at 14:09 reported `No changes`. Both Spot hosts launched from version 7 since then completed their bootstrap. The scheduled ready-check after the apply (2026-12-23 at 08:00) succeeded too. At 11:10 that day the public URL, served by a Spot host, returned `200` and `429` as designed (the limit of 20 in progress is confirmed by local tests only). The On-Demand host brings its configuration to the same bundle as Spot at every boot: the apply to AWS finished on 2026-12-25 at 11:34:29 JST, the host installation followed at 17:15, and the limits were confirmed there after a restart at 17:21. The public URL has not been checked during a failover yet ([#187](https://github.com/nagi4757/ec-portfolio/issues/187))
- Faster CI by parallel and sharded plan gate mutation tests (260.1 → 7.9–9.9 minutes, about 96–97%, measured on 2026-12-07 with 397 mutants; no mutant dropped)
- The first release that changes only the API image (the Terraform image pin; the Backend changes up to [#193](https://github.com/nagi4757/ec-portfolio/issues/193) with Flyway V14 to V18): a pull request that changes one line, the image SHA, a saved plan checked by its own plan gate mode, and an approved apply. Applied to AWS on 2026-12-24 at 22:47 (`2 added / 2 changed / 2 destroyed`); the convergence plan at 22:55 reported `No changes`. In the day-open of 2026-12-25 the Spot task applied V14 to V18 (0.96 s in the API log), the On-Demand cold standby then switched to the same image, and the Store and Admin were deployed. Cognito and PAY.JP were left off in this release. The rollback to the previous image (`api-rollback`) has not run in production
- Payment in PAY.JP test mode ([#163](https://github.com/nagi4757/ec-portfolio/issues/163)): on 2026-12-25 at 18:56 JST the Demo moved from the mock to the test mode of the PAY.JP API v2 (`payjp_demo_stage` is `on`). Nothing is really charged. It is a two-step checkout based on a status lookup of the Payment Flow, with full refunds and the recovery of unknown outcomes, webhooks with automatic reconciliation, and a stop for new checkouts. The same day the Demo took three payments with 3-D Secure, one full refund and one cancellation before payment. Every webhook was answered 200, the API logged no `ERROR`, and the stock of the cancelled and the refunded order came back. A payment while the API is stopped, a webhook sent twice and the stop for new checkouts have not been tried on the Demo ([ADR-004](adr/ADR-004-payjp-v2-payment-provider.md), [docs/payjp-demo-activation.md](payjp-demo-activation.md), [docs/payjp-local-test-mode.md](payjp-local-test-mode.md))
- Order receipts as PDF ([#229](https://github.com/nagi4757/ec-portfolio/issues/229)): on in the Demo since 2026-12-25 at 19:45 JST. The PDF of an order with a Korean name was downloaded from the Store; its order number, amount and name were checked

### Not yet seen in production

- Automatic backend releases ([#235](https://github.com/nagi4757/ec-portfolio/issues/235), the apply to AWS finished on 2026-12-25 at 11:04:23 JST; the convergence plan at 11:04 reported `No changes`): confirmed by six releases on 2026-12-25 (one with code only, one with migration V19, four with settings only: done in 69 to 102 seconds; the first three were also measured from outside, and the API did not answer `200` for at most 37 to 44 seconds, read every 2 seconds). Since the third there is no approval button either. The automatic return after a failure, and the repeat of a release merged outside the service hours, rest on local tests
- Runtime workflow changes applied on 2026-12-08: no `FAILED` or SNS alert for events that are not failures, the failback lease race, and no early recovery of an On-Demand host a prepare is starting. They passed 442 ASL replay tests and 1,018 mutants at that time; their effect is confirmed in normal operation
- The return to the On-Demand host when the Spot end-to-end check fails during a failback, and the stop of the On-Demand host when the parent of a failback ends abnormally (ASL replay tests only)
- Fixes for the defects found in the 2026-12-08 Spot interruption (#115, applied to AWS at 18:08 on 2026-12-08; the convergence plan at 19:39 reported `No changes`. In the 18:08 interruption, a duplicate prepare and a recovery during a prepare ended `SUCCEEDED` in production; the other paths are not yet seen in production): the five readers of the Elastic IP holder read an unassociated address as "no holder"; a DynamoDB transaction cancellation (`TransactionConflict`) is retried up to twice; a duplicate prepare, a recovery during a prepare and a health failure right after an interruption notice end as successes without writes. They passed 488 ASL replay tests and 1,059 mutants at that time. They do not shorten the time the Elastic IP has no association
- Fixes for the defects found in the Spot interruption of 2026-12-09 at 13:21 ([#138](https://github.com/nagi4757/ec-portfolio/issues/138), applied to AWS at 10:45 on 2026-12-10; the convergence plan at 11:40 reported `No changes`): an Elastic IP association that overlaps with the terminating Spot host's network interface is retried, for the observed error only; the recovery from `degraded` reuses the ready On-Demand host instead of stopping it. The retry ran in production in the interruption of 2026-12-10 at 12:05; the reuse path is not yet seen in production
- Carts in DynamoDB ([#230](https://github.com/nagi4757/ec-portfolio/issues/230)): the Demo moved them from Valkey on 2026-12-25 at 20:16 JST. Adding a product and finding it after a reload was checked (no `CART_UNAVAILABLE`, no 5xx). That a cart is still there after the night stop and after a switch to the On-Demand host has not been checked yet

### In progress

- Amazon Cognito authentication: the authentication design moved from Auth0 to Amazon Cognito and work has started. The IAM permissions Terraform needs to create and read a Cognito user pool and the Terraform definition of the Demo Cognito resources (the user pool, the Store and Admin app clients and the rest) are merged to main. The IAM permissions were applied to AWS on 2026-12-10; the resource definition is not applied and no user pool exists yet. The definition stays out of the Demo root (`infra/terraform/demo/deferred/`) until right before the user pool is created. The design is in [ADR-002](adr/ADR-002-cognito-authentication.md). The API's validation of Cognito access tokens, the identity table (`user_identities`), the member registration and email address refresh endpoints, and the Store and Admin Cognito sign-in (authorization code with PKCE, tokens kept in memory only, guidance for sign-up, the login ID and password reset, and an account page) are implemented behind a feature flag that is off by default and merged to main on 2026-12-16. They are deployed to the Demo since 2026-12-25 (Flyway V14 / V15 applied), and the flag stays off there. The API currently uses its own JWT

### Known issues

- The refund webhooks of PAY.JP are received and recorded, but not acted on. The official guide names the events `refund.*`; the ones the Demo got on 2026-12-25 were `payment_refund.created` and `payment_refund.completed`, and the API recorded them as `IGNORED`. A refund is decided by the answer to its request, by the automatic reconciliation or by a re-check from the screen; the refund of that day was decided by the answer ([#163](https://github.com/nagi4757/ec-portfolio/issues/163)).
- If the Spot host's one Elastic IP self-promotion after launch fails, `origin-guard` does not promote that Spot even when it is healthy and ready, and the address stays associated with no host until an On-Demand start (prepare). On a day whose three starts are used, the API is absent until a manual promotion or `day-close` at 22:00 (found by replay, not seen in production). The fix (P3-c4) was applied to AWS on 2026-12-16 (not yet seen in production; [#141](https://github.com/nagi4757/ec-portfolio/issues/141)).
- After `od-standby` moves the mode to `failover-prep` on a Spot interruption warning, and until `origin-guard`, handling the same warning, records the interruption after waiting for the lease (about 21 s on 2026-12-21 at 11:46 JST), an `origin-guard` run that starts in between reads the interrupted Spot as a host to recover. On 2026-12-21 three such runs ended `FAILED` with no write and raised alerts (the failover completed and the service continued on the On-Demand host). With a valid ready and no rebalance record, such a run moves the prepare back to `spot-active` and stops the On-Demand host being prepared (found by replay, not seen in production). The fix (P3-c6) makes `od-standby`'s event run record the holder's interruption warning or terminate hook itself, in the same fenced transaction, before it moves the mode. A run that starts between the mode change and the start record (about 0.1 s on 12-21) still ends `FAILED` with no write after the fix. The interruptions of 2026-12-22 before the apply (10:17 and 11:47) did not hit this race. The fix was applied on 2026-12-22 at 15:41 JST, and the convergence plan at 15:42 reported `No changes`. On the first interruption after it (16:05 that day), `od-standby`'s record succeeded before the mode change, and the run that did the failover ended `SUCCEEDED`. `origin-guard` had recorded first, so only keeping the existing value is confirmed; `od-standby` making the first record has not happened in production yet ([#203](https://github.com/nagi4757/ec-portfolio/issues/203)).
- In a prepare with no interruption record (the switch away from a Spot whose periodic refresh failed twice in a row, guard-health, or a manual one), an `origin-guard` reconciliation that starts while the On-Demand host is booting reads the Spot, still in the group and with a valid ready, as recovered: it moves the mode back to `spot-active` and stops the On-Demand host being prepared. In a guard-health prepare the ready from before the failures can still be valid, and while the Spot keeps failing the prepare repeats. Each time uses one of the promotions (two per 30 minutes) and one of the On-Demand starts (three per day), so under some conditions, such as the promotion limit being reached, the failover does not complete: the mode stays `failover-prep` and the Elastic IP stays on the failing Spot. It then does not recover by itself until that Spot ends or `day-close` at 22:00 (found by replay, not confirmed in production). P3-c6 above does not change this. The fix (P3-c7) makes `origin-guard` read the same "two failed refreshes" that `od-standby` prepares on (`healthFailures`) as evidence that the holder is leaving, like an interruption warning, and never as recovered. A run that read the mode and the day between a prepare's mode switch and its start record, and one whose holder got an interruption warning after its first reads, also read the mode and the day again once they hold the lease, when they would move the address back to the Spot (promote-spot), and leave the prepare to itself, with no write; a promotion to the On-Demand host reads nothing more, as before. With this fix alone, a manual prepare on a healthy Spot still returns to the Spot (P3-c9 below changes that). A manual prepare while a failure count is left from before a passing refresh (about 10 to 40 minutes after a failback and similar attestations, assuming the next refresh runs on schedule and passes) switches to the On-Demand host instead and uses one more promotion. A prepare whose child promotion the limit of two in 30 minutes refused still does not complete on its own (it turns `degraded` 80 minutes after it started). After that it ends on its own only when the Spot leaves and the Elastic IP has no holder (the On-Demand host is adopted), or at `day-close` (22:00). While the On-Demand host runs, `od-standby` refuses a prepare too; an operator's recovery (a stop, then a prepare) is a manual run that needs its own approval ([procedure](../infra/terraform/demo/README.md#operator-recovery-of-a-failover-stopped-by-the-promotion-limit-206), confirmed by replay). The fix was applied on 2026-12-22 at 20:11 JST, and the convergence plan at 20:12 reported `No changes`. How a real guard-health prepare behaves is not yet confirmed in production ([#204](https://github.com/nagi4757/ec-portfolio/issues/204)).
- When an operator switches to the On-Demand host while the Spot is healthy (a manual prepare), `origin-guard` reads the Spot as recovered for as long as its ready is valid, moves the mode back to `spot-active` and stops the On-Demand host. By then one On-Demand start and the desired image SHA are already written. Checking beforehand that the ready has lapsed is not enough: a refresh that began in `spot-active` and waited for the lease writes the ready again after the mode switch, with the same result (found by replay; whether it occurred in production is unconfirmed). The fix (P3-c9) changes `od-standby` only. A refresh runs its smoke and writes the ready only in `spot-active`. An operator's prepare is accepted only when its input names the holder of the Elastic IP (`expectedHolder`); it reads the holder again once it holds the lease, and checks in the transaction that switches the mode that this Spot's ready has lapsed. Otherwise it ends `FAILED` with the mode, the start count, the desired image SHA and the On-Demand host unchanged (its run record and the lease taken and released remain). A prepare whose input has any other form ends before the lease. The automatic prepares (an interruption warning, failed refreshes, a late opening) behave as before. A refresh that overlaps a prepare with no interruption warning ends `FAILED` before it writes, with one alert. The fix was applied on 2026-12-23 at 08:40 JST, and the convergence plan at 08:42 reported `No changes`. In the refresh at 10:32 that day the two changed states succeeded with the check that accepts `spot-active` only. A manual prepare, and a refresh refused after the mode switch, are not yet confirmed in production ([#208](https://github.com/nagi4757/ec-portfolio/issues/208)).
- The fix for the next five points of `day-open` and `od-standby` (P3-c8) was applied to AWS on 2026-12-23 at 13:40 JST, and the convergence plan at 13:42 reported `No changes`. Each item gives the behavior before the fix first, then the behavior with it. The behavior with the fix is confirmed by replay only, not yet in production.
  - A count of failed refreshes can stay on a Spot after it passed a check again. One more failure is then enough to ask for the switch to the On-Demand host. The fix sets the count to 0 when the Spot passes at the morning opening, at the 07:55 check or before a failback, in the transaction that records its ready ([#205](https://github.com/nagi4757/ec-portfolio/issues/205)).
  - A second prepare for the same interruption that overlaps the third start of the day ends `FAILED` with no write and raises an alert (once in production, 2026-12-22 16:05 JST; the failover completed). The fix reads the mode again and ends normally when another prepare is under way. The limit of three starts a day does not change ([#214](https://github.com/nagi4757/ec-portfolio/issues/214)).
  - When a minor version upgrade of RDS begins while `day-open` waits for the database to start, `day-open` fails without waiting. The fix waits for the upgrade too, within the same 20 minutes. When the upgrade is already running before `day-open` starts, it still fails with no write. No failover to the On-Demand host starts during an upgrade either ([#213](https://github.com/nagi4757/ec-portfolio/issues/213)).
  - An operator's stop run of `od-standby` does not check the holder of the Elastic IP, so it also stops an On-Demand host that is serving (found by replay, not seen in production). The fix requires the holder in the input of a manual stop too (`expectedHolder`) and compares it again once the run holds the lease. When the On-Demand host is the holder, it ends with nothing changed. The automatic stops by `origin-guard` get no such check of the holder ([#220](https://github.com/nagi4757/ec-portfolio/issues/220)).
  - When the mode that `origin-guard` read first is out of date because its later reads were slow (retries, about 4 seconds or more), it takes the On-Demand host a failover has just started for a stray one and stops it. A failover after a Spot interruption can then end with no holder of the Elastic IP (found by replay, not seen in production). With the fix, a stop run of `od-standby` reads the mode again once it holds the lease and leaves the host alone during a failover or a failback: an automatic stop then ends normally and an operator's ends `FAILED` ([#222](https://github.com/nagi4757/ec-portfolio/issues/222)).
- When a Spot host ends without an interruption warning, the recovery used to start only at the next scheduled `origin-guard` run (every 30 minutes). When a Spot host was terminated by hand on 2026-12-25 at 14:42, the 15:00 run started the On-Demand host, and the API did not answer for 21 minutes (measured). The fix starts the switch at the host's termination event as well. It was applied to AWS on 2026-12-26 at 02:40, and the plan after it reported `No changes`. The fixed behavior is confirmed by replay only, not yet in production ([#252](https://github.com/nagi4757/ec-portfolio/issues/252)). An ordinary Spot interruption comes with a warning, and the switch starts at that moment.
- A Spot host that replaced another one after an API release was refused by the readiness check, because the name of its running image carries a digest (once in production, on 2026-12-25 at 16:30; the On-Demand host kept serving). The fix also accepts the expected tag followed by a digest. It was applied to AWS on 2026-12-26 at 03:05, and the plan after it reported `No changes`. The fixed behavior is not confirmed in production yet ([#253](https://github.com/nagi4757/ec-portfolio/issues/253)).
- When the Spot host started in the morning but did not pass its check before going public, the site did not open by itself that day (found by replay; whether it has happened in production has not been checked). The fix opens the day on the On-Demand host after a failed or timed-out check too, as on a morning with no Spot capacity. The apply to AWS finished on 2026-12-27 at 11:08:23 JST, and the plan after it reported `No changes`. The new branch is confirmed by replay only, not yet in production ([#263](https://github.com/nagi4757/ec-portfolio/issues/263)).
- The mails about a Spot capacity shortage are now only its start, the pause and the resume of the launches, and failures for another reason than capacity, instead of one per failed launch (14 for one shortage on 2026-12-14; applied to AWS on 2026-12-25 at 10:33 JST, the plan after it reported `No changes`). No shortage has occurred in production since ([#184](https://github.com/nagi4757/ec-portfolio/issues/184)).

Other open work is tracked in [GitHub Issues](https://github.com/nagi4757/ec-portfolio/issues).

## Documentation

- [Demo AWS Architecture](architecture/aws-demo.md) — the current Demo environment, runtime automation details, operations record and cost
- [Production AWS Architecture](architecture/aws-production.md) — the target design for a production service; not built
- [ADR-001](adr/ADR-001-cost-optimized-demo-aws.md) — why the original single-EC2 demo had no ALB, ECS or NAT Gateway (ECS was later adopted on EC2 Spot)
- [ADR-002](adr/ADR-002-cognito-authentication.md) — the move to Amazon Cognito sign-in: the internal ID kept, three conditions for administrator access, token validation and storage, sign-up and account recovery, transition and rollback
- [ADR-003](adr/ADR-003-cognito-account-management.md) — how email and password changes are done: the options compared and the recommendation (proposed, #145)
- [ADR-004](adr/ADR-004-payjp-v2-payment-provider.md) — the PAY.JP API v2 idempotency and status lookup contracts as checked, and the payment design with the Payment Flow (used by the Demo in test mode)
- [ADR-005](adr/ADR-005-dynamodb-cart.md) — the carts in DynamoDB: the stores compared, writes that count once although an answer is lost, expiry, and what happens in an outage (used by the Demo)
- [Phase 5F-3c boot smoke](phase5f3c-boot-smoke.md) — the record of the boot-time convergence verified on the real host
- [Cognito rollout](cognito-rollout.md) — the merge order of the Cognito PRs and what was done, the settings delivery, and the Demo E2E steps after the User Pool is created (the PRs were merged on 2026-12-16 and deployed to the Demo with every flag off on 2026-12-25; the User Pool and the Demo E2E are not done; includes the conditions before any flag is turned on)
- [Access Terraform](../infra/terraform/access/README.md) — Terraform Plan / Apply permissions and guardrails
- [Runtime deployment](../infra/runtime/demo/README.md) / [Terraform](../infra/terraform/demo/README.md) — operations procedures and infrastructure
- [Diagram generator](diagrams/build_diagrams.py) — the README's SVG diagrams ([icon source](diagrams/icons/SOURCE.md))
