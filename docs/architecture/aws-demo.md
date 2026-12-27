# Demo AWS Architecture

<!-- markdownlint-disable MD013 MD060 -->

This document describes the Demo environment as it runs today (2026-12-08): the AWS resources, the runtime automation, the operations record and the cost model. The Terraform under [`infra/terraform/demo`](../../infra/terraform/demo/README.md) and the Step Functions definitions in `infra/terraform/demo/state-machines/` are the source of truth; this document explains them. Sections marked *history* record earlier designs and measurements; they are kept as a record and are not the current configuration.

The target architecture for a real production service is a separate document, [Production AWS Architecture](aws-production.md). Nothing in it exists. The original cost decision is [ADR-001](../adr/ADR-001-cost-optimized-demo-aws.md).

## Contents

- [Status](#status)
- [Architecture](#architecture)
- [Request and network boundaries](#request-and-network-boundaries)
- [Compute](#compute)
- [Runtime automation](#runtime-automation)
- [Data and storage](#data-and-storage)
- [Delivery](#delivery)
- [Configuration and secrets](#configuration-and-secrets)
- [Observability and alerts](#observability-and-alerts)
- [Cost](#cost)
- [Operations record](#operations-record)
- [Future work and design gates](#future-work-and-design-gates)

## Status

| Area | State |
|---|---|
| Edge, network, custom domains | Applied. Custom domains on the three CloudFront distributions since 2026-12-07 |
| ECS on EC2 Spot with the On-Demand cold standby | Applied |
| Runtime automation (five workflows) | Applied. Scheduled production runs since 2026-12-07 |
| Fixes for the five failed executions of 2026-12-08 (PR #115) | Applied at 18:08 JST on 2026-12-08 (0 added, 3 changed, 0 destroyed). The convergence plan at 19:39 reported `No changes` |
| Spot runtime bundle with the per-viewer Nginx limits (#121) | Applied on 2026-12-22 at 09:09 JST (0 added, 5 changed, 0 destroyed; state serial 77, production launch template version 7, measurement version 2). The convergence plan at 14:09 reported `No changes`. Spot hosts launched from version 7 bootstrap successfully, and the scheduled ready-check of 2026-12-23 at 08:00 succeeded. At 11:10 that day the public URL, served by a Spot host, returned `200` and `429` as designed; the limit of 20 requests in progress is confirmed by local tests only. The On-Demand host has the limits since 2026-12-25, confirmed on the host after a restart at 17:21; the public URL has not been checked during a failover (#187) |
| Holder-loss record before `failover-prep` (#203, P3-c6) | Applied on 2026-12-22 at 15:41 JST (0 added, 1 changed, 0 destroyed; state serial 78). The convergence plan at 15:42 reported `No changes`. On the first interruption after it (16:05) `RecordHolderLoss` succeeded before the mode change and kept the time `origin-guard` had already recorded; `od-standby` making the first record has not happened in production yet |
| A holder whose refresh failed twice read by `origin-guard` as leaving, not as recovered (#204, P3-c7) | Applied on 2026-12-22 at 20:11 JST (0 added, 1 changed, 0 destroyed; state serial 79). The convergence plan at 20:12 reported `No changes`. A real guard-health prepare has not been confirmed in production |
| A refresh and an operator's prepare on a healthy Spot host (#208, P3-c9) | Applied on 2026-12-23 at 08:40 JST (0 added, 1 changed, 0 destroyed; state serial 80). The convergence plan at 08:42 reported `No changes`. In the refresh at 10:32 the two changed states succeeded with the check that accepts `spot-active` only. A refresh refused by that check and an operator's prepare have not been confirmed in production |
| Failure counts, a duplicate prepare, a database upgrade and the stops of the On-Demand host (#205, #214, #213, #220, #222, P3-c8) | Applied on 2026-12-23 at 13:40 JST (0 added, 2 changed, 0 destroyed; state serial 81). The convergence plan at 13:42 reported `No changes`. The changed paths have not been confirmed in production |
| First release that changes only the API image (Backend changes up to #193, migrations V14–V18) | Applied on 2026-12-24 at 22:47 JST (2 added / 2 changed / 2 destroyed; state serial 82). The convergence plan at 22:55 reported `No changes`. V14–V18 ran in the day-open of 2026-12-25, the On-Demand host took the same image at 08:20, and the refresh-only settle ended `No changes` at 09:48 (state serial 83). Cognito and PAY.JP stayed off |
| Automatic release of the API image (#235) | Applied on 2026-12-25; the apply finished at 11:04:23 JST (7 added / 2 changed / 0 destroyed; state serial 85). The convergence plan at 11:04 reported `No changes`. Six releases have gone through it on 2026-12-25 (69 to 102 seconds each); the automatic return after a failed one has not been needed |
| Carts in DynamoDB and order receipts in S3 (#230, #229) | The table, the bucket and the API's own role: the apply finished on 2026-12-25 at 13:38:56 JST (10 added / 2 changed / 1 destroyed, the replaced task definition); state serial 89 after the refresh-only apply, `No changes`. Both features are on: receipts in service since 19:45 JST that day (state serial 92), carts since 20:16 (serial 93), each applied 1 / 0 / 1 with `No changes` after it. That a cart outlives the night stop and a switch to the On-Demand host has not been confirmed in production ([Demo Terraform README](../../infra/terraform/demo/README.md#carts-and-receipts-on-aws-230-229)) |
| PAY.JP test mode (#163) | On since 2026-12-25: `parameters` applied at 18:05 JST (2 added / 3 changed / 0 destroyed; state serial 90), `on` at 18:49 (1 / 0 / 1; serial 91), `No changes` after each, in service at 18:56. Three payments, one refund and one cancellation were made on the Demo the same day; what was not tried is in [the activation design](../payjp-demo-activation.md) |
| A Spot host that ends without a warning (#252) | Applied on 2026-12-26 at 02:40 JST (0 added, 1 changed, 0 destroyed; state serial 94), `No changes` after it. The new branch of `origin-guard` has not run in production |
| The image check of a Spot host that replaced another one after a release (#253) | Applied on 2026-12-26 at 03:05 JST (0 added, 5 changed, 0 destroyed; state serial 95), `No changes` after it. Both readiness documents are at version 3, which has not run in production |
| Amazon Cognito authentication | In progress: the IAM permissions Terraform needs were applied on 2026-12-10. No Cognito resource exists; the application code is deployed since 2026-12-25 with every flag off, and the API still uses its own JWT. The Demo definition is kept outside the root (`infra/terraform/demo/deferred/`) until right before the user pool is created |

## Architecture

![System architecture (Demo environment)](../diagrams/architecture.en.svg)

Solid lines are the normal request path, the dashed orange lines the failover path and the dotted line the control by the runtime automation. The diagram is generated by [`docs/diagrams/build_diagrams.py`](../diagrams/build_diagrams.py) with the official AWS icons ([source](../diagrams/icons/SOURCE.md)).

- Region: Asia Pacific (Tokyo), `ap-northeast-1`. Single AZ; scheduled downtime is accepted.
- The API serves weekdays 08:00–22:00 JST. The Store and Admin frontends are static and always reachable, but they cannot load data while the API is stopped.
- A request reaches CloudFront, which serves the Store and Admin from private S3 buckets and forwards API requests to the Elastic IP of the host that currently serves the API. Normally that is the ECS on EC2 Spot host; the stopped On-Demand host takes over only when Spot cannot serve.

| Component | Current configuration |
|---|---|
| CloudFront | Three distributions (Store, Admin, API), `PriceClass_200`, geo restriction allowing `JP` and `KR`, custom domains with ACM certificates in us-east-1 (DNS validation). The API distribution forwards only the headers the API needs and adds `X-Origin-Verify` |
| Route 53 | `demo`, `admin` and `api.yoonec.dev` are alias records to the distributions. `origin-demo.yoonec.dev` is an `A` record (TTL 60) to the origin Elastic IP |
| Elastic IP | The fixed origin address. The automation moves it between hosts; DNS and CloudFront never change for a failover |
| ECS on EC2 Spot | Auto Scaling group of `t3a.medium` or `t3.medium` Spot hosts, 0–2 instances, 30 GiB gp3. One ECS service (`DAEMON`, EC2 launch type, `host` network mode) runs the Spring Boot API and the Valkey sidecar in one task. Nginx on the host terminates TLS and checks `X-Origin-Verify` |
| On-Demand EC2 | One `t3a.medium` host, 20 GiB gp3, normally stopped. Runs the same API image with Docker (Nginx, API and Valkey containers). Only the `od-standby` workflow starts it |
| RDS | MariaDB 10.11, `db.t4g.micro`, Single-AZ, gp3 20 GiB, private subnets, encrypted, public access disabled. The API connects with `sslMode=verify-full` |
| S3 | Private buckets for the Store and Admin (OAC), and a versioned private bucket for the origin TLS state (Let's Encrypt certificate and ACME account) |
| ECR | API images tagged with the full Git SHA, `IMMUTABLE`, lifecycle keeping 30 tagged images |
| Systems Manager | Parameter Store for runtime settings, SecureString secrets and the release state; Run Command for host readiness checks |
| Step Functions, DynamoDB, EventBridge, SNS | The runtime automation ([below](#runtime-automation)) |
| CloudWatch | Logs (7-day retention), alarms, the ECS and EC2 metrics the workflows read |

## Request and network boundaries

### CloudFront geo restriction

The CloudFront country allowlist is `JP` and `KR`. Geo restriction has no extra charge. It reduces the attack surface and accidental traffic; it is not a security boundary and not authentication or authorization. A VPN or proxy bypasses it, and it replaces neither API authentication and authorization nor rate limiting.

Source: [CloudFront geographic restrictions](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/DownloadDistValuesEnableGeoRestriction.html)

### Preventing origin bypass

Every origin host applies **both** controls:

1. The host security group allows `443/tcp` only from the AWS-managed `com.amazonaws.global.cloudfront.origin-facing` prefix list. `0.0.0.0/0 → 443` and `::/0 → 443` are not allowed.
2. The API distribution overwrites and sends `X-Origin-Verify: <high-entropy-secret>`. Nginx returns `403` without proxying to Spring Boot when the header is missing or wrong.
3. The origin protocol policy is HTTPS only; Nginx terminates TLS on `443/tcp` with a publicly trusted certificate for `origin-demo.yoonec.dev`.

With the prefix list alone, any CloudFront distribution could reach the origin; with the header alone, the origin could be scanned directly. Together they limit both the network source and the distribution. The secret is a SecureString in Parameter Store, never logged, and rotated periodically or on suspected exposure. A direct request to the Elastic IP is dropped by the security group.

The CloudFront managed prefix list counts as 55 rules against the security group quota, so the origin security group keeps only the `443` prefix-list rule and the minimum egress.

Sources: [AWS-managed prefix lists](https://docs.aws.amazon.com/vpc/latest/userguide/working-with-aws-managed-prefix-lists.html), [CloudFront custom origin headers](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/add-origin-custom-headers.html)

### Domains and TLS

- **Viewer side.** The three distributions use `demo.yoonec.dev`, `admin.yoonec.dev` and `api.yoonec.dev` with ACM certificates (us-east-1, DNS validation), applied on 2026-12-07. The default `*.cloudfront.net` domains stay valid; the frontends call the API and the runtime end-to-end checks use them.
- **Origin side.** `origin-demo.yoonec.dev` resolves to the origin Elastic IP (no `AAAA`). Terraform looks the public hosted zone up by name and requires an exact match with a hosted zone ID given as a runtime input; the ID is kept out of code, outputs, logs and pull requests.
- **Origin certificate.** Let's Encrypt with the DNS-01 challenge. A separate least-privilege policy of the instance role allows only the TXT `UPSERT` / `DELETE` of `_acme-challenge.origin-demo.yoonec.dev`, zone discovery and change polling. Because Spot hosts are replaced, the certificate and the ACME account are stored in a versioned private S3 bucket and restored at boot; issuing a new certificate at every boot would hit the duplicate-certificate rate limit.
- Self-signed certificates and an HTTP downgrade between CloudFront and the origin are not allowed.

Sources: [CloudFront custom-origin settings](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/DownloadDistValuesOrigin.html), [origin certificate requirements](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/cnames-and-https-requirements.html), [Certbot Route53 plugin](https://certbot-dns-route53.readthedocs.io/en/stable/), [Route 53 record-level IAM conditions](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/specifying-conditions-route53.html)

### No NAT Gateway and no ALB

The hosts sit in a public subnet with the Elastic IP, which removes the NAT Gateway; RDS stays in private subnets with public access disabled. A public subnet does not mean an open server:

- No SSH `22/tcp` from the internet; operator access is SSM Session Manager only.
- IMDSv2 required with a minimal hop limit. On the ECS host, processes other than root cannot reach IMDS, so a container on the host network cannot read the instance role credentials.
- What the API itself calls on AWS, the cart table and the receipt bucket, is allowed by a role of its own with only those actions (#230). On Spot it is the ECS task role. On the On-Demand host root assumes it and hands the container one-hour credentials in a read-only file, so neither host opens IMDS to a container and no static key exists.
- `443/tcp` only from the CloudFront origin-facing prefix list.
- The Spring Boot port and Valkey `6379/tcp` are not published on the Elastic IP. On the ECS host Valkey binds to 127.0.0.1; on the On-Demand host it is on a private Docker network.
- RDS `3306/tcp` allows only the application security groups as the source, never a CIDR.

Without an ALB there is no fixed hourly charge and no multi-AZ target to run, but there is also no managed health routing, connection draining or target failover. The runtime automation provides a slower, scheduled form of failover by moving the Elastic IP. CloudFront VPC origins could reach a private host, but a private host would then need a NAT Gateway or several VPC endpoints for ECR, SSM, patches and CloudWatch, a fixed cost the Demo budget does not allow.

Source: [CloudFront VPC origins](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-vpc-origins.html)

### Minimum L7 controls without paid WAF

The Demo does not use paid AWS WAF or Shield Advanced. The minimum contract:

- CloudFront is in front of all viewer traffic with viewer HTTPS enforced. Shield Standard, included in every account, protects the network and transport layers; it is not a substitute for WAF or authentication.
- The API distribution uses the AWS-managed `CachingDisabled` policy, so no API response enters a shared cache. The frontend distributions cache only with the bounded TTLs [below](#s3-static-hosting).
- Nginx accepts TLS 1.2 and 1.3 only, hides its version (`server_tokens off`), keeps the default 1 MiB request body limit, uses `proxy_connect_timeout 5s` and `proxy_read_timeout 60s`, and removes `X-Origin-Verify` before it proxies to the API.

Per-viewer limits in Nginx (#121), in `configure-origin.sh`. Spot hosts get them from the runtime bundle applied on 2026-12-22: every Spot host launched from launch template version 7. The On-Demand host keeps its Nginx configuration on disk, brings it to the approved Spot bundle at every boot, and keeps the previous one when it cannot ([runtime README](../../infra/runtime/demo/README.md), #187). The apply of that finished on 2026-12-25 at 11:34:29 JST (2 added, 5 changed, 0 destroyed; state serial 86), the host installation followed at 17:15, and the limits were confirmed there after a restart at 17:21; the public URL has not been checked during a failover. On 2026-12-23 at 11:10 the public URL, served by a Spot host, returned `200` and `429` as designed; the limit of 20 requests in progress is confirmed by local tests only.

- **Trust boundary.** Only CloudFront reaches the origin (the security group allows its origin-facing prefix list), and a request without the origin token gets 403 in the server rewrite phase, before any limit runs. CloudFront appends the address it saw as the last `X-Forwarded-For` entry, so that entry is the key; a viewer can add entries before it but cannot replace it. A request without the header, such as the host's own smoke checks, has an empty key and is not counted.
- **Limits.** Every API path: 10 requests per second per viewer with a burst of 40, and 20 requests in progress per viewer. Password sign-in and sign-up (`/api/public/auth/login`, `/api/public/auth/signup`) also take a shared 10 per minute with a burst of 5. Nginx matches these paths after it decodes and normalizes the URI, so `//login` or `%6Cogin` takes the same limit; spellings it does not match (a trailing slash, other letter case, `;` parameters, an encoded slash) are refused by the API with 400, 401 or 404. A refused request gets `429` with the API error shape (`TOO_MANY_REQUESTS` with the API's own message, no path) and `Retry-After: 10`; each refusal is logged at `warn` in the Nginx error log.
- **Checkout, payment, webhooks and Cognito** take the general limit, with no separate rule. Checkout is authenticated and idempotent, and the API has its own per-customer and per-order limits on payment calls ([ADR-004](../adr/ADR-004-payjp-v2-payment-provider.md) B7). PAY.JP retries a refused webhook (`/api/webhooks/payjp`) three times at 3-minute intervals, and the automatic reconciliation reads each open payment from PAY.JP whether or not a webhook arrived (B5). Cognito's sign-in and sign-up are served by Cognito, not by this origin; the API's Cognito account endpoints (`/api/user/auth/registration`, `/api/user/auth/email-sync`) need a Cognito token.
- **Limits of this control.** It counts per address, so viewers behind one address (carrier NAT) share it, and an attacker with many addresses is not stopped. It is not an account lockout. Without WAF, the defense against bots, cache busting and sophisticated L7 abuse is limited; that risk is accepted for the Demo.

Sources: [AWS Shield Standard](https://aws.amazon.com/shield/features/), [CloudFront caching](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/ConfiguringCaching.html)

## Compute

### ECS on EC2 Spot (active)

- An Auto Scaling group of `t3a.medium` or `t3.medium` Spot hosts, minimum 0 and maximum 2. The workflows own the desired capacity: day-open sets 1, day-close sets 0. `capacity_rebalance` is off, so a rebalance recommendation alone does not launch a replacement.
- One ECS service with the `DAEMON` strategy places one task per host. The task runs the Spring Boot API and Valkey on the host network; Valkey binds to 127.0.0.1 only.
- Nginx on the host terminates TLS with the restored origin certificate and checks `X-Origin-Verify`.
- The task definition names the API image by its full Git SHA. The `api-release` workflow registers it from the template that Terraform keeps, so a release changes no Terraform source.

### On-Demand cold standby

- One `t3a.medium` On-Demand host that is normally stopped. A stopped instance is not billed for compute; its 20 GiB EBS volume is.
- Only `od-standby` starts it (the earlier weekday start schedule is disabled). The host runs Nginx, the API and Valkey with Docker, from the image SHA the release state names.
- Before the Elastic IP moves to it, the workflow proves its readiness end to end: the instance, the image SHA and TLS, through Run Command and an HTTPS check.

### Instance type and CPU credits (history)

The production Docker CI builds `linux/amd64` only, so the hosts are x86_64.

| Candidate | Architecture | vCPU / memory | Tokyo On-Demand (2026-08) | Decision |
|---|---|---:|---:|---|
| `t3a.medium` | x86_64, AMD EPYC | 2 / 4 GiB | $0.0490/h | Selected |
| `t3.medium` | x86_64, Intel | 2 / 4 GiB | $0.0544/h | About 10% more; rejected |

`t3a.medium` was the cheapest x86_64 candidate with the same vCPU and memory, and it runs the amd64 image without a rebuild. Both the Spot and the On-Demand launch settings use the `standard` CPU credit mode for predictable cost; `unlimited` would need a new cost review. ARM64 / Graviton remains a future optimization that needs a multi-platform build, an arm64 manifest, image architecture checks in CI and an ARM64 smoke test first.

Sources: [EC2 T3/T3a instances](https://aws.amazon.com/ec2/instance-types/t3/), [burstable performance instances](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/burstable-performance-instances-how-to.html), [EC2 instance state and billing](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-lifecycle.html)

## Runtime automation

![Weekday automation and failover](../diagrams/operations.en.svg)

### Schedules

All times are JST (`Asia/Tokyo`). The workflow schedules are in `infra/terraform/demo/runtime_orchestration.tf`; the backstops are in `scheduler.tf` and `compute_spot.tf`.

| Schedule | Expression | Target |
|---|---|---|
| day-open | `cron(15 7 ? * MON-FRI *)` | Step Functions `day-open` |
| ready-check | `cron(0 8 ? * MON-FRI *)` | Step Functions `ready-check` |
| origin-guard tick | `cron(0/30 8-21 ? * MON-FRI *)` (08:00–21:30) | Step Functions `origin-guard` |
| day-close | `cron(0 22 ? * MON-FRI *)` | Step Functions `day-close` |
| RDS stop | `cron(30 22 ? * MON-FRI *)` | `StopDBInstance` (EventBridge Scheduler) |
| On-Demand stop backstop | `cron(15 0-6,22-23 * * ? *)`, every day | `StopInstances` (EventBridge Scheduler) |
| Spot backstop | `15 0-6,22-23 * * *`, every day | Auto Scaling scheduled action, desired 0 |

The earlier weekday RDS start (09:50) and EC2 start (10:00) schedules still exist but are `DISABLED`: day-open starts RDS, and only `od-standby` starts the On-Demand host.

EventBridge rules also start `origin-guard` on a Spot interruption warning, a rebalance recommendation, an Auto Scaling or ECS task change and an On-Demand host state change.

### Workflows

| Workflow | Started by | What it does |
|---|---|---|
| day-open | 07:15 schedule | Starts RDS and scales Spot to 1. When Spot is not ready in time, starts the On-Demand host through `od-standby` |
| ready-check | 08:00 schedule | Checks the origin and the readiness at opening time |
| origin-guard | 30-minute ticks and EventBridge signals | Reconciles the origin with the observed hosts; starts a failover or a failback when needed |
| od-standby | day-open and origin-guard | Starts the On-Demand host, verifies it end to end, then moves the Elastic IP (failover). One hour after the On-Demand host became active, with one healthy Spot host, moves the Elastic IP back and stops the On-Demand host (failback, at most twice a day) |
| day-close | 22:00 schedule | Scales ECS to 0, stops the On-Demand host and parks the Elastic IP. The 22:30 schedule stops RDS |

### Control table

A DynamoDB table holds the only runtime state:

- **`mode`** — the scope (production or rehearsal) and the state: `off`, `spot-active`, `failover-prep`, `od-active`, `failback`, `day-close` or `degraded`. A production run needs an arming record with an approval reference.
- **`lock#runtime`** — the lease of the running workflow: owner, token and expiry. Right before each change to the runtime, a conditional write (`Fence*`) checks the token, so an execution that lost its lease cannot change anything.
- **`ready#<instance>`** — the readiness proof of a host: instance, image SHA, task definition and expiry. Failover and failback go only to a host with a valid proof.
- **`day#<date>`** — the per-day limits, such as the number of starts and failbacks.

### Failover and failback

1. **Spot active.** The Spot host holds the Elastic IP; `mode` is `spot-active`.
2. **Failover preparation.** An interruption warning or a failed check starts `od-standby`, which starts the On-Demand host and proves its readiness (`failover-prep`).
3. **On-Demand active.** Once verified, the Elastic IP moves to the On-Demand host (`od-active`).
4. **Failback.** One hour later, if one Spot host is healthy, the workflow verifies it, moves the Elastic IP back and stops the On-Demand host (`failback`, then `spot-active`). If the Spot end-to-end check fails, it returns to the On-Demand host.

#### Measuring a failover

After an interruption, two times are measured from records that already exist. All reads are read-only and use the plan role.

| Time | Record |
|---|---|
| Interruption warning (seconds) | `event.time` in the input of the `od-standby` execution |
| API task of the old Spot host stopped | "has stopped 1 running tasks" in the events of the ECS service |
| Start, readiness and promotion of the On-Demand host | `StartOd`, `OdReadinessRead` and `PromoteOd` in the history of `od-standby` |
| Elastic IP associated | the end of `Associate` in the history of the `origin-guard` execution that `PromoteOd` started |
| Old Spot host ended (seconds) | `StateTransitionReason` of the instance |

- **API absence** = Elastic IP associated − API task stopped.
- **Elastic IP without an association** = Elastic IP associated − old Spot host ended. A negative result means that the address moved from a host that was still running, and none was seen without an association. This is not a continuous observation, so the moment of the move itself is unknown. If the end of the old host is missing, the `describeAddresses` reads before the move give a range; if there is none either, the value is recorded as not determined.
- Read within about one hour: after that, EC2 no longer returns the ended instance. Read the histories with their execution data, because the inputs and the results are part of it.
- The differences compare the clocks of several AWS services. They are not the outage a user sees, which needs an external probe.
- Record each failover in the [operations record](#operations-record). The failovers so far are in [the table of every interruption](#every-spot-interruption-2026-12-08-to-2026-12-23).

### Fail-closed behavior

- When the input, the arming or the snapshot taken before a change is not what the workflow expects, it ends `Failed` without writing anything.
- A failure in the middle stops the workflow instead of guessing, and SNS sends an alert.
- Events that are not failures do not fail a workflow: a normal state change of a Spot host, an ECS task or the On-Demand host, or a Spot notice during the day-close scale-in, ends the workflow without a lease, a write or an alert.
- During a failback, no other workflow touches the On-Demand host until the parent's write deadline (`failbackUntil`), because the parent either stops it or returns to it.
- An On-Demand host that a prepare is starting is not a recovery target until the readiness of this start is proven or the prepare's write window ends.

### Night backstops

So that a failed workflow cannot leave hosts running all night, two backstops run every hour from 22:15 to 06:15, every day, independent of Step Functions and DynamoDB: an Auto Scaling scheduled action sets the Spot group to 0, and an EventBridge Scheduler schedule stops the On-Demand host.

## Data and storage

### RDS

- MariaDB 10.11, `db.t4g.micro`, Single-AZ, gp3 20 GiB, public access disabled, encrypted.
- day-open starts it at 07:15; the 22:30 schedule stops it, after day-close. A stopped instance is still billed for storage and backups.
- RDS restarts a database that has been stopped for seven days. The weekday schedule never stops it that long; a long holiday would need a re-stop and a state alert.
- Automated backups stay within the free backup allowance equal to the provisioned storage. Manual snapshots are not kept permanently.

Sources: [Stopping an RDS DB instance temporarily](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_StopInstance.html), [RDS backup storage costs](https://aws.amazon.com/blogs/database/demystifying-amazon-rds-backup-storage-costs/)

### Valkey data policy

- Valkey is reachable only from the API on the same host and is never published.
- The carts are in DynamoDB. Orders in RDS are the business record; the cart is cleared after the order transaction completes, so order correctness never depends on the cart.
- Valkey still runs beside the API as the store to go back to, without persistence. DynamoDB replaced it for the carts rather than a managed cache or EBS persistence: about $0.01 a month at the assumed traffic against $14.60 for the smallest ElastiCache node or $7.37 for the serverless minimum, no charge during the night stop, and no change to the VPC ([ADR-005](../adr/ADR-005-dynamodb-cart.md))

### S3 static hosting

- The Store and Admin each have a private bucket, their own OAC and their own distribution. All four Public Access Block settings are on, ACLs are disabled (`BucketOwnerEnforced`), SSE-S3 and an HTTPS-only bucket policy are used. Each bucket policy allows `s3:GetObject` only to the CloudFront service principal of its distribution.
- The distributions use `PriceClass_200`, the `JP`/`KR` allowlist, IPv6, HTTP-to-HTTPS redirect, GET/HEAD and gzip/Brotli compression.
- A shared CloudFront Function rewrites extensionless GET/HEAD paths to `/index.html` for the single-page apps. It does not rewrite `/api`, `/assets`, paths with a dot or other methods, so a real asset 403/404 is never hidden as an HTML 200. Client-side routes that contain a dot would need a separate review.

| Object | CDN TTL min / default / max | Upload metadata |
|---|---|---|
| HTML, default, SPA shell | `0 / 0 / 60` s | `Cache-Control: no-cache` |
| `/assets/*` (content-hashed) | `0 / 86400 / 31536000` s | `Cache-Control: public,max-age=31536000,immutable` |

Sources: [S3 OAC](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html), [CloudFront Functions URI rewrite](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/example_cloudfront_functions_url_rewrite_single_page_apps_section.html), [cache expiration](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/Expiration.html)

### ECR

- One private repository for the API image, `IMMUTABLE` tags, the full 40-character Git SHA as the only tag, no `latest`.
- The lifecycle policy keeps 30 tagged images, so earlier images stay available for a rollback. Merging without releasing would push the image in service out of those 30, and no server could start from it again. The publish job therefore saves no more images once 20 are newer than the one in service, until someone runs it again to release (25 at most).

## Delivery

### GitHub OIDC roles

No long-lived access key is stored in GitHub. Each role trusts the GitHub OIDC provider with `StringEquals` on `aud = sts.amazonaws.com` and one exact GitHub Environment subject; wildcards are not used. Environment subjects carry no branch, so each Environment's deployment branch policy allows only `main`. Neither has a required reviewer (since 2026-12-25): the merge to `main` is the approval.

- **Frontend deploy role** (`demo-frontend`): only `s3:GetObject` and `s3:PutObject` on the objects of the two frontend buckets. No delete, list, ACL, bucket configuration, CloudFront, IAM, SSM or Terraform state permission.
- **API publish role** (runs of `main`): `ecr:DescribeImages` and the image push actions on the API repository, and read access to the desired image SHA. It releases nothing.
- **API release role** (`demo-backend`): starts the `api-release` workflow and reads its executions. The grants of the earlier publish job stay until two automatic releases have succeeded.
- **Instance and workflow roles**: each limited to its resources by ARN; for example, the hosts can pull only the API repository and read only the application's parameter path.

### Frontend deployment

1. A push to `main` passes the Backend, Frontend and production Docker image checks and, when the API has a change to release, that release has succeeded.
2. A scope check compares the frontend inputs with the last successful `demo-frontend` deployment; without a change, the deployment is skipped.
3. The job builds the Store and Admin and assumes the frontend role for 15 minutes.
4. It uploads a `_releases/<git-sha>/` snapshot with a checksum manifest, then the hashed assets, other files and `index.html` last, and verifies metadata and checksums.

The deploy script rejects source maps, unexpected artifacts and unhashed `/assets/` names. An existing immutable key is reused only when its checksum and metadata match exactly. `sync --delete`, object deletion and CloudFront invalidation are not used; the cache policy makes invalidation unnecessary. The snapshots are reachable under `/_releases/<git-sha>/`; they hold only artifacts that were already served and contain no source maps or credentials.

### Backend image publication and release

- A push to `main` releases the API by itself. `publish-api` compares the commit with the image in service (the desired image SHA), stores a new image in ECR and changes nothing else. Without a change in the API nothing is released. `deploy-api` rejects a run whose commit is no longer the head of `main`, starts the Step Functions workflow `api-release` and waits for its result.
- `api-release` replaces the task, checks it, and goes back to the previous image by itself when the new one is not healthy. It works in the service hours only and never starts EC2 or RDS; a push outside of them changes nothing (`NOT_NOW`), and `release-retry.yml` runs the failed job of the newest commit of `main` again in the next service hours. It repeats no other failure. One release changes the image or the settings, never both: while Terraform settings are not in service yet, a new image is refused (`SETTINGS_PENDING`) until `Run workflow` with `settings` has released them. The API is expected to be unavailable for about 1 to 2 minutes during a replacement (an estimate, not measured).
- The publish script re-checks the image it pushes (non-root `10001:10001`, the expected entrypoint, one exposed port, one JAR, the RDS CA bundle, no secret in the environment or history) before using the ECR credentials.
- **Migrations.** Flyway applies migrations at startup, so an image rollback cannot undo a schema change. A new migration is judged statement by statement: one that only adds, and cannot fail on existing rows, is released automatically; anything else, also a statement the check cannot read, waits for a person, who confirms the versions with `Run workflow`. In both cases the API in service has to work on the new schema: its own integration tests run with the new migrations, and it is started again after them on a database with data. A pull request shows the verdict and cannot be merged when that check fails. It also fails when a migration file of `main` is changed, renamed or deleted: Flyway compares the checksum of every applied file at startup, comments included. Before a release with a migration, `api-release` requires a recent restore point of the database.
- **Release state.** The desired image SHA is the image in service; `api-release` writes it after its checks, and CI only reads it. The last known good SHA and the pending migration SHA belong to the earlier manual release and are removed later.
- **By hand.** `Run workflow` on `main` releases a reviewed migration (`migration`), the image in service with changed settings (`settings`), or an earlier image (`rollback`), through the same workflow. A person starts these.

#### Phase 5F-1 and 5F-2a records (history)

- **5F-1** added the publish job and the three release state parameters with **5 add / 0 change / 0 destroy**; the state was seeded with `799fddbfa5ed7f663182347f6291163fc4f57983` and pending `none`. Deployment to EC2 was out of scope.
- **5F-2a** moved five non-secret runtime values into `/ec-portfolio/demo/runtime/` parameters, extended the migration guard to Flyway settings in `application.properties` and `build.gradle.kts`, and raised the ECR tagged-image retention from 10 to 30. The planned contract was 5 add / 1 change / 0 destroy; because the provider replaces `aws_ecr_lifecycle_policy` when its policy changes, the result was **6 added, 0 changed, 1 destroyed**, and the convergence plan reported `No changes`. Only the lifecycle policy resource was replaced; the repository and every image were unchanged.

Sources: [GitHub OIDC for AWS](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws), [IAM OIDC identity providers](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_create_oidc.html)

## Configuration and secrets

- Parameter Store Standard tier: `String` for non-secret settings, `SecureString` for the database credentials, the JWT secret and the origin verification secret, with the AWS-managed KMS key (no customer-managed key cost).
- Hosts read only the application's parameter path. Images contain no secret; CI checks this.
- Terraform writes the origin verification secret with a write-only argument (`value_wo`), so the value is not kept in saved plans or state.
- Parameter Store has no rotation engine; a production service that needs managed rotation would move to Secrets Manager.

Sources: [Parameter Store](https://docs.aws.amazon.com/systems-manager/latest/userguide/systems-manager-parameter-store.html), [Systems Manager pricing](https://aws.amazon.com/systems-manager/pricing/)

## Observability and alerts

- CloudWatch Logs retention is 7 days; `Never expire` is not used. Request and response bodies, JWTs, `Authorization` headers, passwords and secret values are never logged.
- No Container Insights, high-resolution custom metrics or always-on VPC Flow Logs.
- A failed workflow execution alerts through SNS, and a CloudWatch alarm watches the EventBridge Scheduler `InvocationDroppedCount`.
- A Spot shortage mails only its milestones: its first failure, the pause and the resume of the launches, and any failure that is not for lack of capacity. Until 2026-12-25 every failed launch sent one. Applied that day at 10:33 JST; no shortage has occurred since ([#184](https://github.com/nagi4757/ec-portfolio/issues/184)).
- An AWS Budget watches the whole account with a monthly limit of **30.30 USD**, tax included, credits and refunds excluded. It alerts; it does not stop spending.

| Threshold | Meaning | Response |
|---:|---|---|
| Actual > 70% (21.21 USD) | Warning | Check the increase per service in Cost Explorer |
| Actual > 90% (27.27 USD) | Critical | Check the schedules and log ingestion at once |
| Forecast > 90% (27.27 USD) | Early critical | Check the forecast basis and any runtime extension |
| Actual > 100% (30.30 USD) | Strong alert | Treat as a budget breach; stop or isolate the cost source after the owner confirms |

Sources: [CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/), [AWS Budgets pricing](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/)

## Cost

No actual bill for the current architecture has been reviewed yet; every figure below is an estimate from list prices and the configuration, unless it says *measured*.

### Why Spot with a cold standby

- Spot `t3a.medium` costs about $0.0211/h against $0.0490/h On-Demand in Tokyo (the prices used in the design).
- A stopped On-Demand host costs only its EBS volume (20 GiB, about $1.92/month), and it removes the need to keep a second host running for availability.
- The trade-off is a short origin gap while the Elastic IP moves (see the [operations record](#operations-record)) and the work of the automation itself.

### Current estimate

The design estimate (Phase 6C-5c P3), assuming 6 hours of On-Demand failover a month, in USD per month:

| Item | Before (On-Demand 10:00–17:00) | Current design | Basis |
|---|---:|---:|---|
| On-Demand compute | 7.55 (154 h) | 0.29 (6 h) + 0.05 release checks | failover hours are an assumption |
| On-Demand EBS 20 GiB | 1.92 | 1.92 | billed while stopped |
| Spot compute | 0 | 6.80 (322.3 h, 07:23–22:02 × 22 days) | |
| Spot EBS 30 GiB (prorated) | 0 | 1.27 | |
| Host public IPv4 during boot and preparation | 0 | 0.01 | |
| RDS compute | 4.19 (161 h) | 8.72 (335.5 h, 07:15–22:30) | |
| Orchestration (Step Functions, DynamoDB, Scheduler, EventBridge, SNS, SSM) | ~0 | 0.50 | assumed about 23k transitions a month, free tier not counted |
| CloudWatch Logs increase | 0 | 0.38 | |
| Fixed items and contingency (EIP 3.65, RDS storage 2.76, other 2.92, Phase 5A 0.8155, contingency 2.00) | 12.15 | 12.15 | |
| **Pre-tax total** | **25.81** | **32.09** | |
| **Tax included (JCT 10%)** | **28.39** | **35.30** | |

**Step Functions, measured.** From 2026-12-01 to 2026-12-08 12:40 JST there were 136 executions and 5,575 state transitions. One 30-minute origin-guard tick uses about 72 transitions (origin-guard about 34, its `od-standby` health child about 38), so a weekday uses about 2,770. December is projected at about 55,000 transitions; after the 4,000 free transitions that is about $1.27 at $0.000025 per transition, instead of the 0.50 assumed. The usage is the normal design behaviour, and the architecture is not changed for this cost alone.

**Updated estimate.** With the measured Step Functions cost, the pre-tax total is about 32.87 USD and the tax-included total about **36 USD a month**. Without the 2.00 contingency, the spend the Budget sees is about 34 USD, so the 30.30 USD Budget is expected to alert every month. A month with 28 hours of failover adds about 1.5 USD.

### Earlier cost models (history)

The models below were made for the earlier single On-Demand EC2 design (EC2 10:00–17:00, RDS 09:50–17:10 on weekdays, target ¥3,500–¥4,500, ceiling ¥5,000). They are kept as a record.

#### Monthly cost estimate

Assumptions: price snapshot 2026-08-28; Tokyo, Linux On-Demand, Single-AZ; EC2 22 weekdays × 7 h = 154 h, RDS 161 h 20 m; USD 1 = JPY 160 (stress 165); JCT 10% on tax-exclusive prices; no free tier or credits; the `yoonec.dev` registration ($17/year) tracked separately.

| Cost item | Usage / rate | USD/month |
|---|---:|---:|
| EC2 compute | `t3a.medium` standard, $0.0490/h × 154 h | $7.55 |
| EBS | gp3 20 GiB × $0.096/GiB-month | $1.92 |
| Public IPv4 | 1 EIP × $0.005/h × 730 h | $3.65 |
| RDS compute | `db.t4g.micro`, $0.026/h × 161 h 20 m | $4.19 |
| RDS storage | gp3 20 GiB × $0.138/GiB-month | $2.76 |
| CloudFront | low-traffic allowance | $1.00 |
| S3 | 5 GB and low requests | $0.14 |
| ECR | 1 GB | $0.10 |
| SQS | 100k requests | $0.04 |
| SES | 500 recipients | $0.08 |
| CloudWatch | 0.5 GB logs | $1.00 |
| Route 53 | 1 hosted zone and low queries | $0.54 |
| SSM Parameter Store | Standard tier | $0.01 |
| EventBridge Scheduler | four weekday schedules | $0.01 |
| AWS Budgets | monitoring budget | $0.00 |
| **Base pre-tax** | | **$22.99** |
| **Variable contingency** | | **$2.00** |
| **Pre-tax subtotal** | | **$24.99** |

| Scenario | USD subtotal | FX | JPY pre-tax | JCT 10% | Invoice | Buffer to ¥5,000 |
|---|---:|---:|---:|---:|---:|---:|
| Normal | $24.9907 | ¥160 | ¥3,998.51 | ¥399.85 | **¥4,398.36** | ¥601.64 |
| FX stress | $24.9907 | ¥165 | ¥4,123.46 | ¥412.35 | **¥4,535.81** | ¥464.19 |

Running the same EC2 and RDS 24/7 would have cost about ¥11,968 a month, so the ceiling depended on the schedule. The Budget's `include_tax = true` compares tax-inclusive costs, so 30.30 USD × ¥165 ≈ ¥4,999.50 without adding JCT again.

#### Phase 5A static hosting cost increment

For the Store and Admin together (checked 2026-09-04), paid rates on all usage, no free allowance:

| Item | Assumption | USD/month pre-tax |
|---|---|---:|
| S3 Standard storage | 1 GB × $0.025 | $0.0250 |
| S3 PUT/COPY/POST/LIST | 5,000 × $0.0047/1,000 | $0.0235 |
| S3 GET and other | 100,000 × $0.00037/1,000 | $0.0370 |
| CloudFront data out | 5 GB × $0.120 (KR rate) | $0.6000 |
| CloudFront HTTPS requests | 100,000 × $0.012/10,000 | $0.1200 |
| CloudFront Function | up to 100,000 × $0.10/million | $0.0100 |
| **Increment** | | **$0.8155** |

Base $22.9907 + $0.8155 + contingency $2.00 = $25.8062 pre-tax: ¥4,541.89 at ¥160 and ¥4,683.83 at ¥165, under the ¥5,000 ceiling.

Sources: [AWS Tokyo S3 price catalog](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonS3/current/ap-northeast-1/index.json), [CloudFront pricing](https://aws.amazon.com/cloudfront/pricing/pay-as-you-go/), [AWS Tax Help: Japan](https://aws.amazon.com/tax-help/japan/)

#### Phase 5E deployment cost impact

The OIDC provider and roles have no monthly charge, the deployment creates no invalidation, and the release snapshots stay inside the Phase 5A storage and request allowances. Standard GitHub-hosted runners for a public repository have no runner charge.

## Operations record

### 2026-12-07, first production day

- **07:15 day-open failed safely.** All four schedule inputs had the time placeholder escaped by `jsonencode`; the workflows' input validation rejected them and changed nothing. The fix was applied the same day.
- **Automatic failover.** A start at a time when Spot could not be waited for made `od-standby` start the On-Demand host and make it the origin; the API answered HTTP 200. The Spot-to-On-Demand switch had already been confirmed in rehearsals.
- **Automatic failback.** From the 11:00 origin-guard tick, one hour after the On-Demand host became active, the runtime returned to Spot without a manual step: `mode` `spot-active`, the Elastic IP on the Spot host, the On-Demand host stopped, ECS task 1/1, API HTTP 200 and the runtime lock released. The parent workflow that started the failback ended `FAILED` because its child's stop took the lease first, although the state was correct. The fix was applied on 2026-12-08.
- **22:00 day-close** (finished 22:30) and the **22:30 RDS stop** succeeded without a manual step.

### 2026-12-08

- **07:15 day-open** (Spot as the origin, finished 07:55) and the **08:00 ready-check** succeeded without a manual step.
- **First production Spot interruption.**

| Time (JST) | Event |
|---|---|
| 09:55:48 | Rebalance recommendation |
| 10:01:34 | Spot interruption warning |
| 10:01:59 | On-Demand host started |
| 10:04:18 | Elastic IP observed with no association |
| 10:05:10 | Elastic IP associated to the On-Demand host (`od-active`) |
| 10:09:53 | New Spot host launched |
| 11:30–11:34 | Failback to the new Spot host; On-Demand host stopped |

No step was manual. The Elastic IP had no association for at least 52 seconds (observed) and about 1.5 minutes (estimated). The effect on users was not measured. Of the 3 min 36 s from the warning to the association, about 20 s was a lease wait, about 30 s the host boot and SSM, about 92 s the readiness checks and 60 s a stabilization wait.

Five executions around the event ended `FAILED` and alerted:

- One was a defect of the `od-standby` that performed the failover: it read the Elastic IP holder while the address had no association. The end-to-end check of the On-Demand host was therefore not performed by that execution.
- One was a DynamoDB transaction conflict between two workflows started by the same warning.
- One was a health check failure on the host being interrupted.
- Two were unnecessary recoveries during a prepare.

The fixes (PR #115) read an unassociated address as "no holder" at all five readers, retry a transaction conflict up to twice, and end a duplicate prepare, a recovery during a prepare and a health failure right after an interruption notice as successes without writes. They pass 488 ASL replay tests and 1,059 mutants. They were applied at 18:08 JST on 2026-12-08: 0 added, 3 changed, 0 destroyed, and the post-apply checks of the three state machines passed. The convergence plan at 19:39, after the failback below, reported `No changes`. Shortening the time the Elastic IP has no association is not part of them and is left for later.

- **Second production Spot interruption.**

| Time (JST) | Event |
|---|---|
| 18:08:22–18:08:30 | PR #115 applied (three state machine definitions updated) |
| 18:08:29 | Rebalance recommendation |
| 18:08:31 | Spot interruption warning |
| 18:08:36 | On-Demand host started |
| 18:09:58 | On-Demand host readiness confirmed |
| 18:11:05 | Elastic IP associated to the On-Demand host (`od-active`) |
| 18:11:17–18:11:28 | End-to-end check through the On-Demand host |
| 18:17 | New Spot host `InService` and `Healthy` (observed) |
| 19:30:06 | Failback started from the 19:30 origin-guard tick |
| 19:31:40 | Elastic IP associated to the new Spot host (`spot-active` at 19:31:50) |
| 19:32:02–19:32:33 | On-Demand host stopped |
| 19:39 | Convergence plan after the apply: `No changes` |

No step was manual. Every `od-standby` and `origin-guard` execution from 18:00 to the convergence plan ended `SUCCEEDED` (17 and 16); none of the five workflows was running at the end. The API readiness check answered HTTP 200 after the failover (18:17) and after the failback (19:39).

The apply ended at 18:08:30, between the rebalance recommendation and the interruption warning. It changed only three Step Functions definitions and nothing on the EC2 or Auto Scaling side. The overlap in time is recorded as observed; no causal relation was examined.

Four executions entered states that exist only in the #115 definitions: one `od-standby` ended a duplicate prepare, and three `origin-guard` executions ended a recovery during the prepare, all `SUCCEEDED`. At 10:01 the recovery during a prepare had ended `FAILED` twice.

The failover wrote the desired image SHA again with the same value. The convergence plan reported it, with the Elastic IP association and two time attributes, as drift of runtime-owned values; every planned change was no-op.

Not confirmed:

- Which definition the failover execution that started at 18:08:31 ran. The read role cannot read the definition of an execution, and that execution entered no state that exists in only one of the definitions.
- How long the Elastic IP had no association. It was not measured this time.
- The effect on users. It was not measured.
- The other #115 paths (an unassociated Elastic IP read, a transaction conflict retry, a health failure right after an interruption notice) in production.

### 2026-12-09

- **07:15 day-open** (finished 07:55) and the **08:00 ready-check** succeeded without a manual step.
- **Third production Spot interruption.**

| Time (JST) | Event |
|---|---|
| 09:01:18 | Rebalance recommendation (`od-standby` `event-ignored`, no change) |
| 09:19:12 | Spot interruption warning (`event.time`) |
| 09:19:16.8 | The container instance became `DRAINING` and the API task began to stop (stopped at 09:19:19.2) |
| 09:19:20.2 | On-Demand host start requested |
| 09:20:33–09:20:34 | On-Demand host readiness (local) passed |
| 09:20:46–09:21:46 | Stabilization wait (60 s) |
| 09:21:15 | Spot host terminated |
| 09:21:48.6–09:21:49.9 | Elastic IP associated to the On-Demand host (`od-active` at 09:22:00) |
| 09:22:02–09:22:03 | End-to-end check through CloudFront passed |
| 09:23:28 | Replacement Spot launch failed (`There is no Spot capacity available that matches your request.`) and alerted |
| 09:23:35 | Replacement Spot host launched; Spring Boot started at 09:27:56 (72 s) |
| 10:30:06 | Failback started from the 10:30 origin-guard tick |
| 10:31:38.9–10:31:40.6 | Elastic IP reassociated to the new Spot host without a disassociation (`spot-active` at 10:31:50.8) |
| 10:32:07–10:32:08 | End-to-end check through CloudFront passed |
| 10:32:12–10:32:37 | On-Demand host stopped |

No step was manual. Every `origin-guard` and `od-standby` execution of the day up to 12:01 ended `SUCCEEDED` (24 and 22). At 10:38 and 12:01: `mode` `spot-active`, the Elastic IP on the new Spot host, the On-Demand host stopped, ECS service 1/1, RDS available, no maintenance or lock, the desired image SHA equal to the last-known-good one, and API readiness HTTP 200.

Measured from the AWS records:

- From the start of the API task stop to the association: 153.1 s; to the end-to-end pass through CloudFront: 166.2 s.
- From the On-Demand start request to its readiness pass: about 74 s. The readiness recheck interval is 30 s, so the host became ready between 09:19:53 and 09:20:33.
- The Elastic IP had no association for about 35 s (09:21:15–09:21:49.9; the termination time has one-second precision).
- The failback took 94.3 s from its start to the reassociation, 60 s of it the stabilization wait. The On-Demand host served until the reassociation.

Estimated: in the failover the API was absent for about 153 s, from the task stop to the association. The ECS agent on the Spot host drains on an interruption notice (`ECS_ENABLE_SPOT_INSTANCE_DRAINING=true`), and there is no other container instance to take the task. In the failback only the moment of the reassociation is affected. No external HTTP probe was run, so the outage seen by users is not measured.

The failback ran at the 10:30 tick and not at 10:00 because it needs one hour of On-Demand operation (the host started at 09:19:19). At 10:33:57 the new Spot host received a rebalance recommendation; it was ignored by design, and no interruption followed by 12:01. The candidate improvements (the Spot draining, the On-Demand start, the stabilization wait and the readiness recheck interval) are tracked in #124. The stabilization wait is skipped under fixed conditions since 2026-12-16 ([below](#2026-12-21-to-2026-12-23)); the others are not implemented.

Not confirmed:

- The outage seen by users. No external probe was run, and the read role cannot read the CloudFront metrics.
- The Spring start time and the API stop time on the On-Demand host.

- **Fourth production Spot interruption (13:21), recovered with a delay** ([#138](https://github.com/nagi4757/ec-portfolio/issues/138)).

| Time (JST) | Event |
|---|---|
| 13:21:34 | Spot interruption warning; `od-standby` starts the failover |
| 13:21:42 | On-Demand host started (the day's second start) |
| 13:23:04 | On-Demand host readiness passed; the promotion child starts |
| 13:23:56–13:24:18 | Spot host terminated by the group |
| 13:24:10–13:24:11 | Elastic IP association failed once (the address still named the terminating Spot host's network interface); `origin-guard` `FAILED`, mode `degraded` |
| 13:29:58 | `od-standby` reached the end of its promotion wait: `FAILED` |
| 13:30:07 | The 13:30 tick stopped the ready On-Demand host (`degraded` with no Elastic IP holder) |
| 13:30:53 | On-Demand host started again (the day's third start) |
| 13:33:22 | Elastic IP associated to the On-Demand host (`od-active` at 13:33:33) |

Two executions ended `FAILED` and alerted. Recovery completed without a manual step. Three Spot launches between 13:24:01 and 13:24:22 failed for lack of capacity, and the launch at 13:24:32 succeeded; this was independent of the workflow failures.

Measured: the Elastic IP had no association for about 9 minutes (it lost the Spot host between 13:24:06 and 13:24:21 and was associated at 13:33:22). Estimated: the API was absent for about 12 minutes, from the Spot host's drain (assumed at the same point as in the morning) to the association. With three starts used, failback was not selected, and the day ran on the On-Demand host until day-close.

Causes, confirmed from the execution histories: with the AWS SDK integration every EC2 error is named `Ec2.Ec2Exception`, so the catch that should have retried the association did not match. The recovery from `degraded` stopped and restarted an On-Demand host that had already passed its readiness. The fix (a retry limited to the observed error, and adoption of the ready On-Demand host) is described in the [Demo root README](../../infra/terraform/demo/README.md#phase-6c-5c-p3-c1-the-spot-interruption-of-2026-12-09-1321); it was applied on 2026-12-10 at 10:45, and the convergence plan at 11:40 reported `No changes`.

### 2026-12-21 to 2026-12-23

The four failovers with a saved history in which the conditional skip of the stabilization wait ran (#124, P3-c5, applied on 2026-12-16). Each failover and failback completed without a manual step. The skip first ran on 2026-12-18 at 08:47: no history of that run was saved, but its promotion ended after 16.9 s, against 76–78 s with the wait.

| | 2026-12-21 11:46 | 2026-12-22 10:17 | 2026-12-22 11:47 | 2026-12-23 08:46 |
|---|---|---|---|---|
| Interruption warning | 11:46:41 | 10:17:34 | 11:47:09 | 08:46:26 |
| Elastic IP associated to the On-Demand host | 11:48:17.6 | 10:19:11.4 | 11:48:46.1 | 08:48:04.1 |
| Start of the promotion to the association (measured) | 6.6 s | 6.6 s | 6.8 s | 6.8 s |
| API absence (difference of record times) | 91.1 s | 91.3 s | 92.1 s | 92.7 s |
| Elastic IP back on a Spot host | 13:01:38 | 11:31:40 | 13:01:39 | 10:31:39 |
| Executions that ended `FAILED` | 3 (#203) | 0 | 0 | 0 |

- Measured: differences of the times in the Step Functions history. The promotion skipped the 60 s wait all four times and associated the address once, with no retry. Earlier versions of this table gave 11:48:15.9 and 4.9 s for 2026-12-21: that was the start of the association, not its success.
- The API absence runs from the stop of the old Spot host's API task to the association. No external probe was run, so the outage seen by users is not measured.
- Not determined: how long the Elastic IP had no association. It was not observed continuously. On 2026-12-22 and 12-23 the association came 26 to 27 s before the recorded end of the old Spot host.
- On 2026-12-21, three `origin-guard` runs that started before the interruption was recorded read the interrupted Spot host as one to recover and ended `FAILED` without a write. The failover was not affected. The fix (#203, P3-c6) was applied on 2026-12-22 at 15:41, after the three failovers above.
- On 2026-12-22 the interruptions at 10:17 and 11:47 were both AWS capacity reclaims. After the 11:47 one, five replacement launches between 11:50:39 and 11:52:13 failed for lack of Spot capacity in ap-northeast-1a, and the next one (`t3a.medium`) succeeded. The runtime bundle applied that morning is not involved: the launch failures came before an instance existed, and both hosts launched from the new template completed their bootstrap.

### Every Spot interruption, 2026-12-08 to 2026-12-23

22 interruptions in 12 operating days, up to 2026-12-23 15:46. In 18 of them the Spot host was serving and the On-Demand host took over; in 4 the On-Demand host was already serving, so the API did not stop. No failover needed a manual step.

| Interruption (JST) | Serving | API absence | Failed launches of the replacement |
|---|---|---|---|
| 12-08 10:01, 18:08 | Spot | not determined | not recorded |
| 12-09 09:19 | Spot | 153 s | 1 |
| 12-09 13:21 | Spot | about 12 minutes (#138) | 3 |
| 12-10 12:05 | Spot | 175 s, with one retry of the association | 5 |
| 12-10 14:26, 16:38 | On-Demand | none | 0, 5 |
| 12-11 09:53, 11:47 | Spot | 153 s, 157 s* | 0, 4 |
| 12-11 12:09, 12:52 | On-Demand | none | 0, 7 |
| 12-14 11:05 | Spot | 156 s | 14 |
| 12-15 10:49, 12:04 | Spot | 153 s*, 152 s* | 0, 3 |
| 12-16 10:21 (after the second instance type, #155) | Spot | not determined | 0 |
| 12-18 08:47 (after the conditional skip, #124) | Spot | 91 s* | 0 |
| 12-21 11:46 | Spot | 91 s | 0 |
| 12-22 10:17, 11:47, 16:05 | Spot | 91 s, 92 s, 93 s* | 0, 5, 0 |
| 12-23 08:46, 11:52 | Spot | 93 s, 95 s* | 0, 5 |

- API absence: from the stop of the old Spot host's API task to the association of the Elastic IP, as recorded by AWS. It is not the outage a user sees.
- \* The association itself was not saved. It is computed from the end of the promotion execution, which came 10.4 to 10.7 s after the association in the 15 promotions where both are recorded.
- The end of the Spot host is recorded as a capacity reclaim (`instance-terminated-no-capacity`) for 12-10 16:38 and 12-22 10:17 and 11:47. For the others the reason was not saved or AWS did not state it.
- 7 of the 22 fell between 11:45 and 12:15. The records do not show why.

### 2026-12-24 and 2026-12-25, first release that changes only the API image

The pull request (#236) changes one line, `ecs_api_image_sha`, from `151f8751` to `05d5f4de`. It is also the first manual migration release on the ECS runtime (V14–V18). The previous image change, on 2026-12-07, had no migration and went out with the custom domains.

| Time (JST) | Event |
|---|---|
| 2026-12-24 | Manual RDS snapshot; merge of #193. Its Publish job pushed the image, recorded the pending migration release and ended `failure` at the migration guard, as designed |
| 2026-12-24 22:47 | Saved plan applied: 2 added / 2 changed / 2 destroyed (two task definitions replaced, two services updated) |
| 2026-12-24 22:55 | Convergence plan: `No changes` |
| 2026-12-25 07:55 | day-open finished; the Spot task had applied V14–V18 (0.96 s in the API log) |
| 2026-12-25 08:16–08:20 | One manual `od-standby` run: the On-Demand host deployed the same image and took the Elastic IP |
| 2026-12-25 08:22 | Publish of the pin commit: nothing built or pushed, `pending-migration-image-sha` back to `none` |
| 2026-12-25 08:26 | Store and Admin deployed |
| 2026-12-25 09:31 | Automatic return to a Spot host |
| 2026-12-25 09:46–09:48 | Refresh-only plan applied to the state, then `No changes` |

- Measured: the times in the logs of the tools and in the Step Functions history. No external probe ran during the switches, so no outage is stated.
- Not exercised: `api-rollback`, a migration that fails at the day-open, and a restore of the snapshot.

### 2026-12-25, automatic releases

Through the `api-release` workflow: a release of code by the main run of its merge, a release of settings by a run started by hand. The time the API was away was read from outside, every 2 seconds.

| JST | Release | Result | Not `200` for at most |
| --- | --- | --- | --- |
| 11:15 | `4f571d31`, code only; one approval in GitHub | `RELEASED` after 84 s | 44 s |
| 14:07 | the settings of the applied storage, the same image; one approval | `RELEASED` after 72 s | 40 s |
| 14:30 | `99e54e22` with migration V19; no approval, the reviewers were removed at 14:19 | `RELEASED` after 102 s | 37 s |
| 18:55 | settings: PAY.JP test mode | `RELEASED` after 71 s | not measured |
| 19:45 | settings: receipts in S3 | `RELEASED` after 69 s | not measured |
| 20:16 | settings: carts in DynamoDB | `RELEASED` after 70 s | not measured |

### 2026-12-25, a Spot host terminated by hand

To put launch template version 8 into service, the Spot host was terminated in the console, with no interruption warning.

| JST | Event |
| --- | --- |
| 14:42:26 | The host is terminated; the API stops answering at 14:42:28 |
| 14:44:41 | Auto Scaling notices it (`EC2 Instance-terminate Lifecycle Action`) and launches another |
| 14:46:11 | The API task starts on the new host |
| 14:48:41 | The new host is InService. The Elastic IP is on no host: this event only counts the launch |
| 15:00:02 | The scheduled `origin-guard` run finds the address on no host. The new host has no readiness attestation yet, so it asks for the On-Demand host |
| 15:03:26 | The On-Demand host has the address; the API answers `200` at 15:03:28 |

The API was away for 21 minutes (14:42:28 to 15:03:28). No execution failed. With a warning the switch starts at the warning, as in every interruption of the table above, so this wait belongs to a host that ends without one ([#252](https://github.com/nagi4757/ec-portfolio/issues/252)).

### Verified only offline

- The runtime changes applied on 2026-12-08 (no `FAILED` or SNS alert for non-failure events, the failback lease race, no early recovery of an On-Demand host that a prepare is starting) pass 442 ASL replay tests and 1,018 mutants; their production effect is confirmed in normal operation.
- The return to the On-Demand host when the Spot end-to-end check fails during a failback, and the stop of the On-Demand host when the parent of a failback ends abnormally, are covered only by ASL replay tests.
- The #115 fixes, applied on 2026-12-08: only the duplicate prepare and the recovery during a prepare have been seen in production (the 18:08 interruption above); the other paths are confirmed by tests only.
- The #138 fixes, applied on 2026-12-10: the association retry ran in production in the 12:05 interruption of that day; the reuse of the ready On-Demand host is confirmed by tests only.
- The #152 fix (a holder refresh refused after the prepare moved the mode ends `refresh-superseded`), applied on 2026-12-10 at 20:40: this path ran in production in the interruption of 2026-12-14 at 11:05, and the run ended `SUCCEEDED`.
- The #203 fix (`od-standby` records the holder's interruption before it moves the mode), applied on 2026-12-22 at 15:41: on the first interruption after the apply (16:05 that day), `RecordHolderLoss` succeeded before `FailoverMode`, and the `od-standby` run that did the failover ended `SUCCEEDED`. `origin-guard` had recorded the interruption first, so only keeping the existing value is confirmed in production; `od-standby` making the first record is confirmed by replay and tests only. The outage of that interruption was not measured.
- A prepare with no interruption record (a Spot host whose refresh failed twice, or a manual prepare) can be reverted by an `origin-guard` run while the On-Demand host boots. In the replay this can leave the failover incomplete, with the Elastic IP on the failing Spot host until that host ends or `day-close` (#204). It has not been confirmed in production, and P3-c6 does not change it. The fix for the failed-refresh case (P3-c7) was applied on 2026-12-22 at 20:11; it is confirmed by replay and tests only. With it alone, a manual prepare on a healthy Spot host is still reverted; the next item changes that.
- The #208 fix (P3-c9: a refresh writes the ready only in `spot-active`, and an operator's prepare on a Spot host whose ready is still valid is refused before it changes anything), applied on 2026-12-23 at 08:40: in the refresh at 10:32 that day the two changed states succeeded with the new check. A refresh refused by it and an operator's prepare are confirmed by replay and tests only.
- The P3-c8 fixes (#205, #214, #213, #220, #222), applied on 2026-12-23 at 13:40: the reset of the failure count, the duplicate prepare on the third start of the day, a database upgrade during `day-open`, an operator's stop and a stop refused by the mode are confirmed by replay and tests only.

## Future work and design gates

### SQS and SES

Not used today. When an asynchronous use case such as order notification is built: publish an event with an idempotency key to an SQS standard queue after the API transaction, bounded retries with a DLQ, and a worker that sends transactional email with SES. Leaving the SES sandbox, identity verification and bounce handling are separate operational gates. Sources: [SQS pricing](https://aws.amazon.com/sqs/pricing/), [SES pricing](https://aws.amazon.com/ses/pricing/)

### Cost allocation tags

Every taggable resource gets the common tags `Project` (`ec-portfolio`), `Environment` (`demo`) and `Owner`, plus a `Name`. The On-Demand host and RDS also carry `AutoStop = true`. Tags support access control and schedule targeting but are never the only evidence of a resource's state.

### Design gates (history)

Before the first resources were built, these were reviewed: the Pricing Calculator estimate under ¥5,000, x86_64 image compatibility and a combined memory test, Valkey TLS and ACL against the production profile, RDS TLS hostname verification and the private security group path, the prefix list weight and security group quota, the origin secret rejection test and rotation, the start and stop schedules with holidays and failure alerts, backup retention and a restore test, S3 OAC, Public Access Block, CORS and the SPA fallback, and the OIDC trust limited to the repository, Environment and ref.
