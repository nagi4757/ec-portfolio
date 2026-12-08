# ADR-001: Cost-optimized Demo AWS Architecture

<!-- markdownlint-disable MD013 MD060 -->

- Status: Accepted
- Date: 2026-08-27
- Decision owners: Architect / Infra
- Note (2026-12): ECS was later adopted on EC2 Spot with an On-Demand cold standby; see [aws-demo.md](../architecture/aws-demo.md).

## Context

EC Portfolio needs a demo environment that shows senior backend engineering skills. Using every production-grade managed service would let the fixed costs of ALB, Fargate, NAT Gateway and ElastiCache easily eat into the ¥5,000 monthly ceiling even at low traffic.

The requirements are as follows.

- Tokyo Region
- At most ¥5,000 per month without Free Tier/credits
- Target of ¥3,500~¥4,500
- A scheduled demo centered on weekdays 09:00~19:00 JST
- Use RDS MariaDB and the production Docker image
- Do not hide security trade-offs or the production upgrade path

## Decision

The Demo adopts the following architecture.

- Use CloudFront as the viewer entry point with a JP/KR allowlist
- Store/Admin static assets and media live in private S3 + OAC
- API and Valkey run in Docker on a single x86_64 `t3a.medium` EC2 that matches the current amd64 image
- Database is a private Single-AZ RDS MariaDB `db.t4g.micro`
- EC2 and RDS are started/stopped by EventBridge Scheduler to match weekday operating hours
- ARM64/Graviton is limited to a future optimization after a multi-platform build, CI architecture validation and a runtime smoke test
- EC2 uses an EIP, and application ingress is restricted to the CloudFront origin-facing managed prefix list
- A CloudFront custom origin secret is additionally verified to reduce direct origin bypass
- Use Standard-tier SSM Parameter Store and an instance role
- Use ECR, CloudWatch, Route 53 and AWS Budgets in a minimal configuration
- Introduce SQS/SES only when an application use case is implemented

The Demo excludes ALB, ECS/Fargate, ElastiCache, NAT Gateway, paid WAF and Shield Advanced.

## Why EC2 instead of ECS/Fargate

A single EC2 co-locates API and cache capacity in one billing unit and lets a scheduled stop directly reduce compute hours. Docker images, an instance role, ECR pull and CloudWatch observability are still possible, so the operational elements a portfolio demo should show are preserved.

ECS/Fargate is strong at task isolation, desired state, rolling deployment and horizontal scaling, but a near-production setup also needs an ALB, multi-AZ networking and private outbound. For a low-traffic demo, this fixed architecture cost and operational surface outweigh the business value.

This is not a decision that EC2 is generally better than Fargate. It is limited to the ¥5,000 hard constraint and a scheduled single-demo workload.

## Why EC2-local Valkey instead of ElastiCache

The cart cache workload is small and the demo tolerates cache loss and planned downtime, so Valkey is co-located on the EC2 instance to remove the cost of a separate always-on node.

Trade-offs:

- Cache data may be lost on EC2 stop/restart or disk failure
- Memory/CPU contention with the API
- No automatic failover, managed patching or replica
- The TLS/RBAC contract of the production profile must be satisfied separately in the local Valkey deployment

If the premise that the cache is not the source of truth and that correctness remains in MariaDB breaks, ElastiCache or another durable design is reviewed immediately.

## Why no ALB

CloudFront connects directly to the single EC2 custom origin. This removes the ALB fixed hourly/LCU cost at the price of giving up managed health routing, multiple targets, draining and HA. The API is down during an EC2 failure and during the scheduled stop.

## Why no NAT Gateway

The single EC2 sits in a public subnet and inbound is restricted to the CloudFront prefix list. Outbound to ECR/SSM/AWS APIs uses the Internet Gateway. RDS is protected by a private subnet and security group references.

Without a NAT Gateway, private compute isolation is weaker than in production. SSH is not exposed and SSM Session Manager is used; for production, private tasks and a NAT Gateway or VPC endpoints are to be reconsidered.

## Cost impact

The ¥5,000 constraint directly produced the following decisions.

- EC2/RDS schedule instead of always-on
- Co-location of API and Valkey
- Single-AZ RDS
- CloudFront direct EC2 origin
- Exclusion of NAT Gateway, ALB, Fargate and ElastiCache
- Short log retention and low-cardinality metrics
- Standard SSM and a monitoring-only AWS Budget

Based on the official Tokyo pricing snapshot of 2026-08-28, the base is $22.99 and the subtotal including variable contingency is $24.99. With ¥160/USD and 10% JCT, the normal invoice is about ¥4,398 and the ¥165 stress invoice is about ¥4,536, leaving hard-ceiling buffers of about ¥602 and ¥464 respectively. The ¥5,000 ceiling assumes a weekday limited-hours Demo, not 24/7 operation. Detailed unit prices, the schedule formula and the tax-aware cost contract are recorded in [Demo AWS Architecture](../architecture/aws-demo.md#monthly-cost-estimate).

## Security consequences

Positive:

- Viewer HTTPS and CloudFront geo allowlist
- Defense in depth with the CloudFront managed prefix list + origin secret
- S3 private origin/OAC
- RDS public access disabled
- SSH not exposed, SSM operational access
- Runtime secret injection and least-privilege roles

Accepted risks:

- Public EC2 custom origin
- Single instance/single AZ
- The Nginx certificate lifecycle must be operated directly on the public EC2
- Geo restriction is not an identity control
- No paid WAF/rate protection
- Bots, cache-busting and sophisticated L7 abuse that are hard to stop with Shield Standard alone
- Local Valkey lifecycle is coupled to EC2

These risks are not acceptable for a public production service.

## Alternatives considered

### ECS/Fargate + ALB

Strong operability and scalability, but multiple fixed costs arise even at low traffic, which does not fit the current budget. Kept as the production upgrade target.

### ElastiCache Valkey

Managed failover and patching are advantageous, but the cost exceeds the availability requirement of the demo cache. To be adopted for production or when cache criticality rises.

### NAT Gateway

The standard choice for private compute outbound, but the hourly and data-processing costs do not fit the hard budget. The Demo accepts a tightly restricted public EC2.

### All services always-on

Operationally simple, but it pays for idle time of a scheduled demo, so it is rejected.

## Consequences

- Scheduled downtime and single-node failure must be clearly shown to users.
- The RDS 7-day automatic restart, EC2/RDS scheduler failures and the fixed EIP cost must be monitored.
- Before creating real resources, Spring Boot + Nginx + Valkey memory/load and Valkey TLS/RBAC compatibility must be verified on x86_64.
- The ARM64 optimization is decided separately, only after buildx, a `linux/arm64` ECR manifest, CI architecture validation, an ARM runtime smoke test and compatibility/load validation all pass.
- Monthly price review and Budget alert response are part of operating this architecture.
- If production requirements arise, follow the staged upgrade path in [Production AWS Architecture](../architecture/aws-production.md).

## Reviewer findings disposition

| Severity / finding | Document | Resolution | Status |
|---|---|---|---|
| BLOCKER: EC2 image architecture | Demo: EC2 selection | Chose x86_64 `t3a.medium` to match the current `linux/amd64` image; stated the ARM64 migration gate | RESOLVED |
| BLOCKER: Scheduler/cost alignment | Demo: Runtime; Monthly cost | Applied the same EC2 154 h and RDS 161 h 20 m to the schedule and the cost table | RESOLVED |
| BLOCKER: Direct Origin Protection | Demo: Request and network boundaries | Made SG 443 prefix-list only, no `0.0.0.0/0`, HTTPS-only and an `X-Origin-Verify` Nginx 403 all mandatory together | RESOLVED |
| BLOCKER: ¥5,000 Cost Assumption | Demo: Monthly cost estimate; ADR: Cost impact | Invoice of about ¥4,398 with about ¥602 buffer using the actual schedule, $2 contingency, ¥160/USD and JCT 10%; ¥165 stress about ¥4,536 | RESOLVED |
| MAJOR: RDS 7-day restart | Demo: RDS | Stated the 7-day auto-start and storage charge, weekday ordering, bounded retry and a group final-drop alarm | RESOLVED |
| MAJOR: Local Valkey durability | Demo: EC2-local Valkey; ADR: Valkey decision | Chose internal-only 6379, a memory policy and ephemeral cart loss, separated from durable orders | ACCEPTED RISK |
| MAJOR: OIDC Trust | Demo: GitHub OIDC/CD | `aud`, exact repository, main/protected environment, no wildcard and role separation | RESOLVED |
| MAJOR: Rollback contract | Demo: GitHub OIDC/CD | Full SHA/digest, readiness, stable/previous digest, no `latest`, Flyway non-rollback | RESOLVED |
| MAJOR: Budget is not hard cap | Demo: Observability and cost controls | Separated the roles of actual/forecast alerts and runtime schedule monitoring | RESOLVED |
| MAJOR: L7/DDoS control without WAF | Demo: Minimum L7 and DDoS controls | Stated the CloudFront/Shield Standard/cache contract, Nginx limit, application follow-up and the risk | ACCEPTED RISK |
| MAJOR: VPC Origin explanation | Demo: No NAT Gateway and no ALB | Acknowledged that private EC2 is supported and corrected the exclusion reason to NAT/endpoint fixed cost and complexity | RESOLVED |
| MINOR: Geo restriction limitation | Demo: CloudFront geo restriction | Stated that it is a supplementary attack-surface control, not authentication/authorization, and can be bypassed with VPN/proxy | RESOLVED |
| MINOR: Prefix list quota | Demo: Origin bypass | Stated the weight of 55 and simple origin SG operation | RESOLVED |
| MINOR: CloudWatch cost guardrail | Demo: Observability | 7-day retention, INFO, health suppression, expensive telemetry excluded | RESOLVED |
| NIT: Cost tags | Demo: Cost allocation tags | `Project`, `Environment`, `Owner`, `AutoStop` convention | RESOLVED |
| NIT: Exchange rate documentation | Demo: Monthly cost estimate | Stated ¥160/USD and tax/rate variability | RESOLVED |
