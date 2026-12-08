# EC Portfolio

[日本語](../README.md) | [한국어](README.ko.md) | **English**

![Kotlin](https://img.shields.io/badge/Kotlin-2.0-7F52FF?logo=kotlin&logoColor=white) ![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.5-6DB33F?logo=springboot&logoColor=white) ![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black) ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white) ![MariaDB](https://img.shields.io/badge/MariaDB-10.11-003545?logo=mariadb&logoColor=white) ![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white) ![AWS](https://img.shields.io/badge/AWS-232F3E?logo=amazonwebservices&logoColor=white) ![Terraform](https://img.shields.io/badge/Terraform-844FBA?logo=terraform&logoColor=white) ![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

An e-commerce portfolio built with Kotlin / Spring Boot and React / TypeScript. Rather than stopping at CRUD for products, carts and orders, it is about **how to design the parts that can fail: payment and refund, where an external call sits in the middle of a business transaction**. What happens when the gateway's response is lost, when the same request arrives twice, or when a release contains a database migration — those decisions are implemented here as transaction boundaries, idempotency, row locks and release guards.

The infrastructure is managed with Terraform and operated from GitHub Actions over OIDC. The API origin runs on **ECS on EC2 Spot**, with a **stopped On-Demand EC2 instance as cold standby**, and Step Functions with DynamoDB start, watch, switch and stop it on weekdays from 08:00 to 22:00 JST. Because this is a personal portfolio with a monthly cost ceiling, it deliberately runs without an ALB or a NAT Gateway.

## Highlights

- **Checkout split across transaction boundaries** — the external gateway call sits outside any database transaction, with reservation, result recording and finalisation committing independently
- **Refund orchestration and recovery** — finalisation asks, under the order row lock, which refund attempt currently speaks for the order, so a replayed older attempt cannot break a newer refund
- **Idempotency and concurrency control** — idempotency keys, request fingerprints, `SELECT ... FOR UPDATE` and guarded state transitions prevent duplicate stock restoration
- **Fail-closed releases behind a migration guard** — a change touching Flyway migrations stops the automatic release and requires a manual one
- **ECS on EC2 Spot with a Valkey sidecar** — an ECS service on Spot hosts runs Spring Boot and Valkey as one task, an origin without an ALB or a NAT Gateway
- **On-Demand cold standby with automatic failover and failback** — when Spot capacity is unavailable or interrupted, the stopped On-Demand host is started automatically and the Elastic IP moves to it; once a healthy Spot host is back, the origin returns to Spot
- **Operations automated with Step Functions and DynamoDB** — start, watch, switch and stop are five state machines; a DynamoDB lease (token, expiry and fenced conditional writes) keeps exactly one workflow able to change the runtime
- **Build-only CI and releases through Terraform** — CI stops at publishing an immutable image; an API release is an image SHA pinned in Terraform. Parallelising the plan gate's mutation tests (397 mutants) and splitting them into eight shards cut CI from 260.1 to 7.9–9.9 minutes (about 96–97%, measured)

## Demo

| | URL |
|---|---|
| Store | <https://demo.yoonec.dev> |
| Admin | <https://admin.yoonec.dev> |
| API | <https://api.yoonec.dev> |

> **Domains**: each of the three CloudFront distributions has a custom domain. The default `*.cloudfront.net` names stay valid; the frontends call the API through them, and the runtime's end-to-end checks use them.
>
> **Operating window**: the API runs on weekdays from 08:00 to 22:00 JST. At 07:15 day-open starts RDS and a Spot host, at 22:00 day-close stops the runtime, and RDS stops at 22:30 (`infra/terraform/demo/runtime_orchestration.tf`, `scheduler.tf`). The API is down at night and at weekends. Store and Admin are served from S3 + CloudFront and stay reachable.
>
> **Release timing**: a release containing a database migration goes through a manual release for safety, so the demo can lag behind `main` for a while.

The UI defaults to Japanese, and both Store and Admin let you switch between Japanese and Korean in the interface.

## Architecture

### Current Demo Architecture

```mermaid
flowchart TD
    U[Browser<br/>JP / KR only]
    U --> SCF[CloudFront<br/>Store<br/>demo.yoonec.dev]
    U --> ACF[CloudFront<br/>Admin<br/>admin.yoonec.dev]
    U --> ACF2[CloudFront<br/>API<br/>api.yoonec.dev]
    SCF -->|OAC| SS3[(S3 private<br/>Store)]
    ACF -->|OAC| AS3[(S3 private<br/>Admin)]
    ACF2 -->|HTTPS + X-Origin-Verify<br/>origin-demo.yoonec.dev| EIP((Elastic IP))
    EIP -->|primary| NG1
    EIP -.->|failover| NG2
    subgraph SPOT [ECS on EC2 Spot / t3a.medium / Auto Scaling 0-2]
        NG1[Nginx<br/>TLS / origin verify] --> T1[ECS task<br/>Spring Boot]
        T1 --> V1[(Valkey sidecar)]
    end
    subgraph OD [On-Demand EC2 / cold standby / normally stopped]
        NG2[Nginx<br/>TLS / origin verify] --> A2[Spring Boot<br/>Docker]
        A2 --> V2[(Valkey<br/>Docker)]
    end
    T1 --> RDS[(RDS MariaDB<br/>private subnet)]
    A2 --> RDS
    TLS[(S3 private<br/>origin TLS state)] -.->|restore at boot| NG1
    ECR[ECR<br/>immutable image] -.-> T1
    ECR -.-> A2
```

| Component | Role |
|---|---|
| CloudFront | Separate distributions for Store, Admin and API, each with a custom domain and an ACM certificate (us-east-1, DNS validated): TLS termination and a JP/KR geo restriction. The API forwards only the headers it needs and adds `X-Origin-Verify` |
| S3 | The Store and Admin static builds (private buckets behind OAC) and the origin TLS state (a tar of the Let's Encrypt certificate and ACME account in a private, versioned bucket) |
| Elastic IP / Route 53 | `demo`, `admin` and `api.yoonec.dev` are Route 53 aliases (A / AAAA) for the distributions. `origin-demo.yoonec.dev`, the origin name, points at a fixed Elastic IP. Switching the origin only moves the EIP association; DNS and CloudFront do not change |
| ECS on EC2 Spot | An ECS service (DAEMON) on Spot hosts of an Auto Scaling group (t3a.medium, 0 to 2). Spring Boot and Valkey run as one task (host network, Valkey bound to 127.0.0.1) and the host's Nginx terminates TLS and checks `X-Origin-Verify` |
| On-Demand EC2 | Cold standby. Stopped normally; a workflow starts it only when Spot is not available, and it serves the same API |
| RDS | MariaDB 10.11 in a private subnet, encrypted, no public access; the application connects with `sslMode=verify-full`. Stopped at night and at weekends |
| ECR | API images under the full Git SHA as an immutable tag. The image that runs is pinned by Terraform's `ecs_api_image_sha` |
| Parameter Store | Runtime configuration and SecureStrings such as the database password and the JWT secret |

### Runtime Orchestration

```mermaid
flowchart LR
    SCH[EventBridge Scheduler<br/>weekdays JST] --> DO[day-open<br/>07:15]
    SCH --> RC[ready-check<br/>08:00]
    SCH --> OG[origin-guard<br/>every 30 min 08:00-21:30]
    SCH --> DC[day-close<br/>22:00]
    EV[EventBridge rules<br/>Spot interruption / rebalance<br/>ASG / ECS task / OD state] --> OG
    DO --> ODS[od-standby]
    OG --> ODS
    DDB[(DynamoDB<br/>mode / lease / readiness)]
    DO <--> DDB
    RC <--> DDB
    OG <--> DDB
    DC <--> DDB
    ODS <--> DDB
    OG -->|EIP association| EIP((Elastic IP))
    DO -. failure .-> SNS[SNS alert]
    OG -. failure .-> SNS
    BK[Backstop schedules<br/>22:15-06:15 hourly] -.->|Spot ASG 0 / OD stop| CAP[Spot / On-Demand]
```

| Workflow | Started by | Role |
|---|---|---|
| day-open | Weekdays 07:15 | Starts RDS and scales Spot out to one host; if Spot is late, starts the On-Demand host through od-standby |
| ready-check | Weekdays 08:00 | Checks the origin and its readiness at opening time |
| origin-guard | Every 30 minutes 08:00-21:30 on weekdays, and EventBridge signals | Reacts to Spot interruption warnings, rebalance recommendations and ASG, ECS task and On-Demand host state changes by checking the origin, and starts a failover or failback when needed |
| od-standby | day-open / origin-guard | Starts the On-Demand host and moves the EIP after an end-to-end check (failover). One hour after the On-Demand host started, with exactly one healthy Spot host, returns the origin to Spot (failback, at most twice a day) |
| day-close | Weekdays 22:00 | Scales ECS to zero, stops the On-Demand host and parks the EIP; RDS stops at 22:30 |

A DynamoDB control table is the only state of the runtime.

- **`mode`** — the production or rehearsal scope and the state (`off`, `spot-active`, `failover-prep`, `od-active`, `failback`, `degraded` and others). Production runs require an arming that carries an approval reference.
- **`lock#runtime`** — the lease the running workflow holds (owner, token, expiry). Each step that changes the runtime is preceded by a `Fence*` conditional write that checks the token, so an execution that lost its lease cannot change anything.
- **`ready#<instance>`** — a readiness proof per host (instance, image SHA, task definition, expiry). Failover and failback only go to a host with a valid proof.
- **`day#<date>`** — daily limits such as the number of starts and failbacks.

When the input, the arming or the opening snapshot is not what a workflow expects, it ends in `Failed` without writing anything; a failure midway also stops instead of guessing, and alerts through SNS (fail-closed). So that a failed workflow cannot leave the bill running overnight, schedules that scale the Spot group to zero and stop the On-Demand host run independently every hour from 22:15 to 06:15.

Events that are not failures do not fail a workflow. A workflow started by an ordinary state change of a Spot host, an ECS task or the On-Demand host, or by a Spot notice that arrives while day-close scales in, ends without taking the lease, writing anything or alerting. During a failback no other workflow touches the On-Demand host until the write deadline (`failbackUntil`) of the parent workflow that either stops it or restores to it. An On-Demand host that a prepare is starting is not recovered either, until the readiness of this start is proven or the prepare's write window ends.

### Why this architecture

- **No ALB, no NAT Gateway** — for a low-traffic demo their fixed cost outweighs what they add. The hosts sit in a public subnet whose security group only admits the CloudFront prefix list; because a security group cannot enforce the path on its own, Nginx also verifies a shared secret header. RDS stays in a private subnet.
- **Spot as primary, On-Demand as cold standby** — Spot lowers the compute cost, and an On-Demand host that costs only its EBS volume while stopped covers the times Spot is unavailable or interrupted.
- **Switch the origin by Elastic IP** — CloudFront's origin name and DNS stay fixed and only the EIP association moves, so there is no DNS TTL to wait for and no distribution update.
- **Operations as state machines and a lease** — start, switch and stop are Step Functions, not cron scripts, so the decision rules and failure states are kept as definitions. However many workflows run at once, the DynamoDB lease and fencing let only one of them write.
- **Persisted origin TLS state** — Spot hosts are expected to be replaced, so the Let's Encrypt certificate and ACME account are stored in private S3 and restored at boot. Issuing a certificate on every boot would hit the duplicate certificate rate limit.
- **Immutable release artifacts** — image tags are the full Git SHA and `latest` is forbidden, so a running image always maps to exactly one commit.
- **No secrets in the image** — configuration is injected as runtime environment variables, with values read from Parameter Store SecureStrings; CI verifies that the image carries none.

### Cost Optimization

- Spot (t3a.medium) is the primary; the On-Demand host waits stopped
- ECS, the On-Demand host and RDS are stopped outside weekdays 08:00-22:00 JST
- No ALB, NAT Gateway, WAF, Multi-AZ or ElastiCache; Valkey is a sidecar
- ECS logs are kept in CloudWatch Logs for 7 days
- A monthly budget (30.30 USD including tax) alerts at 70, 90 and 100%

The long-term production reference design with ALB, ECS/Fargate and Multi-AZ is in [aws-production.md](architecture/aws-production.md).

## Core Features

Implemented on `main`.

| Area | Store | Admin |
|---|---|---|
| Auth | Sign-up and login with JWT | Operator login with `ROLE_ADMIN` route guards |
| Products | List and detail, keyword search, price range filter, sorting, pagination | CRUD, stock and availability |
| Categories | Filtering | CRUD |
| Cart | Held in Valkey. Add, change quantity, remove, clear | — |
| Checkout | Creates an order from the cart and charges for it; the amount is computed server-side | — |
| Orders | List and detail, cancellation for unpaid legacy orders | List and detail, transitions enforced by a server-side table |
| Refund | Request a refund and resume an unresolved one (reconcile) | Refund handling and reconcile, including refunds a customer started |

## Backend Design Highlights

### Checkout and refund orchestration

Calling a payment gateway inside a database transaction means holding locks for the length of a network round trip. So the external call is moved out of the transaction, and the work on either side of it is split into transactions that commit independently — a later failure must not roll back a fact that was already settled. Each stage is its own Spring bean, because a call within the same class does not pass through the proxy and the `@Transactional` boundary would be lost.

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

- **Idempotency key and request fingerprint** — repeating a request under the same key replays the original outcome; the same key presented with different content, such as a different amount or charge, is refused fail-closed.
- **Row locks** — a customer and an operator acting on the same order contend for the same order row, so only one refund is ever started.
- **Stale attempt protection** — refund finalisation asks the database, under the order lock, which attempt currently speaks for the order. A replayed older attempt cannot release the `REFUND_PENDING` that a newer refund is relying on.
- **No duplicate stock restoration** — stock is only returned by the transaction whose conditional update actually moved the order. Repeating the same call cannot inflate it.
- **Unresolved outcomes** — when the gateway reports nothing, the order is neither cancelled nor released. Cancelling would return goods without knowing the customer was paid; releasing would hide a refund that may already have gone through.
- **Server-side reconcile** — a client that has lost its idempotency key can still resume, because the server drives the stored attempt under the key recorded on it. The stored key is never handed back to the client, and a new key is never attached to an existing attempt.
- **A known trade-off** — clearing the cart is the best-effort tail of checkout. If the process dies after payment, order and stock are settled but before the cart is cleared, the purchased lines can remain in it. That follows from splitting the transaction boundaries deliberately, and is safer than subtracting the cart again on every retry, which would delete items the customer added afterwards.

## Database & Migration Safety

- **Forward-only Flyway migrations** — there are no down scripts; the schema only moves forward.
- **Invariants enforced by the database** — the order status CHECK, "a completed refund must carry the provider's reference", and "an order has at most one successful charge" are constraints in the schema rather than conventions in code.
- **Upgrades of a database that already holds data** — migrations are verified against a real MariaDB via Testcontainers. An empty schema hides ordering mistakes in a migration that rewrites rows.
- **One statement per constraint swap** — MariaDB does not roll DDL back, so replacing a CHECK is a single `ALTER TABLE` rather than a `DROP` followed by an `ADD`, which could otherwise leave the table with no constraint at all.

## CI/CD & Release Safety

```mermaid
flowchart TD
    PUSH[push to main] --> BE[Backend<br/>build / unit / integration]
    PUSH --> FE[Frontend<br/>lint / build]
    PUSH --> DK[Production Docker image<br/>contents / no secrets]
    BE --> PUB[Publish API image]
    DK --> PUB
    PUB --> GUARD{Flyway migration<br/>changed?}
    GUARD -->|yes| STOP[fail-closed<br/>record pending SHA<br/>manual release required]
    GUARD -->|no| IMG[immutable image in ECR<br/>build-only]
    IMG --> DFE[Deploy Store / Admin]
    BE --> DFE
    FE --> DFE
    DK --> DFE
    STOP -.-> SKIP[Frontend deploy skipped]
    IMG -.-> PIN[API release:<br/>Terraform ecs_api_image_sha pin]
```

- **Production image verification** — CI checks that nothing but the JAR survives into the runtime image, that the RDS CA bundle is present with the right ownership and permissions, and that no secret appears in the environment or the layer history.
- **Migration guard** — if Flyway migration files or configuration differ between the last known good release and the current commit, the publish job stops fail-closed. The SHA is recorded as the pending migration release and becomes the input to a manual one.
- **Three pieces of release state** — the SHA to deploy, the last one known to run, and the one waiting on a migration, all in Parameter Store. A release with no recoverable rollback image is refused at publish time.
- **Build-only CI** — CI only publishes the API image; it neither records the desired SHA nor deploys to a host (Phase 6C-5c D3). An API release is a PR that pins Terraform's `ecs_api_image_sha`, followed by an approved plan and apply.
- **One container definition for production and measurement** — the measurement ECS stack that sizes the Spot host builds its container definitions from the same Terraform local as production. It no longer depends on the production task definition as read back by the provider, so an apply that replaces the production task definition cannot change the measurement plan midway, and the image, CORS and other settings always match production.
- **Faster CI** — the runtime plan gate checks its own detection power against 397 mutants. Each mutant runs in its own fork in parallel and stops at the first assertion failure. The mutants are split into eight shards that run as parallel jobs, and an aggregate step checks that each of the 397 was killed exactly once. With the same mutants and the same verification, a CI run with the full mutation went from 260.1 to 7.9–9.9 minutes, about 96–97% shorter (measured). A change confirmed not to touch what the gate reads skips the mutation run: an application-only change takes about 3 minutes (measured), and a Terraform change unrelated to the cold standby is expected to take about the same (estimate).
- **Frontend follows the API** — the frontend deployment depends on the API image being published, so a release stopped by the guard does not ship a storefront calling endpoints the running backend lacks. Because CI does not deploy the API, a frontend that needs a new endpoint is approved in `demo-frontend` only after the matching `ecs_api_image_sha` is applied.
- **Short-lived credentials** — GitHub Actions assumes AWS roles over OIDC. No static access keys are stored.

## Security

| Area | Implementation |
|---|---|
| Authentication / authorisation | JWT; `/api/admin/**` requires `ROLE_ADMIN` and customers can only act on their own orders |
| Information disclosure | Acting on someone else's order answers "not found" rather than "forbidden", so order ids cannot be probed |
| Database connection | `sslMode=verify-full` with the RDS Tokyo CA bundle, with the system trust store fallback disabled |
| Cache connection | In the demo, Valkey is not exposed and is reachable only from inside the host it shares with Spring Boot (bound to 127.0.0.1 on the ECS hosts, a private Docker network on the On-Demand host). That configuration is an explicit demo-only exception that runs without TLS or authentication. The production profile requires Valkey TLS and a username / password |
| Secrets | Never in the image; read from Parameter Store SecureStrings |
| IMDS | On the ECS hosts, processes other than root cannot reach the instance metadata service, so a host-network container cannot take the instance role's credentials |
| Container | Multi-stage build, runs as a non-root user |
| API documentation | The OpenAPI UI is disabled by default under the production profile |
| Network | RDS is private; direct access to the hosts is refused by their security group and Nginx verifies the origin header |
| AWS authentication | Short-lived credentials from GitHub OIDC only. The roles of the operating workflows are scoped to their resources by ARN |

## Tech Stack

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

## Repository Structure

```
apps/api          Kotlin / Spring Boot API (domain / application / infra / presentation)
apps/store-web    Store frontend (React + TypeScript)
apps/admin-web    Admin frontend (React + TypeScript)
packages          Shared workspace packages (contracts / i18n / ui / config)
infra/terraform   Terraform for the AWS demo environment (Step Functions definitions included) and IAM permissions
infra/runtime     Deployment, convergence and host configuration scripts with their test suites
docs              Architecture design and ADRs
```

## Local Development

Docker Desktop and Node.js 22 are required. Java 21 is only needed to run the backend directly.

```zsh
git clone git@github.com:nagi4757/ec-portfolio.git
cd ec-portfolio
npm install
cp .env.example .env            # local database and JWT values

docker compose up -d            # API + MariaDB + Valkey
npm run dev:store               # Store
npm run dev:admin               # Admin
```

Flyway migrations are applied on startup. To run the backend directly with Java 21 instead:

```zsh
cd apps/api
set -a && source ../../.env && set +a
./gradlew bootRun
```

Deployment and operational procedures live in [infra/runtime/demo/README.md](../infra/runtime/demo/README.md); the infrastructure itself is documented in [infra/terraform/demo/README.md](../infra/terraform/demo/README.md).

## Testing

```zsh
cd apps/api
./gradlew test                  # unit
./gradlew integrationTest       # Testcontainers (starts MariaDB and Redis 7)

npm run test  --workspace=store-web
npm run lint  --workspace=store-web
npm run build --workspace=store-web
```

`integrationTest` covers checkout and refund orchestration, concurrency, database constraints and migration upgrades. The deployment scripts carry their own suites under `infra/runtime/demo/*.test.sh`, and the Step Functions definitions and the Terraform plan gate under `infra/terraform/demo/scripts` (mutation tests included); CI runs them all.

## Status & Roadmap

**Completed**

- Auth, products, categories, search, cart and orders; checkout and payment orchestration; refund orchestration and server-side reconcile
- The AWS demo environment in Terraform, GitHub OIDC, build-only CI, the migration guard and release state management
- ECS on EC2 Spot with a Valkey sidecar, and origin TLS state persisted in S3
- On-Demand cold standby and runtime control with Step Functions and DynamoDB (five workflows) in production
- Scheduled operation (production): the 2026-12-07 22:00 day-close (done at 22:30) with the 22:30 RDS stop, and the 2026-12-08 07:15 day-open (done at 07:55 with Spot as the origin) with the 08:00 ready-check, all succeeded with no manual step. The first scheduled start (2026-12-07) stopped without changing anything, because the workflow's input validation refused input that a Scheduler escaping defect had broken; the fix is applied
- Automatic failover: the Spot-to-On-Demand switch was confirmed in a rehearsal. In production on 2026-12-07, a start too late to wait for Spot made od-standby start the On-Demand host on its own and make it the origin, and the API answered (HTTP 200)
- Automatic failback: in production on 2026-12-07, the 11:00 origin-guard tick, one hour after the On-Demand host started, returned the origin to Spot with no manual step (mode `spot-active`, the EIP on the Spot host, the On-Demand host stopped, ECS task 1/1, API HTTP 200, the runtime lock released). The parent workflow that started the failback still ended `FAILED`: its child's stop run had taken the lease first, so it could not take the lease back (the state was correct). A fix for that race was applied on 2026-12-08 (not yet seen in production, see below)
- A Spot interruption in production (2026-12-08 10:01 JST, the first): on the warning od-standby started the On-Demand host and made it the origin by moving the EIP at 10:05, and at 11:30–11:34 the origin failed back to a new Spot host, all with no manual step. The EIP was on no host for at least 52 s (observed), about 1.5 minutes by estimate; the effect on users was not measured. Five executions around it ended `FAILED` and alerted. One was a defect in od-standby's own failover run (reading an unassociated EIP), so that run's On-Demand end-to-end check did not run; the others were a transaction race on the same warning (one), the interrupted host failing its health check (one) and recoveries with nothing to do during the prepare (two). The fix is not applied yet (below)
- Custom domains (`demo.yoonec.dev` / `admin.yoonec.dev` / `api.yoonec.dev`): applied on 2026-12-07; HTTPS, API responses and CORS confirmed
- The measurement ECS stack's container definitions shared with production (2026-12-08)
- CI shortened by parallelising the plan gate's mutation tests and splitting them into eight shards (260.1 → 7.9–9.9 minutes, about 96–97%, measured; all 397 mutants kept)

**Confirmed by offline tests, not yet in production**

- Runtime workflow fixes (applied 2026-12-08): no more `FAILED` runs and SNS alerts for events that are not failures, no lease race during a failback, and no premature recovery of an On-Demand host that a prepare is starting. Confirmed by the ASL replay tests (442) and mutation tests (1,018 mutants); their effect in production is checked in normal operation from 2026-12-08
- Fixes for the defects found in the 2026-12-08 interruption (not applied): the five EIP holder reads treat an unassociated EIP as no holder and read again; cancelled DynamoDB transactions (`TransactionConflict`) are retried up to twice; a duplicate prepare, a recovery during a prepare and a health failure just after an interruption notice end as successes with no write. Confirmed by the ASL replay tests (488) and mutation tests (1,059 mutants). Shortening the time without the EIP is not included
- Returning to the On-Demand host when the Spot end-to-end check of a failback fails, and stopping the On-Demand host when the parent workflow of a failback ends abnormally (ASL replay tests only)

**In Progress**

- Authentication with Amazon Cognito: the authentication design moves from Auth0 to Amazon Cognito; this is the next piece of development

**Planned**

- A real payment provider adapter. The gateway is a mock today; before a real one is introduced, either replay safety for a repeated refund idempotency key or an authoritative status lookup has to be confirmed
- Revisiting Valkey persistence. The sidecar does not persist, so carts are lost when a host is replaced and at the nightly stop (a limitation accepted for the demo)

## Documentation

- [Demo AWS Architecture](architecture/aws-demo.md) — design intent, network boundaries and cost model for the demo
- [Production AWS Architecture](architecture/aws-production.md) — the production-shaped reference design
- [ADR-001](adr/ADR-001-cost-optimized-demo-aws.md) — why the original single-EC2 demo had no ALB, ECS or NAT Gateway (ECS was later adopted on EC2 Spot)
- [Access Terraform](../infra/terraform/access/README.md) — Terraform Plan / Apply permissions and guardrails
- [Runtime deployment](../infra/runtime/demo/README.md) / [Terraform](../infra/terraform/demo/README.md) — operational procedures and infrastructure layout
