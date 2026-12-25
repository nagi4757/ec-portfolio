# Production AWS Architecture

<!-- markdownlint-disable MD013 MD060 -->

## Scope

This document describes the target architecture for when the cost-optimized demo acquires service operation requirements. It is neither the current implementation nor a list of resources to create immediately. For Demo decisions, see [Demo AWS Architecture](aws-demo.md) and [ADR-001](../adr/ADR-001-cost-optimized-demo-aws.md).

## Target architecture

```mermaid
flowchart TD
    U[Users] --> R53[Route 53]
    R53 --> CF[CloudFront + WAF<br/>TLS, static/media cache]
    CF --> S3[S3 private origins<br/>OAC]
    CF --> ALB[ALB<br/>public subnets, multi-AZ]
    ALB --> ECS1[ECS/Fargate tasks<br/>private subnet AZ-a]
    ALB --> ECS2[ECS/Fargate tasks<br/>private subnet AZ-c]
    ECS1 --> RDS[(RDS MariaDB<br/>Multi-AZ)]
    ECS2 --> RDS
    ECS1 --> CACHE[(ElastiCache Valkey<br/>replication group, Multi-AZ)]
    ECS2 --> CACHE
    ECS1 --> SQS[SQS + DLQ]
    ECS2 --> SQS
    SQS --> WORKER[ECS worker tasks]
    WORKER --> SES[SES]
    ECR[ECR] --> ECS1
    ECR --> ECS2
    SM[Secrets Manager / SSM] --> ECS1
    SM --> ECS2
    NAT1[NAT Gateway AZ-a] --> ECS1
    NAT2[NAT Gateway AZ-c] --> ECS2
    GHA[GitHub OIDC/CD] --> ECR
    GHA --> ECS1
    GHA --> ECS2
    ALL[All services] --> CW[CloudWatch alarms/logs/dashboards]
```

## Production properties

- Spread stateless API tasks across at least 2 AZs.
- Remove single-instance downtime with ALB health checks, deregistration delay and rolling deployment.
- Use RDS Multi-AZ, backup/PITR, deletion protection and restore rehearsal.
- Apply TLS, RBAC and automatic failover to the ElastiCache Valkey replication group.
- For controlled outbound from private subnet workloads, use a per-AZ NAT Gateway or a reviewed combination of VPC endpoints.
- Apply CloudFront, WAF managed rules, rate-based rules and ALB origin protection.
- S3 keeps OAC and Public Access Block, and media lifecycle/replication is decided by the RPO requirement.
- Use Secrets Manager for DB credentials that need rotation and SSM Parameter Store for non-secret configuration.
- Separate email and external side effects from the request transaction with SQS/DLQ and idempotent workers.
- Autoscaling uses request/CPU/memory/queue depth metrics and verified min/max capacity.

## Demo versus production

| Concern | Demo | Production |
|---|---|---|
| Availability | Scheduled, single EC2/Single-AZ RDS | Always-on, multi-AZ |
| Compute | API and Valkey co-located on EC2 | ECS/Fargate with separate API/worker |
| Entry point | CloudFront → EC2 EIP | CloudFront/WAF → ALB |
| Origin network | Public subnet, prefix list + secret | Private workload path and managed load balancing |
| Cache | EC2-local Valkey, cache loss accepted | ElastiCache Valkey Multi-AZ |
| Database | RDS Single-AZ, scheduled stop | RDS Multi-AZ, PITR/restore drill |
| Outbound | Internet Gateway, no NAT | Private subnet, NAT/VPC endpoints |
| Scaling | Vertical/manual | Horizontal autoscaling |
| Deployment | Automatic release of the merge to `main` (#235); Terraform: reviewed saved plan, approved apply | ECS rolling/blue-green strategy |
| Secrets | SSM Standard/SecureString | Secrets Manager rotation + SSM config |
| Security | Geo allowlist, no paid WAF | WAF, rate limit, centralized controls |
| Cost model | Hard ¥5,000, downtime accepted | SLO/RTO/RPO and traffic determine cost |

## Upgrade path

Upgrades proceed in order of measured risk rather than adding many services at once.

1. **Operational baseline:** restore test, alarms, log redaction, OIDC least privilege, deployment rollback
2. **Compute separation:** move EC2-local Valkey to ElastiCache and verify that the API is stateless
3. **Managed ingress:** introduce an ALB and private application subnets, and switch the CloudFront origin
4. **High availability:** at least 2 API tasks, RDS Multi-AZ, ElastiCache automatic failover
5. **Asynchronous work:** SQS/DLQ and a worker service, SES bounce/complaint handling
6. **Security scaling:** WAF managed/rate rules, Secrets Manager rotation, centralized audit
7. **Cost optimization:** consider Savings Plans/Reserved capacity only after a stable baseline has been measured

Each step requires a load test, a failure test, a monthly cost forecast and a rollback plan. The Demo's single-node trade-offs are not promoted to production as they are.

## Production decision triggers

If any of the following occurs, the demo architecture is not treated as a production candidate.

- Availability is required outside business hours
- A single EC2 or single AZ failure cannot be tolerated
- Cache loss affects the correctness of user transactions
- Downtime during deployment cannot be tolerated
- Concurrent load persistently exceeds the baseline of the selected Demo instance
- RTO/RPO falls outside what manual restore can meet
- Compliance requires private workloads, managed rotation or WAF

## References

- [Elastic Load Balancing pricing](https://aws.amazon.com/elasticloadbalancing/pricing/)
- [AWS Fargate pricing](https://aws.amazon.com/fargate/pricing/)
- [Amazon ElastiCache pricing](https://aws.amazon.com/elasticache/pricing/)
- [AWS Secrets Manager pricing](https://aws.amazon.com/secrets-manager/pricing/)
- [CloudFront VPC origins](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-vpc-origins.html)
