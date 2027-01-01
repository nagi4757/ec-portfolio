# Demo Terraform Network and Runtime

<!-- markdownlint-disable MD013 MD060 -->

This root module defines the Tokyo network foundation, Phase 3A Demo runtime, Phase 3B Scheduler/cost/failure guardrails, the Phase 4A deployment foundation, the Phase 4C origin/API distribution, the Phase 5A Store/Admin static hosting, the Phase 5E GitHub frontend deployment identity, the Phase 5F-1 GitHub backend image publication identity, and the Phase 5F-2a runtime state and release guards. Phases 1, 3A/3B, 4A, 4C-2A/2B/3, 5A, 5E, 5F-1, and 5F-2a are applied; their latest approved convergence checks reported `No changes`. Phase 5B uploaded both frontend artifacts, and Phase 5C added both deployed frontend origins to the runtime CORS allowlist without rebuilding the API image. All four schedules exist, the SNS subscription is confirmed, the Scheduler failure alarm is `OK`, alarm-to-SNS delivery is verified, and the tax-inclusive monthly Budget limit is `30.30 USD`.

The Scheduler stop path was verified on 2026-09-01: EC2 was `stopped` after its 17:00 JST invocation and RDS was `stopped` after 17:10. The start path was verified on 2026-09-02: RDS was `available` after 09:50 and EC2 was `running` after 10:00.

Current approved project status: Phase 4C-2A and 4C-2B are `APPLIED / CONVERGED`; Phase 4C-3 is `COMPLETE`; Phase 5A is `APPLIED / CONVERGED`; and the Phase 5B/5C deployment and runtime verification passed. The origin `A` record points to the existing EC2 EIP and has no `AAAA` record. The Let's Encrypt certificate and Nginx HTTPS origin are verified: missing/invalid `X-Origin-Verify` returns `403`, and the valid token returns `200 / UP`; the renewal timer is enabled and active. Phase 5E is `APPLIED / CONVERGED`: its GitHub OIDC provider, exact-subject frontend deploy role, and inline policy were applied as `3 added / 0 changed / 0 destroyed`, the convergence plan reported `No changes`, and every previously applied resource showed zero delta. The `demo-frontend` GitHub Environment exists with its deployment branch policy limited to `main` and its four non-secret variables configured. The `deploy-frontends` CI job completed its first automated deployment of the reviewed `main` commit, and both frontends were verified through CloudFront. Phase 5F-1 is `APPLIED / CONVERGED`: its role, inline policy, and three deployment-state parameters were applied, the convergence plan reported `No changes`, and the `demo-backend` GitHub Environment is configured for `main` only. Its first automated run published an immutable API image, passed the Flyway gate, and recorded the desired image SHA without touching EC2. Phase 5F-2a is `APPLIED / CONVERGED`: its five runtime state parameters and the raised ECR retention were applied as `6 added / 0 changed / 1 destroyed`, and the convergence plan reported `No changes`. All five parameters read back as `String` with values matching the measured Demo runtime, the tagged retention is `30`, and both the last known good and desired API images are still present in ECR.

Architecture sources:

- [Demo AWS Architecture](../../../docs/architecture/aws-demo.md)
- [Production AWS Architecture](../../../docs/architecture/aws-production.md)
- [ADR-001](../../../docs/adr/ADR-001-cost-optimized-demo-aws.md)

## Version contract

- Terraform `~> 1.16.0`
- HashiCorp AWS provider `~> 6.62.0`
- `.terraform.lock.hcl` is committed with official checksums for `darwin_arm64` and `linux_amd64`.

Review and intentionally upgrade these constraints and the lock file together. Do not run an unreviewed provider upgrade during deployment.

Sources: [Terraform install](https://developer.hashicorp.com/terraform/install), [HashiCorp AWS provider](https://registry.terraform.io/providers/hashicorp/aws/latest)

## Network contract

| Network | CIDR | Availability Zone strategy | Routing |
|---|---|---|---|
| VPC | `10.20.0.0/16` | Tokyo only | Local VPC routing |
| Public app | `10.20.0.0/24` | Configured `public_app` AZ | `0.0.0.0/0` to Internet Gateway |
| Private DB A | `10.20.10.0/24` | Configured `private_db_a` AZ | Local VPC routing only |
| Private DB B | `10.20.11.0/24` | Configured `private_db_b` AZ | Local VPC routing only |

The two DB AZ inputs must be distinct. The example uses `ap-northeast-1a` and `ap-northeast-1c`; confirm that the selected AZ names are available to the target account before plan/apply. Stable object keys avoid selecting AZs by a changing API list index.

Automatic public IPv4 assignment is disabled by `aws_subnet.public_app.map_public_ip_on_launch = false`, which is the source of truth. EC2 follows that subnet policy, while the explicit `aws_eip.ec2_origin` allocation provides the stable public origin address. Which instance holds that address is no longer managed by Terraform (see [Phase 6C-5b-1](#phase-6c-5b-1-eip-association-ownership)). The private DB route table has no Internet Gateway, NAT Gateway, or VPC endpoint route.

## Security-group contract

The EC2 origin security group allows only:

- Ingress TCP 443 from the AWS-managed `com.amazonaws.global.cloudfront.origin-facing` prefix list.
- Egress TCP 443 to IPv4 destinations for ECR, SSM, CloudWatch, AWS APIs, and approved HTTPS package repositories.
- Egress TCP 3306 to the RDS security group.

There is no SSH ingress and no public CIDR ingress to TCP 443. Nginx already enforces the origin token; Phase 4C-2B defines its CloudFront header binding without changing any security-group rule.

The RDS security group allows only TCP 3306 ingress from the EC2 origin security group. It has no public ingress and no explicit egress rule because security groups are stateful and response traffic for an allowed inbound connection is automatically permitted.

VPC DNS support and hostnames are enabled, so the future EC2 uses AmazonProvidedDNS. AWS documents that security groups cannot filter traffic to or from the Route 53 Resolver, so adding TCP/UDP 53 rules would not create a DNS security boundary. Domain filtering would require Route 53 Resolver DNS Firewall, which is outside this phase.

Security groups filter by IP, prefix list, protocol, and port; they do not provide FQDN/domain HTTPS egress control. TCP 443 egress therefore permits any IPv4 HTTPS destination. A proxy, firewall, NAT Gateway, or VPC endpoint policy could narrow this in a production design, but those controls are outside this cost-constrained phase.

Source: [Security group rules and Route 53 Resolver limitation](https://docs.aws.amazon.com/vpc/latest/userguide/security-group-rules.html)

The CloudFront managed prefix list has a high security-group quota weight. Keep the origin security group limited to the single prefix-list ingress rule and the explicit runtime egress rules, and verify account quota before apply.

## Tags

The AWS provider applies these tags by default to supported resources:

- `Project = ec-portfolio`
- `Environment = demo`
- `Owner = var.owner`

Each resource also receives an `ec-portfolio-demo-*` `Name` tag. `AutoStop = true` is set directly on the scheduled EC2 and RDS resources only. It is omitted from the VPC, subnets, Internet Gateway, route tables, routes, security groups, Elastic IP, DB subnet group, IAM resources, ECR resources, and SSM parameters because those resources cannot be safely stopped by the runtime schedule.

Removing `AutoStop` from provider default tags is expected to remove that tag from the existing foundation resources in place. Any future plan that proposes replacing the VPC, subnet, Internet Gateway, route, route table, or security group is a blocker and must not be applied. Never place credentials, secrets, personal data, or origin verification values in tags or variable files.

## EC2 runtime contract

- The host is x86_64 `t3a.medium` with Standard CPU credits. Do not reduce it to 2 GiB or switch to ARM64 before the architecture's memory/load and multi-platform image gates pass.
- The AMI is pinned to an exact image ID in `locals.tf`. AWS's public SSM parameter `/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64` is no longer used. See the AMI lifecycle section below.
- The instance follows the existing public app subnet's no-auto-public-IP policy and uses only the existing EC2 origin security group. A separately associated Elastic IP provides the stable future CloudFront origin address and continues to incur public IPv4 cost while EC2 is stopped. Do not duplicate the subnet policy with instance-level `associate_public_ip_address = false`: during partial-apply recovery, provider refresh after the explicit EIP association conflicted with the duplicate setting and proposed perpetual instance replacement.
- The encrypted root volume is 20 GiB gp3 with default IOPS/throughput and is deleted on instance termination. No additional data volume is defined.
- IMDSv2 tokens are required, the metadata endpoint is enabled, metadata tags are disabled, and the hop limit is `1`. Phase 3A containers do not need instance metadata. A future container AWS SDK requirement must justify a separately reviewed hop-limit change to `2`.
- This Terraform root defines no EC2 key pair, SSH ingress, or runtime installation/bootstrap. Phase 4C-2A provides the origin token in SSM and its exact read permission. The separate, completed Phase 4C-3 runtime procedure consumes it on the host and configures origin TLS/header enforcement; Phase 4C-2B does not modify that runtime.

AWS-provided AL2023 AMIs normally include SSM Agent, so Phase 3A does not add network-fetched installation user data. Verify the agent is installed and running during the future launch gate. The dedicated instance role trusts only `ec2.amazonaws.com`. Its custom inline policy permits managed-node registration and Session Manager message channels only.

`AmazonSSMManagedInstanceCore` remains intentionally unattached because its wildcard Parameter Store reads are broader than this deployment contract. The existing custom Session Manager policy is unchanged. Phase 4A adds a separate inline runtime policy: only `ecr:GetAuthorizationToken` uses the API-required `Resource = "*"`; the three image-pull actions use the exact Demo API repository ARN, and `ssm:GetParameter` uses only the DB and JWT SecureString ARNs. It grants no ECR push, Parameter Store path/list, Run Command, KMS, S3, Secrets Manager, SQS, SES, or application CloudWatch permissions.

Both SecureStrings use the default AWS-managed `alias/aws/ssm` key. AWS documents that this key's `Decrypt` permission is available to all IAM principals in the account, so adding another broad `kms:Decrypt` statement would not narrow access and is omitted. Exact `ssm:GetParameter` resource permissions are the retrieval boundary for this role. A future customer-managed key would require a separately reviewed key policy and encryption-context-scoped decrypt permission.

Sources: [AWS public AMI parameters](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/finding-an-ami-parameter-store.html), [AL2023 SSM Agent installation](https://docs.aws.amazon.com/systems-manager/latest/userguide/agent-install-al2.html), [Systems Manager instance permissions](https://docs.aws.amazon.com/systems-manager/latest/userguide/setup-instance-permissions.html), [AmazonSSMManagedInstanceCore policy JSON](https://docs.aws.amazon.com/aws-managed-policy/latest/reference/AmazonSSMManagedInstanceCore.html), [Parameter Store IAM and default-key permissions](https://docs.aws.amazon.com/systems-manager/latest/userguide/parameter-store-setting-up.html), [ECR IAM action/resource reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_ecr.html)

## AMI lifecycle contract

### The AMI is pinned to an exact ID

`local.demo_ami_id` in `locals.tf` holds the exact image the Demo host runs:

| | |
| --- | --- |
| AMI ID | `ami-0794a632d5c1058bf` |
| AMI name | `al2023-ami-2023.12.20260831.0-kernel-6.18-x86_64` |
| Deprecation time | `2026-11-24` |

The AWS-managed `/aws/service/ami-amazon-linux-latest/...` parameter is **not** used. It is a mutable pointer, and `ami` forces replacement on `aws_instance`, so every AL2023 release AWS published turned into a plan that destroys the Demo host. That is not an upgrade policy; it is an unreviewed replacement waiting for whoever runs `plan` next.

**Pinning does not mean the OS stops being updated.** It means an AMI change becomes a deliberate, reviewed act instead of a side effect of the calendar. The pinned image ID is not a secret and is deliberately readable in `plan` output, so a reviewer can see exactly which image is proposed. Do not wrap it in `sensitive()`, and do not use `ignore_changes = [ami]`: that hides the drift rather than resolving it, and leaves the config claiming to track "latest" while telling Terraform not to look.

### `prevent_destroy` on the instance

`aws_instance.demo` carries `lifecycle { prevent_destroy = true }`. The host holds state Terraform does not rebuild:

- the runtime scripts under `/opt/ec-portfolio/runtime/demo/`
- the origin TLS certificate and its private key
- the certbot systemd unit and timer
- Docker images, containers and the `ec-portfolio-demo` network
- the boot convergence installer and `ec-portfolio-api-converge.service` unit

The guard is separate from the pin. The pin removes the cause already encountered; the guard fails the plan closed for causes not yet encountered, such as a change to `subnet_id` or another attribute the provider treats as ForceNew. A plan that requires a replacement will error rather than proceed, which is the intended behaviour.

`prevent_destroy` only stops replacement and destroy. It does not stop a normal in-place update, nor an update the provider performs by stopping and starting the instance. `instance_type` is one of those: the provider changes it in place rather than replacing the instance, so this guard is not what reviews a sizing change.

The guard also does not cover every path to losing the host:

- removing the `aws_instance.demo` block from the configuration removes the `lifecycle` block with it, so the guard cannot protect against its own deletion
- state operations such as `terraform state rm` are outside its scope
- an out-of-band termination through the AWS console or API is outside its scope

Removing the Demo instance resource, running a state operation against it, or terminating it out of band therefore each need their own explicit review.

### Deprecation and the required upgrade cycle

The pinned AMI has a deprecation time of `2026-11-24`. Deprecation makes an image harder to discover for new launches; it does not stop the already-running instance. Even so, **an AMI upgrade and host rebuild cycle should be completed before that date** so the pin does not quietly become the reason the host is years behind on OS updates.

Operational TODO: schedule the next upgrade cycle before `2026-11-24`.

### Upgrade procedure

1. Read the current value of the public `ami-amazon-linux-latest` parameter.
2. Compare it against `local.demo_ami_id` and review what changed between the two images.
3. Review the replacement impact: enumerate what the host holds that Terraform will not restore.
4. Confirm the rebuild runbook is current: `bootstrap-host.sh`, `configure-origin.sh`, `configure-acme.sh`, the four-artifact runtime deployment, and the boot convergence systemd unit installation.
5. Open a PR that changes `local.demo_ami_id` and its name comment, recording the new AMI's name, creation date and the review above.
6. Obtain explicit approval to lift `prevent_destroy`, in that same PR or a companion one.
7. Perform the planned replacement with the runbook at hand.
8. Restore `prevent_destroy` immediately, before touching the host.
9. Re-run host bootstrap and configuration.
10. Run the runtime deployment.
11. Run the smoke and origin checks and confirm end-to-end behaviour.

The guard goes back on at step 8 rather than at the end because everything after it is host-side work that Terraform is not involved in. Leaving the guard lifted through bootstrap and verification would mean that if any of those steps fails, the next `plan` or `apply` someone runs is free to replace the instance again. Restoring it early keeps that window as short as the replacement itself.

`prevent_destroy` is Terraform lifecycle configuration, not infrastructure state. Restoring it takes effect from the next plan once the commit is on `main`; there is nothing to apply for the restore itself.

Steps 6 and 8 are what keep the guard meaningful. Leaving it lifted turns it back into decoration.

## RDS runtime contract

- The DB subnet group contains only `private_db["a"]` and `private_db["b"]`. The public app subnet is excluded.
- MariaDB uses `db.t4g.micro`, Single-AZ, private IPv4, and only the existing RDS security group. The RDS Graviton architecture is independent of the EC2 `linux/amd64` container contract.
- `engine_version = "10.11"`, `auto_minor_version_upgrade = true`, and `allow_major_version_upgrade = false` keep the 10.11 family while allowing RDS-managed security/maintenance patch upgrades. AWS currently lists supported 10.11 patches, including 10.11.18. The version prefix avoids pinning an aging patch; `engine_version_actual` must be reviewed on future plans and major upgrades remain prohibited. The cold standby plan gate accepts a drift of it only toward a higher patch of 10.11 ("Plan gate: the database's patch version" below).
- Storage is encrypted 20 GiB gp3. Storage autoscaling, provisioned IOPS/throughput, Multi-AZ, replicas, Proxy, Performance Insights, Enhanced Monitoring, and DB log exports are not configured.
- Automated backup retention is one day. The plan assumes normal automated backups remain within the RDS backup allowance, but excess automated backup or snapshot storage can cost extra. Long-lived manual snapshots are not created; a destructive migration requires a separate snapshot retention and cost review.
- Deletion protection is enabled. Decommissioning requires explicit PO approval, a reviewed change disabling deletion protection, and a separate destroy review. `skip_final_snapshot = true` avoids an automatic long-lived final-snapshot cost for this disposable Demo database; therefore an approved decommission does not provide a final recovery point unless a separately approved manual snapshot is created first. `prevent_destroy` is intentionally not used.
- The initial database is `ecportfolio` and the non-personal master username is `ecadmin`. Creating a least-privilege application DB user separate from the master is a deployment backlog, not part of Phase 3A.

Source: [RDS MariaDB version management](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/MariaDB.Concepts.VersionMgmt.html), [Terraform `aws_db_instance`](https://registry.terraform.io/providers/hashicorp/aws/6.62.0/docs/resources/db_instance)

## Database credential contract

`db_master_password` is a sensitive ephemeral Terraform input. Terraform 1.16 omits the value from plan and state artifacts, and AWS provider 6.62 marks both `aws_db_instance.password_wo` and `aws_ssm_parameter.value_wo` as sensitive write-only arguments. The same ephemeral value is sent to RDS and to the Standard-tier SecureString `/ec-portfolio/demo/db/master-password`; only the non-secret `db_master_password_version` is persisted.

The input must contain 16-41 printable ASCII characters excluding space and all other whitespace. Slash (`/`), at sign (`@`), double quote (`"`), and single quote (`'`) are also rejected. Non-ASCII input, including Japanese, Korean, and emoji, fails Terraform variable validation before any provider operation.

The SecureString uses the AWS-managed `alias/aws/ssm` key. No secret value is accepted through a committed tfvars file, backend configuration, resource tag, output, or ordinary `password`/`value` argument. Supply it only through an approved ephemeral execution channel that does not log the value. Rotation requires a new secret and an incremented version in the same reviewed operation. If either RDS or SSM update fails, retain the same secret/version securely and retry to convergence rather than incrementing again.

The applied Phase 4A EC2 policy grants `ssm:GetParameter` on this exact parameter and the JWT parameter only. `ssm:GetParameters`, `ssm:GetParametersByPath`, wildcard Parameter Store access, and explicit KMS permissions remain prohibited.

Sources: [Terraform ephemeral variables](https://developer.hashicorp.com/terraform/language/block/variable#ephemeral), [Terraform write-only arguments](https://developer.hashicorp.com/terraform/language/manage-sensitive-data/write-only), [Terraform `aws_ssm_parameter`](https://registry.terraform.io/providers/hashicorp/aws/6.62.0/docs/resources/ssm_parameter)

## Phase 4A deployment foundation

The private `ec-portfolio-demo-api` repository uses immutable tags, AES256 encryption, basic scan-on-push, and `force_delete = false`. Deployment must select an immutable full Git SHA tag and record the resolved digest; it must never depend on `latest`. Enhanced Inspector scanning, cross-Region replication, signing, and deploy automation are outside this phase.

The lifecycle policy retains the thirty newest tagged images for rollback and only the newest untagged image. Phase 5F-2a raised that count from ten because the Demo host is stopped outside a weekday window: a long stop plus frequent publications could otherwise expire the last known good image before it is ever deployed. The provider treats a lifecycle policy change as a replacement, so applying it destroyed and recreated `aws_ecr_lifecycle_policy.demo_api`. That replaces only the policy document: `aws_ecr_repository.demo_api` was untouched and no image was deleted, which the post-apply inventory confirmed. Raising the count also only narrows the expiry set, so it can never widen deletion. Image expiration is asynchronous and count-based: it limits repository growth but does not guarantee a byte-size ceiling. The existing cost model reserves 1 GB, or `$0.10/month` before tax, for ECR. At the stress assumptions, each additional GB is approximately `$0.10 × ¥165/USD × 1.10 = ¥18.15` invoice-equivalent. Same-Region transfer from ECR to EC2 is currently `$0.00/GB`; storage beyond 1 GB consumes the existing variable contingency and must be reviewed before it threatens the ¥5,000 hard ceiling. Free Tier and credits are not assumed.

The Standard SecureString `/ec-portfolio/demo/app/auth-jwt-secret` follows the DB secret's write-only pattern: `auth_jwt_secret` is sensitive and ephemeral, `value_wo` prevents plaintext state storage, and `auth_jwt_secret_version` is the only persisted rotation input. A supplied secret must be at least 32 high-entropy characters. No secret value is committed, tagged, logged, or output; only the parameter name and ARN are non-secret outputs.

The runtime policy is for host-side deployment only. The EC2 host may authenticate to ECR, pull from the exact repository, and fetch the exact DB/JWT parameters with decryption. It must write runtime material to a root-controlled ephemeral location, pass only application values to the container, and remove temporary files after use. The Spring container must not receive AWS credentials or access Instance Metadata/AWS SDK; the IMDS hop limit remains `1`. Phase 4A adds no `user_data`, Docker, Nginx, application install, image push, image pull, or service restart behavior.

Sources: [ECR repository settings](https://registry.terraform.io/providers/hashicorp/aws/6.62.0/docs/resources/ecr_repository), [ECR lifecycle policy properties](https://docs.aws.amazon.com/AmazonECR/latest/userguide/lifecycle_policy_parameters.html), [ECR pricing](https://aws.amazon.com/ecr/pricing/), [Parameter Store SecureString encryption](https://docs.aws.amazon.com/systems-manager/latest/userguide/secure-string-parameter-kms-encryption.html)

## Phase 4C-2A origin foundation

The approved origin hostname is `origin-demo.yoonec.dev` in the existing public Route 53 zone for `yoonec.dev`. Terraform discovers that zone by exact DNS name with `private_zone = false`; a data-source postcondition then requires its ID to equal the runtime-only `route53_public_hosted_zone_id`. A missing zone, duplicate matching public zone, private-only zone, or wrong supplied ID fails the plan rather than selecting a different zone. The hosted zone ID is not hardcoded or output.

One TTL-60 `A` record maps the origin hostname to the existing `aws_eip.ec2_origin.public_ip`. No `AAAA` record, additional EIP, EC2 replacement, subnet change, or security-group change is defined. This prepares public DNS for the existing CloudFront-prefix-list-restricted origin; it does not make the EIP directly reachable from arbitrary Internet sources.

The applied Standard SecureString `/ec-portfolio/demo/origin/verify-token` holds the `X-Origin-Verify` defense-in-depth token. `origin_verify_token` remains sensitive and ephemeral, accepts exactly 32-128 URL-safe `[A-Za-z0-9_-]` characters, and has no default. Together with the unchanged SSM `value_wo`/`value_wo_version` path, this keeps that input and write-only argument out of saved plans and state; only `origin_verify_token_version` is persisted for rotation. No output exposes the value. Phase 4C-2B deliberately introduces a separate non-ephemeral input for the same logical token; the CloudFront copy has the different state boundary documented below. Treat this token as defense in depth layered on the managed prefix-list restriction, not as a DB/JWT-equivalent credential or an application authentication boundary.

Two separate EC2 inline policies preserve reviewable least-privilege boundaries:

- `origin-verification-read` grants only `ssm:GetParameter` on the exact origin-token parameter ARN. It grants no Parameter Store path/list access and no explicit KMS permission.
- `acme-dns-route53` grants `route53:ChangeResourceRecordSets` only on the discovered public zone and only for `TXT`, normalized name `_acme-challenge.origin-demo.yoonec.dev`, and `UPSERT`/`DELETE`. Certbot's Route53 plugin uses `ListHostedZones` to discover the parent zone and `GetChange` to poll propagation; only `ListHostedZones` requires `Resource = "*"`, while `GetChange` is limited to the Route 53 change ARN pattern. The EC2 instance profile supplies short-lived role credentials; no access key or credential file is created.

The AL2023.12 package catalog lists `certbot` and `python3-certbot-dns-route53` in the `2.6.0-4.amzn2023.0.1` package group with Full Support. Certbot upstream documents the three Route 53 API permissions, and its implementation uses `UPSERT` for challenge creation/update, `DELETE` for cleanup, `ListHostedZones` for discovery, and `GetChange` for polling. The separately approved Phase 4C-3 certificate/Nginx setup is complete, with a valid Let's Encrypt certificate and an enabled/active renewal timer. Future maintenance still requires package compatibility and renewal verification under the [runtime runbook](../../runtime/demo/README.md); no package, certificate, private key, timer, or Nginx change is included here.

The existing `yoonec.dev` Route 53 registrar charge is `$17/year`; it is an annual domain cost and is tracked separately from the steady monthly Demo resource subtotal. The existing hosted zone remains `$0.50/month` plus DNS query charges and is already represented by the `$0.54` monthly Route 53 allowance in the architecture cost table. This phase creates neither another hosted zone nor another fixed monthly service. Because the Budget is account-wide, the domain registration or renewal charge can trigger monthly thresholds in its billing month. That expected one-time/annual signal does not change the `30.30 USD` Budget contract.

Sources: [AL2023.12 package list](https://docs.aws.amazon.com/linux/al2023/release-notes/all-packages-AL2023.12.html), [Certbot Route53 plugin](https://certbot-dns-route53.readthedocs.io/en/stable/), [Certbot 2.6.0 Route53 implementation](https://github.com/certbot/certbot/blob/v2.6.0/certbot-dns-route53/certbot_dns_route53/_internal/dns_route53.py), [Route 53 record-level IAM conditions](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/specifying-conditions-route53.html), [Route 53 IAM actions and resources](https://docs.aws.amazon.com/service-authorization/latest/reference/list_route53.html), [Route 53 pricing](https://aws.amazon.com/route53/pricing/)

## Phase 4C-2B CloudFront API distribution

The initial apply created `aws_cloudfront_origin_request_policy.api`, but `CreateDistributionWithTags` returned `InvalidArgument` (HTTP 400): `X-Origin-Verify` was not allowed in both the origin custom header and the origin request policy header configuration. The existing policy must be preserved and updated in place; do not delete it, manually edit AWS resources, or use state removal/import/move to recover. This code-only remediation replaces its header selection with an explicit whitelist before a separately approved distribution creation.

One distribution fronts `origin-demo.yoonec.dev`, never the EIP literal. The custom origin uses HTTPS port 443 and only `TLSv1.2`; the required `http_port = 80` schema field does not enable HTTP origin traffic because `origin_protocol_policy = "https-only"`. The existing origin certificate, DNS, EIP, and CloudFront-prefix-list security group remain unchanged.

The viewer uses the default CloudFront domain/certificate with no alternate domain, ACM viewer certificate, or Route 53 viewer alias. HTTP requests redirect to HTTPS. Viewer IPv6 is enabled without adding an origin `AAAA` record. `PriceClass_200` and the `JP`/`KR` geo allowlist are explicit. Geo restriction is IP-based, is not authentication, and cannot reliably identify a user's physical location or prevent VPN/proxy use. Paid WAF, Shield Advanced, ALB, access-log S3 storage, and frontend hosting are not included. The existing Shield Standard/Nginx guardrails remain important; the prefix list covers CloudFront origin-facing traffic, not exclusively this distribution.

### API cache and forwarding contract

- `CachingDisabled` is referenced by its public AWS-managed policy ID through `data.aws_cloudfront_cache_policy.caching_disabled`; its minimum/default/maximum TTLs are all zero. The required `cached_methods = ["GET", "HEAD"]` field does not enable caching under this policy.
- All seven API methods are allowed: `GET`, `HEAD`, `OPTIONS`, `PUT`, `POST`, `PATCH`, `DELETE`. There is one default behavior and no separately cached API path.
- The explicit `api` origin request policy uses `whitelist`: `Accept`, `Access-Control-Request-Headers`, `Access-Control-Request-Method`, `Authorization`, `Content-Type`, `Origin`, and `X-Correlation-ID`. This preserves bearer authentication, JSON requests, and CORS/preflight inputs. All cookies and query strings are forwarded.
- `X-Correlation-ID` is the only application-specific addition: [CorrelationIdFilter](../../../apps/api/src/main/kotlin/com/nagi4757/ec/api/common/logging/CorrelationIdFilter.kt) validates and reuses a supplied UUID, and [OpenApiConfig](../../../apps/api/src/main/kotlin/com/nagi4757/ec/api/common/config/OpenApiConfig.kt) documents it as an optional request header. Forwarding it preserves existing client-to-server request correlation; no speculative headers are included.
- Viewer `Host` and `X-Origin-Verify` do not appear in the policy header list and are not forwarded. CloudFront generates `Host` from the origin hostname, and only the unchanged origin custom header supplies `X-Origin-Verify` to the origin. A viewer-supplied verification value cannot select the origin token. Do not revert to an all-headers policy or an exclusion list.
- `CachingDisabled` already disables normal and error response caching. The explicit `custom_error_response` settings with `error_caching_min_ttl = 0` are retained as an additional safeguard to pin the API error-cache contract and avoid relying on implicit/default behavior, without rewriting status codes or bodies. CloudFront does not cache `416` responses, so no override is defined for that status.

No application CORS or response-header policy is introduced. Forwarding CORS inputs does not itself permit a browser origin; that remains the application's separately reviewed contract. Post-apply verification must cover authenticated/unauthenticated requests, cookies/query strings, CORS preflight, spoofed verification headers, HTTPS redirection, and JP/KR versus blocked locations. These runtime checks are not claimed by static validation.

Sources: [CloudFront header selection](https://docs.aws.amazon.com/cloudfront/latest/APIReference/API_OriginRequestPolicyHeadersConfig.html), [Custom origin headers and Authorization](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/add-origin-custom-headers.html), [Managed origin request policies and Host](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/using-managed-origin-request-policies.html), [CachingDisabled](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/using-managed-cache-policies.html), [Error cache TTL](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/custom-error-pages-expiration.html)

### Accepted CloudFront token state boundary

`cloudfront_origin_verify_token` is a new required string: sensitive, **non-ephemeral**, no default, with the same 32-128 URL-safe validation as the existing token. Only `custom_header.value` consumes it. The existing `origin_verify_token` variable and SSM write-only/version arguments are unchanged. No SSM secret data source, generated replacement token, rotation, or secret output is introduced.

Architecture explicitly accepts that the **CloudFront header value is included in encrypted Terraform remote state**. It is also retained in saved plans and readable by appropriately authorized CloudFront configuration readers. `sensitive = true` redacts normal CLI presentation; it does not encrypt a local saved plan or hide plaintext from state readers, `terraform show -json`, or equivalent exports. Protect plan/state files, their backups, and access permissions; never print, upload to PR/CI artifacts, or commit their contents. This is a distinct boundary from the still-ephemeral DB/JWT inputs.

For initial rollout, the operator must supply the same existing Keychain token used by SSM/Nginx to both origin-token inputs through a protected, non-logging channel. Matching these values is an explicit rollout gate; Terraform does not fetch the SSM plaintext to compare them. A mismatch causes Nginx to reject origin requests. No actual value belongs in locals, documentation, examples, tfvars, tags, outputs, or logs. Token rotation remains a separate Architecture/PO operation.

Only `cloudfront_distribution_id` and `cloudfront_distribution_domain_name` remain as non-secret CloudFront outputs; their definitions are unchanged. Recovery expects one distribution create and one in-place origin request policy update, plus the unchanged managed-policy read; a real plan is still required under separate approval. All other previously applied resources, including Phase 4C-2A and Phase 4A, must remain unchanged.

Sources: [Terraform sensitive data boundaries](https://developer.hashicorp.com/terraform/language/manage-sensitive-data), [CloudFront distribution](https://registry.terraform.io/providers/hashicorp/aws/6.62.0/docs/resources/cloudfront_distribution), [CloudFront origin request policy](https://registry.terraform.io/providers/hashicorp/aws/6.62.0/docs/resources/cloudfront_origin_request_policy)

## Runtime schedule contract

All four schedules belong to `ec-portfolio-demo-runtime`, use the `Asia/Tokyo` timezone, and disable the flexible time window. Up to P3-c0 all four are `ENABLED` with the "Up to P3-c0" expression and the On-Demand origin runs 10:00-17:00; the RDS lead/lag reduces application connection failures during startup and shutdown. Since P3-c (below) each entry carries its own `state`: the workflows start the day, the two starts are `DISABLED` with their cron kept for P3-r, and the two stops hold the night.

| Operation | Up to P3-c0 | Since P3-c | Universal target | Input shape |
|---|---|---|---|---|
| RDS start | `cron(50 9 ? * MON-FRI *)` | `DISABLED`, same cron | `arn:aws:scheduler:::aws-sdk:rds:startDBInstance` | `DbInstanceIdentifier = aws_db_instance.demo.identifier` |
| EC2 start | `cron(0 10 ? * MON-FRI *)` | `DISABLED`, same cron | `arn:aws:scheduler:::aws-sdk:ec2:startInstances` | `InstanceIds = [aws_instance.demo.id]` |
| EC2 stop | `cron(0 17 ? * MON-FRI *)` | `cron(15 0-6,22-23 * * ? *)` | `arn:aws:scheduler:::aws-sdk:ec2:stopInstances` | `InstanceIds = [aws_instance.demo.id]` |
| RDS stop | `cron(10 17 ? * MON-FRI *)` | `cron(30 22 ? * MON-FRI *)` | `arn:aws:scheduler:::aws-sdk:rds:stopDBInstance` | `DbInstanceIdentifier = aws_db_instance.demo.identifier` |

The target inputs are generated with `jsonencode`. RDS Query/API documentation names the request field `DBInstanceIdentifier`, while EventBridge Scheduler Universal AWS SDK target validation requires the SDK request JSON casing `DbInstanceIdentifier`. Scheduler targets therefore use `DbInstanceIdentifier`; exact request-shape casing and an actual invocation remain mandatory post-apply checks. Lambda is not used.

The dedicated execution role trusts only `scheduler.amazonaws.com`. `aws:SourceAccount` resolves from the current caller identity and `aws:SourceArn` equals the exact schedule group ARN, as required by the Scheduler confused-deputy contract. Its inline policy permits only EC2 Start/Stop on `aws_instance.demo.arn` and RDS Start/Stop on `aws_db_instance.demo.arn`; it has no terminate, delete, Lambda, SSM, S3, Organizations, or wildcard resource permission.

Each target retains an event for at most 900 seconds and makes at most three retries. One standard-resolution alarm watches `AWS/Scheduler` `InvocationDroppedCount` with the `ScheduleGroup` dimension, `Sum >= 1`, and missing data treated as not breaching. This metric represents a final drop after retries are exhausted, so a transient first attempt does not page by itself.

Phase 3B intentionally does not create an SQS DLQ: four simple lifecycle calls have bounded retries, final-drop detection, and a separate cost fallback. This keeps the Demo guardrail small, but it accepts less failure-payload evidence than a DLQ. Add a DLQ only through a later reviewed incident-analysis requirement; it is not technically required for universal targets.

Sources: [Scheduler cron and time zones](https://docs.aws.amazon.com/scheduler/latest/UserGuide/schedule-types.html), [Universal targets and input](https://docs.aws.amazon.com/scheduler/latest/UserGuide/managing-targets-universal.html), [Scheduler confused-deputy prevention](https://docs.aws.amazon.com/scheduler/latest/UserGuide/cross-service-confused-deputy-prevention.html), [Scheduler CloudWatch metrics](https://docs.aws.amazon.com/scheduler/latest/UserGuide/monitoring-cloudwatch.html), [RDS StartDBInstance](https://docs.aws.amazon.com/AmazonRDS/latest/APIReference/API_StartDBInstance.html), [RDS StopDBInstance](https://docs.aws.amazon.com/AmazonRDS/latest/APIReference/API_StopDBInstance.html)

## Alert and cost guardrail contract

`ec-portfolio-demo-alerts` is a Standard SNS topic shared by the Scheduler final-failure alarm and AWS Budget. The email endpoint comes only from required sensitive variable `alert_email`; there is no default or committed example address, and the email is never output. Unlike the write-only database password, the provider must persist subscription metadata, including the endpoint, in Terraform state. State readers can therefore see it.

The subscription remains `PendingConfirmation` until the recipient accepts the SNS confirmation email. No Scheduler or Budget email is considered operational before confirmation. The topic policy grants `sns:Publish` separately to AWS Budgets and CloudWatch, each limited by current `aws:SourceAccount`, the exact topic ARN, and the exact Budget or alarm `aws:SourceArn`. No 12-digit account ID is committed.

Server-side topic encryption is intentionally not enabled. Alerts must never contain a password, token, secret, customer record, or request body; a customer-managed KMS key would add cost and requires extra Budgets/KMS policy that can silently break delivery. Revisit encryption with an explicit payload and key-policy design if alert sensitivity changes.

The monthly account-wide COST Budget is alert-only and has no Budget Action or control role:

- Limit: `30.30 USD` of tax-inclusive cost, equivalent to `30.30 × ¥165/USD = ¥4,999.50` under the stress FX assumption.
- Actual 70% threshold exceeded: `21.21 USD × ¥165/USD = ¥3,499.65`, approximately ¥3,500 Warning.
- Actual 90% threshold exceeded: `27.27 USD × ¥165/USD = ¥4,499.55`, approximately ¥4,500 Critical.
- Forecasted 90% threshold exceeded: predicted tax-inclusive spend above `27.27 USD`, approximately ¥4,500 under stress FX.
- Actual 100% threshold exceeded: tax-inclusive spend above `30.30 USD`, approximately ¥5,000 Strong alert.

The Budget has no project/tag filter, so it watches the whole AWS account and does not miss global, untagged, or not-yet-activated cost-allocation-tag spend. Its `cost_types` selects unblended cost with both `use_blended` and `use_amortized` false, includes tax, recurring/upfront/subscription/support/discount costs, and excludes credits and refunds. AWS provider 6.62 treats the newer `metrics` argument as part of `filter_expression` and conflicts it with `cost_types`, so this account-wide budget uses the supported `cost_types` path. Promotional credits or refunds therefore cannot reduce the monitored spend and hide resource burn. Free Tier or credit is not a condition of the architecture cost model.

Because `include_tax = true`, the cost compared with this Budget is already tax-inclusive. Interpret a Budget threshold as `tax-inclusive USD × FX = invoice-equivalent JPY`; do not multiply by JCT again. This differs from the architecture's infrastructure estimate, which starts with tax-exclusive AWS resource prices and correctly calculates `pre-tax resource estimate + 10% JCT = estimated invoice`.

AWS Budget is not a hard spending cap and does not stop resources. Billing data is updated at least daily, so both cost data and notifications can lag. A forecast also needs about five weeks of usage history and may be absent for a new account. Actual 70/90/100 alerts remain the primary cost signals; the control stack is the EC2/RDS schedule, resource-only `AutoStop` tags, the Scheduler final-failure alarm, and delayed Budget alerts together.

Sources: [AWS Budgets cost types](https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_budgets_CostTypes.html), [AWS Budgets best practices and update frequency](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-best-practices.html), [AWS Budgets SNS policy](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-sns-policy.html), [AWS Budgets pricing](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/)

### Guardrail cost check

Price check date: 2026-08-31. Four weekday schedules at 22 weekdays produce 88 normal invocations per month. Scheduler lists $1.00 per million invocations above its current monthly allowance; without using that allowance, `88 / 1,000,000 × $1.00 = $0.000088`. Even three retries on every invocation would remain below $0.0004.

The action-free monitoring Budget costs $0.00. One standard-resolution CloudWatch alarm is conservatively $0.10 per alarm-metric-month without using its current allowance. A Standard SNS topic has no fixed monthly fee; even ten 64 KiB API requests and ten email deliveries at $0.50/million requests and $2.00/100,000 email deliveries are about $0.000205 before any allowance.

The added guardrails are therefore approximately $0.101/month without relying on free request/delivery/invocation allowances. The existing architecture already reserves $0.01 for Scheduler, $1.00 for CloudWatch, and a separate $2.00 variable contingency, so this phase does not consume the cost buffer unexpectedly. Prices vary by region and time and must be rechecked before the combined plan/apply.

Sources: [EventBridge Scheduler pricing](https://aws.amazon.com/eventbridge/pricing/), [CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/), [SNS pricing](https://aws.amazon.com/sns/pricing/), [AWS Budgets pricing](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/)

## Phase 3 live verification and code-only gates

Phases 1, 3A/3B, 4A, and 4C-2A are applied, and the approved pre-4C-2B convergence check reported `No changes`. Phase 4A includes the ECR repository, JWT SecureString, and EC2 runtime deployment IAM policy. The four schedules, confirmed SNS subscription, `OK` failure alarm, alarm-to-SNS path, and `30.30 USD` monthly Budget are verified.

The first complete weekday stop/start cycle is verified by read-only status checks:

- 2026-09-01 17:00 JST: EC2 reported `stopped` after its scheduled stop.
- 2026-09-01 17:10 JST: RDS reported `stopped` after its scheduled stop.
- 2026-09-02 09:50 JST: RDS reported `available` after its scheduled start.
- 2026-09-02 10:00 JST: EC2 reported `running` after its scheduled start.

Keep the following contract checks as operational regression guards:

- All four schedules are `ENABLED`, show `Asia/Tokyo`, have flexible windows off, and preview the expected next invocation.
- The execution-role trust has the current account and exact schedule group ARN; its policy has only the exact EC2/RDS resource ARNs and four Start/Stop actions.
- Universal target inputs use `InstanceIds` and `DbInstanceIdentifier` with the actual resource identifiers.
- The SNS email subscription remains `Confirmed` and the alarm-to-SNS path remains functional.
- The group-level CloudWatch alarm remains `OK`, and the Budget remains active with all four SNS notifications connected.
- The verified EC2 17:00 and RDS 17:10 stop invocations continue to reach `stopped` without a final-failure alarm.
- `AWS/Scheduler` `InvocationDroppedCount` remains zero for the runtime schedule group.
- The RDS 09:50 start completes before the EC2 10:00 start, and both resources reach their verified ready states.

The observed resource states provide invocation evidence in addition to the `OK` failure alarm. Retain the stop/start evidence during operational review. If a manual interview/demo start extends beyond the standard window, the same day's stop schedules remain the automatic stop policy; an extension after those times requires an explicit manual stop and cost review.

The applied Phase 4C-2A Route 53 `A` record, origin SecureString, and two EC2 inline IAM policies must remain `no-op` in Phase 5E. Phase 4A, both Phase 4C-2B resources, and every Phase 5A hosting resource must also have zero delta. Any previously applied resource create/change/replacement/destroy is a blocker: stop and report backend/state selection, AWS identity, and live drift concerns instead of applying or editing existing resources.

## Phase 5A Store/Admin static hosting

Phase 5A is applied and converged. The two frontends use separate buckets, OACs, and distributions, with shared static-only cache policies and one route-independent viewer-request function:

```text
Browser -> Store CloudFront -> Store private S3 REST origin
Browser -> Admin CloudFront -> Admin private S3 REST origin
Browser -> existing API CloudFront -> existing HTTPS EC2 origin
```

There is no API origin or API proxy behavior in either frontend distribution. The deployed builds use `https://d1q0vfmnxby7vo.cloudfront.net` as public `VITE_API_BASE_URL`; it contains no token or secret. Terraform does not manage frontend objects. Phase 5E adds only the dedicated artifact-deploy identity and workflow; it does not change frontend source, Route 53, ACM, runtime IAM, API CORS, or either distribution. The Admin static bundle is not confidential or an authorization boundary: API authentication and ADMIN authorization remain mandatory.

### S3 and OAC boundary

- Both buckets use generated globally unique names with `ec-portfolio-demo-store-` / `ec-portfolio-demo-admin-` prefixes. No account ID is hardcoded.
- All four Public Access Block settings are enabled. `BucketOwnerEnforced` disables ACLs; no ACL resource or public policy is created.
- SSE-S3 (`AES256`) avoids a new KMS key or KMS grants. Non-TLS S3 requests are explicitly denied.
- Each bucket policy grants the CloudFront service principal only `s3:GetObject` on that bucket's objects, conditioned on its own exact distribution ARN. OAC always signs with SigV4, using the regional S3 REST endpoint over HTTPS, not S3 website hosting. No cross-frontend OAC read grant is present.
- These policies restrict viewer access through CloudFront; separately privileged account administrators remain an IAM governance boundary. The Phase 5E role can only read and write objects in these two buckets and cannot change bucket or CloudFront configuration.
- `force_destroy = false`; Terraform does not manage `aws_s3_object`, releases, object metadata, versioning, or artifact deletion. The Phase 5E workflow retains content-hashed assets and immutable `_releases/<git-sha>/` snapshots; cleanup requires a separate cost and lifecycle review.

### Delivery, routing, and cache contract

Both distributions use `PriceClass_200`, JP/KR geo allowlists, IPv6, HTTP-to-HTTPS redirect, default CloudFront viewer certificates, GET/HEAD only, and compression with gzip/Brotli cache-key normalization. No aliases, WAF, Origin Shield, Lambda@Edge, log-delivery resources, or paid fixed-cost service is added. Country restrictions reduce exposure but do not replace authentication and cannot prevent VPN/proxy use.

The viewer-request function rewrites extensionless GET/HEAD navigation to `/index.html`, including `/`, `/login`, `/products/4/`, `/orders/3`, and future frontend routes. It never hardcodes application route names. `/api`, `/api/*`, `/assets`, `/assets/*`, and paths containing a dot remain unchanged. Dotted client-side routes are intentionally treated as file-like paths and would need an explicit future routing decision. Other HTTP methods are never rewritten and are not allowed by the static distributions.

The function changes only `request.uri`; query strings, duplicate query values, headers, and cookies remain intact. The browser retains its original route/query string for React. The static cache policies deliberately omit query strings, cookies, and viewer headers from the S3 request/cache key: these requests fetch the same static shell, not query-dependent API content. This has no effect on the existing API's forwarding policy.

| Behavior | CDN min/default/max TTL | Next deployment's object metadata |
|---|---|---|
| Default, HTML, SPA shell, non-hashed root files | `0 / 0 / 60` seconds | HTML: `Cache-Control: no-cache` |
| `/assets/*` content-hashed files | `0 / 86400 / 31536000` seconds | `Cache-Control: public,max-age=31536000,immutable` |

Deployment places only content-hashed artifacts under `/assets/`, uploads both applications' assets before non-hashed files and publishes `index.html` last. It sets content types and cache metadata explicitly. CDN maximum TTL does not cap browser caching, so correct HTML object metadata remains a deployment gate. Real S3 403/404 responses are not mapped to HTML 200. Their configured error TTL is zero, although CloudFront enforces a one-second minimum for S3-origin errors.

### Managed resources and outputs

Phase 5A applied the following 17 resources and subsequently converged with no planned changes:

| Resource address | Instances |
|---|---:|
| `aws_s3_bucket.frontend` | `store`, `admin` (2) |
| `aws_s3_bucket_public_access_block.frontend` | `store`, `admin` (2) |
| `aws_s3_bucket_ownership_controls.frontend` | `store`, `admin` (2) |
| `aws_s3_bucket_server_side_encryption_configuration.frontend` | `store`, `admin` (2) |
| `aws_s3_bucket_policy.frontend` | `store`, `admin` (2) |
| `aws_cloudfront_origin_access_control.frontend` | `store`, `admin` (2) |
| `aws_cloudfront_distribution.frontend` | `store`, `admin` (2) |
| `aws_cloudfront_cache_policy.frontend_shell` | 1 |
| `aws_cloudfront_cache_policy.frontend_assets` | 1 |
| `aws_cloudfront_function.frontend_spa_rewrite` | 1 |

New outputs expose only the Store/Admin bucket names and each distribution's ID/domain. Existing API outputs and all secret contracts remain unchanged. The frontend resources neither consume nor duplicate `cloudfront_origin_verify_token`.

The [Phase 5A cost model](../../../docs/architecture/aws-demo.md#phase-5a-static-hosting-cost-increment) reserves `$0.8155/month` before tax for both frontends together, without free allowances. Keeping the existing `$2` contingency gives a conditional invoice estimate of `¥4,541.89` at ¥160/USD and `¥4,683.83` at ¥165/USD, including JCT. The latter leaves `¥316.17` below ¥5,000. Phase 5E adds no fixed-cost service; retained release storage and deployment requests remain inside the existing frontend allowance but require monitoring.

Sources: [S3 OAC](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html), [CloudFront Functions URI rewrite](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/example_cloudfront_functions_url_rewrite_single_page_apps_section.html), [Cache expiration](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/Expiration.html), [Error caching](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/custom-error-pages-expiration.html)

## Phase 5E GitHub frontend deployment

Phase 5E defines an account-level GitHub OIDC provider and a dedicated `ec-portfolio-demo-github-frontend-deploy` role. The trust policy uses `StringEquals` for both `aud = sts.amazonaws.com` and the verified exact subject `repo:nagi4757/ec-portfolio:environment:demo-frontend`; it contains no repository, branch, or environment wildcard. The role grants only `s3:GetObject` and `s3:PutObject` on the existing Store/Admin object ARNs. It has no delete, list, ACL, bucket-configuration, CloudFront, IAM, SSM, application secret, or Terraform state access. Conditional `PutObject` plus exact manifest keys make bucket listing unnecessary. These three resources are applied and converged; a re-run of the plan reports `No changes`.

The existing CI workflow adds `deploy-frontends` with `needs = [backend, frontend, docker]`. It runs only for a push to `main`, uses the `demo-frontend` GitHub Environment, checks that its queued commit is still `origin/main`, builds Store and Admin with the public API URL `https://d1q0vfmnxby7vo.cloudfront.net`, and obtains a 15-minute AWS session through GitHub OIDC. Long-lived AWS access keys are forbidden. The workflow validates the exact account, role, and bucket inputs before requesting AWS credentials.

The job runs only when `frontend-release-scope` (`infra/runtime/demo/frontend-release-scope.sh`, no environment and no AWS credentials) finds that the frontend release inputs (`apps/store-web`, `apps/admin-web`, `packages`, the root `package.json`, `package-lock.json` and `tsconfig.base.json`, and `deploy-frontends.sh`) differ from the commit of the last successful `demo-frontend` deployment. A push that changes none of them, such as an infrastructure, access, API or documentation change, skips the job. A frontend change whose deployment failed stays pending until one succeeds. With no usable baseline the job runs as before. A failed read of the deployments stops the scope, and the job does not run.

`deploy-frontends.sh validate` checks both build directories before the workflow requests AWS credentials. It rejects symlinks, source maps, unexpected nested files, unknown root artifacts, and `/assets/` names without a content hash. `deploy-frontends.sh deploy` repeats that validation, creates an immutable `_releases/<git-sha>/` snapshot and `manifest.sha256` in each bucket, then publishes both applications in this order:

1. Content-hashed `/assets/*` with `public,max-age=31536000,immutable`
2. Non-hashed root files with `no-cache`
3. `index.html` with `no-cache`

Immutable uploads use `If-None-Match: *`. An existing key is accepted only when its content checksum, `Cache-Control`, and `Content-Type` match; otherwise deployment fails without overwriting it. The script never invokes S3 sync/delete or CloudFront. `deploy-frontends.sh rollback` is a script-level primitive only: it downloads and verifies both selected release manifests and snapshots, then republishes them in the same assets-first/HTML-last order using only `GetObject` and `PutObject`. No GitHub Actions entrypoint invokes it yet, because the workflow has no `workflow_dispatch` trigger and the deploy role can be assumed only from the `demo-frontend` environment; a manual rollback entrypoint is deferred to a later phase. Old releases are not deleted automatically.

CloudFront invalidation is intentionally absent. Hashed assets use new names, frontend shell objects use `no-cache`, and the existing default behavior has a zero-second default TTL. If an exceptional invalidation is later required, its exact distribution ARNs and paths need a separate permission and cost gate.

NOTE: `_releases/<git-sha>/` snapshots live in the same bucket as the served site, so the existing default CloudFront behavior serves them at `/_releases/<git-sha>/...`; their file extensions keep them out of the SPA rewrite, and release SHAs are public in this repository. The snapshots hold only the production artifacts that are already served: `deploy-frontends.sh` rejects source maps and hidden files, and a re-check of both build outputs found no `.map` file, no `sourceMappingURL` reference, and no credential or token, only the public API CloudFront URL. Phase 5E therefore leaves every CloudFront behavior and bucket policy unchanged; restricting `/_releases/*` would be a separate distribution change with its own approval.

The `demo-frontend` GitHub Environment is created with a custom deployment branch policy that allows only `main` (one branch, no tags), and these non-secret Environment variables are configured from the approved Terraform outputs and account metadata:

- `AWS_ACCOUNT_ID`
- `AWS_FRONTEND_DEPLOY_ROLE_ARN`
- `STORE_BUCKET_NAME`
- `ADMIN_BUCKET_NAME`

Since #235 the workflow no longer reads the first two. The log of a public repository prints the environment of every step, and only a secret is masked there, so the account number is the repository secret `AWS_ACCOUNT_ID` and the workflow builds the role ARNs from it.

Since 2026-12-25 neither `demo-frontend` nor `demo-backend` has a required reviewer: the merge to `main` is the approval. The branch policy stays, so only a run on `main` can assume their roles. The OIDC provider and role are applied and converged, so the deploy job's AWS trust path is already in place. Terraform apply and GitHub Environment configuration are complete; the first frontend object deployment remains a separate explicit approval.

Sources: [GitHub OIDC for AWS](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws), [IAM OIDC providers](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_create_oidc.html), [S3 `PutObject`](https://docs.aws.amazon.com/AmazonS3/latest/API/API_PutObject.html), [CloudFront versioned files](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/Invalidation.html)

## Phase 5F-1 GitHub backend image publication

Phase 5F-1 is the first of three backend continuous-delivery stages. Its scope stops at publishing an immutable API image and recording the deployment state that later stages converge to. **It does not deploy to EC2.** Systems Manager Run Command, the EC2 instance role change that Run Command requires, readiness verification, and rollback all belong to Phase 5F-2, and the boot-time reconciliation unit belongs to Phase 5F-3. Nothing in this stage touches the running Demo API, the RDS schema, CloudFront, CORS, the frontend pipeline, or any existing runtime secret.

The design is desired-state rather than push-to-host. The Demo EC2 instance and RDS are stopped outside a weekday window, so a pipeline that deploys synchronously would fail for every push made while the host is down. Instead the image and the desired state are always recorded, and later stages converge the host to them. Phase 5F-1 delivers the recording half, which is independently useful and carries no host risk.

Phase 5F-1 reuses the account-level GitHub OIDC provider created in Phase 5E and adds a dedicated `ec-portfolio-demo-github-backend-deploy` role. Its trust policy uses `StringEquals` for both `aud = sts.amazonaws.com` and the exact subject `repo:nagi4757/ec-portfolio:environment:demo-backend`; it contains no repository, branch, or environment wildcard, and it is separate from the frontend role. Long-lived AWS access keys remain forbidden.

The role grants only what publication needs:

| Statement | Actions | Resource |
|---|---|---|
| `GetEcrAuthorizationToken` | `ecr:GetAuthorizationToken` | `*`, because the API supports no resource-level restriction |
| `InspectExistingApiImage` | `ecr:DescribeImages` | the Demo API repository ARN |
| `PublishImmutableApiImage` | `ecr:BatchCheckLayerAvailability`, `BatchGetImage`, `CompleteLayerUpload`, `InitiateLayerUpload`, `PutImage`, `UploadLayerPart` | the Demo API repository ARN |
| `ReadDeploymentState` | `ssm:GetParameter` | the three deployment-state parameter ARNs |
| `RecordDeploymentState` | `ssm:PutParameter` | the desired and pending parameter ARNs only |

It has no `ecr:*`, `ssm:*`, or `iam:*` wildcard, no image or repository deletion, no lifecycle or tag-mutability change, no SecureString access, and no EC2, Run Command, CloudFront, S3, or Terraform state permission. Write access to `last-known-good-image-sha` is deliberately withheld: that parameter is the reference point for the migration gate, and only a verified Phase 5F-2 deployment may advance it.

### Deployment-state parameters

Three non-secret `String` parameters carry the deployment state. Terraform creates them and seeds them once, then ignores their values, because GitHub Actions owns them at runtime.

| Parameter | Seed | Written by | Purpose |
|---|---|---|---|
| `/ec-portfolio/demo/deploy/desired-image-sha` | `799fddbfa5ed7f663182347f6291163fc4f57983` | GitHub Actions | Image SHA the Demo host should converge to |
| `/ec-portfolio/demo/deploy/last-known-good-image-sha` | `799fddbfa5ed7f663182347f6291163fc4f57983` | Phase 5F-2 only | Last image SHA verified healthy on the host |
| `/ec-portfolio/demo/deploy/pending-migration-image-sha` | `none` | GitHub Actions | Image SHA blocked by the migration gate |

Each parameter also carries an `allowed_pattern`, so Parameter Store itself rejects a malformed value: `^[0-9a-f]{40}$` for the two convergence parameters and `^([0-9a-f]{40}|none)$` for the pending marker. The seed is the image SHA the Demo host is verified to be running today; the tag exists in ECR and the running `ec-portfolio-demo-api` container uses it. Both convergence parameters therefore start consistent with reality, so no later stage can converge the host onto an unverified image. None of these values is a secret, so `String` is correct and no KMS permission is introduced.

Since Phase 6C-5c D3 the CI workflow is build-only: no job writes `desired-image-sha` or sends a command to the host, and GitHub Actions writes only `pending-migration-image-sha` (through the migration gate). Until #235 the API release was the Terraform-pinned `ecs_api_image_sha`. Now the [`api-release` workflow](#backend-release-the-api-release-workflow) releases the image and writes `desired-image-sha`; `od-standby` still sets it from the live task definition. The role's `RecordDeploymentState` grant on `desired-image-sha` and its `runtime-deploy-command` policy stay until a follow-up removes them.

### Publication workflow

The existing CI workflow adds `build-and-push-api` with `needs = [backend, docker]`. It runs only for a push to `main`, uses the `demo-backend` GitHub Environment, serialises on its own concurrency group, and obtains a 15-minute AWS session through GitHub OIDC. It checks that its queued commit is still `origin/main`, runs the publication contract test, and validates the exact account and role inputs before requesting AWS credentials. The existing `backend`, `frontend`, `docker`, and `deploy-frontends` jobs are unchanged.

Images are tagged with the full 40-character lowercase Git SHA and nothing else. The repository is `IMMUTABLE`, so `publish-api-image.sh ensure-image` is idempotent by inspection rather than by overwrite:

1. `ecr:DescribeImages` for the exact tag. If the image exists, the build, the ECR login, and the push are all skipped and the existing image is reused.
2. If the repository reports `ImageNotFoundException`, the image is built from `apps/api` and pushed once.
3. If that push is rejected because the immutable tag already exists, the repository is inspected again; the run succeeds only if the tag is genuinely present.
4. Any other inspection or push failure stops the run without starting or retrying a build.

A re-run of the same commit therefore reuses the published image instead of failing. The script never uses `latest`, never deletes or retags an image, and never changes tag mutability.

The `docker` CI job verifies its own local build, not the artifact the registry receives, so `ensure-image` re-asserts the same core contract on the exact tagged image immediately after building it and before any ECR credential is used: the non-root `10001:10001` runtime user, the expected `java -jar /app/app.jar` entrypoint, exactly one exposed `8080/tcp` port, a single `/app/app.jar` entry under `/app`, the root-owned mode `444` RDS CA bundle that contains a certificate and no private key, and no `DB_PASSWORD`, `REDIS_PASSWORD`, or `APP_AUTH_JWT_SECRET` in the image environment or build history. A violation stops the run before the push, so an unverified image can never reach ECR.

### Flyway migration gate

Flyway runs at application start, so a new image applies its migrations to the production database as soon as a container starts, and rolling the image back does not roll the schema back. Automatic delivery is therefore fail-closed for any release that changes migrations.

`publish-api-image.sh migration-guard` compares `apps/api/src/main/resources/db/migration` between `last-known-good-image-sha` and the release commit. The reference point is the image actually running, not the pushed commit's parent, so a migration introduced several commits earlier is still caught. When the comparison is clean the run continues. When it is not:

- the image stays in ECR, so the reviewed artifact is preserved;
- `pending-migration-image-sha` records the blocked SHA;
- `desired-image-sha` is **not** updated, which also blocks the Phase 5F-3 boot-time convergence path, not only this workflow;
- the job fails with the changed migration files and the manual release procedure.

An unreadable, malformed, or unknown `last-known-good-image-sha` also fails closed. A warning that still deploys is explicitly not an acceptable substitute. The guard never overwrites a marker: it reads `pending-migration-image-sha` again right before recording and stops if it is not `none`.

The marker belongs to the release by pin: since #235 no workflow reads or writes it. This is how it worked. Since Phase 6C-5c D3 nothing ran `record-desired`, so the marker was cleared by the Publish job itself (#197; first done in production on 2026-12-25). `release-scope` reads the marker with the two convergence parameters. When it is not `none`, the release is complete only if the release commit's Terraform pin (`ecs_api_image_sha`), `desired-image-sha` (od-standby) and `last-known-good-image-sha` (the On-Demand host) all name it; otherwise the job stops before anything is published or recorded. For a complete release `clear-pending` runs whether or not the API changed (the push that pins the release changes Terraform only), before `ensure-image` and the guard: it decides again from fresh reads, requires the image in ECR, writes `none` and reads it back. It needs no permission beyond the role's existing `GetParameter` and `PutParameter` on the marker.

### Planned resources and gates

The code expectation is **5 add / 0 change / 0 destroy**, subject to the actual approved plan:

| Resource address | Instances |
|---|---:|
| `aws_iam_role.github_backend_deploy` | 1 |
| `aws_iam_role_policy.github_backend_deploy` | 1 |
| `aws_ssm_parameter.deploy_desired_image_sha` | 1 |
| `aws_ssm_parameter.deploy_last_known_good_image_sha` | 1 |
| `aws_ssm_parameter.deploy_pending_migration_image_sha` | 1 |

The GitHub OIDC provider is reused, so it is not an add. Every previously applied resource, including the EC2 instance role, must show zero delta; a `change` on the EC2 role belongs to Phase 5F-2 and is a blocker here. New outputs expose only the backend role ARN and the three parameter names.

Before the deploy job can run, the `demo-backend` GitHub Environment must exist with a custom deployment branch policy that allows only `main` and these non-secret Environment variables:

- `AWS_ACCOUNT_ID`
- `AWS_BACKEND_DEPLOY_ROLE_ARN`

Since #235 the workflow reads neither: see the repository secret `AWS_ACCOUNT_ID` in the frontend section above.

Terraform apply, GitHub Environment creation, the first API image publication, and commit/push each remain a separate explicit approval. As of this document, none of them has been performed.

Sources: [GitHub OIDC for AWS](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws), [ECR image tag mutability](https://docs.aws.amazon.com/AmazonECR/latest/userguide/image-tag-mutability.html), [ECR IAM action reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_amazonelasticcontainerregistry.html), [Parameter Store parameter types](https://docs.aws.amazon.com/systems-manager/latest/userguide/parameter-store-about-examples.html)

## Phase 5F-2a runtime state and release guards

Phase 5F-2 is split so that everything independent of the Demo host lands first. **Phase 5F-2a publishes no deployment and touches no EC2 resource.** It records the non-secret runtime configuration the host will need, raises the rollback retention window, and closes two ways a release could reach the database or lose its rollback path. Systems Manager Run Command, the EC2 instance role change it requires, the deployment wrapper, and the deploy job are all Phase 5F-2b.

### Runtime parameters

Five non-secret `String` parameters carry the runtime configuration that `deploy-api.sh` currently receives from an operator's shell. Terraform owns the values, so they cannot drift from the infrastructure that produces them.

| Parameter | Value source | `allowed_pattern` |
|---|---|---|
| `/ec-portfolio/demo/runtime/db-host` | `aws_db_instance.demo.address` | `^[A-Za-z0-9.-]{1,255}$` |
| `/ec-portfolio/demo/runtime/db-port` | `aws_db_instance.demo.port` | `^[0-9]{1,5}$` |
| `/ec-portfolio/demo/runtime/db-name` | `aws_db_instance.demo.db_name` | `^[A-Za-z0-9_]{1,64}$` |
| `/ec-portfolio/demo/runtime/db-username` | `aws_db_instance.demo.username` | `^[A-Za-z0-9_]{1,64}$` |
| `/ec-portfolio/demo/runtime/cors-allowed-origins` | Phase 5C contract, below | `^https?://[A-Za-z0-9.:-]+(,https?://[A-Za-z0-9.:-]+)*$` |

The CORS allowlist is the Phase 5C contract and had four entries (six since the custom viewer domains, see [Custom viewer domains](#custom-viewer-domains)): the Store and Admin Vite dev servers on `http://127.0.0.1:5174` and `http://127.0.0.1:5173`, plus the two deployed frontend origins, which are interpolated from the applied Phase 5A distributions rather than hardcoded. **Reducing this list to the two CloudFront origins would silently break the Phase 5C contract**, so the loopback entries are written out explicitly and the parameter pattern rejects a malformed list.

No new secret is introduced. The database password and the JWT signing secret stay in their existing SecureStrings, and only the EC2 instance role decrypts them.

### Release guards

`publish-api-image.sh migration-guard` previously compared only `apps/api/src/main/resources/db/migration`. A release could therefore reach the database by repointing Flyway rather than by adding a migration file. The guard now blocks, through the same fail-closed path, when any of the following is true between the last known good image and the release commit:

1. Files under the migration directory changed.
2. A line matching `spring.flyway.`, `org.flywaydb`, `flyway-core`, or `flyway-mysql` changed anywhere under `apps/api/src/main/resources` or in `apps/api/build.gradle.kts`.
3. The release commit no longer declares `spring.flyway.enabled=true` or `spring.flyway.locations=classpath:db/migration`.
4. Flyway is configured in any file other than `apps/api/src/main/resources/application.properties`.

Because the guard matches Flyway lines rather than whole files, unrelated property or dependency edits do not block a release. A Flyway version bump does block one, which is intentional: it can change migration behaviour.

`publish-api-image.sh assert-rollback-image` runs between the migration gate and `record-desired`. It reads `last-known-good-image-sha` and confirms with `ecr:DescribeImages` that the image is still published. If the lifecycle policy has expired it, the run fails **before** the desired image SHA advances, so the workflow never leaves the deployment state pointing at a release whose rollback target no longer exists. Placing the check here also blocks the Phase 5F-3 boot-time convergence path, exactly as the migration gate does. The guard needs no new permission: `ecr:DescribeImages` is already in the Phase 5F-1 role.

### Applied resources and gates

The approved plan was expected to be `5 add / 1 change / 0 destroy`. The provider treats the `policy` argument of `aws_ecr_lifecycle_policy` as forcing a new resource, so the applied result was **6 add / 0 change / 1 destroy**:

| Resource address | Action |
|---|---|
| `aws_ssm_parameter.runtime_db_host` / `runtime_db_port` / `runtime_db_name` / `runtime_db_username` / `runtime_cors_allowed_origins` | create |
| `aws_ecr_lifecycle_policy.demo_api` | replacement (destroy + create), retention `10` to `30` |

```text
Apply complete! Resources: 6 added, 0 changed, 1 destroyed.
No changes. Your infrastructure matches the configuration.
```

The single destroy was the lifecycle policy resource itself. `aws_ecr_repository.demo_api` was not changed and keeps `IMMUTABLE` tags, Git SHA tagging, and the ban on `latest`; no container image was deleted, and both the last known good and desired API images remain in the repository. Every other applied resource, including the EC2 instance role, stayed `no-op`; an EC2 role change belongs to Phase 5F-2b and would be a blocker here. Phase 5F-2b work remains a separate explicit approval.

Sources: [ECR lifecycle policy properties](https://docs.aws.amazon.com/AmazonECR/latest/userguide/lifecycle_policy_parameters.html), [Parameter Store parameter types](https://docs.aws.amazon.com/systems-manager/latest/userguide/parameter-store-about-examples.html), [Flyway Spring Boot configuration](https://docs.spring.io/spring-boot/reference/how-to/data-initialization.html)

## Phase 6C-3 ECS EC2 Spot foundation

Applied on 2026-09-28 (24 added) and converged on 2026-09-29: after a refresh-only state normalization, the convergence plan reports `No changes`. The Auto Scaling group stays at desired capacity `0`, so no Spot instance runs and there is no Spot charge. The On-Demand origin host, its Elastic IP association, CloudFront, Route 53, RDS, and the existing schedules are untouched by this phase.

### What exists after apply

`aws_ecs_cluster.demo`, `aws_ecs_capacity_provider.ecs_spot`, `aws_ecs_cluster_capacity_providers.demo`, `aws_launch_template.ecs_spot`, `aws_autoscaling_group.ecs_spot`, `aws_autoscaling_lifecycle_hook.ecs_spot_launching`, the `ec-portfolio-demo-ecs-spot` instance role and profile, and the private runtime artifact bucket holding one bundle object. No task definition and no ECS service: what runs on this capacity is Phase 6C-4.

### Runtime bundle delivery

`bootstrap-spot-host.sh` is larger than the 16 KiB EC2 raw user-data limit on its own, so the bundle cannot be embedded in the launch template. It is published to S3 instead and the launch template carries only a loader.

Fourteen files are packed into one `tar.gz` by `data.archive_file.spot_runtime_bundle`: `bootstrap-spot-host.sh`, the twelve artifacts the bootstrap requires (three of them added in Phase 6C-4a, two in Phase 6C-5c-2, see below, and `origin-smoke-check.sh`, which only the On-Demand standby runs, for [#187](#on-demand-origin-bundle-187)), and a `bundle.sha256` manifest generated from `filesha256` over the same reviewed files. The files are listed one by one rather than swept from `infra/runtime/demo/`, which also holds the standalone host's scripts and every test suite.

The archive is written to `.terraform/ec-portfolio/` so building it never dirties the working tree, and uploaded to a stable key with the object **version** carrying the identity:

- bucket: `ec-portfolio-demo-runtime-artifacts-*`, private, versioned, AES256, Block Public Access on all four settings, bucket policy denying insecure transport only
- key: `runtime/spot-runtime.tar.gz`
- the launch template's user_data pins the **exact S3 version ID** and the **archive SHA256**

A key alone is a mutable pointer: replacing the object would silently change what every existing launch template version executes as root. Pinning the version means publishing a new bundle is a reviewed launch template change, and older launch template versions keep running the bundle they were reviewed with.

The expected SHA256 in user_data is `data.archive_file.spot_runtime_bundle.output_sha256`, never a literal. The archive, the uploaded object and the hash the loader demands therefore come from one expression and cannot drift apart. `hashicorp/archive` is pinned to exactly `2.8.1` for the same reason the AMI IDs are pinned: the tar framing that hash covers is provider implementation, not a documented contract, and a minor upgrade that changed it would move the hash with no change to any reviewed file.

### Chain of trust

`bundle.sha256` detects a partial or corrupted delivery. It is not an authenticity check — anyone who can write the bundle can rewrite the manifest to match. The anchor is therefore outside the bundle: the loader verifies the **whole archive**, bootstrap and manifest included, against a SHA256 that comes from Terraform.

```
reviewed repository files
  -> data.archive_file output_sha256   (one Terraform value)
    -> launch template user_data       (pinned bucket + version ID + hash)
      -> archive verified on the host
        -> bundle.sha256 verified by bootstrap-spot-host.sh
          -> the twelve required artifacts
```

### Bundle rollback

Reverting the runtime files restores the previous archive hash, which produces a **new** object version carrying the old content rather than reusing the old version ID. Rollback is forward-only, which is why noncurrent versions must survive.

`aws_s3_bucket_lifecycle_configuration.runtime_artifacts` therefore has **no** `noncurrent_version_expiration`, only a 7-day incomplete-multipart cleanup. Expiring an old bundle would break every launch template version still pointing at it, and the breakage would surface at launch as `AccessDenied` rather than `NoSuchVersion`, because the instance role holds no `s3:ListBucket` and S3 cannot return a 404 to a caller that cannot list. A bundle is about 26 KiB, so retaining the history costs nothing worth trading for that failure mode.

### Launch lifecycle

`bootstrap-spot-host.sh` already keeps a half-built host out of the cluster: it holds the ECS agent back and disables it again on any failure. What it cannot do is make the Auto Scaling group notice, and an EC2 health check will not either — the operating system is healthy on a host whose TLS restore failed.

So the instance is held in `Pending:Wait` by an `autoscaling:EC2_INSTANCE_LAUNCHING` hook while the bootstrap runs, and the outcome is reported with `CompleteLifecycleAction`. Since Phase 6C-4a there is exactly one reporter at a time: the loader reports `ABANDON` if the pre phase fails, and once the pre phase has queued `ec-portfolio-spot-post-bootstrap.service` that unit reports `CONTINUE`, or `ABANDON` on any failure. `default_result` is `ABANDON` because the failure that has to be survived is the one where nothing reports at all — a loader that died before it read its own instance ID, or a host that never ran user data. Those must not reach `InService` by timing out.

`heartbeat_timeout` is 3600 seconds (1800 in Phase 6C-3). It is sized from configured bounds, not measured: about 12 minutes of pre phase at worst (the ten-minute certbot install budget plus the rest), then the post unit's `TimeoutStartSec=1800s` and `TimeoutStopSec=120s`, about 44 minutes in all. `bootstrap-spot-host.test.sh` reads the unit file and this resource and fails if the sum stops fitting.

`health_check_grace_period` is a different clock and is deliberately short by comparison: it starts when an instance reaches `InService`, which for this group is after `CONTINUE`, so by then the host has already restored its TLS state, joined the cluster and passed an HTTPS smoke check. It only has to cover EC2 status checks settling.

**Open item for Phase 6C-4.** Whether ECS places a task on a container instance whose EC2 instance is still in `Pending:Wait` is not stated directly in AWS documentation. The indirect evidence is strong — the ECS agent gates registration on Auto Scaling state only when `ECS_WARM_POOLS_CHECK` is `true` (it defaults to `false` and the bootstrap does not set it), and even then it waits for the IMDS target lifecycle state to be `InService`, which it already is during a launch hook. If the assumption is wrong the result is a bounded failure, not a hang: `wait_for_api_readiness` gives up after 300 seconds, the post-bootstrap abandons, and Auto Scaling rate-limits launches when lifecycle hooks fail consistently. It must still be confirmed against the first real launch.

### Spot instance role

`ec-portfolio-demo-ecs-spot` is separate from `aws_iam_role.ec2` on purpose: extending the On-Demand host's role would let the host currently serving production join the cluster, which it has no reason to do.

The AWS-managed `AmazonEC2ContainerServiceforEC2Role` is not attached. It grants fifteen actions on `*` and cannot be scoped to one cluster. The inline statements cover the same agent contract with the cluster and repository named, and omit four actions the managed policy includes:

| Omitted | Why |
| --- | --- |
| `ecs:CreateCluster` | The cluster is a Terraform resource. |
| `ecs:TagResource` | The agent only calls it when registering with tags, which needs `ECS_CONTAINER_INSTANCE_TAGS` or `ECS_CONTAINER_INSTANCE_PROPAGATE_TAGS_FROM`. The bootstrap sets neither. |
| `ecs:ListTagsForResource` | Used only by the task metadata endpoint's `/taskWithTags` path. |
| `ec2:DescribeTags` | Read by the agent only when tag propagation is on. Capacity provider association is decided by ECS from the `AmazonECSManaged` tag, server side. |
| `logs:*` | No CloudWatch Logs destination exists in this phase. |

`ecs:DiscoverPollEndpoint` is the only ECS action left on `*`; it has no resource type. Runtime bundle access is `s3:GetObjectVersion` on the single object and nothing else — not `s3:GetObject`, because the loader always supplies a version ID and S3 requires the version-scoped action for that request; granting `s3:GetObject` would add the mutable read this design exists to avoid.

The database password and JWT secret parameters are **not** readable by this role. Those belong to the Phase 6C-4 task execution and task roles.

### Capacity provider settings

| Setting | Value | Reason |
| --- | --- | --- |
| `managed_scaling` | `DISABLED` | Desired capacity belongs to the Phase 6C-5 schedule. With managed scaling on, ECS and the scheduler would be two controllers fighting over one value. |
| `managed_termination_protection` | `DISABLED` | Only meaningful for ECS-driven scale-in, which managed scaling would have done. |
| `managed_draining` | `ENABLED` | The AWS default at creation, and what turns a Spot interruption into a graceful drain. It works regardless of termination protection. ECS attaches its own `EC2_INSTANCE_TERMINATING` hook to implement it — a different transition from the launch hook, so the two do not interact. |

No `default_capacity_provider_strategy` on the cluster: a default would send any `RunTask` that omitted a strategy to the Spot group. The Phase 6C-4 service does not use a strategy either: it is a `DAEMON` on the `EC2` launch type (AWS accepts a launch type or a capacity provider strategy, not both), and its tasks land only on Spot hosts because this capacity provider's group is the cluster's only source of container instances.

### Two settings that are load-bearing and easy to lose

`AmazonECSManaged` is declared as an Auto Scaling group `tag` with `propagate_at_launch = true`. ECS adds this tag itself when a capacity provider is associated, so omitting it from Terraform means every subsequent plan tries to remove it, and instances launched without it are not matched to the capacity provider.

The Auto Scaling group pins a **numeric** launch template version through `aws_launch_template.ecs_spot.latest_version`, never `$Latest`. `$Latest` is resolved by AWS at launch time, which would let a template edit change what the group launches without any plan showing it.

### Local validation without AWS credentials

`terraform plan` needs the protected runtime inputs described under [Local validation](#local-validation) and must be run by the operator. Everything below runs without them:

```
terraform fmt -check -recursive
terraform validate
terraform graph              # builds the dependency graph; fails on a cycle
infra/runtime/demo/bootstrap-spot-host.test.sh
```

The bundle contract can also be exercised end to end without AWS: build the archive, extract it, apply the loader's `chmod`, then source the extracted `bootstrap-spot-host.sh` and call `resolve_bundle` and `verify_bundle_checksums`. Those are the host's own verification functions, so a pass means the Terraform-generated manifest satisfies the Phase 6C-2 contract rather than merely resembling it.

## Phase 6C-4a Spot host bootstrap hardening

Applied since: it is part of the runtime in production since 2026-12-07 ([status](../../../docs/architecture/aws-demo.md#status)). The text below describes the change as it was reviewed. Two problems are fixed before any Spot host is launched.

**The bootstrap no longer waits for the ECS agent from inside user data.** The Amazon Linux ECS AMI packaging of `ecs.service` (`amazon-linux-ami-integrated`) carries `After=cloud-final.service`. On such an AMI an agent started from user data cannot come up until user data has finished, so the Phase 6C-3 bootstrap — which started the agent and then waited for registration and API readiness inside user data — would time out on every launch and abandon the host. Whether the pinned AMI carries that ordering was not verified against a live instance; the structure below is correct either way.

| Phase | Runs in | Does | Reports |
| --- | --- | --- | --- |
| pre | user data, started by the loader | bundle check, TLS restore, certbot, IMDS guard (installed and proven), `ecs.config`, `systemctl enable ecs`, `systemctl start --no-block ec-portfolio-spot-post-bootstrap.service` | nothing; the loader reports `ABANDON` if pre fails |
| post | `ec-portfolio-spot-post-bootstrap.service`, `After=cloud-final.service ecs.service`, `Wants=ecs.service` | cluster registration, API readiness, HTTPS origin and smoke, renewal timer | `CONTINUE`, or `ABANDON` on any failure or on its start timeout (SIGTERM is trapped) |

```
cloud-final.service ── loader ── pre phase ──(start --no-block)──┐
                                                                 ▼
ec-portfolio-imds-guard.service ──Before= / RequiredBy=──▶ ecs.service
                                                                 │
                                   After=cloud-final.service ecs.service
                                                                 ▼
                               ec-portfolio-spot-post-bootstrap.service ──▶ CONTINUE | ABANDON
```

The post unit has no `[Install]` section: the launch lifecycle action exists only on the first boot, so a reboot does not run it again.

**Host-network containers cannot reach IMDS.** The launch template's hop limit of 1 does not apply to host network mode. `imds-guard.sh` puts one jump at the top of the filter `OUTPUT` chain for `169.254.169.254/32` into `EC_PORTFOLIO_IMDS`, which returns for UID 0 and rejects every other UID. `ec-portfolio-imds-guard.service` re-applies it at every boot, `Before=ecs.service` and `RequiredBy=ecs.service`, so the agent does not start without it. On first boot the pre phase also proves the effect: root obtains an IMDSv2 token, UIDs 10001 (API) and 999 (Valkey) get a refused connection. A host-network container running as UID 0 is not covered; the Phase 6C-4 task definition must not run any container as root. The runtime README has the full model.

No security group, IAM policy, instance role or chain policy changes.

### Expected plan delta when this is applied

| Resource | Action | Why |
| --- | --- | --- |
| `aws_s3_object.spot_runtime_bundle` | update in-place | new `source_hash` (bootstrap, three new artifacts, manifest); a new object version |
| `aws_launch_template.ecs_spot` | update in-place | `user_data` pins the new version ID and SHA256 and carries the new loader; this creates a **new launch template version**, not a replacement |
| `aws_autoscaling_group.ecs_spot` | update in-place | `launch_template.version` follows `latest_version` |
| `aws_autoscaling_lifecycle_hook.ecs_spot_launching` | update in-place | `heartbeat_timeout` 1800 → 3600 |

Expected `0 to add, 4 to change, 0 to destroy`, with output changes to `spot_runtime_bundle_sha256`, `spot_runtime_bundle_version_id` and `ecs_spot_launch_template_version`. Anything else — in particular any change to the On-Demand host, RDS, CloudFront, Route 53 or SSM — is a blocker.

The apply launches no instance: `desired_capacity = 0` is unchanged and still managed by Terraform, managed scaling is `DISABLED`, and the group has no `instance_refresh` block, so a new launch template version only affects instances launched later. The permissions for these four update calls (`s3:PutObject` on the bundle key, `ec2:CreateLaunchTemplateVersion`, `autoscaling:UpdateAutoScalingGroup`, `autoscaling:PutLifecycleHook`) are already in `ECPortfolioTerraformApplySpotFoundation`.

### Local validation without AWS credentials

```
terraform fmt -check -recursive
terraform validate
infra/runtime/demo/bootstrap-spot-host.test.sh
infra/runtime/demo/imds-guard.test.sh
infra/runtime/demo/spot-user-data-loader.test.sh
infra/runtime/demo/spot-runtime-bundle.test.sh
```

`spot-runtime-bundle.test.sh` checks that `spot_bundle_manifest_artifacts`, the loader's mode lists and `REQUIRED_BUNDLE_ARTIFACTS` name the same files, then builds a bundle from the repository and runs the bootstrap's own `resolve_bundle` and `verify_bundle_checksums` on it. `spot-user-data-loader.test.sh` renders the template, runs it against recording fakes, and checks the rendered upper bound against the 16 KiB user-data limit.

## Phase 6C-4 ECS application layer

Applied since: it is part of the runtime in production since 2026-12-07 ([status](../../../docs/architecture/aws-demo.md#status)). `ecs_application.tf` defines what runs on the Spot capacity: one task per container instance, API and Valkey side by side on the host network.

| Resource | Name | Notes |
| --- | --- | --- |
| `aws_cloudwatch_log_group.ecs_api` | `/ec-portfolio/demo/ecs/api` | 7-day retention, no KMS key |
| `aws_iam_role.ecs_task_execution` | `ec-portfolio-demo-ecs-task-execution` | trust `ecs-tasks.amazonaws.com` only; no managed policy |
| `aws_iam_role_policy.ecs_task_execution_ecr_pull` | `ecr-image-pull` | `ecr:GetAuthorizationToken` on `*`; the three pull actions on `ec-portfolio-demo-api` only |
| `aws_iam_role_policy.ecs_task_execution_runtime_secrets` | `runtime-secrets-read` | `ssm:GetParameters` on the DB password and the JWT secret only; no `kms:Decrypt` (`alias/aws/ssm`) |
| `aws_iam_role_policy.ecs_task_execution_logs` | `api-task-logs-write` | `logs:CreateLogStream`, `logs:PutLogEvents` on the log group's streams only |
| `aws_ecs_task_definition.api` | family `ec-portfolio-demo-api` | `host` network, `EC2`, execution role only; the API's own task role is in [api_storage.tf](#carts-and-receipts-on-aws-230-229) |
| `aws_ecs_service.api` | `ec-portfolio-demo-api` in `ec-portfolio-demo` | `DAEMON`, launch type `EC2`, no desired count, no capacity provider strategy, no load balancer, no service connect, execute command off, AZ rebalancing off, no wait for steady state |

The names are the ones the Access IaC grants on (Phase 6C-4 ECS application permissions in `infra/terraform/access/README.md`); a different name fails with an AccessDenied. The three inline policies are the reviewed task execution role document (canonical `77dcb0cccd66dd1b32d4c59bd4a8ebbc1752c957f7b7f90c758aa2bcb9da3374`).

The DAEMON service is what the bootstrap's post phase relies on: every host that registers gets exactly one task, and the post phase waits for registration, then API readiness on `127.0.0.1:8080`, then configures the origin and reports `CONTINUE`.

| Container | Image | User | Listens on | Notes |
| --- | --- | --- | --- | --- |
| `valkey` | `valkey/valkey@sha256:16625369f78a3844287f298799bebb7f4e59d0f7f40e789779d60e890f3d4399` (the `8.1.9-alpine` linux/amd64 manifest) | `999:1000` | `127.0.0.1:6379` only | `--bind 127.0.0.1 --protected-mode yes --save '' --appendonly no`; health check `valkey-cli -h 127.0.0.1 -p 6379 ping` |
| `api` | the image in service, set by the [`api-release` workflow](#backend-release-the-api-release-workflow); Terraform keeps the rest of the container | `10001:10001` | `127.0.0.1:8080` only | starts after `valkey` is `HEALTHY`; `SERVER_ADDRESS=127.0.0.1`, `JAVA_TOOL_OPTIONS=-Djava.net.preferIPv4Stack=true`, `REDIS_HOST=127.0.0.1` |

- Both containers are essential, unprivileged, run with `no-new-privileges`, and log to the log group with the `awslogs` driver through the execution role (`ECS_ENABLE_AWSLOGS_EXECUTIONROLE_OVERRIDE=true`, Phase 6C-4b).
- The Valkey user comes from the image itself: its `/etc/passwd` reads `valkey:x:999:1000` (linux/amd64 manifest `sha256:16625369f78a3844287f298799bebb7f4e59d0f7f40e789779d60e890f3d4399`). The task definition pins that digest rather than the tag, because a tag is only resolved when the first task starts, which with the group at desired 0 is long after the apply. Neither user is 0, so the IMDS guard rejects both.
- The API's non-secret environment is the standalone host's, derived from the same resources `runtime_parameters.tf` uses. `DB_PASSWORD` and `APP_AUTH_JWT_SECRET` are ECS `secrets` that name the parameter ARNs; no secret value is in the task definition or the state.
- The API image is the On-Demand host's last-known-good release, pinned as a constant (a full Git SHA in the `IMMUTABLE` repository): Flyway migrates the shared RDS at startup, so a Spot task must run the same release.

### Expected plan delta when this is applied

`7 to add, 0 to change, 0 to destroy`: the seven resources above. With the Auto Scaling group at desired 0 the service places no task and no instance starts. Anything else is a blocker.

## Phase 6C-5b-1 EIP association ownership

Applied on 2026-10-01: the apply removed only the state entry (`0 added, 0 changed, 0 destroyed`). The live association, the EIP, Route 53 and CloudFront were unchanged, and the convergence plan reports `No changes`. Terraform stops owning the EIP association. The address itself and the DNS record that points at it stay managed.

| Address | After this change |
| --- | --- |
| `aws_eip.ec2_origin` | still managed: the allocation, its tags and its public IP |
| `aws_route53_record.origin_demo` | still managed: the `A` record to `aws_eip.ec2_origin.public_ip` |
| `aws_instance.demo` | still managed, unchanged |
| `aws_eip_association.ec2_origin` | `removed` with `destroy = false`: dropped from state only |

Phase 6C-5b moves the EIP between the On-Demand host and a validated Spot host as a reviewed operator step. While the association was in state, the first plan after such a move would propose re-attaching the EIP to the On-Demand host. `ignore_changes` cannot prevent that: the association ID changes, the read returns not found, and the resource is created again. `terraform state rm` would do the same as the `removed` block, but as an unreviewed manual step.

The apply makes no association call: no `DisassociateAddress` and no `AssociateAddress`. The live association (EIP to the On-Demand host) stays as it is until the separately approved cutover. From then on Terraform does not restore the association if it goes missing; putting the EIP back is part of the cutover runbook, not of a plan.

### Expected plan delta when this is applied

```
  # aws_eip_association.ec2_origin will no longer be managed by Terraform, but will not be destroyed
  # (destroy = false is set in the configuration)

Plan: 0 to add, 0 to change, 0 to destroy.
```

- In `terraform show -json` of the saved plan, `resource_changes` has exactly one entry that is not `no-op`: `aws_eip_association.ec2_origin` with `actions = ["forget"]`. Every other resource, in particular `aws_eip.ec2_origin`, `aws_instance.demo`, `aws_route53_record.origin_demo` and the CloudFront distributions, is `no-op`, and there is no output change.
- There is exactly one warning, with exactly this address:

  ```
  Warning: Some objects will no longer be managed by Terraform

  If you apply this plan, Terraform will discard its tracking information for the following objects, but it will not delete them:
   - aws_eip_association.ec2_origin
  ```

  Any other warning, or any other address in that list, is a blocker.
- In the `-json` UI stream of Terraform 1.16 the forget appears as a `planned_change` with `action` `remove` ("Plan to remove"). It is not counted in `change_summary`, whose `remove` counts destroys and must be `0`. A real destroy appears as `delete` and `1 to destroy`. Gate on the saved plan's `resource_changes` actions, not on the word "remove".
- A `delete` for the association means the `removed` block lost `destroy = false`. Stop.

After the apply the convergence plan reports `No changes` again. The `removed` block stays in the configuration and is a no-op from then on, with no warning.

### Drift after a cutover

Once the EIP is associated with a Spot host, a refresh shows the association-derived attributes of `aws_eip.ec2_origin` changing (`instance`, `association_id`, `network_interface`, `private_ip`, `private_dns`). The configuration sets none of them, so they are drift only, never a planned change. The convergence drift rule allows exactly these attributes for this one address; the exact list is confirmed at the first cutover. Any other change to `aws_eip.ec2_origin` (`domain`, `tags`, replacement, destroy) or any change to the Route 53 record is a blocker.

### Local validation without AWS credentials

```
terraform init -backend=false -input=false -lockfile=readonly
terraform fmt -check -recursive
terraform validate
```

## Phase 6C-5c-2 Spot origin EIP promotion

> Superseded by [P3-a2](#phase-6c-5c-p3-a2-single-eip-writer): new launches no longer promote themselves. This section records what that change removes.

A Spot host launched from the new launch template version moves the origin Elastic IP to itself, once, after Auto Scaling has accepted its `CONTINUE`. Until now that move was an operator step (Phase 6C-5b). The bootstrap still never associates the address: the post phase only leaves a `continue-accepted` marker and queues `ec-portfolio-spot-eip-promotion.service`, which runs `promote-origin-eip.sh` from the same runtime bundle (see the runtime README).

| Address | Change |
| --- | --- |
| `aws_iam_role_policy.ecs_spot_origin_eip_promotion` | new inline policy `origin-eip-promotion` on the Spot host role |
| `aws_s3_object.spot_runtime_bundle` | new object version: the bundle carries `promote-origin-eip.sh` and its unit (13 files) |
| `aws_launch_template.ecs_spot` | new version: the loader passes `EIP_ALLOCATION_ID` (`aws_eip.ec2_origin.allocation_id`) and pins the new bundle |
| `aws_autoscaling_group.ecs_spot` | `launch_template.version` moves to the new version; capacity is unchanged |

`origin-eip-promotion`:

| Sid | Action | Resource / condition |
| --- | --- | --- |
| `AssociateExactOriginEip` | `ec2:AssociateAddress` | `elastic-ip/<allocation of aws_eip.ec2_origin>` |
| `AssociateOriginEipToSpotHost` | `ec2:AssociateAddress` | `instance/*` with `ec2:InstanceMarketType = spot` and `ec2:InstanceProfile = ` the Spot host profile |
| `ReadOriginEipHolder` | `ec2:DescribeAddresses` | `*` (no resource-level permissions) |
| `ReadSpotGroupCapacity` | `autoscaling:DescribeAutoScalingGroups` | `*` (no resource-level permissions) |

- The same shape as the Apply permission set's `ECPortfolioOriginEipAssociation` for its Spot statement. The On-Demand host is `on-demand` and carries `ec-portfolio-demo-ec2`, so it is never a target; returning the address to it is the day-close's and the operator's job, not this role's.
- The current holder is not named. Reassociation needs no `ec2:DisassociateAddress`. Whether EC2 also authorizes the current holder on that path is not documented, so the promotion asks first with `associate-address --dry-run` and makes the real call only on `DryRunOperation`. An `UnauthorizedOperation` there ends the promotion with no association made, and the permission model is reviewed again; nothing is widened by reflex.
- Not granted: `ec2:DisassociateAddress`, a `network-interface` resource, any other address, any tag, profile or instance launch permission that would let a host widen the conditions.
- The promotion moves the address only while the group's desired capacity is at least 1 and this instance is `InService`, so a host that finishes after the night's scale-down does not take the address back. It never completes a lifecycle action, terminates or stops anything, or takes the ECS agent down: a failed promotion leaves a healthy host `InService` and the address with its current holder.

### Expected plan delta when this is applied

```
Plan: 1 to add, 3 to change, 0 to destroy.
```

- add: `aws_iam_role_policy.ecs_spot_origin_eip_promotion`.
- update in place: `aws_s3_object.spot_runtime_bundle` (`source_hash`, `version_id`), `aws_launch_template.ecs_spot` (`user_data`, `latest_version`), `aws_autoscaling_group.ecs_spot` (`launch_template[0].version` only).
- No change to `aws_eip.ec2_origin`, `aws_instance.demo`, `aws_route53_record.origin_demo`, the CloudFront distributions, the lifecycle hook or the group's `min_size`, `max_size` and `desired_capacity`. Any replace or destroy is a blocker.
- The Apply permission set already covers every call: `iam:PutRolePolicy` and `iam:GetRolePolicy` on the Spot role, the launch template version, the group update and the bundle object come from `ECPortfolioTerraformApplySpotFoundation`. The Plan permission set already reads the role's inline policies. No access root change is needed.

Apply only while the group is at desired 0 and no cutover is running. From then on every Spot launch promotes itself after `CONTINUE`; the operator-only mode of Phase 6C-5a and 6C-5b is gone for new launches. Returning to it is a revert of this change and an apply, which publishes a launch template version without `EIP_ALLOCATION_ID`; a host built from it installs no promotion unit.

### Verification at the first launch

The promotion's own dry run is the live verification of the Spot path of the role ("Spot path pending live verification" in the access README): the address moving to the new host after `InService` means EC2 answered `DryRunOperation` and the association was verified. On the host the outcome is in `/run/ec-portfolio-demo/`: `spot-eip-promoted`, or `spot-eip-promotion-failed` holding one reason word (for example `dry-run-unauthorized`). If the address does not move, the operator associates it as in Phase 6C-5b and the cause is investigated before the next launch.

## Phase 6C-5c measurement stack

Whether the Spot host can move from `t3a.medium` (4 GiB) to `t3a.small` (2 GiB) depends on host memory that no production metric reports, and measuring it on the production capacity would change the production task definition, which restarts the API on every host. `ecs_measurement.tf` and `iam_ecs_measurement.tf` add a separate stack that runs the same task beside production instead. No production file changes.

The stack is off on `main`. The switch is code, not a variable, so turning it on, switching the instance type and turning it off are each a reviewed pull request, `main` always matches what exists, and nobody's plan removes the stack by leaving a `-var` out:

```hcl
measurement_stack_enabled = false        # ecs_measurement.tf, locals
measurement_instance_type = "t3a.medium" # then "t3a.small"; anything else fails a precondition
```

The names are fixed by the Access IaC ("Phase 6C-5c measurement stack permissions" in the access README), which also holds the two role policies below as reviewed documents. The Apply and Plan customer managed policies of that change must be attached before the stack is enabled; otherwise the enable plan or apply stops with an AccessDenied.

### Resources (13, each `count = local.measurement_count`)

| Address | Name | Settings |
| --- | --- | --- |
| `aws_ecs_cluster.measurement[0]` | `ec-portfolio-demo-measure` | Container Insights disabled, no capacity provider |
| `aws_cloudwatch_log_group.measurement[0]` | `/ec-portfolio/demo/ecs/measure` | 7 days |
| `aws_iam_role.ecs_task_execution_measurement[0]` | `ec-portfolio-demo-ecs-task-execution-measure` | trusted by `ecs-tasks.amazonaws.com` only |
| `aws_iam_role_policy.ecs_task_execution_measurement[0]` | `measurement-task-execution` | image pull, the two task secrets, logs to the measurement group only |
| `aws_ecs_task_definition.measurement[0]` | family `ec-portfolio-demo-api-measure` | host network, EC2, no task role; containers below |
| `aws_ecs_service.measurement[0]` | `ec-portfolio-demo-api-measure` | DAEMON on EC2 in the measurement cluster, no execute command, no load balancer |
| `aws_iam_role.ecs_spot_measurement[0]` | `ec-portfolio-demo-ecs-spot-measure` | trusted by `ec2.amazonaws.com` only |
| `aws_iam_role_policy.ecs_spot_measurement[0]` | `measurement-host` | the production Spot role's agent, pull, bundle, token and lifecycle statements on the measurement cluster and group; the TLS archive read only |
| `aws_iam_instance_profile.ecs_spot_measurement[0]` | `ec-portfolio-demo-ecs-spot-measure` | the measurement host role only |
| `aws_launch_template.ecs_spot_measurement[0]` | `ec-portfolio-demo-ecs-spot-measure` | the production template's AMI, bundle version, Spot, standard credits, IMDSv2 hop 1, encrypted 30 GiB gp3, public IPv4 and security group; the measured instance type, the measurement profile and loader |
| `aws_autoscaling_group.ecs_spot_measurement[0]` | `ec-portfolio-demo-ecs-spot-measure` | `public_app`, min 0 / desired 0 / max 1 managed in code, capacity rebalance off, no `AmazonECSManaged` |
| `aws_autoscaling_lifecycle_hook.ecs_spot_measurement_launching[0]` | `ec-portfolio-demo-ecs-spot-measure-launching` | LAUNCHING, ABANDON, 3600 s (the production contract) |
| `aws_autoscaling_schedule.ecs_spot_measurement_backstop[0]` | `ec-portfolio-demo-ecs-spot-measure-backstop` | `30 0-11,16-23 * * *` Asia/Tokyo to 0/0/1 (see cost control) |

The task definition is derived from `local.ecs_api_container_definitions`, the container list `aws_ecs_task_definition.api` encodes, so the measurement runs the production API image and Valkey. Only three things change on them: every container logs to the measurement group under a `measure-` prefix, the API's `JAVA_TOOL_OPTIONS` gains ` -Xlog:gc,gc+init:stdout:uptime,level,tags`, and the API never gets the settings of two features. PAY.JP (settings and secrets of stage `on`): it stays on the mock provider, because its execution role cannot read the two secrets, and with PAY.JP it would run the reconciliation jobs on the production database. [Carts and receipts](#carts-and-receipts-on-aws-230-229): the task has no role to call AWS with, so it keeps the carts in Valkey and offers no receipts. So a measurement does not include the memory of the PAY.JP client and jobs or of the DynamoDB and S3 clients (not measured). Two non-essential helpers join them, both on the pinned Valkey image as `65534:65534`, read-only, no capability, no new privileges, no port, 16 MiB reserved and 32 MiB hard:

- `memory-probe`: `ecs-memory-probe.sh` (Phase 6C-5c S0);
- `load-driver`: `ecs-measurement-load.sh`, started after the API container starts (runtime README).

Preconditions stop the enable plan if the production task definition is no longer exactly `api` and `valkey`, if the measurement API image differs from production, if the API lacks exactly one GC option, or if any container logs elsewhere. The reservation is 1,184 MiB (production 1,152 plus 2 × 16); at evaluation the helpers' own usage is subtracted per container from the task metadata.

### Isolation from production

| Path | Separation |
| --- | --- |
| Measurement host → production cluster | `ECS_CLUSTER` is the measurement cluster (loader → bootstrap), and the bootstrap checks the cluster it registered with. The host role may register with the measurement cluster only |
| Production host → measurement cluster | the production role registers with the production cluster only |
| Production DAEMON ↔ measurement host | each service places only on its own cluster's instances |
| Capacity provider | none on the measurement cluster; the production provider is bound to the production group ARN |
| Task logs and execution role | the measurement task uses neither the production execution role nor `/ec-portfolio/demo/ecs/api`; observers and the cutover proof that read it never see a measurement event |
| Shared, referenced only | VPC, subnet `public_app`, security group `ec2_origin`, RDS, three SSM parameters, the API image, the runtime bundle version, the origin TLS archive, the AMI. The measurement plan gate requires each of these to be a no-op |

### No path to the origin Elastic IP

| Layer | Control |
| --- | --- |
| Loader | the measurement launch template renders `EIP_ALLOCATION_ID_VALUE=""`; a precondition requires that and no `eipalloc-` anywhere in the loader |
| Bootstrap | with an empty allocation it neither installs nor queues the promotion unit, and `promote-origin-eip.sh` refuses to run (runtime tests) |
| Host role | no `ec2:AssociateAddress`, `ec2:DisassociateAddress` or `ec2:DescribeAddresses` |
| Operator policy | the Spot statement of `ECPortfolioOriginEipAssociation` requires the production Spot instance profile, which a measurement host never carries |
| Plan gate | PG5 decodes the loader; PG1/PG2 keep `aws_eip.ec2_origin` a no-op |
| Run | the operator records the association before a run and stops the run (desired 0) if it changes |

### Access from a measurement host

The host uses the production Spot host's subnet, public IPv4 and security group, so every path below is one the production Spot hosts already use. No rule is added.

| Target | Network | Identity | Proven at run time by |
| --- | --- | --- | --- |
| RDS (private) | egress 3306 to the RDS security group, whose ingress names `ec2_origin` | DB master user, `DB_PASSWORD` from SSM, `sslMode=verify-full` | readiness UP, which includes `db` |
| SSM parameters | 443 | execution role `ssm:GetParameters` (2), host role `ssm:GetParameter` (verification token); `alias/aws/ssm`, no KMS grant needed | the task starts; the local origin smoke passes |
| ECR | 443 | execution role pull (and the host role, as in production) | the API container runs |
| S3 bundle and TLS archive | 443 | host role `s3:GetObjectVersion` / `s3:GetObject` | the bootstrap pre phase completes |
| CloudWatch Logs | 443 | execution role, the measurement group only (`ECS_ENABLE_AWSLOGS_EXECUTIONROLE_OVERRIDE`) | streams appear in the measurement group |

A host is `InService` only after the bootstrap's post phase proved registration with the measurement cluster, API readiness (`db` and `redis`), and the local HTTPS end-to-end check, and reported `CONTINUE`.

### Load and database limits

- The load driver sends GET requests only, to four public read-only paths, at most 2 per second (1,200 s, at most 2,400 requests per run), one at a time, and stops itself on 5 consecutive failures or more than 5 % 5xx and errors in a minute.
- The measurement API adds one Hikari pool (default 10 connections) to the database; the driver opens none. Flyway runs at startup but has nothing to apply: the image is the production one.
- The operator ends a run (desired 0) when RDS `CPUUtilization` (5-minute average) exceeds 50 % or `DatabaseConnections` exceeds 40.

### Cost control

The measurement budget is 0.30 USD including tax for the whole measurement. Hourly cost while a host runs: `t3a.medium` Spot 0.0211 + public IPv4 0.005 + gp3 30 GiB 0.00395 = 0.03005 USD (0.0331 with tax); `t3a.small` 0.01995 (0.0219). Logs are about 3 MB per run. With nothing running the stack costs nothing.

| Control | Where |
| --- | --- |
| One host at most | `max_size = 1` |
| Desired back to 0 in code | `desired_capacity = 0` without `ignore_changes`: a host left running shows up in the next plan |
| Backstop | the scheduled action returns the group to 0/0/1 at minute 30 of every hour outside 12:00–16:00 JST, every day. A host raised inside the run window (weekdays 12:05–16:30) ends by 16:30; one raised outside it ends within the hour, weekends included. The worst case of a host left running is about 5 hours, 0.165 USD with tax |
| Run window | weekdays 12:05–16:30 JST: after the certbot timer (02:00 and 14:00 UTC plus up to an hour) and inside the database's running hours |
| Per run | at most 1.5 hours, at most 2 runs a day |
| Whole measurement | stop and ask again at 9 instance-hours or 0.30 USD estimated, whichever comes first |

Planned: two `t3a.medium` and two `t3a.small` runs of 1.25 hours, 0.134 USD before tax, 0.148 with tax. The monthly budget of 30.30 USD keeps room: the current forecast is 26.19 (28.39 with contingency), and the 0.30 cap brings it to 26.49 (28.69).

### Plans and the gate

Every saved plan of this stack goes through `scripts/measurement-plan-gate.sh` before apply. The enable mode also compares both role policies with the reviewed documents of the access README:

```sh
terraform show -json "$PRIVATE_DIR/measurement.tfplan" > "$PRIVATE_DIR/measurement.plan.json"
scripts/measurement-plan-gate.sh enable "$PRIVATE_DIR/measurement.plan.json" \
  --reviewed-host-policy "$PRIVATE_DIR/measurement-host.json" \
  --reviewed-exec-policy "$PRIVATE_DIR/measurement-task-execution.json" \
  --allow-drift <address expected to drift, if any>
```

| Change | Mode | Expected plan |
| --- | --- | --- |
| This change (switch off) | `merge` | `No changes.` |
| `measurement_stack_enabled = true` | `enable` | `Plan: 13 to add, 0 to change, 0 to destroy.` |
| `measurement_instance_type = "t3a.small"` | `switch` | `Plan: 0 to add, 2 to change, 0 to destroy.` (launch template version, group's template version) |
| `measurement_stack_enabled = false` | `teardown` | `Plan: 0 to add, 0 to change, 13 to destroy.` |

Any other change, any replace, any production change, output change or unlisted drift fails the gate; the plan is then kept as evidence and not applied. After each apply a convergence plan reports `No changes`.

### Teardown

1. Before: the evidence and checksums of every run are saved locally (the log group is deleted with the stack); the group is at desired 0 with no instance; the measurement cluster has no container instance and no running task; the Elastic IP association is unchanged.
2. A pull request sets `measurement_stack_enabled = false`; its saved plan passes the gate in `teardown` mode (exactly the 13 deletes), is applied, and the convergence plan reports `No changes`. A `DeleteCluster` that fails on a remaining container instance is a STOP.
3. After: the cluster is inactive or absent, the group, launch template, roles, profile and log group are gone, the task definition family is `INACTIVE` only, and `Name=ec-portfolio-demo-ecs-spot-measure` instances are terminated with no volume left.
4. The Access IaC change that removes both customer managed policies, then a change that removes these files and the load driver.

Emergency stop at any time: `aws autoscaling update-auto-scaling-group --auto-scaling-group-name ec-portfolio-demo-ecs-spot-measure --desired-capacity 0`.

### Local validation without AWS credentials

- `terraform fmt -check -recursive` and `terraform validate`.
- `scripts/measurement-plan-gate.test.sh`: the gate on synthetic plans of every mode and on mutants that must each fail.
- `../../runtime/demo/ecs-measurement-load.test.sh` (`--image` in CI) and `ecs-memory-probe.test.sh`.
- Offline, outside the repository: `terraform test` with a mocked AWS provider plans this root from a synthetic state with the switch as a variable. Off, the plan is the same set of no-op resources as `main`; on, it adds exactly the 13 resources and leaves every production resource a no-op, the gate passes in `enable` mode and both rendered role policies match the reviewed documents canonically; off again, it deletes exactly the 13. This is a synthetic plan, not an AWS plan: it cannot show drift, replacements or provider-side diffs, and a mocked provider does not mark the launch template's `latest_version` unknown, so the `switch` delta is only checked by the real plan.

### Open points

- The new resources' provider calls were mapped from their production equivalents, not traced: a missing permission stops the first apply with an AccessDenied, which is a STOP. At desired 0 a partial apply launches nothing.
- The measurement task definition is derived from the production one as Terraform last read it back. Whether its first convergence plan is clean is known only after the enable apply.
- Whether `/proc/meminfo` in a container shows the host on this AMI, `t3a.small` Spot capacity, and the database's real `max_connections` are measured, not assumed.

## Phase 6C-5c cold standby control plane (P3-a)

The orchestration that will run the Spot origin on weekdays 08:00–22:00 JST with the stopped On-Demand host as cold standby. This step creates it **inert**: nothing it adds can start, stop, scale, move the Elastic IP or send a command, and the four existing schedules (09:50 / 10:00 / 17:00 / 17:10) keep running the service as before. Turning it on is the separate cutover step.

### Resources (25)

| File | Resources | State after apply |
| --- | --- | --- |
| `runtime_orchestration.tf` | control table `ec-portfolio-demo-runtime-control`; roles `-runtime-orchestrator`, `-runtime-eip-writer`, `-runtime-events` and their inline policies (`runtime_iam.tf`); state machines `-day-open`, `-ready-check`, `-day-close`, `-origin-guard`, `-od-standby`; rules `-origin-guard-signals`, `-spot-capacity-unavailable`, `-runtime-orchestration-failed` with 4 targets; schedules `day-open` 07:15, `ready-check` 08:00, `day-close` 22:00, `origin-guard-tick` every 30 minutes 08–21 (MON–FRI) | table empty, every schedule and rule `DISABLED`, no execution |
| `runtime_documents.tf` | SSM documents `-od-readiness`, `-spot-smoke` (no `permissions`, no association) | never sent |

`compute.tf` adds `prevent_destroy` to the origin Elastic IP (no plan diff). Every state machine starts with `ArmGate`: without a `mode` item that an operator armed (`enabled`, `scope`, `approvalRef`), and with `maintenance` present, it fails before any write. The definitions in `state-machines/` are generated by `scripts/runtime-asl-build.py`; CI checks that the committed files are exactly its output.

### Plans and the gate

The saved plan is made with the Plan profile from a clean checkout of the reviewed commit, goes through `scripts/cold-standby-plan-gate.sh`, and is then applied, unchanged, with the Apply profile:

```sh
terraform plan -input=false -lock-timeout=60s -out="$PRIVATE_DIR/p3a.tfplan"
terraform show -json "$PRIVATE_DIR/p3a.tfplan" > "$PRIVATE_DIR/p3a.plan.json"
COLD_STANDBY_TERRAFORM=<terraform 1.16.0 binary> \
  scripts/cold-standby-plan-gate.sh p3a "$PRIVATE_DIR/p3a.tfplan" "$PRIVATE_DIR/p3a.plan.json" <sha256 of the 12-digit account id>
# review, then right before the apply:
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3a.tfplan" <saved_plan_sha256> <source_commit>
terraform apply -input=false -lock-timeout=60s "$PRIVATE_DIR/p3a.tfplan"
```

The account digest comes from the reviewed baseline, not from the plan. Expected: `Plan: 25 to add, 0 to change, 0 to destroy.` The gate:

- runs `terraform show -json` on the saved plan itself (without AWS variables) and rejects a plan JSON that is not exactly that output;
- accepts exactly the 25 creates with the values the reviewed source renders to (state machine definitions, IAM and trust documents, SSM content), no replace, delete, import or move, every existing resource and output a no-op, and only the listed drift fields;
- requires every new schedule and rule to be `DISABLED`, known at plan time;
- lets AWS provider 6.62.0 leave unknown only the settings it computes and the source does not set, by exact address (`PROVIDER_COMPUTED_UNKNOWN` in `scripts/cold-standby-plan-addresses.json`): logging, tracing, encryption and version description of the five state machines, `inline_policy` of the three roles, point-in-time recovery and global secondary indexes of the table. Each must be unknown as a whole with no planned value; any other unknown of a checked setting, or a planned value that turns one on, is a rejection. The database's `latest_restorable_time` may drift with its `status`, as in the measurement stack plans;
- requires the Demo source to be committed and unchanged while it runs (the Demo root and `infra/runtime/demo`, which the Spot bundle and the measurement commands are read from; tracked, staged or untracked changes), and records the commit, the account digest, the Terraform version and the digests of the saved plan and of the plan JSON.

`verify` checks, right before the apply, that the saved plan still has the reviewed digest and the checkout is still the reviewed commit with a clean Demo source. Terraform itself refuses a saved plan whose state changed after it was made. Any rejected plan is kept as evidence and not applied. After the apply a convergence plan reports `No changes`, and a read-only check confirms the four new schedules and three rules are `DISABLED`, no state machine has an execution, and the On-Demand host, Elastic IP, database, Spot group and the existing schedules are as before.

Because those settings are final only after the apply, the read-only check after it also reads them back:

- each role: its inline policies are exactly its reviewed `aws_iam_role_policy`, no managed policy is attached, no permissions boundary;
- each state machine: logging `OFF` with no destination, tracing disabled, encryption `AWS_OWNED_KEY`, no published version;
- the table: point-in-time recovery disabled, no global or local secondary index, streams disabled, AWS owned encryption, deletion protection on;
- the four schedules and three rules `DISABLED`, the 25 new resources and nothing else, and every existing resource as before.

No state machine is started by hand and no rehearsal runs after this apply. The live check of the On-Demand public IPv4 condition (V2-B), which the orchestrator policy depends on, is a prerequisite of the rehearsal step (P3-b), not of this one; until it has passed, nothing after P3-a starts. If it shows that the condition must change, the policy change gets its own plan and gate before P3-b.

### Local validation without AWS credentials

- `scripts/runtime-asl.test.mjs` and `runtime-asl.mutation.mjs`: the five definitions against fixtures, with mutants of every write fence and the arming gate.
- `scripts/ssm/ssm_test.py` and `scripts/runtime-iam.test.py`: the SSM documents and the runtime IAM documents.
- `scripts/cold-standby-plan-gate.test.sh` and `cold-standby-plan-gate.mutation.sh`: the gate on synthetic plans and on mutants of each of its checks.
  - In CI the mutants run in eight shards (`--shard I/8 --report FILE`, round robin over the fixed mutant list), side by side with the offline suite job; the mutation scope is a job of its own. Each mutant runs in a fresh fork of an untouched process: its recorded killer test alone first, and the whole suite, in a process that ran no mutant code, when that does not kill it. Each shard also runs the control, the whole suite on the unmodified gate. `scripts/cold-standby-plan-gate.shards.py` accepts the run only with all eight reports from the same commit, each mutant reported once, every control passed and every mutant killed.
  - The recorded killers (`scripts/cold-standby-plan-gate.killers.json`) are, for each mutant, the test that killed it in the last recording run (`--mutation --record-killers FILE`): its recorded killer run alone, or the first failing test of the whole suite for a mutant with no record. The run writes them only when every mutant is killed. A pull request that adds plan gate mutants records them again in the same pull request: a mutant with no record runs the whole suite in every shard, and each shard's log line `Killed by the recorded killer alone: a; by the whole suite: b` shows a stale record as b greater than 0. They only order the tests: only an assertion failure kills a mutant, so a killer that passes, errors or crashes leaves the verdict to the whole suite. A recorded killer that is no longer a test of the suite, or that fails alone on the unmodified gate, is not used; a mutant with no record runs the whole suite; a malformed record fails the run. `scripts/cold-standby-plan-gate.mutation.test.py` tests the runner on a synthetic gate and suite.
  - Measured on 2026-12-15 with the same 650 mutants, one run each (main `666356e` push run 49362998238, PR #191 run 49455535766): the same 650 mutant IDs, none missing or duplicated, every per-mutant verdict identical; slowest shard 1974 → 166 s; cold standby path (first cold standby job start → last end) 36.4 → 3.1 min; runner time of the cold standby jobs 189.3 → 17.8 min.
  - On 2026-12-19 (main `9454114`, dispatch run 50454615490) 177 of the 827 mutants had no record, because the changes after the 2026-12-15 recording (P3-c4, P3-c5, the runtime posture and `spot-bundle`) added mutants without recording them: the eight shards reported 650 mutants killed by their recorded killer alone and 177 by the whole suite, and the cold standby path took 28.2 min again. The killers were recorded again for all 827 mutants (locally, the same runner: 827 killed, 650 records unchanged, none missing); a full local run with the new record killed all 827 by their recorded killer alone. Measured on 2026-12-21 with the new record (#201, one run each: PR run 50705364786 and main `8b5b36b` push run 50707434122): all 827 killed by their recorded killer alone, none by the whole suite; cold standby path 4.2 and 4.1 min; slowest shard 3.8 and 3.5 min.
  - #200 (the `spot-bundle` measurement contract) adds 35 mutants and records them in the same change: 861 records, the 827 above less the old record of one renamed scope mutation plus the 35 new ones. The times above are for the 827.
  - #203 (P3-c6) adds 63 mutants (17 checks, 46 scope) and records them in the same change: 924 records, the 861 above unchanged and none missing. A full local run with the new record killed all 924 by their recorded killer alone.
  - #204 (P3-c7) adds 57 mutants (15 checks, 42 scope) and records them in the same change: 981 records, the 924 above unchanged and none missing. A full local run with the new record killed all 981 by their recorded killer alone.
  - #208 (P3-c9) adds 56 mutants (17 checks, 39 scope) and records them in the same change: 1037 records, the 981 above unchanged and none missing. A full local run with the new record killed all 1037 by their recorded killer alone.
  - #213 (the database's patch version) adds 11 mutants (1 check, 10 scope) and records them in the same change: 1048 records, the 1037 above unchanged and none missing. The local run that recorded them killed all 1048: the 1037 by their recorded killer alone, the 11 new ones by the whole suite.
  - P3-c8 (#205, #213, #214, #220, #222) adds 76 mutants (20 checks, 56 scope) and records them in the same change: 1124 records, the 1048 above unchanged and none missing.
  - The backend release modes add 76 mutants (56 checks, 20 scope) and record them in the same change: 1200 records, the 1124 above unchanged and none missing.
  - The rule for a role's copy of its policies adds 17 mutants (6 checks, 11 scope) and records them in the same change: 1217 records, the 1200 above unchanged and none missing.
  - `api-storage`, `api-storage-settle` and `api-switch` (#230, #229) add 63 mutants (39 checks, 24 scope) and record them in the same change: 1440 records, none missing. The local run killed all 1440.
  - `definitions` (#252) adds 19 mutants (9 checks, 10 scope) and records them in the same change. The local run killed all 19 with the mode's own tests.
  - `documents` (#253) adds 17 mutants (8 checks, 9 scope) and records them in the same change: 1577 records. The local run killed all 17, and the 19 above again, with the two modes' own tests.
  - `scripts/cold-standby-plan-gate.scope.sh` skips the mutants for a change whose every path is known not to be read by the gate or its suite. The Demo files it skips are listed one by one, so a new Demo file is unknown. Gate paths, unknown paths, schedules and manual runs run all of them. `scope.test.sh` checks the scope's gate list against what the exporter, the gate and the suite read (`scope.references.py`).

### Open points

- Later steps each have their own change and approval: the scheduler and alert permissions, the On-Demand public IPv4 check (V2-B) before any rehearsal, rehearsals, and the cutover that disables the two legacy start schedules and enables the new ones.
- The new resources' provider calls were checked against the deployed permission sets (read-only), not traced: a missing permission stops the apply with an AccessDenied, which is a STOP. Everything created before it stays inert.
- The gate's `terraform show` and Git calls are exercised offline with stand-ins; their first real run is the P3-a plan. A failure there is a rejection, never a pass.

## Phase 6C-5c P3-a2: single EIP writer

Removes the second automated writer of the origin Elastic IP before any rehearsal can launch a Spot host. Until now a host moved the address to itself after `CONTINUE`, with no view of the arming, `maintenance`, lease, `ready#` attestation and daily move limit that fence `origin-guard`. A replacement finishing its bootstrap while the On-Demand host is the origin would take the address back. `capacity_rebalance = true` is the other half: the workflows' `SnapshotGate` refuses a group that has it, so nothing past `ArmGate` runs until it is off, and it is the loop that took the origin down on 2026-10-13.

### Plan delta

```
Plan: 0 to add, 2 to change, 1 to destroy.
```

| Address | Change |
| --- | --- |
| `aws_launch_template.ecs_spot` | new version: the loader's `EIP_ALLOCATION_ID_VALUE` becomes empty, and no other line of it changes |
| `aws_autoscaling_group.ecs_spot` | `capacity_rebalance` to `false`, `launch_template[0].version` to the new version; capacity stays 0/0/2 |
| `aws_iam_role_policy.ecs_spot_origin_eip_promotion` | destroyed: the Spot host role has no `ec2:AssociateAddress` any more |

The only output that changes is `ecs_spot_launch_template_version`. The runtime bundle does not change: `promote-origin-eip.sh` and its unit stay in it unused, because removing them would publish a new bundle and a new measurement launch template for no behaviour. With an empty allocation the bootstrap installs no promotion unit and the script refuses to run, the path every measurement host has already taken. A host still leaves `spot-continue-accepted`, which `spot-smoke` requires.

After this, the origin Elastic IP is written by the operator (`ECPortfolioOriginEipAssociation`) and by `origin-guard`, which still has no execution. An interrupted host is still replaced, because desired capacity stays at one while the workflows run; a rebalance recommendation is only recorded.

### Plans and the gate

Same flow as P3-a, with the mode `p3a2`, while the group is at desired 0 and outside the legacy windows:

```sh
scripts/cold-standby-plan-gate.sh p3a2 "$PRIVATE_DIR/p3a2.tfplan" "$PRIVATE_DIR/p3a2.plan.json" <sha256 of the 12-digit account id>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3a2.tfplan" <saved_plan_sha256> <source_commit>
```

The gate accepts exactly those three changes: the loader differs in the allocation line alone and starts from version 4, the deletion is of `origin-eip-promotion` on the Spot role because the source no longer has it, every other resource is a no-op with its refreshed values, and no other output moves. The real provider's unknown shape is first seen in the real plan; a difference is a rejection, not a pass.

The first plan with a saved state after P3-a also reports the refresh of five P3-a resources in `resource_drift`, which a text plan does not show because nothing in the plan depends on them. No apply has stored what a refresh reads for them yet. Only the `p3a2` mode accepts these, through `P3A2_DRIFT_RULES` and only with the exact change below, and the `p3a` mode and every other P3-a resource still reject any drift.

| Address | Refresh | Also required |
| --- | --- | --- |
| `aws_iam_role.runtime_orchestrator`, `runtime_eip_writer`, `runtime_events` | `inline_policy`: `[]` to one policy | same name and semantically equal JSON as the separate `aws_iam_role_policy` on that role, which stays no-op; `inline_policy` is not configured |
| `aws_ssm_document.od_readiness`, `spot_smoke` | `permissions`: `null` to `{}` | the reviewed document name; `permissions` is not configured; any share is a value and fails |

The Apply permission set covers every call through `ECPortfolioTerraformApplySpotFoundation` (`iam:DeleteRolePolicy` on the Spot role, the template version, `autoscaling:UpdateAutoScalingGroup`). No access root change is needed.

### Rollback

A revert and an apply: a further template version with the allocation, `capacity_rebalance = true` and the policy again. Nothing runs on the group at desired 0, so neither direction touches the service. It is not expected to be needed: it brings back the 2026-10-13 failure and the second writer.

## Phase 6C-5c P3-a3: On-Demand readiness boot race

`od-standby` sends `od-readiness` as soon as SSM reports the host Online. Boot convergence can still be running then, and the document answered that the same way as a broken host: exit 1, `Failure`, mode `degraded`, then the next tick stops the host. Each cycle spends one of the three daily starts. A healthy cold boot could therefore fail the failover and repeat until the cap. The real timing is NOT VERIFIED; the offline replay on `c0f4156` reproduces the path once the document answers that way.

### The change

The document reports a boot still converging as its own result (see [the contract](scripts/ssm/ssm-contract.md)), and `OdReadiness` alone waits for it:

```
OdReadinessRead
  Success, 0, in time                       -> AttestOd
  Pending/InProgress/Delayed, polls < 36    -> OdReadinessWait
  Failed, 75, NOT_READY line, rechecks < 24,
    before odBootAt + 20 min                -> OdReadinessRecheck (rechecks + 1)
                                                 -> Wait 30 s
                                                 -> OdReadinessRecheckGate: before odBootAt + 20 min
                                                 -> FenceOdReadiness -> SendCommand
  anything else                             -> Failure
```

- **Bounds:** at most 24 re-sends, each cycle at least 40 s, so the limit is reached after 16 minutes at the earliest, and the existing absolute deadline of `odBootAt` + 20 minutes applies to every step. A success after it is still a failure. The unit's own `TimeoutStartSec` is also 20 minutes, so a slower boot fails here.
- **Workflow timeout:** the deadline is not extended. From `StartOd` the worst case stays 20 minutes to the proof, 7 to see the promotion and 6 for `OdEndToEnd`; with up to 7 minutes before `StartOd` that stays inside the 45-minute `od-standby` timeout.
- **Fences:** every re-send passes `FenceOdReadiness`: no `maintenance` item, current arming and approval, mode exactly `failover-prep`, this execution's lease and the write window. Any of them gone means `Failure`, with no further command.
- **Lease:** it stays held while waiting, so a run that started a host keeps the only right to act on it. `origin-guard` runs that need the lease give up after their 2-minute wait with no write, as they already do during a long readiness poll; see below for what that costs.
- **Taking the lease:** the first `ReacquireReadiness` can lose to a guard signal holding the lease for seconds. It now waits (up to 6 attempts, 20 s apart, before the same deadline) and each attempt re-checks arming, maintenance and mode. If it stays busy it takes `Failure`, which never adopts a live lease. Before, this ended the run with no cleanup.
- **Unchanged:** `StartOd` and `RecordStart` are not on the path, so no second start and no extra daily count. `OdEndToEnd`, `SuperviseOdReadiness`, `RefreshOdReadiness`, `RestoreOdEndToEnd`, `MorningOdReadiness` and every Spot command treat exit 75 as a failure, because the host has proved convergence or is not an On-Demand boot. No new EIP writer; only `origin-guard` associates the address.

### Signals during the wait

Replayed offline with both workflows on one store (`leaseRaceTests`), final state for a prepare already running:

| While the lease is held | `origin-guard` | Outcome |
| --- | --- | --- |
| Interruption warning | gives up, no write, not recorded | the host is gone 2 minutes after the warning, so the promotion sees it and OD takes the EIP. A signal within the guard's 2-minute wait of the release is recorded |
| The same, with the host still `InService` at the promotion | gives up | `origin-guard` treats the host as recovered, keeps it and stops OD; when the host goes, its ECS task event or at the latest the next tick requests `prepare`. It costs a start and up to 30 minutes, and needs AWS to terminate more than 60 s late. The group has no terminate lifecycle hook, so no other signal fires |
| Rebalance | gives up, not recorded | advisory only: nothing boots or stops. A failback within 30 minutes cannot see it |
| Replacement launch | gives up, not counted | OD still promotes; the launch loop breaker counts later than it would |
| Tick | read-only with no holder; gives up with an attested holder | no write |
| Failing host holding the EIP | no write | the EIP moves only after the OD proof, through `origin-guard` |

Recovery does not depend on the lost signals: `Reconcile` works from the holder and the instance states it reads.

Re-acquiring on every cycle was replayed too. It records those signals, but adds 2 lease transactions per cycle and lets `origin-guard` flip the mode to `spot-active` and stop OD in the middle of a boot, which the promotion check otherwise does once at the end, with the proof available.

Two gaps found in this review are closed by [P3-a4](#phase-6c-5c-p3-a4-failover-recovery-safety).

### Plan delta

```
Plan: 0 to add, 4 to change, 0 to destroy.
```

| Address | Change |
| --- | --- |
| `aws_ssm_document.od_readiness` | `content`; new version |
| `aws_ssm_document.spot_smoke` | `content`; new version. It embeds the same source; its checks do not change |
| `aws_sfn_state_machine.runtime["od_standby"]` | `definition`: the recheck, the lease retry, and `DocumentVersion` 2 on its 8 commands |
| `aws_sfn_state_machine.runtime["day_open"]` | `definition`: `DocumentVersion` 2 on its 4 commands |

`day_close`, `origin_guard` and `ready_check` send no command and do not change. No IAM changes: `ssm:SendCommand` names the document without a version, `ssm:GetCommandInvocation` already returns stdout, `ECPortfolioTerraformApplyColdStandby` already allows `ssm:UpdateDocument` and `ssm:UpdateDocumentDefaultVersion` on these two documents, and `ECPortfolioTerraformApplyRuntimeOrchestration` allows `states:UpdateStateMachine` on these machines.

`aws_sfn_state_machine.runtime` now depends on both documents. A failed document update leaves the definitions pinned to version 1, which still exists, and a definition pinned to 2 cannot be written before version 2 exists. If it did run first, `SendCommand` is refused and the run fails closed. Nothing runs either way while `mode` is unarmed. The new `depends_on` is not a resource change.

### Plans and the gate

Same flow as P3-a2, with the mode `p3a3`:

```sh
scripts/cold-standby-plan-gate.sh p3a3 "$PRIVATE_DIR/p3a3.tfplan" "$PRIVATE_DIR/p3a3.plan.json" <sha256 of the 12-digit account id>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3a3.tfplan" <saved_plan_sha256> <source_commit>
```

The gate accepts exactly those four updates and every other resource and output unchanged. Each document must be stored at version 1 with `content` equal to the reviewed source, and only `default_version`, `document_version`, `hash`, `latest_version` and `parameter` unknown, as AWS provider 6.62.0 plans them. Each definition must equal the reviewed render, pin version 2 on all its commands, and name both documents. The source must order the definitions after the documents.

The convergence after P3-a2 was never applied, so the stored `aws_iam_role.ecs_spot` still lists the deleted `origin-eip-promotion` and each plan reports it in `resource_drift`. Only this mode accepts that drift, and only when the single removed policy has that name, every other policy is identical, and the separate policy exists nowhere in state or source. The backstop `start_time` keeps its existing rule.

### After the apply

Read back both documents at version 2 and `Active`, with the content's SHA-256 equal to the source, then run a convergence plan and expect `No changes`. A real boot through this path is verified only by a rehearsal.

### Rollback

A revert and an apply: the definitions pin version 1 again, which still exists, and the documents move on to version 3 with the old content. No host runs either during the change.

## Phase 6C-5c P3-a4: failover recovery safety

Applied together with P3-a3, which has not reached AWS. Two defects, both present since P3-a and reproduced by replay on `c0f4156`.

### Orphaned failover-prep

A prepare that ended without `Failure` left mode `failover-prep`, and `Reconcile` has no branch for it: it ends in `Done`, so OD ran without the EIP until the day closed.

**Direct failures.** `BootChoice` and `SsmOnlineChoice` running out now take `Failure`, like every other failure on that path: mode `degraded`, lease free, no EC2 or EIP write. The next tick asks to stop OD and then to prepare again, within the daily limit.

**Detection.** It covers what cannot reach `Failure`: a timed-out execution, a lease busy past the retry, the `A1` path, and maintenance or disarming during the run. No runtime role can read an execution's status, and none is added. The evidence is what the run can no longer do:

| Evidence | Proves | Does not prove |
| --- | --- | --- |
| `mode = failover-prep` | a prepare entered it | that the run is alive |
| `odStartedAt` | the run that wrote it started no later; its write window ends within 2700 s of it, enforced by every fence and argument guard, and a redrive is refused | anything about a later run |
| `lock#runtime` | exclusivity, atomically | absence does not mean no run: the boot wait holds no lease |
| `run#` | the key was used | that the run finished |
| `ready#` | a proof at a time | liveness; not used here |
| arming, maintenance | whether a write may happen | liveness |

The prepare is quiet 80 minutes after `odStartedAt`: 2700 s for `od-standby`, 1800 s for the `origin-guard` child it may have started last, and 300 s of margin. A test ties this to the Terraform windows. The longer `day_open` and `day_close` windows are not in the sum on purpose: only the prepare path can return to `failover-prep` after waiting without the lease, which a test enumerates, and every other writer needs the lease this cleanup takes.

```
Reconcile: failover-prep, holder is not OD, odStartedAt present, quiet
  -> BootstrapOrphan -> Bootstrap (never takes a live lease; fences arming, maintenance, approval)
  -> re-read holder and day: anything changed -> Release, no write
  -> one transaction: mode failover-prep -> degraded, odStartedAt unchanged, orphanClearedAt recorded
  -> Release. The next ticks use the existing paths
```

It makes no EC2, EIP or `StartInstances` call, and no attestation is read or written.

| State past the quiet time | Result |
| --- | --- |
| EIP on OD | not cleared; the existing proof path runs, OD is not stopped |
| EIP on Spot, OD running | `degraded`, then only stopping OD is asked; the EIP stays. With that Spot still `InService` nothing is asked: each tick ends `FAILED` and OD keeps running (#206, "Operator recovery" below) |
| EIP on Spot, OD stopped | `degraded`, nothing starts |
| no EIP holder, OD running or stopped | `degraded`, then stop and prepare, within the daily limit |
| a live lease, of a dead or live run | nothing; the run fails in `BootstrapBusy` and a later tick retries |
| arming off, maintenance | `NotArmed`, nothing; cleared by a later tick once it is back |
| no `odStartedAt` today | `Runtime.ManualRecovery`, nothing |

**What this cannot do.** It is time, not an observation of the run, so recovery is late: 80 minutes, then the next `Reconcile`, the stop and the new boot. `Reconcile` runs on an accepted signal or on `origin_guard_tick`, every 30 minutes from 08:00 to 21:30 JST on weekdays, so the wait is at most 30 minutes only inside those hours. A prepare after about 20:40 is not quiet before `day_close` at 22:00, which closes it from `failover-prep` instead. In the rehearsal scope nothing but a manual run reaches it. `TIMED_OUT` and `FAILED` already reach the alert topic, so an operator can act sooner.

**Manual recovery.** Needed for `Runtime.ManualRecovery`, for the daily limit of 3 starts reached in `degraded` with no holder, and for a holder on OD whose proof keeps failing. Check the holder, the host and the failed execution's history, then set the state with the Operator permission set.

### Failures of runs that do not own the transition

Any run failing during a prepare could mark it degraded, which cancelled a healthy recovery: `MarkDegraded`, the next tick stops OD, and a start is spent. Replayed before the fix:

| While a prepare is under way | Result before |
| --- | --- |
| A second prepare past the gate, which the shared signal rule makes likely by starting `od-standby` directly and through `origin-guard` | its `FailoverMode` fails, and it marks the first run's prepare degraded |
| An event-started `od-standby`, a supervise child, a `day_open`, or a tick failing on a read in the boot wait | degraded |
| A launch signal failing on a read after taking the lease | ended in `Failed` holding the lease, so the prepare could not re-acquire it |

Now only the owner may mark it: in `od-standby` the run whose `FailoverMode` or `FailbackMode` succeeded, in `origin-guard` the run moving the address (`$dispatch='associate'`). A failure of any other run releases its own lease and changes nothing. Reads that ended in `Failed` while the lease could be held now go through `Failure`, as most already did.

A promotion that really fails still marks degraded, and that still costs a start: the parent has nothing left to wait for.

### Day-close overwritten

A failure in another workflow during a close moved `day-close` to `degraded`, so the waiting close could never take its lease. Only `day-close` itself, and the `park-od` child parking the address for it, may do that now. `FailureModeChoice` and the `MarkDegraded` and `ReacquireFailure` transactions all enforce it, so a change between the read and the write is refused too.

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 5 to change, 0 to destroy.
```

The four updates of P3-a3 and `aws_sfn_state_machine.runtime["origin_guard"]`, in `definition` only. `day_close` and `ready_check` do not change, the documents are as in P3-a3, and there is no IAM change: `CountDailySignals` already allows `dynamodb:UpdateItem` on `day#*` for the guard.

The gate mode is `p3a4`. It runs every check of `p3a3` on the four updates and adds exactly `origin_guard`: only its `definition` differs, it equals the reviewed render, and it sends no command. `p3a3` still accepts exactly four, so it rejects this plan.

```sh
scripts/cold-standby-plan-gate.sh p3a4 "$PRIVATE_DIR/p3a4.tfplan" "$PRIVATE_DIR/p3a4.plan.json" <sha256 of the 12-digit account id>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3a4.tfplan" <saved_plan_sha256> <source_commit>
```

### Rollback

A revert and an apply of the definitions. The mode and day records stay compatible: the extra `orphanClearedAt` attribute is not read.

## Phase 6C-5c P3-a5: day-close ownership and lease cleanup

Applied together with P3-a3 and P3-a4, neither of which has reached AWS yet. Three defects, reproduced by replay on `dcd8120`:

| Defect | Before |
| --- | --- |
| A read error before `CloseMode`, during a boot wait | marked the live prepare degraded |
| `FinalSnapshotGate` not matching | ended in `Failed` holding the lease for up to 160 minutes |
| `CloseMode` committed, response lost | ended in `Failed` with the mode `day-close` and the group, OD and the EIP untouched |

### Ownership

A close owns the mode from the moment its `CloseMode` commits, and only then.

```
Before: CloseMode not committed -> no lease, no transition -> Failure -> Failed, no write
After:  CloseMode committed     -> ownsClose -> Failure -> own lease: MarkDegraded -> Release -> Failed
                                                        -> free lease: ReacquireFailure -> MarkDegraded -> Release -> Failed
                                                        -> another run's live lease: Failed, nothing touched
```

Both layers enforce it: `FailureModeChoice` and `FailureLeaseChoice` read `$ownsClose` and the mode, and the `MarkDegraded` and `ReacquireFailure` transactions accept only `day-close`.

**A lost response.** `CloseMode` writes `closeOwner` and `closeUntil` in the same transaction as the mode, so the record exists only if this execution's write committed. On an error it reads the mode consistently: its own `closeOwner` proves the commit and the close continues; anything else, or an unreadable answer, is `Failed` with no write. Nothing is assumed.

**Duplicates.** A close inside another's `closeUntil` is refused by `CloseMode` itself, so it cannot overwrite the owner. The same run key stays refused by `run#`. After `closeUntil` a later close can take over a dead one, as the next night's close could before.

### Failure path

Every stop after the mode is owned goes through `Failure`: `BootstrapBusy`, `ParkChoice`, `FinalSnapshotGate`, `FinalInvariant`, reads and writes, and `ReacquireClose` and `ReacquireFinal`. `OffMode` still runs only after `FinalSnapshotGate` and `FinalInvariant` both pass.

A failed release is `Runtime.ReleaseFailed`, never a success. All cleanup transactions keep the fence, so under maintenance, without arming or past the write window the lease stays until it expires: the fence wins over the cleanup.

### What stays manual

A close can end with mode `day-close`, which `day-open` does not accept. No automatic path covers it before the next night's close:

| Condition | Result | Lease |
| --- | --- | --- |
| Maintenance or arming off during the close | `Runtime.Failed` or `Runtime.ReleaseFailed` | held up to 160 minutes if taken |
| Another run's live lease when it fails | `Runtime.Failed`, nothing touched | that run's |
| `ReadFailureMode` or `ReadFailureLease` failing | `Runtime.Failed` | held up to 160 minutes if taken |
| `CloseMode` outcome unreadable | `Runtime.Failed`, no further write | none |

Both errors reach the alert topic. Check the execution history and the hosts, then set the state with the Operator permission set, or let the next night's close take over after `closeUntil`.

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 6 to change, 0 to destroy.
```

The five updates of P3-a4 and `aws_sfn_state_machine.runtime["day_close"]`, in `definition` only. `ready_check`, the documents' content beyond P3-a3, `*.tf` and IAM do not change: `UpdateExistingMode` already allows `dynamodb:UpdateItem` on `mode`.

The gate mode is `p3a5`. It runs every earlier check and adds exactly `day_close`: only its `definition` differs, it equals the reviewed render, and it sends no command. `p3a3` and `p3a4` still accept exactly four and five, so they reject this plan.

```sh
scripts/cold-standby-plan-gate.sh p3a5 "$PRIVATE_DIR/p3a5.tfplan" "$PRIVATE_DIR/p3a5.plan.json" <sha256 of the 12-digit account id>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3a5.tfplan" <saved_plan_sha256> <source_commit>
```

### Rollback

A revert and an apply of the definitions. The extra `closeOwner` and `closeUntil` attributes on `mode` are not read by earlier definitions.

## Phase 6C-5c P3-a6: lease hand-off with an origin-guard child

Applied on top of the converged P3-a5 state. One defect, found by the rehearsal safety review and reproduced by running a parent and its child concurrently on the replay of `df63613` (the earlier tests ran a child inside a single parent call, so its lease was always gone):

| Parent | After the child starts | Before |
| --- | --- | --- |
| `day-open` | `PromoteSpot` → `ReleasePromotion` → wait 15 s → holder is the target → `ReacquireSmoke` | refused while the child holds the lease: `Failed` |
| `od-standby` | `PromoteOd` → … → `ReacquireE2e`; also `EarlyParking`, `RequestFailback` and `RestoreRequest` | the same |
| `day-close` | `ParkEip` → … → `ReacquireClose`, later `ReacquireFinal` | the same, then `Failure`; mode stays `day-close`, RDS can stay available |

The child takes the lease at `Bootstrap` and keeps it through `WaitStable` (60 s; a promote-od child skips it only on the conditions of [#124](#phase-6c-5c-the-conditional-skip-of-waitstable-124-p3-c5)) and, when it moves the address, `WaitAddress` (10 s). The parent decides on the holder alone. When the address is already on the target, as on a rehearsal close after a failover, the parent re-acquires while the child is still in `WaitStable`, whatever the latencies.

### The wait

Each of the seven re-acquires waits for its own child, and only for it:

```
Reacquire* --DynamoDb.TransactionCanceledException--> read lock#runtime, mode, maintenance (consistent)
           --any other error, an access error included--> its own failure path, as before

wait 20 s and run the same transaction again, at most 6 times, only if all hold:
  the lease is free, or held unexpired by the execution this run started (childArn, from StartExecution)
  maintenance is off
  the mode is this run's: enabled, same scope, same approval, same armedUntil with more than the wait left,
    state one of the parent's or the child's; for day-close, closeOwner is this execution
  redrive 0, and the wait plus the write margin fit inside writeUntil
otherwise, or after the sixth wait: the re-acquire's own failure path (Failed; Failure for day-close)
```

Every attempt is the unchanged re-acquire transaction, so it still checks maintenance, arming, mode and redrive, and it takes only an absent or expired lease. Nothing is deleted, adopted or taken from a live owner. The reads run without a lease and fail to the same path as the re-acquire. The address keeps one writer, `origin-guard`. IAM does not change: the reads are `dynamodb:GetItem` on items the role already reads.

The bound is 120 s of waiting per re-acquire. A child that never lets go, fails or loses its approval ends the parent on its existing failure path.

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 3 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["day_open"]`, `["od_standby"]` and `["day_close"]`, in `definition` only. `origin_guard`, `ready_check`, the documents (already at version 2), `*.tf` and IAM do not change.

The gate mode is `p3a6`. It expects exactly those three updates on the converged state: the documents stored at the pinned version 2 with the reviewed content, the definitions equal to the reviewed render, `day_close` sending no command, every other resource and output no-op, and no drift beyond the existing allow-list. `p3a3` to `p3a5` reject this plan.

```sh
scripts/cold-standby-plan-gate.sh p3a6 "$PRIVATE_DIR/p3a6.tfplan" "$PRIVATE_DIR/p3a6.plan.json" <sha256 of the 12-digit account id>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3a6.tfplan" <saved_plan_sha256> <source_commit>
```

### Not verified

- The error name `DynamoDb.TransactionCanceledException` for a refused `transactWriteItems` in a real execution. If AWS names it otherwise, the re-acquire takes its old failure path: no wait, as before this change.
- Real latencies, which only change how many of the six waits are used.

### Rollback

A revert and an apply of the three definitions. The added variables (`childArn`, the wait counters) are not stored anywhere.

## Phase 6C-5c P3-c0: scheduler start and alert delivery grants

P3-c0 is the step before the cutover (design 12.5 and 13.4). It grants the two permissions the cutover needs, and nothing uses either grant yet: the four new schedules and the three new rules stay `DISABLED`, and every workflow still stops at `ArmGate` without an armed `mode` item.

| Resource | Change |
|---|---|
| `aws_iam_role_policy.scheduler_runtime_control` | adds `StartRuntimeWorkflows`: `states:StartExecution` on exactly the four workflows a runtime schedule starts (`day-open`, `ready-check`, `day-close`, `origin-guard`), from `local.runtime_scheduled_workflows`. `od-standby` is never started by a schedule. `ControlDemoEc2` and `ControlDemoRds` stay as they are |
| `aws_sns_topic_policy.alerts` | adds `AllowRuntimeOrchestrationNotifications`: `events.amazonaws.com` may publish to the alert topic only from the two notification rules (`spot-capacity-unavailable`, `runtime-orchestration-failed`), with `aws:SourceAccount`. The budget and scheduler-alarm statements stay as they are |

Both documents are replaced as a whole by these resources, so a mistake would silently break the legacy schedules (EC2 and RDS start/stop) or the budget and drop-alarm mail. That is why P3-c0 is applied on its own, days before the cutover, and the legacy runs prove the documents before anything depends on the new statements.

### Plan delta

`Plan: 0 to add, 2 to change, 0 to destroy.` with no output change. Gate mode `p3c0` (on the converged P3-a6 state) requires:

- exactly the two updates, each changing `policy` only, each equal to the provider-free render of the reviewed HCL (`cold-standby-plan-export.py export_grants`);
- every existing statement unchanged and in place, exactly one new statement with the reviewed Sid, and by content: `states:StartExecution` alone on exactly the four scheduled workflow ARNs (no wildcard, no `od-standby`, no condition), and `sns:Publish` by `events.amazonaws.com` on the topic with `aws:SourceAccount` and `ArnEquals aws:SourceArn` exactly the two notifying rules, each rule's target being the topic;
- every other resource a no-op, all five definitions the reviewed source, both documents at version 2, the four legacy schedules `ENABLED` with their current cron, the four new schedules and three rules `DISABLED`, and no drift beyond the allow-list.

`scripts/runtime-iam.test.py` checks the same grants against the rendered schedule targets and the rules that target the topic, and refuses ten widenings of either grant.

### After the apply (at least one business day, read-only)

- the legacy runs at 09:50, 10:00, 17:00 and 17:10 change their targets, `AWS/Scheduler` `TargetErrorCount` and `InvocationDroppedCount` stay 0, and the drop alarm stays `OK`;
- `iam get-role-policy` and `sns get-topic-attributes` show the existing statements byte for byte and the one new statement;
- no schedule or rule became `ENABLED`, and no workflow ran.

### Rollback

Revert the two statements: `0 to add, 2 to change, 0 to destroy`, inert at any time, because nothing uses the grants before P3-c.

## Phase 6C-5c P3-a7: day-open database start wait

Applied on top of the converged P3-c0 state. One defect, found by the rehearsal of 2026-11-15: `day-open` started the stopped database and polled it every 30 s. The poll read `starting` six times and then `configuring-enhanced-monitoring`, which `RdsAvailable` did not list, so the run took its `Default` to `Failure` 3.5 minutes after the start, inside both bounds, before `OpenMode`. No Spot host started and the address did not move. Enhanced Monitoring is off; the start passes through that status all the same. Three minutes later the database was `backing-up`.

| `RdsAvailable` reads | Before | After |
| --- | --- | --- |
| `available`, within 20 minutes of the start | `OpenMode` | the same |
| `starting`, `stopped` | wait 30 s and poll again | the same |
| `configuring-enhanced-monitoring`, `backing-up` | `Failure` | wait 30 s and poll again |
| any other status, or none | `Failure` | the same |
| anything after 40 polls or 20 minutes | `Failure` | the same |

The statuses are `RDS_START_PENDING` in `scripts/runtime-asl-build.py` (P3-c8, #213, added `upgrading`). Only `available` goes on, the start is still sent once, and nothing is written while the run waits. `NightGate` and `RdsChoice` do not change: a database found in any of these statuses before the start is not waited for. The other four workflows, the documents, `*.tf` and IAM do not change; no new API is called.

`scripts/runtime-asl.test.mjs` replays the statuses of 2026-11-15, each status that never ends, the deadline, unexpected statuses, and a disarm, maintenance, approval change, mode change, lost lease or redrive during the wait. `runtime-asl.mutation.mjs` removes each status and each bound in turn.

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 1 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["day_open"]`, in `definition` only.

The gate mode is `p3a7`. On the converged P3-c0 state it requires:

- exactly that one update, from the stored definition to the reviewed render;
- by content, independent of the render: the stored definition and the new one differ only in the wait condition of `RdsAvailable`, which is the previous one before and lists `configuring-enhanced-monitoring` and `backing-up` after, with `$polls<40` and `$millis()<$rdsWaitUntil` kept; the choice goes to `OpenMode` on `available` within the deadline alone, back to `WaitRds` otherwise, and `Failure` by default;
- both commands still pinned to document version 2;
- every other resource and output a no-op, the other four definitions and both P3-c0 grants the reviewed source, the documents at version 2, the four legacy schedules `ENABLED` with their current cron, the four new schedules and three rules `DISABLED`, and no drift beyond the allow-list and the two grant mirrors below.

The P3-c0 apply stored both grants but not the attributes that mirror them, and its convergence was a plan, so State serial 55 still holds the old copies. Its refresh of 2026-11-07 shows four drifts: the backstop `start_time` and the database `latest_restorable_time`, on the allow-list, and `inline_policy` of `aws_iam_role.scheduler` and `policy` of `aws_sns_topic.alerts`. `p3a7` accepts each of the last two only by content: that one field alone, the refreshed value equal to the stored grant (`aws_iam_role_policy.scheduler_runtime_control` as the role's one inline policy, under its name and role; `aws_sns_topic_policy.alerts` under the topic's ARN), that grant a no-op with exactly its reviewed statements, and the previous value exactly that grant without the statement P3-c0 added (`StartRuntimeWorkflows`, `AllowRuntimeOrchestrationNotifications`). Any other statement added, removed, changed or reordered, a wider grant, another field or another drift fails. `p3c0` and `p3a6` still accept no mirror.

`p3c0` and `p3a6` reject this plan, and `p3a7` rejects theirs.

```sh
scripts/cold-standby-plan-gate.sh p3a7 "$PRIVATE_DIR/p3a7.tfplan" "$PRIVATE_DIR/p3a7.plan.json" <sha256 of the 12-digit account id>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3a7.tfplan" <saved_plan_sha256> <source_commit>
```

### Not verified

- Whether a start that is followed by a backup reports `available` before `backing-up`. If it does, `day-open` goes on at the first `available`, and the later checks that need `available` (the `od-standby` prepare gate and the rehearsal runner) can refuse while the backup runs. This change does not alter them.
- Real durations: one weekday start reached `available` four minutes after it began; the rehearsal start was still polling at 3.5 minutes.

### Rollback

A revert and an apply of the one definition. Nothing is stored by the change.

## Phase 6C-5c P3-c: cutover to the scheduled Spot origin

P3-c hands the weekday origin from the legacy schedules (On-Demand host 10:00-17:00) to the workflows (Spot origin 07:15-22:00, the stopped On-Demand host as its cold standby). It changes schedules and one lifecycle setting only; every workflow still stops at `ArmGate` until a separately approved production `mode` item exists, so after the apply and before arming nothing writes, and the night stops alone run.

| Resource | Change |
|---|---|
| `aws_scheduler_schedule.runtime` (4) | `rds_start` and `ec2_start` `DISABLED` (cron kept); `ec2_stop` `cron(15 0-6,22-23 * * ? *)` and `rds_stop` `cron(30 22 ? * MON-FRI *)`. Exactly the values day-open's `LegacyInterlock` accepts in production scope; in rehearsal scope it accepts only the values up to P3-c0 |
| `aws_scheduler_schedule.runtime_orchestration` (4), `aws_cloudwatch_event_rule` `origin_guard_signals`, `spot_capacity_unavailable`, `runtime_orchestration_failed` | `DISABLED` to `ENABLED`, each with `depends_on = [aws_scheduler_schedule.runtime]` so a failed legacy change enables nothing |
| `aws_autoscaling_schedule.ecs_spot_backstop` (new) | the Spot group back to 0/0/2 every night hour 22:15-06:15 `Asia/Tokyo` (`15 0-6,22-23 * * *`), whatever a workflow left. min and max are written as they are, because the Apply role may only set `MinSize` 0 and `MaxSize` up to 2 |
| `aws_autoscaling_group.ecs_spot` | `lifecycle { ignore_changes = [desired_capacity] }`: the workflows own desired capacity, so a plan or apply during the service day cannot scale the origin away. No change to the group itself |

`scripts/runtime-schedule.test.py` reads every schedule, rule, the backstop and the lifecycle setting from the HCL and simulates a week: one start owner, nothing stops capacity during 07:15-22:00 except day-close, an On-Demand and a Spot stop in every night hour, the last night stop at least 30 minutes before day-open and none inside day-close's 15-minute budget, ready-check at least 45 minutes after day-open, the RDS stop after day-close, nothing starting on a weekend, and the legacy values equal to the production interlock. It also checks the state up to P3-c0 (which P3-r restores) the same way, and the partial states a failed apply can leave. The rehearsal of 2026-12-02 measured day-open at 9 minutes 28 seconds and day-close at 2 minutes 56 seconds, inside both budgets. Production day-close leaves the database to the legacy `rds_stop` at 22:30 (`rdsStop = "schedule"`).

### Plan delta

`Plan: 1 to add, 11 to change, 0 to destroy.` with no output change is the expected delta after the last definition change has converged. The rehearsal on 2026-12-02 remains INCOMPLETE. On the same day the operator accepted the observed AWS results in place of the P3-b PASS prerequisite for P3-c. Gate mode `p3c` requires:

- exactly the 11 updates and the one create, and every other resource a no-op with no unknown, move or import;
- the starting state: all five definitions and both documents the reviewed source (documents at version 2), no promotion policy, both P3-c0 grants applied, origin-guard the only definition that can associate or disassociate the EIP, and no `aws_dynamodb_table_item` anywhere (arming is never Terraform's);
- each legacy schedule from its value up to P3-c0 to exactly its production interlock value read from the reviewed day-open definition, `state` and `schedule_expression` only, both starts `DISABLED`;
- each new schedule and rule `DISABLED` to `ENABLED` and nothing else, and each depending on the legacy schedules in the configuration;
- the backstop exactly the reviewed source: 0/2/0, `Asia/Tokyo`, the recurrence of `CUTOVER_DRIFT_RULES`, no hour between 07:00 and 21:59, on the Spot group, `start_time` and `end_time` unconfigured and computed;
- the Spot group at rest (0/0/2) in the refreshed state and `ignore_changes = [desired_capacity]` in the reviewed source;
- planned values consistent, outputs unchanged, and no drift beyond the allow-list.

The two P3-c0 grant mirrors (`inline_policy` of `aws_iam_role.scheduler`, `policy` of `aws_sns_topic.alerts`) were stored by the P3-a7 apply and have not drifted in any plan since; `p3c` rejects them like every mode but `p3a7`. Any other drift is a rejection too, for example the `version` of `aws_ssm_parameter.deploy_desired_image_sha` after a run or a deploy wrote the parameter.

```shell
scripts/cold-standby-plan-gate.sh p3c "$PRIVATE_DIR/p3c.tfplan" "$PRIVATE_DIR/p3c.plan.json" <sha256 of the 12-digit account id>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3c.tfplan" <saved_plan_sha256> <source_commit>
```

After the cutover the backstop's `start_time` moves every night hour. Every later gate accepts exactly that as drift (`DRIFT_ALLOWLIST` and `CUTOVER_DRIFT_RULES`, the same rule as the measurement backstop): the next occurrence of the recurrence after the plan time, nothing else.

### When to apply

Apply over a weekend, and finish it. A partial apply can only leave the legacy schedules changed with the new ones still `DISABLED` (the order above): then nothing starts the origin on the next weekday, so complete the apply or roll back before Monday 07:15. Production arming is a separate approved step after the apply.

### Rollback (P3-r)

Revert this change. `Plan: 0 to add, 11 to change, 1 to destroy.`, from a new saved plan (a P3-c plan is never reused). Gate mode `p3r` requires the same 11 updates the other way (the legacy four back to the values up to P3-c0, the new seven `DISABLED`), the backstop destroyed because the source no longer has it, `ignore_changes` gone so Terraform owns `desired_capacity` again, the Spot group at rest, and the P3-c0 grants kept. The backstop's own `start_time` observation is checked by `p3r`, because the allow-list rule only applies to a resource that stays.

Terraform re-enables the legacy schedules before it disables the new ones, so for a moment both can start the origin. Set the `maintenance` item first, and apply outside 07:15-08:00 and 09:50-10:00. A day-open that runs in between is refused by its interlock without a write.

## Custom viewer domains

`domain.tf` gives each existing CloudFront distribution one name in the existing
public `yoonec.dev` zone. No hosted zone, distribution, ALB or NAT Gateway is
created.

| Distribution | Name | Certificate |
|---|---|---|
| Store (`aws_cloudfront_distribution.frontend["store"]`) | `demo.yoonec.dev` | `aws_acm_certificate.custom_domain["store"]` |
| Admin (`aws_cloudfront_distribution.frontend["admin"]`) | `admin.yoonec.dev` | `aws_acm_certificate.custom_domain["admin"]` |
| API (`aws_cloudfront_distribution.api`) | `api.yoonec.dev` | `aws_acm_certificate.custom_domain["api"]` |

- Certificates are public ACM certificates in `us-east-1` (provider
  `aws.us_east_1`, the only region CloudFront reads viewer certificates from),
  one per distribution and DNS validated. The validation CNAMEs stay in the
  zone so ACM renews them automatically.
- Viewer TLS is `sni-only` with `TLSv1.2_2021`. A dedicated IP certificate
  (600 USD a month) is never used.
- Each name has an Alias `A` and `AAAA` record to its distribution
  (`is_ipv6_enabled` is on for all three). Alias queries to CloudFront are free.
- The `*.cloudfront.net` names keep working. The runtime end-to-end checks
  (`cloudfront_domain` in the state machines and SSM documents), the frontends'
  `VITE_API_BASE_URL` and existing links still use them; moving any of them is
  a separate change.
- CORS: the runtime allowlist gains `https://demo.yoonec.dev` and
  `https://admin.yoonec.dev` from the same map as the aliases, so it now has six
  entries. The CloudFront origins stay. The API uses bearer tokens with
  `allowCredentials = false`, so no cookie or authentication domain changes.
- The origin side is unchanged: `origin-demo.yoonec.dev`, the host's Let's
  Encrypt certificate and `X-Origin-Verify`. No CAA record is added; one would
  have to allow both `amazon.com` and `letsencrypt.org`.

Cost: no fixed monthly charge is added. Public ACM certificates, SNI custom
domains and Alias queries are free; the hosted zone is already paid for.

### Apply window and expected plan

The CORS change rewrites `/ec-portfolio/demo/runtime/cors-allowed-origins` and
registers a new revision of the API task definition. The DAEMON service would
replace a running task, and every readiness record names the task definition
it proved, so the apply runs while the runtime is off (after the 22:30 RDS stop
and before the 07:15 day-open, or on a weekend). The next day-open then starts
the new revision on the Spot host.

The On-Demand host does not pick the allowlist up at its next boot. Its boot
convergence (`deploy-api-from-ssm.sh`) leaves a host that already runs the
desired image as it is, and Docker restarts the container with the allowlist
it was created with. The host reads the new allowlist only when it next deploys
a different image. Until then, while the On-Demand host holds the origin, a
browser on `demo.yoonec.dev` or `admin.yoonec.dev` gets no CORS grant from the
API, and the `*.cloudfront.net` names keep working.

The same apply releases the API image `151f8751a909eb586dc19925a78afb687f1f6774`
(`ecs_api_image_sha`, previously `868efcc04316de89e73174c48d42619cd4466a14`).
CI published it to the `IMMUTABLE` repository, and its migration guard found no
Flyway migration, configuration or dependency change between the two. The new
SHA rides on the task definition replacement the CORS change already makes,
so the counts below do not change. The state machine definitions do not embed
the SHA (the workflows read it from the live task definition), so no workflow
changes. When od-standby next prepares the On-Demand host, it writes that SHA
to `desired-image-sha`, and the host deploys a different image and reads the
new allowlist with it. `868efcc0` stays published as the rollback image.

Expected plan: 17 to add, 6 to change, 2 to destroy.

- Add: 3 certificates, 3 validation records, 3 validations and 6 alias records.
- Change: the 3 distributions, the CORS parameter, the API service and the
  measurement service.
- Replace (1 add and 1 destroy each): the API task definition and the
  measurement task definition, which copies the API container definitions
  (`ecs_measurement.tf`). The measurement Auto Scaling group stays at 0.

Anything else stops the apply.

The Plan and Apply permission sets need, before the plan:

- Apply: `acm:RequestCertificate` in `us-east-1` for exactly the three names
  with DNS validation; `acm:DescribeCertificate`, `acm:ListTagsForCertificate`,
  `acm:AddTagsToCertificate` and `acm:DeleteCertificate` on `us-east-1`
  certificates; `route53:ChangeResourceRecordSets` on the zone for `A`/`AAAA`
  at the three names and `CNAME` at `_*.` under them; and
  `cloudfront:UpdateDistribution` on the Store and Admin distributions (the API
  distribution already has it).
- Plan: `acm:DescribeCertificate` and `acm:ListTagsForCertificate` on
  `us-east-1` certificates.

After apply: `curl -sI https://<name>` for the three names and the three
`*.cloudfront.net` names, a CORS preflight from both new origins and from both
CloudFront origins, and a convergence plan with `No changes`.

## Phase 6C-5c: the Spot interruption of 2026-12-08

The first Spot interruption in production. The failover to the On-Demand host and the failback to a new Spot host ran with no manual step and ended in the designed state. Five executions around them ended `FAILED` and alerted; one of them was the failover's own run. This change fixes the four causes in the definitions of `day-open`, `origin-guard` and `od-standby`. Merged code is not applied until a separately approved plan and apply.

### What was observed

From the executions' histories (times JST):

| Time | Observed |
| --- | --- |
| 09:55:48 | rebalance recommendation for the Spot holder |
| 10:01:34 | Spot interruption warning; origin-guard records it on the holder (`interruptionAt`) |
| 10:01:37 | origin-guard `FencePrepare` cancelled with `TransactionConflict` by the `Bootstrap` of the od-standby run started by the same warning; that run waits 20 s for the lease |
| 10:01:58 | the od-standby run sets `failover-prep` and starts the On-Demand host |
| 10:04:18 | the address reads unassociated at `ReadOdPromotion` |
| 10:05:10 | the promote-od child associates the address with the On-Demand host (`od-active`) |
| 10:09:53 | a new Spot host launches |
| 11:30–11:34 | failback to the new Spot host; the On-Demand host stopped and its public address turned off |

Afterwards: `spot-active`, no lease, the group at 1/1, the address on the Spot host.

The address was on no host for at least 52 s (observed: the read at 10:04:18 to the association at 10:05:10) and for about 1.5 minutes by estimate (from the Spot host's termination two minutes after the warning, which was not observed, to the association). This is a time without the address on a host, not a measured outage: the viewer-side errors in that window were not measured (the Plan role cannot read the CloudFront metrics).

### The five FAILED executions

| Execution | Where it ended | Cause | What it was |
| --- | --- | --- | --- |
| od-standby, the run started by the warning (the failover itself) | `ReadOdPromotion`, then its `Release` | `Addresses[0].InstanceId` absent while the address was unassociated: `States.QueryEvaluationError`. Its release was then refused because the promote-od child held the lease | a defect: the child still completed the association, but the run's On-Demand end-to-end check did not run |
| origin-guard on the warning | `FencePrepare` | `TransactionConflict` with that od-standby `Bootstrap`; transactions were not retried | a race; the failover went on through the od-standby run |
| od-standby supervise (guard-health), 10:01:43 | `HealthFailureChoice` | the refresh of the interrupted holder failed (first failure) | an effect of the interruption, nine seconds after the warning |
| origin-guard on the On-Demand host's state changes, 10:01:59 and 10:02:02 | `RecoverObserved`, then `PromotionPolicy` | in `failover-prep` the holder was still the interrupted Spot host; recovery offered it back and the policy refused it (`interruptionAt`) | runs with nothing to do while the prepare ran |

### The change

1. **Unassociated address reads.** Every EIP holder read uses one expression, `ADDRESS_HOLDER`: an unassociated address is holder `''`, as `ReadPark` has done since P3-a8, and is read again within the reader's existing bound. A failed `describeAddresses` is still a Task failure (`READ_RETRY`, then the `Catch`). The five readers that failed on an unassociated address:

   | Reader | Workflow | Bound (unchanged) |
   | --- | --- | --- |
   | `PollPromotion` | day-open | 8 reads, 15 s apart |
   | `VerifyAddress` | origin-guard | 6 reads, 10 s apart |
   | `ReadOdPromotion` | od-standby | 28 reads, 15 s apart (`RecoveryModeChoice`, which already polled; no loop is added) |
   | `ReadFailbackAddress` | od-standby | 8 reads, 15 s apart |
   | `ReadRestoreAddress` | od-standby | 8 reads, 15 s apart |

2. **Cancelled transactions.** Every transaction of the three workflows retries `DynamoDb.TransactionCanceledException` twice, 1 s and then 2 s apart with full jitter: at most about 3 s, far inside the 120 s write margin. DynamoDB applies nothing of a cancelled transaction, so a retry is the same transaction a moment later: every condition (arming, approval, mode, maintenance, lease owner, token, expiry, write window, redrive count) is evaluated again. A `ConditionalCheckFailed` therefore fails again and takes the same `Catch` after the retries; a conflict that clears goes on. Nothing else is retried: a timeout or another error may have committed and keeps its `Catch` at once. No `ClientRequestToken` is sent: a retry follows only a cancellation, which applied nothing, and its arguments differ from the first attempt (they carry the current time), which the token would refuse. `day-close` is unchanged.
3. **Outcomes with nothing to do.** Three cases end `SUCCEEDED` with no write. Every other case keeps its path to `Failed` and the alert; the alert rule is unchanged.

   | Outcome | Workflow | When | Otherwise |
   | --- | --- | --- | --- |
   | `prepare-owned-by-peer` | od-standby | a prepare request (or the holder-loss event) while another prepare owns the failover: `failover-prep`, a start recorded today within the orphan window (80 minutes). Before its `Bootstrap` at `PrepareGate`; after it, when `FailoverMode` is cancelled, by reading the mode and the day again, with the same arming and approval, then releasing its lease | `Failed`; a release refused (lease lost, arming changed) also ends `Failed` |
   | `prepare-owns-failover` | origin-guard | `failover-prep`, the holder a Spot host of the group with an interruption notice or terminate hook recorded, a start recorded today within the orphan window. No lease | `RecoverObserved` as before; past the window `BootstrapOrphan` as before |
   | `holder-leaving` | od-standby | a refresh of the holder fails for the first time within 10 minutes of its interruption notice. The failure stays recorded and the lease is released | a first failure without a recent notice fails; a second failure still asks for a prepare, the way back if the holder-loss prepare failed |

   The duplicate prepare did not happen on 12-08, because `FencePrepare` failed first. With the retry, origin-guard starts its prepare, and the od-standby run started by the same warning is a second prepare of the same failover; the first to move the mode owns it and the other ends `prepare-owned-by-peer`.

The definitions add no service integration and call no new API: IAM, rules, schedules, alarms and the documents do not change.

### Tests

- `scripts/runtime-asl.test.mjs`: the replay models `Retry` (by error name; `States.TaskFailed` matches all but `States.Timeout`; an expression error is not retried; the upper bound of each interval). 488 tests, 46 of them new: each reader polled, never associated and failing; one, two and three cancellations, a refusal, a disarm between attempts and a timeout; each outcome and its refusals (a stale start, no start, an undeliverable event, another mode, a changed approval, a lost lease, a stale notice, a second failure); and 12-08 in its observed order. 29 of the new tests fail on the previous definitions.
- `scripts/runtime-asl.mutation.mjs`: 1059/1059 killed, 25 new: each reader unguarded, the retry removed, widened to every error or to `States.TaskFailed`, or unbounded, and each condition of the three outcomes removed or its release skipped.

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 3 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["day_open"]`, `["origin_guard"]` and `["od_standby"]`, in `definition` only. `day_close` and `ready_check` do not change. Any other change, a replacement or a destroy stops the apply.

### Not verified

- In production, all but two paths: the duplicate prepare and the recovery during a prepare ran in the interruption of 2026-12-08 at 18:08 and ended `SUCCEEDED`. No rehearsal is planned for the others.
- The time without the address on a host does not change: the waits that make it (the lease wait, the readiness rechecks, the promote-od child's stability wait) are a separate decision.
- `prepare-owns-failover` needs the holder still in the group. If the group has already removed the interrupted host, the run ends `Failed` as before.
- The 10-minute window of `holder-leaving` is a choice: the host is reclaimed two minutes after the notice.

### Rollback

A revert and an apply of the three definitions. The change stores nothing new.

## Phase 6C-5c P3-c1: the Spot interruption of 2026-12-09 13:21

The fourth Spot interruption in production, the second of the day ([#138](https://github.com/nagi4757/ec-portfolio/issues/138)). The failover's association of the Elastic IP failed once and was not retried, so `origin-guard` and `od-standby` ended `FAILED` and alerted. The recovery from `degraded` then stopped the On-Demand host that had passed its readiness, and started it again at the next run. The address was on no host for about 9 minutes, and the restart used the day's third start. This change fixes both in the definitions of `origin-guard` and `od-standby`. Merged code is not applied until a separately approved plan and apply.

### What was observed

From the executions' histories and the group's activity (times JST):

| Time | Observed |
| --- | --- |
| 13:21:34 | Spot interruption warning; `od-standby` starts the failover |
| 13:21:42 | On-Demand host started (the day's second start) |
| 13:23:04 | On-Demand readiness passed and attested; the `promote-od` child (`origin-guard`) starts |
| 13:23:56–13:24:18 | the group terminates the interrupted Spot host |
| 13:24:08 | the address reads with no `InstanceId`, but still associated with the network interface of the Spot host being terminated |
| 13:24:10–13:24:11 | `Associate` (`AllowReassociation`) fails once: `Failure`, `degraded`, `origin-guard` `FAILED` |
| 13:29:58 | `od-standby` reaches the end of its promotion wait: `FAILED` |
| 13:30:07 | the 13:30 tick: `degraded` with no holder, so `Reconcile` stops the ready On-Demand host (`BootstrapStop`) |
| 13:30:53 | another `od-standby` starts it again (`RecordStart`, the day's third start) |
| 13:33:22 | `promote-od` associates the address with the On-Demand host (`od-active` at 13:33:33) |

The failed call returned the error `Ec2.Ec2Exception` with the cause `The networkInterface ID 'eni-…' does not exist (Service: Ec2, Status Code: 400, Request ID: …) (SDK Attempt Count: 1)`. The interface it named was the Spot host's, the one the address was still associated with, not the On-Demand host's. With the AWS SDK integration, Step Functions names every EC2 error `Ec2.Ec2Exception`, and the error code is in neither the error nor the cause. The `Associate` catch named `Ec2.InvalidNetworkInterfaceID.NotFoundException`, so it did not match, and `States.ALL` ended the run. The morning's interruption (09:19) associated 33 s after the Spot host had gone, when the association was already released.

The address was on no host for about 9 minutes (measured: it lost the Spot host between 13:24:06 and 13:24:21 and was associated at 13:33:22). The API was absent for about 12 minutes by estimate (from the drain of the Spot host's task, assumed at the same point as in the morning, to 13:33:22). After 13:33 the day ran on the On-Demand host: with three starts used, failback is not selected (`starts<3`), and the host ran until `day-close`.

### The change

1. **P0: the association retried when the address still names the interrupted Spot's interface.** `Associate` keeps its three named catches and its catch-all. A new catch takes `Ec2.Ec2Exception`, keeps its error and cause, and passes them to `ClassifyAssociateError`. That state sends the error to the existing retry (`AssociateFailure`) only when all of these hold; everything else goes to `Failure` as before:

   - the error is `Ec2.Ec2Exception` and the cause is exactly the observed message: `The networkInterface ID 'eni-…' does not exist (Service: Ec2, Status Code: 400, Request ID: …)`, with or without ` (SDK Attempt Count: N)`;
   - the interface it names is the one the last read of the address showed, which is neither the target's nor the On-Demand host's;
   - that read's holder is neither the target nor the On-Demand host, and is either no instance or an instance `shutting-down` or `terminated`.

   AccessDenied, an invalid request, any other message, and a missing or non-string cause are not retried. The retry is the existing loop: at most 8 attempts, 15 s apart. Before each attempt `StableSnapshot` reads the address and the target again, and `AssociationNeeded` makes no association if the address is already on the target. The lease, owner and mode checks are unchanged. A lease taken or maintenance set during the wait ends the retry without an association, and the address stays unassociated until the next run, as before.

   The three named EC2 catches (two on `Associate`, plus `Ec2.InsufficientInstanceCapacityException` on `StartOd`) are kept unchanged. They have never been seen to match, they cannot widen a retry, and this fix does not need them removed. A static test fixes the exact set.

2. **P1: an unheld On-Demand host adopted, not stopped.** Just before its generic stop, `Reconcile` sends an origin-guard run to adoption when all of these hold:

   - mode `degraded`, and the address on no host;
   - the On-Demand host `running` and RDS `available`;
   - today's start recorded (`odStartedAt`), and at least 20 minutes left before `odDeadline`;
   - no adoption yet today (at most one a day);
   - within the hours a prepare may start (weekdays 07:00–21:40 JST; any time in a rehearsal);
   - the On-Demand readiness recorded for this start: after `odStartedAt` and after the host's launch, for the desired image SHA and the current task definition.

   `origin-guard` then asks `od-standby` (`supervise`, reason `unheld-od-adopt`) under its lease. `od-standby` checks the same conditions again, plus no standby hold. One transaction then moves the mode from `degraded` to `failover-prep` and records the adoption on the day (`adoptedAt`, `adopts`). It commits only if no adoption was recorded, the start is unchanged and the deadline is still 20 minutes away, and it also checks that the readiness item is unchanged. The existing path follows: a new local readiness check, `promote-od`, the end-to-end check, `od-active`. No `StartInstances` call and no `RecordStart` (`day.starts` unchanged), and no desired or last-known-good image write.

   When any condition fails, the generic stop runs as before. A request that no longer qualifies ends `adopt-declined` with no write. A failed adoption ends `degraded`, still counted, so the next run stops the host as before. An orphaned `failover-prep` is now judged from the later of the start and the adoption. `day-close` at 22:00 and the failback condition `starts<3` are unchanged.

   **Known limit.** A failed adoption is one outcome, whatever failed: the host's new readiness, or the promotion (for example the P0 retries exhausted while the interrupted host's interface lingers). Both end `degraded` with the adoption counted, so the next tick stops a host that may have been able to serve. With the day's three starts used, nothing starts it again that day. This change does not tell the two apart; a test holds the current behavior.

   After that stop, with the starts used, the origin comes back the same day only through a new Spot host (#141, replayed). A healthy Spot of the group with a valid readiness attestation that has moved the address to itself (`ec-portfolio-spot-eip-promotion.service`, once after it is accepted InService) is recovered by the next tick (`RecoverObserved`, then `spot-active`), with no start. One that has not moved it is promoted by the next tick since P3-c4 (below), also with no start. If no Spot qualifies (none launched, none attested, an interruption recorded), the address stays unheld until the host is promoted by hand or until `day-close`.

The definitions call no new API. They read and write only existing control-table keys (`ready#`, `day#`), and they start the child execution. `scripts/runtime-iam.test.py` passes with no IAM change. `day-open`, `ready-check` and `day-close` do not change.

### Tests

- `scripts/runtime-asl.test.mjs`: the mock now throws EC2 errors as `Ec2.Ec2Exception` with the AWS message as the cause, and the replay applies a catch's `Assign`. 555 tests (488 before). The new ones include the 12-09 13:24 replay, each refusal of the classifier, an outcome taken behind the error, AccessDenied, 15 other causes, exhaustion, and a lease or maintenance change during the wait. They also cover the 13:30 replay; each adoption condition unmet (the host is then stopped as before); the 20-minute margin and the window edges; a failed adoption, by its new readiness or by its promotion; duplicate and racing requests; a foreign or expired lease; `day-close` during an adoption; the orphan window; and the failback at `starts=3`. 30 of the new tests fail on the previous definitions.
- `scripts/runtime-asl.mutation.mjs`: 1104/1104 killed (1059 before). 28 were written for this change, among them a relaxed cause pattern, a retry for the target's interface or a running holder, a retry bound raised or removed, a skipped re-read, an adoption with no daily cap, not counted in its transaction, starting the On-Demand host, skipping readiness, at any time or without the margin, and a failback at `starts=3`.
- `scripts/cold-standby-plan-test.py`: the `p3c1` plan gate mode below, its rule for the desired image parameter included, on synthetic plans and on mutants of each of its checks.

### Plan gate (`p3c1`)

```bash
scripts/cold-standby-plan-gate.sh p3c1 "$PRIVATE_DIR/p3c1.tfplan" "$PRIVATE_DIR/p3c1.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3c1.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly two in-place updates, `aws_sfn_state_machine.runtime["origin_guard"]` and `["od_standby"]`, each in `definition` only;
- each new definition is the reviewed source;
- each stored definition is the reviewed one with this change undone: the added states, branches and catch removed, and the orphan time from the start alone. Nothing else may differ;
- the new states call only the control-table and child-start APIs, with their usual bounded retry, and fail closed. The classifier fails anything it does not match;
- the state P3-c left (the legacy schedules at the production values, the new schedules and rules on, the backstop, `desired_capacity` owned by the runtime). The other three definitions, the documents and the P3-c0 grants match the reviewed source;
- every other resource and output no-op;
- no drift beyond the existing allow-list, but for the desired image parameter below.

**The desired image parameter, before `api-release` (#235).** This is the contract for a state in which Terraform still holds the running image, as it did until 2026-12-25. For the state since then, read [the two image parameters after the adoption](#the-two-image-parameters-after-the-adoption-183): a release changes the SHA, and the gate accepts that.

`od-standby` writes the desired image SHA parameter again outside Terraform before it starts the On-Demand host (`SetDesiredSha`), so in every failover, and with the SHA the service already runs. Its version therefore moves between plans: the convergence plan of 2026-12-08 observed it, in `version` only. `day-open` does not write the parameter. Its `SetDesired` sets the desired capacity of the Auto Scaling group, and the parameter moves on such a morning only when `day-open` hands over to `od-standby` (`OpenMissed`). The `SetDesired` of `api-release` (#235) does write the parameter. `p3c1` accepts that one drift, and so do the later modes that name its rule and read-back argument; the shared allow-list is unchanged. The last argument is the parameter as read from AWS right before the plan, `<SHA>@<version>`. The drift is accepted only when all of these hold:

- it is `aws_ssm_parameter.deploy_desired_image_sha`, at most once, an `update` with no unknown value, no move and no import;
- only `version` differs, and it goes up. The SHA is the same before and after: a SHA that changed since the state was written is refused and needs its own review;
- it ends at the refreshed parameter, whose SHA and version are the ones read back. A write between the read and the plan, such as a failover, makes the gate refuse; the plan is then taken again;
- the refreshed SHA is also the last-known-good parameter's and the image tag of the API task definition;
- the parameter is no-op in the plan, as is every resource but the two machines.

A drift of the last-known-good parameter, of the pending migration parameter, or of any other resource outside the allow-list is still refused. The gate never writes the parameter.

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 2 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["origin_guard"]` and `["od_standby"]`, in place, in `definition` only. When it was applied, the Cognito files were out of the root (#139), so the plan created no user pool. Any other change, a replacement or a destroy stops the apply.

### Not verified

- The reuse of the ready On-Demand host in production. The association retry ran in the interruption of 2026-12-10 at 12:05. No interruption is forced.
- The cause format comes from one observation (2026-12-09 13:24). Any other format fails closed, as before.
- Whether the three kept named catches ever match.
- With P0, the time without the address depends on how long the interrupted host's interface takes to go. The retries cover at most about 2 minutes (8 attempts, 15 s apart).

### Rollback

A revert and an apply of the two definitions. The adoption's `adoptedAt` and `adopts` on the day item are not read by the previous definitions.

## Phase 6C-5c: a holder refresh refused after the holder-loss prepare moved the mode (#152)

On 2026-12-10 at 12:05, the fifth Spot interruption in production, the failover itself ran without a manual step: the P0 retry of P3-c1 associated the address with the On-Demand host. One `od-standby` run, a refresh of the leaving Spot holder, ended `FAILED` and alerted ([#152](https://github.com/nagi4757/ec-portfolio/issues/152)). This change ends that run `SUCCEEDED` when it can prove the race, and keeps every other case on its path to `Failed`. Applied on 2026-12-10 (P3-c2, see Apply).

### What was observed

From the executions' histories (times JST):

| Time | Observed |
| --- | --- |
| 12:05:38.955 | `origin-guard` records the interruption notice on the Spot holder (`interruptionAt`) and starts the prepare |
| 12:05:40.835 | an `od-standby` refresh of the holder reads the mode: `spot-active` |
| 12:05:41.957 | the prepare moves the mode to `failover-prep`, starts the On-Demand host, and releases its lease for the boot wait at 12:05:44 |
| 12:05:45.210 | the refresh takes the lease; its smoke on the leaving holder fails at 12:05:55.8. The address is still on the holder |
| 12:05:55.9–12:05:57.2 | `RecordHealthFailure`, which writes only in `spot-active`, is cancelled three times, then `Failure`, the lease released, `FAILED` |

Each cancellation had the cause `Transaction cancelled, please refer cancellation reasons for specific reasons [None, ConditionalCheckFailed, None, None] (Service: DynamoDb, Status Code: 400, Request ID: …) (SDK Attempt Count: 1)`. DynamoDB names one reason per item, in order: maintenance, mode, lease, instance record. Only the mode was refused.

### The change

`RecordHealthFailure` keeps its transaction, its `spot-active` condition, its retry and its catch-all. A new catch takes `DynamoDb.TransactionCanceledException` after the retries, keeps its error and cause, and passes them to `ClassifyRefreshConflict`. Only the exact observed cause, the mode alone refused, goes on; any other reasons (the lease, maintenance, a conflict, another number of items) and every other error go to `Failure` as before.

Then five consistent reads (mode, maintenance, the target's instance record, the address, the lease) and `SupersededChoice`, which requires all of these:

- the mode enabled, with this run's scope and approval (and arming in a rehearsal), and moved to `failover-prep` or `od-active`. `degraded`, `failback` and every other state are refused;
- no maintenance;
- the target's record, of the group, with its interruption notice (`interruptionAt`) or terminate hook (`terminatingAt`) recorded no later than now and under 10 minutes old;
- the address with the target or the On-Demand host. Unassociated or another instance is refused;
- the execution not redriven and inside its `writeUntil`;
- the lease still this run's: owner, token, expiry past the write margin, `writeUntil`, `redriveCount` 0.

The run then releases its own lease (the existing fenced release) and ends `refresh-superseded`. It records no failure: `healthFailures` only asks for a prepare from `spot-active`, and the failover that moved the mode already owns the holder. It writes no mode, calls no EC2, Auto Scaling or SSM API and asks for no prepare. A lease another run holds is never touched.

`HealthFailureChoice` and `holder-leaving` are unchanged, interruption notice only. The new path also takes the terminate hook because `origin-guard` treats both as the holder's loss and starts the same prepare (`prepare-owns-failover` takes both too), and the path requires that the mode has already moved.

The definition calls no new API (`dynamodb:getItem`, `ec2:DescribeAddresses` and `dynamodb:TransactWriteItems` are already used by `od-standby`). `scripts/runtime-iam.test.py` passes with no IAM change. Only `od-standby` changes.

### Tests

- `scripts/runtime-asl.test.mjs`: 580 tests (555 before). The mock's cancelled transaction now names one reason per item in the observed cause format. The new tests are the 12-10 replay, the same race with the promotion done (`od-active`, the address on the On-Demand host), with a terminate hook and with a notice just under 10 minutes old, 20 refusals and a static test. The refusals cover the lease refused, alone or with the mode, maintenance with the mode, a conflict, another reason list, another error, a disarm, another approval, `degraded`, `failback`, no notice, a stale or future notice, another group, a third or no address holder, maintenance or another lease after the refusal, past `writeUntil` and a redrive. In each the run fails, nothing is recorded, no prepare is asked, and the fresh reads are reached only on the mode-alone refusal.
- `scripts/runtime-asl.mutation.mjs`: 1124/1124 killed (1104 before). 12 were written for this change: any cancellation or any reasons classified, `degraded` accepted, the notice, its age or its time unchecked, another group or any address holder accepted (an unassociated one included), the release skipped, the failure recorded, the retry removed. The other 8 are the generic transaction mutants of the new release. The arming, approval, maintenance, lease, `writeUntil` and redrive checks of `SupersededChoice` are repeated by the fenced release, so removing one alone still ends `Failed`; the replay tests above cover them.
- `scripts/cold-standby-plan-test.py`: 226 tests (214 on main). The P3-c1 transition is judged on the source without this change, this change's anchors are pinned, `p3c1` refuses its plan, and the `p3c2` mode below is checked on synthetic plans and on mutants of each of its checks (531 mutants, 502 on main).

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 1 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["od_standby"]`, in place, in `definition` only.

### Plan gate (`p3c2`)

```bash
scripts/cold-standby-plan-gate.sh p3c2 "$PRIVATE_DIR/p3c2.tfplan" "$PRIVATE_DIR/p3c2.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3c2.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly one in-place update, `aws_sfn_state_machine.runtime["od_standby"]`, in `definition` only;
- the new definition is the reviewed source;
- the stored definition is the one P3-c1 applied: the reviewed source without the nine new states and without the new catch of `RecordHealthFailure`. Nothing else may differ;
- the new content, as the gate itself reads it: the five reads call only `dynamodb:getItem` and `ec2:DescribeAddresses`, with the usual bounded retry, and fail closed; the classifier takes only the reviewed cancellation, and `SupersededChoice` fails anything it does not match; the release is the existing fenced release (`Release`: the same arguments, retry, catch and timeout) followed by `RefreshSuperseded`; `RecordHealthFailure` keeps its catch-all after the new catch;
- the state P3-c1 left: the other four definitions, the documents and the P3-c0 grants match the reviewed source, with one EIP writer; the legacy schedules at the production values, the new schedules and rules on, the backstop, and `desired_capacity` owned by the runtime;
- every other resource and output no-op, IAM, Scheduler, the group, ECS, the address and RDS included;
- no drift beyond the existing allow-list, except the `version` of the desired image parameter, with the rule and the read-back argument of `p3c1`.

The gate compares the definitions with the source rendered at run time, not with fixed digests, because the account and the ARNs differ from the fixture. The tests pin the digests of the fixture rendering instead: the stored definition is P3-c1's (`af475188…`), the new one this change's (`f62eac3d…`).

After the apply, the state holds this definition, and `cognito` and the later modes take it as the reviewed source. No mode pins the previous definition, so none of them needs a change.

### Apply

A credentialed saved plan with the Plan role, `p3c2` above, `verify` right before the apply, then the apply and a convergence plan (`No changes`). Each step needs its own approval. The other modes refuse this plan: `p3c1` (exact updates) and `cognito` (the stored `od_standby` is not the source).

Applied on 2026-12-10: the saved plan from main `bd338ff` passed `p3c2`, the apply at 20:40 JST updated `od_standby` only (0 / 1 / 0), and the convergence plan at 21:40 JST was `No changes`. The state compare after the apply also saw the computed `revision_id` change with the definition, equal to the live `revisionId`; later compares allow exactly that on the updated machines. The new path ran in production in the interruption of 2026-12-14 at 11:05, and the run ended `SUCCEEDED` ([#152](https://github.com/nagi4757/ec-portfolio/issues/152)).

### Not verified

- The cause format comes from one execution of 2026-12-10 (its three attempts of this transaction). Any other format fails closed, as before.
- A race while the address is between hosts (unassociated) still ends `Failed`.
- The refresh smoke still runs on the leaving holder after the mode moved (`FenceRefreshSpotSmoke` accepts every mode); unchanged here.

### Rollback

A revert and an apply of `od_standby`. No new item or attribute is written.

## Phase 6C-5c P3-c3: the Spot launch loop breaker (#154)

The loop breaker of `od-standby` (`CooldownPath` → `RecordCooldown` → `CoolSpot`) scaled in Spot hosts that had launched and passed their checks, three times on 2026-12-10 and once on 2026-12-09, and resumed later than intended ([#154](https://github.com/nagi4757/ec-portfolio/issues/154)). The service stayed on the On-Demand host each time, with no manual step; the cost was a longer On-Demand day, more Spot launches and a later failback. This change, to `origin-guard` and `od-standby`, keeps the loop breaker for real launch failures and stops it from removing a healthy Spot. Code only: P3-c3 below applies it, with its own approvals.

### What was observed

From the group's activity, the executions' histories and the day item (times JST):

| Day | Observed |
| --- | --- |
| 12-09 | 3 launch failures (capacity), a success at 13:24:32; `CoolSpot` at 14:00:13; `ResumeSpot` at 15:30:20, 90 minutes later. The day was at `starts=3`, so no failback could follow, and the resumed Spot ran unused until day-close (22:00) |
| 12-10 12:30 | 5 failures, then a success at 12:11:10; `launchCount=6` counted all six. `CoolSpot` at 12:30:17. The 13:30 tick evaluated `Supervision` 0.5 s before `cooldownUntil` (13:30:09), so `ResumeSpot` waited for 14:00 |
| 12-10 15:00 | after the resume, a failure, an InService Spot interrupted at 14:28, and its replacement (`launchCount=3`). `CoolSpot` at 15:00:14 took the replacement, which had no interruption notice; the window would have expired 128 ms later. Resumed at 16:30 |
| 12-10 17:00 | after the resume, an interruption at 16:38 and 5 failures before the replacement; `CoolSpot` took the replacement again |

Four causes: `launchCount` counted successful launches as failures; `CooldownPath` ran before `SelectFailback` and scaled in a healthy Spot; `cooldownUntil` was written a few seconds after the tick read it, so 60 minutes always became 90; and `ResumePath` ignored the daily caps.

### The change

- **A. Real failures only.** `origin-guard` keeps `launchWindowStart`, `launchCount` and `abandonCount` as before and adds, through a new `LaunchTally` Pass state before the same fenced `RecordLaunchDay`: `launchFailureTimes` (the failures after the latest success, the newest ten), `launchFailures` (their count), `launchFailuresSince` (the latest success or resume), `launchSuccesses` in the window, and `lastLaunchFailureAt` / `lastLaunchEventAt`. Event times are the validated `scheduledTime` (the event's own time), capped at the run's time. A success resets the failures; a failure older than a recorded success is not counted, and a success older than a recorded failure does not reset it, so late events change nothing. A redelivered event is refused by its `run#` item, as before.
- **The cooldown condition.** `launchFailures>=3`, `abandonCount>=2` (unchanged), or churn: `launchSuccesses>=3` in the window. `launchCount` alone no longer triggers it.
- **B. A 50-minute readiness grace.** `od-standby` reads the instance record of the one InService and Healthy instance (`ReadCandidateRecord`, read only). The cooldown does not take that instance while all of these hold: it is the only one, `running`, a Spot of the Spot instance profile; its `firstInServiceAt` is under 50 minutes old; no interruption notice or terminate hook, no rebalance in the last 30 minutes; no standby hold; a failback is still possible (`starts<3`, `failbacks<2`, the failback ban passed, before 21:00, `odDeadline` ahead). The grace is not a delay: `SelectFailback` and its 15-minute settle are evaluated as before, so the failback runs at the first tick that allows it. After 50 minutes, or once a failed failback sets `failbackBanUntil`, the cooldown takes the Spot as before, so a Spot that never becomes ready does not wait forever. A Spot that no tick has observed yet (no record, or a record of signals only) is held from its `LaunchTime` instead, which is never later than `firstInServiceAt`: the grace is not extended, and it ends 50 minutes after the launch even if the record is never written. Every other condition is the same, so a missing record alone protects nothing. A read error of the record fails the run; it is never taken for a missing record.
- **The decision again under the lease (R1/R2).** `Supervision` decides on reads taken before the lease, and the cooldown run may wait up to 120 seconds for it (`BootstrapBusy`), so a launch can complete in between: the Spot turns InService after the reads, or its success is tallied while the run waits. Once the lease is held, the cooldown path reads the day, the standby hold, the mode, the group, its instances and the candidate record again (`ReadCooldownDay` … `ReadCooldownRecord`, consistent reads, failing closed), and `CooldownRecheck` evaluates the same condition on them. When it no longer holds, the run releases its lease and ends `cooldown-superseded` (`CooldownSuperseded`, `SUCCEEDED`) with nothing written. The cooldown end is computed from the day read under the lease. Every run that writes the day item holds the lease, so the day cannot change between that read and `RecordCooldown`; no conditional update is added.
- **C. No resume without a failback.** `ResumePath` also requires the daily caps and the failback ban to allow a failback. Otherwise the cooldown stays and day-close ends the day.
- **D3. The cooldown ends 60 minutes after the last real failure** (`lastLaunchFailureAt`; the last launch event for churn), not 60 minutes after it is written; the first tick after that resumes. No fixed correction is subtracted. `ResetCooldown` also clears the failures and successes and moves `launchFailuresSince` to the resume.

Kept as they were: the lease and every fence, maintenance, `writeUntil`, the redrive limit, `CooldownReIpGate` and the real EIP holder (the cooldown runs only in `od-active`), the daily caps, `odDeadline`, `failbackBanUntil`, the P0/P1 handling of P3-c1 and the refresh-superseded path of P3-c2.

**State compatibility.** The new attributes are on the existing day item. A missing one reads as 0: an old item with `launchCount=6` alone does not cool down, an old `abandonCount=2` still does, and the first event on an old item counts from zero. No item is migrated.

The definitions call no new API (`dynamodb:getItem` and `dynamodb:TransactWriteItems` are already used). `scripts/runtime-iam.test.py` passes with no IAM change.

### Tests

- `scripts/runtime-asl.test.mjs`: 660 tests (580 before). The replays of 12-10 12:30, 15:00 and 17:00 keep the Spot and fail back at the 13:30, 15:30 and 17:30 ticks; the 12-09 replay neither cools down nor resumes nor fails back. Also: real failures only (the cooldown, then the resume at 13:30, where the previous definitions resume at 14:00 with the observed drift), a success resetting the failures, a redelivered event, out-of-order events, the window expiry, the newest ten, churn with and without a Spot in its grace, abandons, the grace edges (49:59 / 50:00) and every grace condition unmet, a failed readiness (the ban ends the protection), no resume at `starts=3`, `failbacks=2` or during a ban, the D3 boundary, the reset, old day items, `od-active` only, a foreign lease, and the writes and reads of the new states. For R1/R2: the tick with the Spot InService before it, between the two reads, and during the lease wait (with and without its success tallied); the mode, the address, the standby hold, an interruption notice and a fourth failure changing during the wait; a change after the reads under the lease (the residual below); a record read error before and under the lease; a record that is never written (kept until `LaunchTime` + 50 minutes, not longer); a signal-only record; and that every day writer holds the lease. The event-order and grace checks of the pre-merge review run as tests too: a failure and a success in the same second, an old failure after a success, an old success after failures, late events in a new window (failures, churn and abandons, counted in the window they are processed in, as `launchCount` and `abandonCount` always were), a cooldown end already past, stale failures after the resume, abandons a success does not clear, a lost success around the On-Demand minimum run time, and the limit below.
- `scripts/runtime-asl.mutation.mjs`: 1178/1178 killed (1124 before). 46 were written for this change: each tally rule, each cooldown trigger, the grace, its length, its record read and each of its conditions, the resume caps, D3, each reset attribute, the grace of an unobserved Spot and its bound, the recheck and each of its reads, the cooldown end on the day read under the lease, the release and the outcome of a superseded cooldown, and both record reads failing closed. The new release transaction adds 8 to the generic lease and arming families. The `odDeadline` condition of the grace is not mutated alone: `BootstrapStop` is evaluated first and stops the On-Demand host once it has passed.
- `scripts/cold-standby-plan-test.py`: 236 tests (226 on main). The P3-c1 and P3-c2 transitions are judged on the source without this change, this change's anchors are pinned, and the `p3c3` mode below is checked on synthetic plans and on mutants of each of its checks (585 mutants, 531 on main).

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 2 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["origin_guard"]` and `["od_standby"]`, in place, in `definition` only.

### Plan gate (`p3c3`)

```bash
scripts/cold-standby-plan-gate.sh p3c3 "$PRIVATE_DIR/p3c3.tfplan" "$PRIVATE_DIR/p3c3.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3c3.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly two in-place updates, `aws_sfn_state_machine.runtime["origin_guard"]` and `["od_standby"]`, each in `definition` only;
- each new definition is the reviewed source;
- each stored definition is the one P3-c2 left: the reviewed source without `LaunchTally`, `ReadCandidateRecord` and the states of the decision under the lease (`ReadCooldownDay`, `ReadCooldownHold`, `ReadCooldownMode`, `ReadCooldownRecord`, `CooldownRecheck`, `ReleaseCooldownSuperseded`, `CooldownSuperseded`), with the previous `ReadLaunchDay`, `ReadHold`, `PathChoice` (cooldown) and `ReadCooldownInstances` edges, day update of `RecordLaunchDay`, `ResumePath` and `CooldownPath` conditions, `cooldownUntil` and `ResetCooldown`. Each before and after is written out in the gate; nothing else may differ;
- the new content, as the gate itself reads it: `LaunchTally` is a Pass that only assigns the tally; `ReadCandidateRecord` and the four control table reads under the lease are consistent `dynamodb:getItem` reads of the control table with the usual bounded retry, and fail closed, in the reviewed order around the group and instance reads; `CooldownRecheck` is the reviewed cooldown condition on the reads under the lease, and otherwise goes to a release identical to `Release` and to `cooldown-superseded`; the day updates and the conditions are the reviewed ones, and the cooldown names the Spot instance profile that `FailbackIdentity` names;
- the state P3-c2 left: the other three definitions, the documents and the P3-c0 grants match the reviewed source, with one EIP writer; the legacy schedules at the production values, the new schedules and rules on, the backstop, and `desired_capacity` owned by the runtime;
- every other resource and output no-op, IAM, Scheduler, the group, ECS, the address and RDS included;
- no drift beyond the existing allow-list, except the `version` of the desired image parameter, with the rule and the read-back argument of `p3c1`.

The tests pin the digests of the fixture rendering: the stored definitions are those of main (`37f5defe…` and `f62eac3d…`), the new ones this change's (`fa65e62e…` and `3f81c4e5…`). The other modes refuse this plan: `p3c2` and `cognito` (a stored definition is not the source) and `p3c1` (the added states).

### Apply

A credentialed saved plan with the Plan role, `p3c3` above, `verify` right before the apply, then the apply and a convergence plan (`No changes`). Each step needs its own approval. After the merge, every other mode that requires the stored definitions to be the source, `cognito` included, refuses a plan from main until P3-c3 is applied. After the apply, the state compare allows a new `revision_id` on the two machines only, equal to the live `revisionId`.

The saved plan step also sends the two final rendered definitions of the plan (from the plan JSON the gate read, each bound to its digest) to `ValidateStateMachineDefinition` with the Plan role: type `STANDARD`, diagnostics down to `WARNING`. It requires `result` `OK` and no diagnostic, and stops on a `FAIL`, an `ERROR` or a `WARNING`, a truncated list, an AccessDenied (not retried), or an API or parse error; a warning is reviewed before any `verify` or apply. The AWS provider already calls this API while it plans a state machine (the Plan grant is in the [access README](../access/README.md)); the step keeps the result, warnings included, as evidence of the saved plan, and the apply checks it for the definitions it pins. The API checks a definition, not an evaluation: it replaces neither the JSONata tests above nor reading the first executions after the apply.

**A partial apply.** The two updates are instances of one `for_each` resource with no dependency between them, so Terraform updates them concurrently, in no guaranteed order; no `depends_on` is added for this. If the apply ends with only one of them updated, the run is a STOP and nothing is applied again automatically. The state and the live definitions are read with the Plan role to find which one changed, and the next step is approved on its own. The new `origin_guard` with the previous `od_standby` writes attributes the previous definition ignores, so the loop breaker is the one of main. The previous `origin_guard` with the new `od_standby` records no failures and no successes, so only `abandonCount>=2` can start a cooldown until `origin_guard` is updated; it is the combination to close first. The `p3c3` gate refuses a plan with one update, so completing either one needs its own reviewed plan check.

### Not verified

- In production: the grace for the readiness after InService, `CooldownSuperseded`, a cooldown for another reason than launch failures, and a resume put off by the limits of the day. The cooldown after launch failures and its resume ran on 2026-12-14 (11:30 and 12:30).
- A Spot that turns InService after the reads under the lease, a few hundred milliseconds before `CoolSpot`, is still scaled in: Auto Scaling has no conditional desired capacity. The cooldown is then the one those reads justify, and the next tick after it resumes. Before this change the same window was the whole decision, up to the lease wait.
- After the grace, a supervise inside a launch window that is still current cools a healthy Spot down before `SelectFailback`. In `od-active` the supervise runs at the 30-minute ticks, the grace starts at the tick that observes the Spot, and the window starts before that, so the first tick after the grace finds the window expired; only a supervise between the ticks (a manual run, or an event that starts one) can meet it. A Spot whose record is never written is held from its `LaunchTime` only, and a tick after that bound can meet a current window: that is the bound working. It is shown by a test and not changed: the grace is not lengthened.
- The window of `launchCount`, `abandonCount` and `launchSuccesses` is still a fixed 60 minutes from its start.
- The tally and the conditions are evaluated with the vendored JSONata 2.0.6 in the tests; Step Functions implements JSONata on the same 2.0.6 specification. `$sort`, `$join` and the range index of the tally run in Step Functions for the first time. The saved plan step validates both definitions with `ValidateStateMachineDefinition`; that checks the definition, not an evaluation, so the first executions after the apply are read for `States.QueryEvaluationError`. `launchFailureTimes` is written as an empty string after a reset or a success.

### Rollback

A revert and an apply of the two definitions. The previous definitions do not read the new attributes; an item they leave behind is ignored.

## #155 Stage 1: two Spot instance types in the same subnet

**Applied on 2026-12-15.** The apply at 23:25 JST (state serial 73 → 74, launch template version 5 → 6, the group on the MixedInstancesPolicy) and the convergence plan at 00:25 on 2026-12-16 (`No changes`). The run's own post-check stopped on the order of the template's tag specifications (the same four tags), and the apply was judged applied from the live template before the convergence. The next day-open's Spot launched at 07:21 from version 6 (`t3a.medium`, Spot) and took the origin address.

The Spot group draws from one capacity pool, `t3a.medium` in ap-northeast-1a. After the interruptions of 2026-12-09 and 12-10 the replacement Spot failed to launch for lack of capacity, three times on 12-09 (13:24) and five times on 12-10 (12:08–12:10), with `There is no Spot capacity available that matches your request.` Stage 1 of [#155](https://github.com/nagi4757/ec-portfolio/issues/155) adds a second pool in the same subnet; Stage 2 (another Availability Zone) is not part of it. Code only: not applied.

### The change

- `aws_launch_template.ecs_spot`: `instance_market_options` removed. A group with a MixedInstancesPolicy refuses a launch template that requests Spot itself; the group requests Spot instead. Nothing else in the template changes (AMI, user data, IMDS, CPU credits, instance profile, EBS, network interface, tags). `instance_type` stays `t3a.medium`; the group overrides it.
- `aws_autoscaling_group.ecs_spot`: the `launch_template` block becomes a `mixed_instances_policy`:
  - `launch_template_specification`: the same template, `version = latest_version` (a number, never `$Latest`, as before);
  - `override`: `t3a.medium` and `t3.medium`, no weights;
  - `instances_distribution`: `on_demand_base_capacity = 0`, `on_demand_percentage_above_base_capacity = 0`, `spot_allocation_strategy = "price-capacity-optimized"`, and no `spot_max_price`, so the Spot price is capped at the On-Demand rate as before.
- Unchanged: the subnet and Availability Zone, min 0 / max 2, `capacity_rebalance = false`, the health check, the tags, the lifecycle hook, `ignore_changes = [desired_capacity]`, no `instance_refresh`, the On-Demand cold standby (`t3a.medium`), the runtime definitions, IAM and ECS.

`t3.medium` (Intel) and `t3a.medium` (AMD) are both x86_64 with 2 vCPU and 4 GiB and the same ENI and IP limits; the same AMI, user data and DAEMON service run on both. The runtime reads no instance type, launch template or Availability Zone. It reads the group's size, `CapacityRebalance` and InService count, and each instance's `InstanceLifecycle` (`spot` only), instance profile and state. With 0% On-Demand every instance the group launches is Spot.

`price-capacity-optimized` takes the pools with the most spare capacity for the instances requested, then the cheaper of them. In ap-northeast-1a the two pools differed by about 0.001 USD/h from 2026-12-03 to 12-10, `t3.medium` being the cheaper (`describe-spot-price-history`).

### Tests

- `scripts/cold-standby-plan-test.py`: 255 tests. `SpotMixedTests` checks the `spot-mixed` mode below, one violation at a time, on the group as the real saved plan of 2026-12-15 planned it (`fixtures/terraform116-provider662-spot-mixed-group.json`, a masked projection of that group only), and reads `compute_spot.tf` to check that the source is the contract the gate holds. The mode's checks are mutated with the others (650 mutants: 37 checks of the mode and 28 scope mutants among them).
- `terraform fmt` and `terraform validate` (without a backend).

### Plan delta

The real saved plan of 2026-12-15 02:25 JST (main 629d617; refused by the gate as first merged, see Not verified, and not applied):

```
Plan: 0 to add, 2 to change, 0 to destroy.
```

`aws_launch_template.ecs_spot` (a new version, 5 to 6, without `instance_market_options`) and `aws_autoscaling_group.ecs_spot` (`mixed_instances_policy` from none to the policy), both in place, and the output `ecs_spot_launch_template_version`. No instance is launched or replaced: the group has no instance refresh, and the workflows own its desired capacity.

### Plan gate (`spot-mixed`)

```bash
scripts/cold-standby-plan-gate.sh spot-mixed "$PRIVATE_DIR/spot-mixed.tfplan" "$PRIVATE_DIR/spot-mixed.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/spot-mixed.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly two in-place updates, the template and the group;
- the template: `instance_market_options` from `[{market_type = "spot"}]` to none, and the version from 5 to unknown; nothing else, and only the version unknown;
- the group: only `mixed_instances_policy` changes, from none to exactly the policy above. `launch_template` (the same template, version `"5"`) stays in the plan exactly as refreshed: AWS provider 6.62.0 keeps it Optional + Computed and sends `LaunchTemplate` only when it changes, and the source the plan was made from (its `configuration`) sets no top-level `launch_template` and names the template by its id and `latest_version` in the policy. The policy: the two types in that order, no weight, no per-type template or requirements, 0 / 0 On-Demand, `price-capacity-optimized`, no max price, the same template id. The template version in it is unknown. Three settings AWS fills are each unknown, null (as the real plan showed the first and the third) or the one value AWS gives them (`on_demand_allocation_strategy` `prioritized`, `spot_instance_pools` 0, the template name). Unset settings may be null, empty or `[]`. The refreshed group is min 0, max 2, rebalance off, with no instance refresh, and nothing else changes;
- the template version output updates with the template; every other output no-op;
- the state P3-c3 left: every definition, document and P3-c0 grant the reviewed source, the P3-c state, and `desired_capacity` owned by the runtime;
- made at rest, after day-close: the refreshed group 0 / 0 / 2 and kept at 0 by the update, the API service (`DAEMON`) at 0, the On-Demand host and RDS `stopped`;
- the runtime's night drift of the two capacities it owns, this mode only: the group's `desired_capacity` and the API service's `desired_count`, each optional, each one entry, an update with no unknown, bound to the refreshed state, and that one field from 1 to 0. The state P3-c3 left recorded the daytime posture (1 and 1), and the real night plan of 2026-12-07 22:38 JST showed both. They are checked first and then taken out; every other drift goes to the shared check unchanged;
- every other resource no-op, and no drift beyond the existing allow-list, except the `version` of the desired image parameter, with the rule and the read-back argument of `p3c1`.

The shared allow-list is unchanged, and no other mode takes the night drift (`cognito` and `p3c3` refuse it, tested). The other modes refuse this plan, and this mode refuses a plan made before P3-c3 is applied. After the merge, every mode refuses a plan from main until this change is applied, `cognito` included.

### Apply

At rest, after day-close (desired capacity 0, no Spot running): a credentialed saved plan with the Plan role, `spot-mixed`, `verify` right before the apply, the apply and a convergence plan (`No changes`), each with its own approval. The next day-open launches from the new settings. No IAM change is expected: the Apply role already updates this group (`autoscaling:UpdateAutoScalingGroup` on its ARN), creates the template version (tag condition) and has `ec2:RunInstances` with no instance type condition ([access README](../access/README.md)). Auto Scaling checks the launch when the group is updated; that is not verified before the apply.

The gate reads the plan only. The run checks the live runtime right before each step as well, and both must hold: mode `off`, that night's day-close `SUCCEEDED`, the group 0 / 0 / 2 with no instance, no running or pending ECS task, the On-Demand host and RDS stopped, no runtime lock or maintenance, no running workflow. Each step starts in a window clear of the hourly 22:15-06:15 backstop and On-Demand stop actions.

After the apply the state recorded the at-rest posture. A later plan in the other posture is accepted only with `--runtime-posture` (#178); P3-c4 was planned that way in daytime and recorded the daytime posture.

### Not verified

- The plan representation is now from a real plan: the saved plan of 2026-12-15 02:25 JST was refused by the gate as first merged (`SPOTMIX group changed fields`: it expected `launch_template` to become none, and the three settings AWS fills unknown), the run stopped there, and the gate was corrected to that plan. The refresh after the apply has since been seen: the convergence plan showed `No changes`.
- A `t3.medium` launch: the first day-open after the apply launched `t3a.medium` (Spot, readiness and the origin address as designed).
- The JVM performance of `t3.medium` against `t3a.medium` (not measured).
- A capacity shortage of the whole Availability Zone: both pools are in ap-northeast-1a. Stage 2, another zone, will not be done (decided on 2026-12-23).

### Rollback

A revert and an apply after day-close: the template requests Spot again (a new version) and the group returns to its `launch_template` block, both in place. `spot-mixed` does not accept that plan; the rollback plan needs its own reviewed check.

## Phase 6C-5c P3-c4: a healthy Spot promoted to an unheld address (#141)

With the address held by no instance, `Reconcile` asked for a prepare even when the group had a healthy Spot that could serve ([#141](https://github.com/nagi4757/ec-portfolio/issues/141)). The Spot host promotes itself once after it is accepted InService (`ec-portfolio-spot-eip-promotion.service`) and never retries, so when that one promotion failed, the address stayed unheld until a prepare started the On-Demand host, until a manual promotion, or, with the day's three starts used (the P1 known limit above), until `day-close`. Found by replay, not observed in production.

### The change

`origin-guard` only. Just before the prepare it replaces, `Reconcile` gains one branch: mode `spot-active` or `degraded`, the address held by no instance, exactly one InService and Healthy instance in the group, `running`, a Spot of the Spot instance profile, inside the prepare window (weekdays 07:00 to 21:40 JST, as `PrepareGate`). It reads the instance's readiness attestation, its instance record and the promotion record (`ReadUnheldReady`, `ReadUnheldRecord`, `ReadUnheldPromotion`: consistent reads, the usual bounded retry, failing closed), and evaluates `PromotionPolicy` itself on them (`UnheldSpotPolicy`):

- the attestation is for this instance, the live image and the live task definition, and still valid;
- no interruption notice or terminating record, no rebalance recommendation in the last 30 minutes, launched at least 60 seconds ago;
- at most 2 promotions in 30 minutes and 6 a day.

If it accepts, `RecoverUnheld` requests a `promote-spot` of that instance, marked as this recovery, and the existing path follows: `PromotionPolicy`, the lease (`Bootstrap`), the stable snapshot, `StablePromotionPolicy`, `FenceAssociate` (the attestation, the instance record and the promotion count in the same transaction), the association and `spot-active`. If it refuses, the tick asks for the prepare exactly as before. The day's starts are not used, so the recovery also works after they are spent.

Holding the lease, the stable snapshot reads the address again. If it is now held by any instance other than this Spot (the On-Demand host, another Spot), the run releases with no move and no write (a new branch of `StablePromotionPolicy`). If the Spot host promoted itself in the meantime, no second association is made (`AssociationNeeded`), or the association names the same instance. A Spot that an interruption notice names never gets here: the notice is recorded first, and the policy refuses it.

Kept as they were: the lease and every fence, maintenance, `writeUntil`, the redrive limit, failure ownership (a failure here never moves `spot-active` or `degraded` to another mode), the night (the mode is `off` or `day-close`), and every other branch of `Reconcile`. The definition calls no new API. `scripts/runtime-iam.test.py` passes with no IAM change.

**When no Spot qualifies** (none launched, still Pending, two in the group, no or an expired attestation, an interruption recorded, the limits reached), the address stays unheld as before: a prepare when the starts allow it, otherwise until a manual promotion or `day-close`. Allowing a second adoption after a promotion failure (#141 option B) is not part of this change; it is needed only for a day with the starts spent and no qualifying Spot.

### Tests

- `scripts/runtime-asl.test.mjs`: 688 tests (660 on main). The #141 replay (starts spent after a failed adoption, the On-Demand host stopped) is promoted by the next tick with no start, in `degraded` and in `spot-active`. Each refusal keeps the prepare and moves nothing: no attestation, an expired one, one of another image, task definition or instance, an interruption, terminating or recent rebalance record, a launch under 60 s, the two limits, two healthy Spots, another instance profile, a Spot not running, a Spot still Pending, outside the prepare window and on the weekend. Also: the interruption notice, maintenance, and the races: the Spot host promoting itself before the stable read and before the association, the On-Demand host or another Spot of the group taking the address (released with no write), an instance outside the group taking it (the snapshot gate fails closed), and an interruption recorded after the decision (refused, the mode left as it was).
- `scripts/runtime-asl.mutation.mjs`: 1187/1187 killed (1178 on main). The 9 new ones: the one-Spot rule, the window, the modes, the running and profile checks, the fallback to the prepare, the policy drifting from `PromotionPolicy`, and the stable branch and its holder condition.
- `scripts/cold-standby-plan-test.py`: 278 tests (265 on main). The earlier transitions are judged on the source without this change, this change's anchor is pinned, and the `p3c4` mode below is checked on synthetic plans and on 33 new mutants (each of its 15 checks, and 18 for its scope and its order), all killed.

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 1 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["origin_guard"]`, in place, in `definition` only.

### Plan gate (`p3c4`)

```bash
scripts/cold-standby-plan-gate.sh p3c4 "$PRIVATE_DIR/p3c4.tfplan" "$PRIVATE_DIR/p3c4.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3c4.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly one in-place update, `aws_sfn_state_machine.runtime["origin_guard"]`, in `definition` only;
- the new definition is the reviewed source;
- the stored definition is the one P3-c3 left: the reviewed source without `UnheldSpot`, the three reads, `UnheldSpotPolicy`, `RecoverUnheld` and the two branches, and nothing else different;
- the new content, as the gate itself reads it: the pick of the one healthy Spot; the three reads (key, consistency, retry, fail-closed catch, order); `UnheldSpotPolicy` with the condition of `PromotionPolicy` itself, falling back to `BootstrapPrepare`; the exact request of `RecoverUnheld`; the `Reconcile` branch with its exact condition, just before the prepare; the `StablePromotionPolicy` branch, exactly, after the promote-od recovery;
- the state P3-c3 left, every other resource and output no-op, and no drift beyond the allow-list, with the read-back argument of `p3c1`, as `p3c3`.

The tests pin the digests of the fixture rendering: the stored definition is main's (`fa65e62e…`), the new one this change's (`bb5118e9…`). The other modes refuse this plan: `p3c3` (one update), `p3c2` and `cognito` (a stored definition is not the source).

### Apply

**Applied on 2026-12-16.** The saved plan at 17:10 JST (`PASS p3c4 0/1/0` with `--runtime-posture day`, `ValidateStateMachineDefinition` OK with no diagnostic), the apply at 17:40 (state serial 74 → 75) and the convergence plan at 18:10 (`No changes`). The real definition digest of `origin_guard` moved from `fd414105…` to `f3231c2c…`; the other four machines are unchanged. The first tick on the new definition (18:00) succeeded with the address held, so the unheld path has not run in production.

A credentialed saved plan with the Plan role, `p3c4` above, `ValidateStateMachineDefinition` on the final definition as for `p3c3`, `verify` right before the apply, then the apply and a convergence plan (`No changes`). Each step needs its own approval. **Order:** after #155 Stage 1 is applied and converged, because that plan must leave `origin_guard` unchanged. After the merge, every other mode that requires the stored definitions to be the source, `cognito` included, refuses a plan from main until P3-c4 is applied.

### Not verified

- In production. It needs the Spot host's own promotion to fail while the Spot is healthy; nothing forces that.
- The Spot host's promotion and the guard's association can both run. Both name the same instance, so the second is a reassociation to the same instance; the fixture models it as a no-op. EC2's behavior for that call is not exercised here.

### Rollback

A revert and an apply of `origin_guard`. The previous definition never reads the request's `recovery` field.

## Phase 6C-5c: the conditional skip of `WaitStable` (#124, P3-c5)

**Applied on 2026-12-16.** The saved plan at 20:40 JST (`PASS p3c5 0/1/0` without `--runtime-posture`,
`ValidateStateMachineDefinition` OK with no diagnostic), the apply at 21:10 (state serial 75 → 76) and the convergence plan
at 21:40 (`No changes`). The real definition digest of `origin_guard` moved from `f3231c2c…` to `6eed5983…`; the other four
machines are unchanged. The tick at 21:30 on the new definition succeeded on the usual path. The skip first ran in production on
2026-12-21 (see Observed below). P3-c4 (#141, which changes `origin_guard` too) was applied before it.

The promote-od child of a prepare waits 60 s (`WaitStable`) after taking the lease. The wait changes one decision only:
`StablePromotionPolicy`'s recovered branch, which keeps a Spot holder that is healthy again (`AbortOdMode`,
`spot-recovered`). That branch needs a holder record with neither `interruptionAt` nor `terminatingAt`, and neither is ever
removed, so with either recorded the wait cannot change the outcome; it only keeps the API down longer.

On 2026-12-10 12:05 (#124): the API task stopped at 12:05:36, the child started at 12:07:06.3 with `interruptionAt` on the
holder and the service at 0/0/0, and waited 12:07:09–12:08:10. The Spot ended inside the wait (12:07:37–52), so the first
`Associate` met its deleted interface (12:08:11.8) and the P0 retry moved the address at 12:08:29.5.

### The change (`runtime-asl-build.py`, `STABLE_SKIP`)

`Dispatch` → `StableSkipChoice` → `SkipStable` → `ReReadTarget` (no wait) when all of these hold on the snapshot before the
lease; otherwise `WaitStable` (60 s) as before:

| Condition | Why |
| --- | --- |
| `promote-od`, mode `failover-prep`, target the On-Demand host, running, on `od_eni_id`, one address of the allocation | only the child of a prepare; failback, restore-od, park-od and promote-spot keep the wait |
| the holder is a running Spot of the group (lifecycle `spot`, the Spot profile) | the address moves straight from the running Spot with `AllowReassociation`, before its interface is deleted |
| its record has `interruptionAt` or `terminatingAt`, at or before now and less than 10 minutes old | the recovered branch can no longer be taken; `rebalanceAt` alone, a transient health failure or no signal keep the wait |
| the API service has desired, running and pending all 0 | no API task anywhere (the On-Demand host is not in the cluster); a count that lags only keeps the wait |
| `ready#` of the On-Demand host for this image and task definition, unexpired, `readyAt` at or after today's `odStartedAt` | a proof of this start, not an older one |

The decision is confirmed once on the first snapshot under the lease (`StableSkipConfirm`, between `ReadHolderRecord` and
`StablePromotionPolicy`): if any condition no longer holds (a task started, the Spot ended, the address moved), the run goes
to `StableSkipRevoked` → `WaitStable` and continues as before. A P0 retry after a confirmed skip does not re-judge it.

Everything after the wait is unchanged: the full re-read, `StablePromotionPolicy`, `StableTarget`, `AssociationNeeded`,
`FenceAssociate` (lease, mode, arming, maintenance, `ready#`), `WaitAddress` and the parent's re-acquire. The child holds
the lease about 60 s less; the parent's re-acquire waits (6 × 20 s) and `ReadOdPromotion` polling are upper bounds, and
the parent still sees the holder before the child releases (`WaitAddress`).

One addition to the P0 classification (`ClassifyAssociateError`): after a confirmed skip, the snapshot may still show the
doomed Spot running when it ends just before `Associate`. Its deleted interface is then retried as in P0 when the holder is
a Spot of the group with `interruptionAt` or `terminatingAt` recorded. The P3-c1 clause is kept verbatim beside it; without
a skip, a running holder is still refused as before.

### Expected effect (estimate, not measured)

On the 12-10 times, the address would have moved at about 12:07:12 instead of 12:08:30: the replay goes from 85 s (60 s
wait, 15 s retry wait, 10 s `WaitAddress`) to 10 s, and the API outage from about 174 s to about 96 s. The real effect is
measured at the next interruption after the apply, as #124 records each one.

### Observed in production

The four failovers with a saved history that took the skip, each with `StableSkipChoice` → `SkipStable` → `StableSkipConfirmed`, no `WaitStable`
and one `associateAddress` that succeeded:

| Interruption (JST) | `PromoteOd` start → association succeeded (measured, Step Functions history) | API task stop → association (estimated API absence) |
| --- | --- | --- |
| 2026-12-21 11:46 | 6.6 s | 91.1 s |
| 2026-12-22 10:17 | 6.6 s | 91.3 s |
| 2026-12-22 11:47 | 6.8 s | 92.1 s |
| 2026-12-23 08:46 | 6.8 s | 92.7 s |

The first column is the difference of recorded times. The second is an estimate: it takes the stop of the old Spot's API task as
the start of the absence and the association as its end, and nothing measured it from the user's side.
The time the address had no association was not observed
continuously, so it stays undetermined; the reads before and after the move saw a holder, and on 2026-12-22 and 12-23 the association
succeeded 26 to 27 s before the old Spot's recorded end. Most of the remaining absence is the On-Demand host's start and
readiness (about 82 s at 10:17). `StableSkipRevoked` and the added retry have not run in production.

### Tests

- `runtime-asl.test.mjs` (`#124 …`, 25 cases; 713 tests, 688 on main): the 12-10 replay on the same evidence before and after (85 s → 10 s, one
  `Associate` from a running Spot, no retry); each condition alone keeps the wait (13 cases); a terminate hook skips like
  the notice; a transient health failure keeps the wait and a Spot healthy again within it is kept; revoked under the lease
  (a task starts, the Spot ends, the address moves); the Spot ending between the confirmed snapshot and `Associate` is
  retried, the same race without a skip is refused, and an access error after a skip still fails; failback and restore-od
  keep the wait; the od-standby parent still waits for a child that skipped.
- `runtime-asl.mutation.mjs`: 15 mutants of the skip (each clause, the confirmation, its once-only rule, the retry clause
  and its tie to the skip), all killed; 1202/1202 in total (1187 on main).
- `cold-standby-plan-test.py`: 290 tests (278 on main). The earlier transitions are judged on the source without this change
  (`without_stable_skip`), its anchor is pinned (`STABLE_SKIP_REVIEWED`), and the `p3c5` mode below is checked on
  synthetic plans and on 36 new mutants (its checks, the clauses it reads, its scope and its order).

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 1 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["origin_guard"]`, in place, in `definition` only.

### Plan gate (`p3c5`)

```bash
scripts/cold-standby-plan-gate.sh p3c5 "$PRIVATE_DIR/p3c5.tfplan" "$PRIVATE_DIR/p3c5.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3c5.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly one in-place update, `aws_sfn_state_machine.runtime["origin_guard"]`, in `definition` only;
- the new definition is the reviewed source;
- the stored definition is the one P3-c4 left: the reviewed source without the five states, with `Dispatch`,
  `ReadHolderRecord`, `Init` and the `ClassifyAssociateError` clause as before, and nothing else different;
- the new content, as the gate itself reads it: the skip condition with each clause bounded on both sides and no
  disjunction; the same condition under the lease; the three marks and where each leads; the moved edges; the retry
  clause tied to a confirmed skip;
- the state P3-c4 left, every other resource and output no-op, and no drift beyond the allow-list, with the read-back
  argument of `p3c1`, as `p3c4`.

The tests pin the digests of the fixture rendering: the stored definition is P3-c4's (`bb5118e9…`), the new one this
change's (`8e2fb4d2…`). The other modes refuse this plan: `p3c4` (added states), `p3c3` and `p3c1` (one update), `p3c2`
and `cognito` (a stored definition is not the source).

### Apply

A credentialed saved plan with the Plan role, `p3c5` above, `ValidateStateMachineDefinition` on the final definition as
for `p3c4`, `verify` right before the apply, then the apply and a convergence plan (`No changes`). Each step needs its
own approval. **Order:** after P3-c4 is applied and converged (done on 2026-12-16); a plan of both changes at once is refused
by every mode. The P3-c4 apply recorded the daytime posture (the group's `desired_capacity` and the service's
`desired_count` at 1), so a daytime plan takes no `--runtime-posture` and a plan at rest takes `rest` (#178). Before the apply
AWS stored P3-c4's real rendering (`f3231c2c…`, state serial 75); the digests above are the fixture's.

### Not verified

- `StableSkipRevoked` and the retry after a confirmed skip on a real interruption (replay only), and the API absence seen by users.
- How fast the ECS service counts reflect a drained task at other times (one observation, 12-10).
- `terminatingAt` recorded by something other than an interruption (an ASG scale-in): the skip needs mode `failover-prep`,
  which only a prepare sets.

### Rollback

Revert the change and apply the previous definition: the wait is back for every run. Nothing is stored by the skip.

## Runtime bundle update: the Nginx per-viewer limits (#121)

**Applied on 2026-12-22** from main `a5d5b04`: the saved plan at 08:46 JST (`PASS`, 0 / 5 / 0), the apply at 09:09 (0 added, 5 changed, 0 destroyed; state serial 76 → 77) and the convergence plan at 14:09 (`No changes`, 172 resources and 62 outputs no-op). The production launch template moved from version 6 to 7 and the measurement one from 1 to 2; the new bundle digest is `156f3dac…`.

- The local check after the apply reported a failure that was the check's own: it compared the outputs with the plan's refreshed state, which already held the new digest, and so counted two changed outputs instead of three. The state itself was as planned. The check was corrected and judged again on the same evidence before the convergence plan.
- The two Spot hosts launched from version 7 so far (10:20 and 11:53, after the two interruptions of that day) completed their bootstrap, which verifies the bundle digest, and became InService. Both interruptions were AWS capacity reclaims; the first took a host launched before the apply.
- Failovers rewrite the desired image parameter with the same SHA ([#183](https://github.com/nagi4757/ec-portfolio/issues/183)), so the convergence plan refreshed its version from 40 to 42 as allowed drift.

Confirmed on 2026-12-23:

- the scheduled ready-check at 08:00 ended `SUCCEEDED`;
- at 11:10 the public URL, served by a Spot host of version 7, returned `200` and `429` as designed: 45 and 15 of 60 product requests in 0.6 s, `Retry-After: 10`, and the sign-in limited on its own ([#121](https://github.com/nagi4757/ec-portfolio/issues/121)).

Still open:

- the On-Demand host has the limits since 2026-12-25 ([#187](https://github.com/nagi4757/ec-portfolio/issues/187)); the public URL has not been checked during a failover;
- the limit of 20 requests in progress is confirmed by local tests only.

`configure-origin.sh` is one of the files of the Spot runtime bundle, so the per-viewer limits ([aws-demo.md](../../../docs/architecture/aws-demo.md)) reach a Spot host only through a new bundle: a new S3 object version, a new launch template version whose loader pins it, and the group naming that template version. The measurement stack ([ecs_measurement.tf](ecs_measurement.tf), on) runs the same loader, so its template and group follow the bundle too. It was applied with the `spot-bundle` gate mode below, after #155 Stage 1, P3-c4 and P3-c5 were each applied and converged (state serial 76).

The first saved plan (2026-12-21 08:38 JST, main `9454114`) stopped at the gate: it was 0 / 5 / 0, and the mode of `9454114` expected 0 / 3 / 0 and refused it (`BUNDLE exact updates`). Nothing was applied and the state did not change ([#200](https://github.com/nagi4757/ec-portfolio/issues/200)). The mode below is the corrected one.

### Plan delta

From the real saved plan of 2026-12-21 (measurement stack on):

```
Plan: 0 to add, 5 to change, 0 to destroy.
```

`aws_s3_object.spot_runtime_bundle` (`source_hash` and a new `version_id`), `aws_launch_template.ecs_spot` (a new version, 6 to 7, with a new loader in `user_data`), `aws_autoscaling_group.ecs_spot` (the template version its MixedInstancesPolicy names), `aws_launch_template.ecs_spot_measurement[0]` (a new version, 1 to 2, with a new loader) and `aws_autoscaling_group.ecs_spot_measurement[0]` (the template version its launch template names), all in place, and the outputs `ecs_spot_launch_template_version`, `spot_runtime_bundle_version_id` and `spot_runtime_bundle_sha256`. With the measurement stack off it is 0 / 3 / 0 without the two measurement updates. No instance is launched or replaced: neither group has an instance refresh, and the measurement group stays at 0 / 0 / 1. The next Spot the production group launches runs the new bundle; a running Spot keeps the one it started with.

### Plan gate (`spot-bundle`)

```bash
scripts/cold-standby-plan-gate.sh spot-bundle "$PRIVATE_DIR/spot-bundle.tfplan" "$PRIVATE_DIR/spot-bundle.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/spot-bundle.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly the in-place updates of the plan delta above, each bound to the refreshed state, with exactly the unknown values below: five with the measurement stack on, three with it off. The switch is the literal `measurement_stack_enabled` of `ecs_measurement.tf`, and the state must agree with it (off, the shared root contract still refuses a state without the stack: turning it off is its own reviewed change);
- the object: only `source_hash` (a new 64-digit hex digest) and `version_id` (unknown) change, on the same bucket, key, source and content type;
- the template: only `latest_version` and `user_data` change, both unknown (the new loader names the new object version). The stored template is version 6, the one #155 Stage 1 left, without `instance_market_options`, and its loader pins exactly the object being replaced: the bucket, the key, the version ID and the digest, each on one line, once;
- the group: only the template version of its MixedInstancesPolicy changes, to unknown; it named the template's version 6; the rest of the policy (`t3a.medium` and `t3.medium`, 0% On-Demand, `price-capacity-optimized`), min 0 / max 2, no capacity rebalance and no instance refresh are as #155 Stage 1 left them, and its desired capacity is 0 or 1 as refreshed;
- the measurement template: only `latest_version` and `user_data` change, both unknown. It is version 1 (and default 1), named and profiled for the measurement stack, with its own Spot `instance_market_options`; every other setting is the production template's. Its loader is the production one, the same bundle pins and an empty Elastic IP allocation, but the cluster, group and hook lines;
- the measurement group: only the version of its launch template changes, to unknown, on the same template; it named version 1, and min / desired / max 0 / 0 / 1, no capacity rebalance, no instance refresh and no MixedInstancesPolicy are kept;
- the template version and the object version outputs follow their resources (unknown), the digest output is the new digest, and every other output is no-op;
- every runtime definition is the reviewed source, every other resource is no-op, and no drift beyond the allow-list, with the read-back argument of `p3c1`.

The mode prints the digests before and after (`bundle_sha256_before` / `bundle_sha256_after`). The other modes refuse this plan: `spot-mixed` (two updates, from template version 5), `p3c7`, `p3c6`, `p3c5` and the earlier modes (one or two definition updates).

### Tests

`scripts/cold-standby-plan-test.py`: 303 tests (290 before #177). `SpotBundleTests` checks the mode on a synthetic plan in the shapes of the Phase 6C-5c-2 bundle plan and of the measurement updates of the 2026-12-21 saved plan, one violation at a time, and reads `locals.tf`, `compute_spot.tf` and `ecs_measurement.tf` (the files the gate's scope reads) for the object key, the groups' template versions, the loader pins and the measurement switch. The gate now reads `ecs_measurement.tf`, so the mutation scope classes it as a gate file. The object, the loader template and the outputs are not read by the suite; a source that leaves the contract there is refused by the gate on the real plan. The mode's checks and 67 scope mutants are in the mutation run. The real plan JSON of 2026-12-21 is not in the repository (it holds the state); offline, the corrected mode passes it and the mode of `9454114` refuses it.

### Apply

Done on 2026-12-22 as follows. In daytime (a weekday, 08:08–21:50 JST, outside the `origin-guard` ticks), like P3-c5: the group's capacity cannot drift in this plan, and the state records the daytime posture of the P3-c5 apply, so the plan takes no `--runtime-posture` and a plan at rest is refused. A credentialed saved plan with the Plan role, `spot-bundle`, `verify` right before the apply, then the apply and a convergence plan (`No changes`), each with its own approval. The running Spot keeps its configuration (no instance refresh); a Spot launched after the apply, the replacement after an interruption or the next day-open's, runs the new bundle. After the apply, the live object version's digest is compared with `bundle_sha256_after`, and the next Spot launch is watched until InService. No IAM change is expected: the Apply role already writes this object and updates the template and the group.

The On-Demand host keeps its Nginx configuration on disk; a bundle does not change it. It gets the limits with `deploy-origin-runtime.sh` and `configure-origin.sh` ([runtime README](../../runtime/demo/README.md)), which need the host running and their own approval. This has not been done: when the On-Demand host is the origin, it serves without the limits.

### Rollback

A revert and an apply: a new object version with the previous content and a new template version (forward-only; the previous object versions are kept, see [Bundle rollback](#bundle-rollback)). `spot-bundle` does not accept that plan, because the stored template is then version 7; the rollback plan needs its own reviewed check.

## Phase 6C-5c P3-c6: the holder-loss record before the mode moves (#203)

**Applied on 2026-12-22 at 15:41 JST** (main `fb75630`; 0 added, 1 changed, 0 destroyed; state serial 77 to 78), after the runtime
bundle above. The convergence plan at 15:42 reported `No changes`. The interruptions at 10:17 and 11:47 that day came before the
apply and did not hit the race: origin-guard's record came before `FailoverMode`, and no execution failed. On the first one after
the apply (16:05), `RecordHolderLoss` succeeded before `FailoverMode`, and the od-standby run that did the failover ended `SUCCEEDED`.
A duplicate prepare of that interruption ended `FAILED` with no write (#214; P3-c7 does not solve it, P3-c8 below does).

On 2026-12-21, od-standby's event run moved the mode to `failover-prep` on the holder's interruption warning at 11:46:45.777 JST.
origin-guard's run for the same warning waited for the lease (`WaitLease`) and recorded `interruptionAt` only at 11:47:07.171.
In those 21.4 s, three origin-guard event runs (the API task stop and the On-Demand host's pending and running notices) found
`failover-prep` with no notice on the holder, missed `PrepareOwnsFailover`, went to `RecoverObserved` and failed at
`PromotionPolicy` with no lease and no write; each `FAILED` reached the alert topic (`runtime_orchestration_failed`). The
failover itself completed: the address moved to the On-Demand host at 11:48:15.9 through `SkipStable` (P3-c5). That day
`PromotionPolicy` refused only because the Spot's `ready#` had expired and a `rebalanceAt` was recorded. With a valid `ready#`
and no `rebalanceAt`, the replay shows such a run taking the lease in the boot wait, moving the mode back to `spot-active` and
asking for a stop of the On-Demand host being prepared.

### The change (`runtime-asl-build.py`, od-standby)

A new last choice of `PathChoice`: a prepare from an event (`$request.trigger='event'`) that is the holder's interruption
warning or its terminate hook in the group (the `HOLDER_LOSS_EVENT` that `PrepareGate` already reads) goes to
`RecordHolderLoss`, then `FailoverMode`. `RecordHolderLoss` is `FailoverMode`'s fenced transaction (no maintenance, mode
`spot-active` or `degraded`, this run's lease) with the mode only checked, not moved, and one more item:
`SET #signal = if_not_exists(#signal, :now)` on `instance#<holder>`, `interruptionAt` for the warning and `terminatingAt` for
the hook. A time already recorded is kept. Its `Catch` is `FailoverMode`'s: a refusal goes to the peer check, any other error
to `Failure`. Manual prepares (manual, guard-signal, guard-health) and ignored events are unchanged. origin-guard's
`RecordSignal` still sets its own time unconditionally, so once it records, the value is its time, as before.

### Residual races (replay, before and after)

- Between `RecordHolderLoss` and `FailoverMode` (the lease held): origin-guard's tick ends `Done`, its ECS and reconcile runs
  wait for the lease and refresh the holder. A warning or hook run waits, records and, on its snapshot of `spot-active`,
  sends a guard-signal prepare that od-standby ends `PrepareOwnedByPeer` with no write (as at 11:47:07 on 12-21; unchanged).
- Between `FailoverMode` and `RecordStart` (111 ms on 12-21, no `odStartedAt` yet): a reconcile run (a tick, an ECS or On-Demand
  state notice, a manual reconcile) still fails at `PromotionPolicy` with no lease and no write, and reaches the alert topic.
  Before the change the same run could take the lease after `ReleaseBoot` and revert the prepare. `PrepareOwnsFailover` keeps
  its `odStartedAt` condition: the window is closed by refusal (fail-closed), not by relaxing it.
- A duplicate delivery of the warning or the hook ends `Failed` at `PrepareGate` inside that window and `PrepareOwnedByPeer`
  after it, with no write; the first recorded time is kept.
- `RecordHolderLoss` committed and `FailoverMode` failed: the notice stays, the mode stays `spot-active`, nothing starts, and
  origin-guard's run for the same warning prepares; the failover completes. A first refresh failure in that state ends
  `HolderLeaving` instead of `Failure`, and a second still asks for a prepare.
- After the failover, the old holder's warning or hook ends `EventIgnored`; a late guard-signal prepare ends `Failed` at
  `PrepareGate` with no write (unchanged).
- `SkipStable` and holder leaving read od-standby's time until origin-guard records its own. If origin-guard never records
  (its 120 s lease budget runs out), their 10-minute windows start up to that lease wait earlier. Their other conditions are
  unchanged.

Not changed here, the same before and after: a prepare with no notice on the holder (manual, guard-health) is moved back to
`spot-active` by an origin-guard reconcile run in its boot wait while the Spot is healthy, in service and ready (replay only; [#204](https://github.com/nagi4757/ec-portfolio/issues/204)).
This is more than an extra On-Demand start and an alert: each revert counts as a promotion (two per 30 minutes) and uses one of the
day's three On-Demand starts. In the replay, a guard-health prepare whose promotion is then refused by the 30-minute limit stays at
`failover-prep` with the On-Demand host running and the address on the failing Spot, so the failover does not complete and does not
recover by itself until that Spot ends or `day-close`. Whether it happens in production is not confirmed. #204 needs its own change.
P3-c7 below changes it for a guard-health prepare.

### Tests

- `runtime-asl.test.mjs` (block `3b-2`, 19 cases; 732 tests, 713 on main): the 12-21 order, H1 at `PollBoot` and
  `ReadSsmOnline`, the 111 ms window, the record's order, field and kept time, the prepares that record nothing, and its
  refusals and errors. On the definitions of main, 11 of the 19 fail and 8 (unchanged behaviour) pass.
- `runtime-asl.mutation.mjs`: 6 behaviour mutants and 8 fence mutants of the new transaction, all killed; 1216/1216 (1202 on main).
- `cold-standby-plan-test.py`: 316 tests (303 on main): `P3c6Tests` (13) and the earlier transitions judged on the source
  without this change (`without_holder_loss`, anchor `HOLDER_LOSS_REVIEWED`). The mutation run gains 63 mutants (17 checks,
  46 scope): 924/924 killed (486 checks, 438 scope). Their killers are recorded in this change (#190): 924 records, the 861 of
  main unchanged; with the new record all 924 are killed by their recorded killer alone.
- `runtime-iam.test.py`: passes with no IAM change: od-standby already writes `instance#` in the same fenced transaction
  (`RecordHealthFailure`).

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 1 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["od_standby"]`, in place, in `definition` only. The other four machines, the outputs, IAM, the
schedules, the groups, the launch templates and the bundle object are no-op.

### Plan gate (`p3c6`)

```bash
scripts/cold-standby-plan-gate.sh p3c6 "$PRIVATE_DIR/p3c6.tfplan" "$PRIVATE_DIR/p3c6.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3c6.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly one in-place update, `aws_sfn_state_machine.runtime["od_standby"]`, in `definition` only;
- the new definition is the reviewed source, with `RecordHolderLoss` added and `PathChoice` changed, nothing else;
- the stored definition is the one P3-c3 left: the reviewed source without `RecordHolderLoss` and its `PathChoice` choice;
- the new content, as the gate itself reads it: the one branch, last, is `PrepareGate`'s holder-loss condition behind
  `$path='prepare'` and `$request.trigger='event'`; `RecordHolderLoss` is `FailoverMode`'s task (type, resource, retry, catch,
  timeout) leading to `FailoverMode`; its items are the maintenance check, `FailoverMode`'s mode condition as a check with no
  write, the lease labelled `RecordHolderLoss`, and the holder record with `if_not_exists` on the one field the event names;
- the state the bundle left: the production template at version 7 named by the group, the measurement template at version 2
  named by its group (measurement stack on), and both loaders pinning the same object; the state P3-c left for the other
  machines; every other resource and output no-op, and no drift beyond the allow-list, with the read-back argument of `p3c1`.

The mode prints `bundle_sha256` and `bundle_version_id`, which the apply kit compares with the bundle apply's pins. The tests
pin the digests of the fixture rendering: the stored definition is P3-c3's (`3f81c4e5…`), the new one this change's
(`b4c9df88…`). The other modes refuse this plan: `spot-bundle`, `p3c7`, `p3c5` and `p3c4` (the
od_standby definition), `p3c3` and `p3c1` (one update), `p3c2` (added states), `cognito`. `p3c6` refuses the bundle plan.

### Apply

**Order:** after the runtime bundle is applied and converged (done on 2026-12-22). The plan starts from what it left: state serial
77, production template version 7, measurement template version 2, bundle digest `156f3dac…`. The desired image parameter's
version moves with every failover (#183), so it is read again right before the plan. In daytime like P3-c5 and the bundle, without
`--runtime-posture`. A credentialed saved plan with the Plan role, `p3c6`, `ValidateStateMachineDefinition` on the final
definition, `verify` right before the apply, then the apply and a convergence plan (`No changes`), each once. An execution already running keeps the definition it started
with; the next od-standby execution uses the new one.

Result (2026-12-22, JST):

| Step | Time | Result |
|---|---|---|
| Saved plan | 15:38:46-15:40:05 | `Plan: 0 to add, 1 to change, 0 to destroy`; gate `PASS p3c6`; `ValidateStateMachineDefinition` OK, no diagnostic |
| Apply | 15:41:06-15:41:13 | 0 added, 1 changed, 0 destroyed; only the od_standby `definition` and its `revision_id` moved |
| Convergence plan | 15:42:20-15:42:34 | `No changes`; changes=0, outputs=0, outside_allowlist=0; state serial 78 |

### Not verified

- od-standby making the first record on a real interruption (the 12-21 order): replayed only. At 16:05 on 12-22 origin-guard had
  recorded first, so only keeping its value is confirmed. The outage of that interruption was not measured.

### Rollback

Revert the change and apply the previous definition (a plan `p3c6` does not accept; it needs its own reviewed check). A time
recorded by `RecordHolderLoss` stays on the record; origin-guard writes the same field.

## Phase 6C-5c P3-c7: the holder's failed refreshes read by origin-guard (#204)

**Applied on 2026-12-22 at 20:11 JST** (0 added, 1 changed, 0 destroyed; state serial 78 to 79), after P3-c6 above. The
convergence plan at 20:12 reported `No changes`. How a real guard-health prepare behaves is not confirmed in production.

od-standby asks for a prepare when its refresh of the Spot holder fails twice (`HealthFailureChoice`,
`instance#<holder>.healthFailures >= 2`, then `RequestHealthFailover`: a `manual` trigger with reason `health-failed-twice`).
That prepare leaves no interruption warning or terminate hook on the holder. While the On-Demand host boots, origin-guard's
reconcile runs (a tick, an ECS task stop, the On-Demand host's state notices) read `failover-prep` with that Spot still in
service and its `ready#` from before the failures, and took `RecoverObserved`: the promote-od child kept the Spot
(`AbortOdMode`), moved the mode back to `spot-active`, stopped the On-Demand host and counted a promotion. The Spot kept
failing, so the next failures prepared again, each prepare one of the day's three On-Demand starts. Replay only; whether it
occurred in production is unconfirmed. Of the 12 combinations of trigger (tick or ECS stop), `ready#` validity (24 h, 9 min, expired) and forced
shutdown, before and with #203 (the same results):

- 2 stay in `failover-prep` with the address on the failing Spot, the On-Demand host running and the day's three starts used:
  the third prepare's child is refused at the limit of two promotions in 30 minutes;
- 1 ends in `spot-active` on the failing Spot, the On-Demand host stopped and the three starts used;
- 5 complete the failover at the second prepare (two starts), and the 4 with an expired `ready#` at the first, after a guard
  run ends `FAILED` (no write, an alert);
- with one promotion already in the last 30 minutes, 8 of the 12 stay in `failover-prep` after two starts (with a `ready#` of
  9 minutes, later guard runs end `FAILED`).

With this change all 24 complete the failover at the first prepare (one start; one move, two with the earlier promotion).

### The change (`runtime-asl-build.py`, origin-guard)

`HOLDER_HEALTH_FAILED` is `$exists($holderRecord.healthFailures.N) and $number($holderRecord.healthFailures.N)>=2`, the count
od-standby prepares on, read on the holder record of the same run (the `Reconcile` snapshot; `ReadHolderRecord` under the lease):

- `Reconcile`'s branch to `PrepareOwnsFailover` takes it beside the two notices: a prepare replacing a holder that failed its
  refresh twice owns the failover (no lease, no write), under the same `odStartedAt` and 80-minute orphan bounds;
- `StablePromotionPolicy`'s branch to `AbortOdMode` takes its negation as a last clause: such a holder is not healthy again on
  a `ready#` from before the failures;
- under the lease, a promote-spot reads the mode and the day again and takes the same branch on them: `ReadHolderReady` leads
  to `StableIntentChoice`, which sends a promote-spot to `ReadStableMode` and `ReadStableDay` (consistent reads with
  `ReadHolderRecord`'s retry and failure), then `StablePrepareChoice` to `StablePrepareOwns` (a Pass to `Release`: no write, the
  lease released) or on to `ReadHolderRecord`. `Reconcile` reads the mode first and the day about 16 reads later, both before
  the lease: a run that read the mode after a prepare's `FailoverMode` and the day before its `RecordStart` saw no start, and
  one that read the holder before its interruption warning was recorded saw no notice. The holder and its record are those of
  the snapshot under the lease. A re-read that still fails after its retries takes `ReadHolderRecord`'s failure path: from
  `failover-prep` the run marks `degraded` (`MarkDegraded`) and ends `FAILED` with an alert, with no stop, no association and
  the lease released;
- every other intent goes from `StableIntentChoice` straight to `ReadHolderRecord`, as before: a promote-od (a prepare's own
  child, and its #124 `SkipStable` path to `StableSkipConfirm`) reads nothing more and cannot fail on the re-read, so a
  prepare's failover and od-standby's spot-recovered abort are unchanged.

The `PrepareOwnsFailover` Comment says so. od-standby, the limits (two promotions in 30 minutes, six moves and three starts a
day), the lease, the fences and the orphan bound are unchanged.

### Safety review (replay, before and after)

- (Before P3-c8: since then, #205, each of these attestations resets the count.) Only a passing refresh resets the count (`ResetHealthFailures`). A failback (`AttestFailback`) and day-open's attestations
  (its start and the 07:55 `RefreshReadyAttest`) write a Spot `ready#` and leave the count, so a count can outlast a recovery
  until the next passing refresh. It cannot outlast a day: `day-close` sets the group to 0 every night, and each day's Spot is
  a new instance.
- No Spot `ready#` is written while the mode is `failover-prep`: every Spot attestation runs under a lease taken in
  `spot-active`, or in `od-active` for a failback. In a guard-health prepare the holder's `ready#` predates the failures, so the
  change removes no recovery that can be real.
- origin-guard cannot tell a current guard-health prepare from a manual prepare on a holder whose count a non-resetting
  attestation left: the mode records no cause, and the prepare's reason is only in od-standby's input. A manual prepare on a
  Spot with a count below 2 is unchanged (the child ends spot-recovered, or a reconcile run in the boot wait moves it back and
  the parent ends `FAILED`, as before). With a count of 2 or more left that way (about 10 to 40 minutes after a failback or the
  07:55 attestation, assuming the next refresh runs on schedule and passes), it now completes the failover to the On-Demand
  host instead of returning to the Spot: one more promotion of the two in 30 minutes, and a move the next failback undoes,
  within the same limits. Only an operator's `StartExecution` of od-standby reaches this: the other prepares start on a current
  count (guard-health), a new day's instance (`open-missed`), or a notice or no holder (`guard-signal`). Telling the two apart
  needs od-standby or day-open too (below), so it is left as it is.
- Between `FailoverMode` and `RecordStart` (no `odStartedAt` yet; 111 ms on 2026-12-21): a reconcile run whose two reads fall
  there takes `RecoverObserved` and waits for the prepare's lease (`BootstrapBusy`). Under the lease it now reads the prepare's
  mode and start and leaves a guard-health prepare, or one whose holder got a notice after the run's first reads (before: the
  first moved back, the second refused under the lease and marked `degraded` during the boot). A run that read `degraded` just
  before a prepare is the same. A manual prepare on a Spot with a count below 2 is still moved back there, as before. An
  earlier prepare's `odStartedAt` in the day record already leads to `PrepareOwnsFailover` or, past 80 minutes, to the orphan
  path, with and without this change.
- The orphan bound, unchanged: a run 79 minutes after `odStartedAt` ends `PrepareOwnsFailover`, one at 81 minutes
  `BootstrapOrphan`, then `degraded`.
- A prepare whose child the 30-minute limit refuses (two other promotions in the last 30 minutes, an existing case): the guard
  runs now end `PrepareOwnsFailover` until the orphan bound instead of `FAILED` with an alert each; od-standby still ends
  `FAILED` and alerts (the child and the parent). The state stays `failover-prep` with the On-Demand host running and the address
  on the failing Spot until the orphan bound turns it `degraded` (no alert); then each guard tick ends `FAILED` again, as
  before. Nothing completes the failover once the limit frees, with or without this change. Replayed on fixtures from a prepare
  refused at 18:00 (with and without this change, but for the guard runs before the orphan bound):
  - on its own: when the Spot leaves (the address has no holder), a guard tick after the orphan bound adopts the running
    On-Demand host (`ReadAdoptReady`, within the adoption's bounds: the prepare window, 20 minutes before `odDeadline`, one
    adoption a day); otherwise `day-close` at 22:00 stops the On-Demand host, parks the address on it and turns the mode `off`;
    a prepare stuck at 21:00 ends the same way;
  - not a recovery path: od-standby refuses a prepare while the On-Demand host runs (`PrepareGate`: `PrepareOwnedByPeer` in
    `failover-prep`, `Failed` in `degraded`); a supervise run does nothing; a manual origin-guard promote-od ends `FAILED` at
    `PromotionPolicy` (the On-Demand host's `ready#` of this boot expired);
  - only with an operator's separate approval (manual `StartExecution`s, not run here): after the orphan bound, an od-standby
    stop and then a prepare (one more of the day's three starts, in the prepare window, with the limit free) completes the
    failover; before it, a stop only stops the On-Demand host. A manual change of the mode record is no designed path. The steps are
    in "Operator recovery of a failover stopped by the promotion limit" below.
  The guard cannot tell a booting prepare from one that ended before the orphan bound, since no record marks a prepare's end.
- `RecoverObserved` from `degraded`, a notice prepare and the day's start limit (`PrepareGate`): unchanged.

Not taken: resetting the count at `AttestFailback` and `RefreshReadyAttest` (two more machines, and a manual prepare is still
not told apart); recording the prepare's cause on the mode (a new record contract, and od-standby with origin-guard); a time on
the count (a new attribute, and od-standby); for the `FailoverMode` to `RecordStart` window, a re-read under the lease for every
dispatch (wider than the race), a refusal at `PromotionPolicy` for a count of 2 or more in `failover-prep` (an orphaned prepare
before `RecordStart` would end `FAILED` on every tick instead of moving back), or a bound on the mode's `updatedAt` (a guess at
the prepare's timing).

### Tests

- `runtime-asl.test.mjs` (`#204`, 31 cases; 763 tests, 732 with #203): the guard-health prepare on each boot-wait run (tick,
  ECS stop, On-Demand pending and running, reconcile), the child at counts 2 and 3, a promotion in the last 30 minutes, an
  expired `ready#`, spot-recovered at no count, 0 and 1, the manual revert, the limits, the orphan bound at ±60 s, `degraded`,
  the failback trade-off (a count of 2 left by `AttestFailback`, and 0), the threshold against od-standby's, and the
  `FailoverMode` to `RecordStart` window: counts 2 and 3, a notice (`interruptionAt`, `terminatingAt`) recorded after the first
  reads, a run that read `degraded`, the bound 60 s inside and past when the re-read runs, and unchanged a manual prepare, a
  count of 1 and a fresh `degraded`; the shape of the re-read (`StableIntentChoice` sending only a promote-spot to it, its
  reads equal to `ReadHolderRecord` but for the key and the variable, the choice equal to `Reconcile`'s branch on the
  variables read under the lease); each of the two reads failing after its retries, ending as a failing `ReadHolderRecord`
  does; with the re-read failing on every call, a guard-health prepare that still fails over and a manual prepare that still
  ends spot-recovered (the child never reaches it); and the #124 skipping promote-od child with no read added under the lease.
  On the definitions with #203 only, 20 of the 31 fail and 11 (unchanged behaviour) pass.
- `runtime-asl.mutation.mjs`: 15 mutants (the count left out of either branch, or its threshold at 1 or 3 in either; the
  re-read on the snapshot mode or day, without the count, at a count of 1, without the bound, skipped, or failing; every
  intent sent to the re-read, or a promote-spot sent past it), all killed; 1231/1231 (1216 with #203).
- `cold-standby-plan-test.py`: `P3c7Tests` (12) and the earlier transitions judged on the source without this change
  (`without_health_failures`, anchor `HEALTH_FAILURES_REVIEWED`). Run locally on 2026-12-22 in an isolated run (Terraform
  1.16.0, provider-free `terraform console -no-color` only, through a guard; no network, no AWS credentials, no backend
  or state): 328 test cases pass; the mutation run kills all 981 mutants (57 for this change, 15 checks and
  42 scope; plan gate 501/501, first-refresh scope 480/480); the killers are recorded again (#190): 981
  records, the 924 earlier ones unchanged and none missing, and with the new record all 981 are killed by their recorded
  killer alone. CI ran them on PR #212 (run 51018743592) and on main `0dd3d61` (run 51026322349): 328 test cases pass, 981/981
  mutants are killed, all by their recorded killer alone, and the ASL mutation run above kills 1231/1231.
- `runtime-iam.test.py`: PASS in the same local run and in both CI runs (offline source contract; the runtime roles' calls as with
  #203). origin-guard
  already reads `instance#`, `mode` and `day#` (the `Reconcile` snapshot, `ReadHolderRecord`, `ReadMode`, `ReadTickDay`): no IAM
  change.

### Plan delta

Expected, not from a real plan:

```
Plan: 0 to add, 1 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["origin_guard"]`, in place, in `definition` only. The other four machines, the outputs, IAM,
the schedules, the groups, the launch templates and the bundle object are no-op.

### Plan gate (`p3c7`)

```bash
scripts/cold-standby-plan-gate.sh p3c7 "$PRIVATE_DIR/p3c7.tfplan" "$PRIVATE_DIR/p3c7.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3c7.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly one in-place update, `aws_sfn_state_machine.runtime["origin_guard"]`, in `definition` only;
- the new definition is the reviewed source, with exactly `StableIntentChoice`, `ReadStableMode`, `ReadStableDay`,
  `StablePrepareChoice` and `StablePrepareOwns` added, none removed, and `Reconcile`, `StablePromotionPolicy`,
  `PrepareOwnsFailover` and `ReadHolderReady` changed, nothing else;
- the stored definition is the one P3-c5 applied (kept by the runtime bundle and P3-c6): the reviewed source with the two
  clauses, the Comment and the re-read undone;
- the new content, as the gate itself reads it: the count once, inside the notices' parentheses, in the one branch to
  `PrepareOwnsFailover`; once, negated, as the last `and` clause of the one branch to `AbortOdMode`; `ReadHolderReady` to
  `StableIntentChoice`, which sends a promote-spot to the two reads and every other intent to `ReadHolderRecord`; the two
  reads, each `ReadHolderRecord`'s own read with only the key and the variable changed; `StablePrepareChoice` that branch to
  `PrepareOwnsFailover` on the variables read under the lease, defaulting to `ReadHolderRecord`; and `StablePrepareOwns` a
  Pass to `Release`;
- od_standby is the definition P3-c6 applied (the reviewed source); the state P3-c left for the other machines; every other
  resource and output no-op, and no drift beyond the allow-list, with the read-back argument of `p3c1`.

The tests pin the digests of the fixture rendering: the stored definition is P3-c5's (`8e2fb4d2…`), the new one this change's
(`297a0196…`). The other modes refuse this plan: `p3c6`, `spot-bundle` and `p3c2` (the origin_guard definition), `p3c5` and
`p3c4` (added states), `p3c3` and `p3c1` (one update). `p3c7` refuses the P3-c6, P3-c5, bundle and converged plans.

### Apply

**Order:** after the runtime bundle and P3-c6 (#203) are applied and converged (both done on 2026-12-22). The plan starts from what
P3-c6 left: state serial 78, od_standby at the P3-c6 definition, production template version 7, measurement template version 2,
bundle digest `156f3dac…`. The desired image parameter's version moves with every failover (#183), so it is read again right
before the plan. In daytime like P3-c5, without `--runtime-posture`. A credentialed saved plan with the Plan role, `p3c7`,
`ValidateStateMachineDefinition` on the final definition, `verify` right before the apply, then the apply and a convergence
plan (`No changes`), each with its own approval. An execution already running keeps the definition it started with.

Result (2026-12-22, JST):

| Step | Time | Result |
|---|---|---|
| Apply | 20:09:57-20:11:02 | 0 added, 1 changed, 0 destroyed; state serial 79 |
| Convergence plan | 20:11:25-20:12:26 | `No changes` |

### Not verified

- A real guard-health prepare, the `FailoverMode` to `RecordStart` window and a notice recorded after a run's first reads
  (replay only).

### Rollback

Revert the change and apply the previous definition (a plan `p3c7` does not accept; it needs its own reviewed check). The change
writes nothing.

## Phase 6C-5c P3-c9: a refresh and an operator's prepare on a healthy Spot (#208)

**Applied on 2026-12-23 at 08:40 JST** (0 added, 1 changed, 0 destroyed; state serial 79 to 80), after P3-c7 above and, in spite of
its number, before the P3-c8 change. The convergence plan at 08:42 reported `No changes`. In the refresh of the Spot holder at 10:32
that day, `FenceRefreshSpotSmoke` and `RefreshSpotAttest` succeeded with the check that accepts `spot-active` only. A refresh refused by
that check and an operator's prepare are not confirmed in production.

An operator's prepare on a healthy Spot is a planned switch to the On-Demand host. While the On-Demand host boots,
origin-guard moves the mode back to `spot-active` if the Spot's `ready#` is valid (`RecoverObserved`, or the promote-od child's
`AbortOdMode`): by design, a healthy holder needs no failover. The prepare then ends `FAILED` after it used one of the day's
three starts and wrote the desired image SHA. A check before the start that the `ready#` has lapsed does not close this:

- **a refresh that waits for the lease.** `RefreshSpotPath` is chosen in `spot-active`, but `Bootstrap`,
  `FenceRefreshSpotSmoke` and `RefreshSpotAttest` accepted all seven modes. A refresh in `BootstrapBusy` (up to 120 s) takes the
  lease the prepare releases for the boot, and writes a new 10-minute `ready#` in `failover-prep`;
- **a refresh that finishes first**, between that check and the prepare's `FailoverMode`.

Replay only; whether it occurred in production is unconfirmed. On the definitions with #204, all 16 replayed orders of a refresh
and an operator's prepare end `FAILED` after the mode, the day's start, the desired SHA and the On-Demand start were written.

### The change (`runtime-asl-build.py`, od-standby)

- **F1.** `FenceRefreshSpotSmoke` and `RefreshSpotAttest` accept `spot-active` only, as `ResetHealthFailures` did. A refusal
  of the fence by its mode check alone goes to `ClassifyRefreshFence` and then to the #152 reads (`ReadSupersedeMode`), so a refresh
  overtaken by a holder-loss failover still ends `refresh-superseded`. Any other refusal is `Failure`, as before.
- **F2, the input.** `ActionChoice` accepts a prepare in three forms and ends every other one in `BadInput`, before the lease:

  | Form | Fields |
  | --- | --- |
  | event | `trigger: event`; `action` absent or `prepare` |
  | automatic | `trigger: manual`, `action: prepare`, no `expectedHolder`, and one of the three child starts: `guard-signal` from `Prepare`, `health-failed-twice` from `RequestHealthFailover`, `open-missed` from `OpenMissed`, each with the `scheduledTime` its parent makes (`manual-<execution ARN>-<state>`) |
  | operator | exactly `trigger: manual`, `scheduledTime`, `action: prepare`, `expectedHolder`; `expectedHolder` equals the holder this run reads, or `none` when the address has none |

  Before, a prepare with no `action`, with any `reason`, or from the scheduler was accepted. No definition or schedule sends one.
- **F2, under the lease.** For an operator's prepare on a Spot, `ReadPlannedHolder` reads the address again and `PlannedHolderChoice`
  compares it. `PlannedFailoverMode` is `FailoverMode` with one more item in the same transaction: a `ConditionCheck` that
  `ready#<expectedHolder>` exists, names that instance and has `validUntil` before now. A refusal ends `FAILED` with the lease released:
  no mode, day, desired SHA or On-Demand change. The run record stays, so a new attempt needs a new `scheduledTime`.
- `expectedHolder` `none`, or the On-Demand host's id, is an operator's recovery (no healthy Spot serves) and goes to `FailoverMode` as before.

```json
{"trigger":"manual","scheduledTime":"manual-<new value>","action":"prepare","expectedHolder":"<the Spot holding the address>"}
```

### Safety review (replay, before and after)

The same 16 orders (a refresh before, during and after the prepare's `Bootstrap`; no other run, a tick, an ECS stop, the On-Demand
host running), with the real definitions of both machines:

| Order | With #204 | With this change |
| --- | --- | --- |
| the prepare moves the mode first (8) | the refresh writes `ready#`; the prepare ends `FAILED` after its writes | the refresh ends `FAILED` at its first fence, no `ready#`; the prepare ends `od-active` |
| the refresh finishes first (8) | the prepare ends `FAILED` after its writes | the prepare is refused in `PlannedFailoverMode`, nothing moved |

- The automatic prepares take the same states, writes and result as before, in every case replayed: an interruption event,
  `guard-signal`, `health-failed-twice`, `open-missed`.
- **An expected alert.** A refresh refused by F1 while the holder has no interruption warning or terminate hook ends `FAILED` and
  alerts once. Before, it wrote the `ready#` that moved the prepare back.
- A refused transaction is tried again twice within seconds, as every fenced write: a `ready#` that lapses in those seconds
  passes, which is correct.
- **Not covered: day-open.** `AttestSpot` and `RefreshReadyAttest` of day-open still write a Spot's `ready#` in any mode. An operator's
  prepare is not started while a day-open runs.
- An operator who writes a child's `scheduledTime` by hand passes as an automatic prepare. The form guards against mistakes, not
  against someone who may start executions.
- Only the operator form is new. The parents already send the automatic forms, so no other machine changes and an execution that is running keeps its definition.

### Tests

- `runtime-asl.test.mjs`: 844 tests (763 with #204). New: the input matrix (a missing or mistyped field, an unknown reason, a wrong
  state in `scheduledTime`, an extra field, `none` with a holder, a holder that is not the expected one), the real inputs of every
  parent, `ready#` missing, of another instance, mistyped, and at one millisecond on each side of its bound, a holder replaced before the
  lease, a failing read, the peer path, both refusal points of a refresh with and without a notice, and the race orders. The mock compares
  DynamoDB values with their type.
- `runtime-asl.mutation.mjs`: 35 new mutants, all killed; 1266/1266 (1231 with #204).
- `cold-standby-plan-test.py`: 340 tests (328 with #204; 12 new in `P3c9Tests`). Gate mutation: 1037/1037 killed (981 with #204), 518 checks
  and 519 scope. `runtime-iam.test.py` passes. These are local runs with a provider-free `terraform console`; no plan was made. CI
  runs the same suites on the pull request and on main.
- No IAM change: `CheckRuntimeFence` already allows `ConditionCheckItem` on `ready#*`. The reads are ones od-standby already makes.

### Plan delta

The real saved plan of 2026-12-23:

```
Plan: 0 to add, 1 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["od_standby"]`, in place, in `definition` only. The other four machines, the outputs, IAM, the
schedules, the groups, the launch templates and the bundle object are no-op.

### Plan gate (`p3c9`)

```bash
scripts/cold-standby-plan-gate.sh p3c9 "$PRIVATE_DIR/p3c9.tfplan" "$PRIVATE_DIR/p3c9.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3c9.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly one in-place update, `aws_sfn_state_machine.runtime["od_standby"]`, in `definition` only;
- the new definition is the reviewed source, with exactly `ClassifyRefreshFence`, `ReadPlannedHolder`, `PlannedHolderChoice` and
  `PlannedFailoverMode` added, none removed, and `ActionChoice`, `FenceRefreshSpotSmoke`, `PathChoice` and `RefreshSpotAttest` changed;
- the stored definition is the one P3-c6 applied and P3-c7 kept: the reviewed source with those changes undone;
- the new content, as the gate itself reads it: the mode check of the two refresh writes equals `ResetHealthFailures`'; the input
  condition, written out in the gate; one branch to `ReadPlannedHolder`; and `PlannedFailoverMode` equals `FailoverMode` but for its label and
  the `ready#` check;
- origin_guard is the definition P3-c7 applied; every other resource and output no-op, and no drift beyond the allow-list,
  with the read-back argument of `p3c1`.

The tests pin the digests of the fixture rendering: the stored definition is P3-c6's (`b4c9df88…`), the new one this change's
(`8144664e…`).

### Apply

**Order:** runtime bundle, P3-c6 (#203), P3-c7 (#204), then this change, each converged. The first three were applied and converged
on 2026-12-22 and left state serial 79. `p3c6` and `p3c7` refuse a plan made from a source that has this change. In daytime like
P3-c7, without `--runtime-posture`. A credentialed saved plan with the Plan role, `p3c9`, `ValidateStateMachineDefinition` on the
final definition, `verify` right before the apply, then the apply and a convergence plan (`No changes`), each with its own
approval. No operator's prepare is started between the merge and the convergence.

Result (2026-12-23, JST):

| Step | Time | Result |
|---|---|---|
| Apply | 08:39:49-08:40:59 | 0 added, 1 changed, 0 destroyed; state serial 80 |
| Convergence plan | 08:41:18-08:42:22 | `No changes` |

### Not verified

- A real refresh refused by F1 and a real operator's prepare with this input (replay only).
- DynamoDB's own answer for a `validUntil` of another type (the mock refuses it).

### Rollback

Revert the change and apply the previous definition (a plan `p3c9` does not accept; it needs its own reviewed check). The change adds
no record. An operator's input with `expectedHolder` is accepted by the previous definition too, without its check.

## Phase 6C-5c P3-c8: failure counts, a duplicate prepare, a database upgrade and the stops of the On-Demand host (#205, #214, #213, #220, #222)

**Applied on 2026-12-23 at 13:40 JST** (0 added, 2 changed, 0 destroyed; state serial 80 to 81), after P3-c9 above. The
convergence plan at 13:42 reported `No changes`. Five changes of `day-open` and `od-standby` in one apply,
because they change the same two definitions. The plan gate mode is `p3c8` (below).

### The change (`runtime-asl-build.py`)

- **#205, a count that outlives a recovery (both).** `instance#<Spot>.healthFailures` was set to 0 only by a passing refresh. A Spot that
  passed its smoke at the opening, at 07:55 or before a failback kept the count from before: its next single failed refresh
  could reach 2 and ask for a prepare, and origin-guard read it as a failing holder (`HOLDER_HEALTH_FAILED`), so a prepare with no
  other evidence went to the On-Demand host instead of back to the healthy Spot. `AttestSpot`, `RefreshReadyAttest` and `AttestFailback` now
  set the count to 0 in the transaction that writes the `ready#`: both or neither. The On-Demand host's attestations do not change.
- **#214, a duplicate prepare on the third start of the day (od-standby).** The mode is the first read of a run and the day one of the
  last. On 2026-12-22 at 16:05 the duplicate read `spot-active`, the other prepare moved the mode and recorded the third start, and
  the duplicate read `starts` = 3: `PrepareGate` had no branch for that and it ended `FAILED` with an alert. A new last branch of
  `PrepareGate` takes a prepare that read `spot-active` or `degraded` with a start recorded within 80 minutes, reads the mode again
  (`ReadGateMode`, consistent) and ends `prepare-owned-by-peer` on the conditions `PeerPrepareChoice` already uses (`GatePeerChoice`), or
  `Failed` as before. It takes no lease, writes nothing and never leads to a start: the limit of three a day is unchanged.
- **#213, a minor version upgrade of the database (day-open).** `RDS_START_PENDING` has `upgrading` too: an upgrade that begins after the
  start of the database is polled again (`RdsAvailable`) instead of failing at once. Only `available` opens, and the bounds are the same
  40 polls and 20 minutes. `backing-up` after the upgrade was already waited for. `maintenance`, `modifying` and `rebooting` have not
  been observed there and still fail at once. `NightGate` does not change: a database found `upgrading` before the start ends `FAILED`
  with no write. This is the second line. The first is an upgrade at a chosen time outside service hours.
- **#220, an operator's stop of the serving host (od-standby).** `ActionChoice` took any input with `action` `stop` and nothing after it read
  the address, so a stop by hand in `od-active` stopped the host that served and ended `SUCCEEDED`. A stop now has two forms, as a
  prepare since P3-c9, and every other input ends in `BadInput` before the lease:

  | Form | Fields |
  | --- | --- |
  | automatic | `trigger: manual`, `action: stop`, no `expectedHolder`, and one of origin-guard's two child starts: `guard-signal` from `StopStray`, `spot-recovered` from `StopPreparedOd`, each with the `scheduledTime` origin-guard makes |
  | operator | exactly `trigger: manual`, `scheduledTime`, `action: stop`, `expectedHolder`; `expectedHolder` equals the holder this run reads (`none` when the address has none) and is not the On-Demand host |

  Under the lease `ReadPlannedHolder` reads the address again and `PlannedHolderChoice` compares it: an address that moved since the
  input was checked ends `FAILED` with no host write and the lease released. The automatic stops are not checked for the holder:
  origin-guard stops an On-Demand host that holds the address on purpose in `degraded`.
- **#222, a stop decided before a failover (od-standby).** origin-guard reads the mode first and the hosts later. When the reads between
  them are slow (about 4 seconds or more, a retry is enough), it combines `spot-active` with an On-Demand host that a prepare has started
  since, takes it for a stray one and asks for the stop. The transaction before the stop accepted every mode, so the stop took the
  host from the running failover, which ended `degraded`, with no holder of the address after a Spot interruption. A requested stop
  (`action` `stop`) now reads the mode again under the lease (`ReadStopMode`, consistent; every writer of the mode needs that lease).
  In `failover-prep`, `od-active` and `failback` (`StopModeChoice`) an automatic stop releases the lease and ends `SUCCEEDED` with no
  other write, and an operator's ends `FAILED`. In every other mode it goes on as before. `StopPreparedOd` is sent after the mode is
  back in `spot-active`, so it still stops the host. The supervision's own stop keeps its path: past the deadline of the day it stops
  the host in `od-active` on purpose.

### The other workflows while the database is `upgrading` (unchanged, now pinned by a replay)

| Workflow | Result |
| --- | --- |
| day-open, found `upgrading` before the start | `FAILED` (alert) at `NightGate`, no write |
| ready-check | `FAILED` (alert), no write |
| od-standby, any prepare | `FAILED` at `PrepareGate`, no write: the On-Demand host cannot serve without the database |
| origin-guard | records an interruption notice and asks for the prepare as before; a `degraded` On-Demand holder is stopped, one in `od-active` is not |
| day-close | closes the hosts, waits for `stopping` or `stopped` until 22:45, then `FAILED` (alert) with the mode `degraded` |

An upgrade that is still running when a Spot is interrupted therefore leaves no failover: a planned upgrade belongs outside service
hours, with the workflows idle.

### Safety review (replay, before and after)

- The attestation and a failing refresh both run under the lease, so they are ordered: a failure before the proof is cleared by it,
  one after it counts 1 and two in a row still ask for a prepare. A refused attestation leaves the `ready#` and the count as they were.
- A Spot attestation needs a smoke that passed in the same run, so a count is never cleared without a proof.
- After a real failback of a Spot that had failed twice, a prepare with no evidence on the holder keeps that Spot (`spot-recovered`); on
  the definitions before, it went to the On-Demand host.
- With one or two starts the 16:05 order passes `PrepareGate`, is refused at `FailoverMode` and ends `prepare-owned-by-peer` after it
  releases its lease, before and after. When the other prepare moved before the duplicate read the hosts (On-Demand `pending` or
  `running`), it was `FAILED` at every count and is now `prepare-owned-by-peer`.
- A day that is really spent, `standby-hold`, a database that is not `available` and an On-Demand host that runs in an unmoved mode keep
  `Failed`; a start in the last 80 minutes costs one more read.

- An automatic stop in `off`, `spot-active`, `day-close` and `degraded` makes the same writes as before, after one more read.
- 3,972 replayed races of an origin-guard with a slow or a normal read against a failover, automatic and by hand: 570 ended with the
  host stopped before #222 and none after. Of another 11,989 races of the manual switch with the other workflows, 134 did, all with a
  slow read of an origin-guard, and none does now; the other results are the same.

### Tests

- `runtime-asl.test.mjs`: 1032 tests (844 with #208); 188 new, of which 19 are the recovery procedure below, 67 #220 and 30 #222. 151
  tests fail on the definitions of P3-c9, all 30 of #222 also on those before it; the rest pin what does not change. `upgrading` moved
  from the statuses that fail at once to the ones that are waited for. Four older tests wrote a stop by hand and now send origin-guard's
  input.
- `runtime-asl.mutation.mjs`: 74 new mutants, all killed; 1340/1340 (1266 with #208).
- `runtime-schedule.test.py --mutation` and `runtime-iam.test.py` pass. No IAM change: both roles already update `instance#*` and read the
  table.

### Plan delta

The real saved plan of 2026-12-23:

```
Plan: 0 to add, 2 to change, 0 to destroy.
```

`aws_sfn_state_machine.runtime["day_open"]` and `["od_standby"]`, in place, in `definition` only.

Result (2026-12-23, JST):

| Step | Time | Result |
|---|---|---|
| Apply | 13:39:57-13:41:14 | 0 added, 2 changed, 0 destroyed; state serial 81 |
| Convergence plan | 13:41:33-13:42:46 | `No changes` |

### Plan gate (`p3c8`)

```bash
scripts/cold-standby-plan-gate.sh p3c8 "$PRIVATE_DIR/p3c8.tfplan" "$PRIVATE_DIR/p3c8.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/p3c8.tfplan" <saved_plan_sha256> <source_commit>
```

The mode accepts only the following plan, and the other modes are unchanged:

- exactly two in-place updates, `aws_sfn_state_machine.runtime["day_open"]` and `["od_standby"]`, each in `definition` only; one of them
  alone is refused;
- each new definition is the reviewed source. `day_open`: `AttestSpot`, `RdsAvailable` and `RefreshReadyAttest` changed, nothing added.
  `od_standby`: exactly `ReadGateMode`, `GatePeerChoice`, `ReadStopMode` and `StopModeChoice` added, and `ActionChoice`, `AttestFailback`, `PathChoice`, `PlannedHolderChoice`
  and `PrepareGate` changed. No state removed;
- each stored definition is the one P3-c9 left: the reviewed source with those changes undone. `day_open` is the definition every step
  since P3-c1 kept. A plan that would apply P3-c9 and this change together is refused;
- the new content, as the gate itself reads it: each Spot attestation is the `ready#` of its target and then the reset of that instance's
  count in the same table; the five database statuses inside the bounds that were there; the new branch of `PrepareGate` is its last one
  and equals the peer branch for the two modes before a prepare; `ReadGateMode` and `ReadStopMode` equal `ReadPeerMode` but for the
  variable and the next state, and `GatePeerChoice` equals `PeerPrepareChoice` but for the variables; the stop input, the branches of
  `PathChoice` to a stop and to the address read in their order (the supervision's stop first), the modes in which a requested stop goes
  on, ends or is refused, and the choice on the second address read, written out in the gate, with the On-Demand host `PrepareGate` names;
- the other three machines are the reviewed ones already; every other resource and output no-op, and no drift beyond the allow-list,
  with the read-back argument of `p3c1`.

The tests pin the digests of the fixture rendering: the stored definitions `c4dc6e6e…` (`day_open`) and P3-c9's `8144664e…` (`od_standby`),
the new ones `d1f8ff49…` and `8a97dab9…`. `p3c9` reads states this change edits, so its own cases are judged on the source before this
change, and `p3c9` refuses a plan made from a source that has it.

`cold-standby-plan-test.py`: 360 tests (346 with the patch rule of #213; 14 new in `P3c8Tests`). Gate mutation: 1124 mutants (1048 with it), 539 checks
and 585 scope, all killed.

Drift, judged by the shared rules (`drift_check` and `p3c1_desired`); the mode adds none of its own:

| Address and fields | `p3c8` |
| --- | --- |
| Spot and measurement backstops `start_time` | accepted: the next occurrence only |
| `aws_eip.ec2_origin` association, `aws_instance.demo` state and public address | accepted: the listed fields only |
| `aws_db_instance.demo` `status`, `latest_restorable_time` | accepted |
| `aws_ssm_parameter.deploy_desired_image_sha` `version` (#183) | accepted: the same SHA written again, read back right before the plan |
| Spot group `desired_capacity`, `aws_ecs_service.api` `desired_count` | refused without `--runtime-posture`: the plan is made in daytime with the Spot serving |
| `aws_db_instance.demo` `engine_version_actual` | accepted: a higher patch of 10.11 only ("Plan gate: the database's patch version" below), so the upgrade may come before or after this apply |
| Measurement group, template and roles, null to empty or the first `inline_policy` | cannot appear: the applies since then stored them |
| A role's `inline_policy`, the alert topic's `policy` after a grant changed | cannot appear: the step before this one (P3-c9) changes a definition only. After a step that changes a role's policy (the PAY.JP stages) it would appear, and this mode refuses it |

A change of another state of these machines, or of another machine, needs the lists, the content checks and the anchors of this mode
changed with it: the mode accepts exactly the states above.

### Not verified

- A real upgrade: the order and the length of `upgrading` and `backing-up`, and whether 20 minutes are enough.
- The duplicate prepare of #214, a cleared count, an operator's stop and a stop refused by the mode in production (replay only).

### Rollback

Revert the change and apply the previous definitions (its own reviewed check). The change adds no attribute. The previous definition
accepts an operator's stop with `expectedHolder` too, without its check.

## Spot shortage mails (#184)

**Applied on 2026-12-25 at 10:33 JST** (0 added / 4 changed / 0 destroyed; state serial 84); the plan after it reported `No changes`. When Spot capacity is short, Auto Scaling retries every minute or so, and before this change the rule `spot-capacity-unavailable` mailed
each failed launch: 14 mails on 2026-12-14 (11:07:52 to 11:28:33 JST) for one shortage. The mails now follow the shortage, not the launches.

### What is mailed

| Mail | When | From |
| --- | --- | --- |
| `spot-launch-failing`, `cause` = `capacity` | the first failure counted since the latest successful launch or resume; once more if failures go on into a new 60-minute window | `origin-guard`, `SpotLaunchFailing` |
| `spot-launch-failing`, `cause` = `other` | every failure whose message is not one of the two capacity messages Auto Scaling gives: a quota, a permission, a template or an abandoned launch needs a person | the same |
| `spot-cooldown-started` | the launches are paused after three failures (or churn), with the time the pause ends and whether a tick is expected to resume them today | `od-standby`, `SpotCooldownStarted` |
| `spot-resumed` | the launches are resumed | `od-standby`, `SpotResumed` |
| a workflow `FAILED`, `TIMED_OUT` or `ABORTED` | unchanged: `runtime-orchestration-failed` | all five workflows |

The shortage of 2026-12-14 gives two mails up to its pause instead of 14 (replay), and one more at the resume.

### The change

- `origin-guard` and `od-standby` already decide each of these moments. After the work (`RecordLaunchDay`, `CoolSpot`, `ResetCooldown`) the run
  now releases its lease in a state of its own (`ReleaseLaunchTally`, `ReleaseCooldown`, `ReleaseResume`, each the shared `Release` but for its
  successor) and ends `SUCCEEDED` with an outcome and a short text. No condition, write, fence or recovery step changes.
- The rule `spot-capacity-unavailable` keeps its name and matches those outcomes of the two workflows (`Step Functions Execution Status Change`,
  `SUCCEEDED`, `detail.output`) in place of Auto Scaling's failures. The target sends `$.detail.output` as the message. The text names no
  instance, ARN or address.
- No permission changes: the topic policy and the Apply role name this rule already, and no workflow publishes to SNS.

Why not the other two ways: a workflow that publishes to SNS needs a new grant and a decision on what a failed publish does to a recovery;
a CloudWatch alarm on the rule's metric knows neither the pause nor the resume, and the Plan role cannot read a second alarm's tags.

### What can be missed

- A mail comes from the run that recorded the event. A run that cannot record a failure or release its lease ends `FAILED` and is mailed by the
  other rule; the next failure is then the first one counted. An `origin-guard` that never starts sends nothing from either rule: before this
  change such a failure was still mailed. The ticks use the same workflow, and the Scheduler's own alarm (`InvocationDroppedCount`) covers
  their start.
- Step Functions sends these events to EventBridge on a best-effort basis, as Auto Scaling did.
- If the caps are used up during the pause, the resume the mail announced does not come; no further mail says so. The On-Demand host serves until day-close.
- A capacity message AWS words differently counts as another cause: more mails, not fewer.

### Plan delta

`Plan: 0 to add, 4 to change, 0 to destroy.`: the `definition` of `aws_sfn_state_machine.runtime["origin_guard"]` and `["od_standby"]`, the
`description` and `event_pattern` of `aws_cloudwatch_event_rule.spot_capacity_unavailable`, and `input_path` and `input_transformer` of its
target. Expected, from the source and an offline plan of the rule and the target with provider 6.62.0 and MOCK credentials.

Merged and not applied, the other modes that compare the workflow definitions refuse any plan (`machine definition`): merge it right before
its own apply.

### Plan gate (`spot-alerts`)

```bash
scripts/cold-standby-plan-gate.sh spot-alerts "$PRIVATE_DIR/spot-alerts.tfplan" "$PRIVATE_DIR/spot-alerts.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
```

The mode accepts exactly those four in-place updates. The two definitions go from the ones P3-c7 (`origin_guard`) and P3-c8 (`od_standby`) left
to the reviewed source, with the added states only and the three work states leading to them; the gate reads that each release equals the
shared one but for its successor, that each end is a `Succeed` with its outcome, and that the rule takes those outcomes from the two
workflows. The rule and the target start from exactly their old values. Everything else is a no-op, the other three machines are the reviewed ones.

It adds no drift rule of its own: `drift_check`, `p3c1_desired` and, because it can be the first plan after a PAY.JP step,
`role_policy_copies`. The Spot group's `desired_capacity` needs `--runtime-posture`, as in every mode.

### Tests

- `runtime-asl.test.mjs`: 18 tests (`#184`), which apply the rule's own pattern from the source to the output of each replay: the shortage of
  2026-12-14, a second shortage of the day, late and repeated events, both capacity messages on record and five other causes, the pause with and
  without a resume, and the runs that end `FAILED`. 14 mutants in `runtime-asl.mutation.mjs`.
- `cold-standby-plan-test.py`: `SpotAlertsTests` (12 tests). The older modes are judged on the source without this change. 53 mutants.

### Not verified

- In production, all of it. Whether EventBridge gives `detail.output` to the wildcard and to `input_path` as the documentation describes, and how the
  mail looks. The count of mails is checked in the next real shortage.

### Rollback

Revert the change and apply (its own reviewed check). The change adds no attribute, so either version of a workflow reads the other's day item.

## On-Demand origin bundle (#187)

**Applied on 2026-12-25; the apply finished at 11:34:29 JST** (2 added / 5 changed / 0 destroyed; state serial 86), `No changes` after it, and installed on the On-Demand host the same day. A Spot host builds its Nginx configuration from the approved runtime bundle at every launch; the On-Demand standby
kept the one an operator last installed, so it served without the per-viewer limits. `converge-origin-runtime.sh` brings the standby to the same
bundle at its boot ([runtime README](../../runtime/demo/README.md)). This change gave it what it reads.

### The change

- `aws_ssm_parameter.runtime_origin_bundle`, `/ec-portfolio/demo/runtime/origin-bundle`: `<bucket> <version id> <SHA-256>`, from the same three
  resources the launch template pins. One apply moves both, so the two hosts cannot be told different bundles. Not a secret.
- `aws_iam_role_policy.ec2_origin_runtime_bundle` on the On-Demand role: `ssm:GetParameter` on that parameter and `s3:GetObjectVersion` on the
  one bundle key. No `s3:GetObject`, no `s3:ListBucket`, no wildcard.
- The bundle gains `origin-smoke-check.sh`, the standby's own check. A Spot host verifies the file like the others and does not run it.
- `configure-origin.sh`, in the same bundle: a run stopped by SIGTERM, SIGINT or SIGHUP restores the previous configuration (bash gives the
  EXIT trap the status 0 after an untrapped signal, so it did not), and an installed Nginx is not installed again, so a boot waits for no
  package repository. Spot hosts get both with their next launch.

### Plan delta

`Plan: 2 to add, 5 to change, 0 to destroy.`: the two creates above, and as in [the bundle update of #121](#runtime-bundle-update-the-nginx-per-viewer-limits-121)
the bundle object, `aws_launch_template.ecs_spot` (version 7 to 8), `aws_autoscaling_group.ecs_spot`, and the measurement template (2 to 3) and
group. Without the measurement stack, 2 / 3 / 0. Expected from the source, the real bundle plan of 2026-12-21 and an offline plan of the two creates with
provider 6.62.0 and MOCK credentials.

### Order

1. An Access change first: the Apply role creates, reads, updates and tags this one parameter name, the Plan role reads its tags. No delete:
   a rollback writes the previous value.
2. The boot files are installed on the On-Demand host in a step of its own, after the storage change of #230: the scripts they come with
   need its two read permissions. Without the parameter they change nothing.
3. This change is merged right before its own apply. Merged and not applied, every other mode refuses the plan (it creates two resources).
4. A bundle change waits for a token rotation to end: a convergence writes a token map with the current token only.

The first plan after the apply shows `aws_iam_role.ec2` with one more policy in its `inline_policy` copy. The next apply stores it.
[A role's copy of its policies](#plan-gate-a-roles-copy-of-its-policies-previous_inline_policies) lists the modes that take it.

### Plan gate (`origin-bundle`)

```bash
scripts/cold-standby-plan-gate.sh origin-bundle "$PRIVATE_DIR/origin-bundle.tfplan" "$PRIVATE_DIR/origin-bundle.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
```

The mode accepts exactly that delta on the state `release-workflow` leaves, also when `api-release` has released an image since then. The bundle it replaces is the one approved and applied on 2026-12-22
(`156f3dac…`, written out in the gate): the [rollback](#rollback-origin-bundle-rollback) returns to it. The bundle, the two templates and the two groups are judged by the functions of
`spot-bundle`, from template version 7 and measurement version 2. Of the parameter it reads every known value, the tags its siblings have, that the
value is unknown, and that the value is made of the bucket, the version id and the archive digest in this order. The role policy is the exact
document, on the On-Demand role, for that parameter and that key. Everything else is a no-op. The drift it takes is that of `spot-alerts`.

As for `spot-bundle`, the Spot group is updated, so its capacity cannot drift: the plan is made in the posture the last apply recorded.

### Tests

- `scripts/cold-standby-plan-test.py`: 468 tests (440 before). `OriginBundleTests` changes one thing at a time in a plan built from the shapes above
  (`fixtures/terraform116-provider662-origin-bundle.json`), and checks the role copy the apply leaves in the next plan.
  `OriginBundleRollbackTests` does the same for the way back.
- `converge-origin-runtime.test.sh` compares the parameter's name, form and order in `runtime_parameters.tf` with the script that reads it.
- `configure-origin.test.sh` runs the whole script with stubs, with a signal at each point of the change.
- `tests/payjp.tftest.hcl` plans and applies the root with mock providers.

Not confirmed: anything on AWS or on a real host. The plan's real shape is compared with the gate's fixture before the apply.

### Rollback (`origin-bundle-rollback`)

Revert the files that make the bundle, in a pull request of their own: `infra/runtime/demo/bootstrap-spot-host.sh` and `configure-origin.sh` with
their tests, the file list in `runtime_artifacts.tf`, and the loader template. The parameter, the role policy and the gate stay. With these six files
reverted, the archive provider builds the digest approved before, and the suites that read them pass.

```bash
scripts/cold-standby-plan-gate.sh origin-bundle-rollback [--runtime-posture day|rest] "$PRIVATE_DIR/rollback.tfplan" "$PRIVATE_DIR/rollback.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
```

`Plan: 0 to add, 6 to change, 0 to destroy.` (0 / 4 / 0 without the measurement stack): the bundle object, the two templates (versions 8 to 9 and 3 to 4),
their groups and the parameter. The mode refuses any other change, and it accepts this one only if:

- the bundle's new digest is that of the archive approved before (`156f3dac…`). The archive is built from the files alone, so the digest is the content;
- the loader template of the source is the one of that time, by its digest. The plan cannot show the rendered loader (the object's version is unknown);
- the parameter names the object being replaced, only its value and version change, and the value is made of the same three parts.

A failed Spot start can be the reason to go back, and then the group's capacity has moved since the last apply. The plan names the posture it was made in,
as for every mode, and the gate accepts the drift of the group's `desired_capacity` toward it, and of the API service's `desired_count`.

An apply of `origin-bundle` that stopped halfway is completed first; from there no mode takes a rollback.

After the apply, a Spot host gets the previous bundle with its next launch; a running host is not changed. The On-Demand standby refuses that bundle at boot
(it has no `origin-smoke-check.sh`), records `bundle-invalid`, and starts with the configuration it already has. Applying the bundle of #187 again after a rollback
needs a mode of its own: the versions have moved on.

Not confirmed: the plan's shape is from an offline plan of provider 6.62.0 with MOCK values for the object and the parameter, and from the real bundle plan of
2026-12-21 for the others.

## Carts and receipts on AWS (#230, #229)

**Applied on 2026-12-25; the apply finished at 13:38:56 JST** (10 added / 2 changed / 1 destroyed, the replaced task definition; state serial 88), then the refresh-only apply `api-storage-settle`, finished at 13:41:01 (serial 89); the plan after each reported `No changes`. The API can keep the carts in DynamoDB and the order receipts in S3. The table, the bucket, the role and the settings came first and changed nothing for a member. Each
feature is then switched by its own plan and its own release: **both are on** (the two values in `api_storage.tf`). Receipts: the apply finished on 2026-12-25 at 19:34:28 JST, the release that put the setting on the service at 19:45. Carts: the apply at 20:09:02, the release at 20:16. Each apply was 1 added / 0 changed / 1 destroyed, the task definition (state serials 92 and 93), with `No changes` after it. It comes after the adoption of the [`api-release` workflow](#backend-release-the-api-release-workflow).

### The change

- `aws_dynamodb_table.cart`: `userId` and `productId`, on demand, TTL on `expiresAt`, deletion protection. No stream, no backup.
- `aws_s3_bucket.receipts`: private, HTTPS only, SSE-S3, no versioning, `receipts/` deleted after 7 days. The PDFs can be made again.
- `aws_iam_role.api_task`: the one role of the API, taken by the Spot task and by the On-Demand host. `dynamodb:Query`, `PutItem` and `DeleteItem`
  on the table; `s3:GetObject` and `PutObject` below `receipts/`; `s3:ListBucket` on the bucket, without which S3 answers 403 for a receipt that does
  not exist yet. No `UpdateItem`, no `Scan`, no wildcard.
- The task template gets seven variables and the role. A release brings them to the service. The measurement task gets neither, and no plan of these changes it.
- `api-release` may pass that role to ECS beside the execution role. Without it every release of the changed template would be refused.
- The On-Demand host may read the API service and its task definition (`ecs:DescribeServices` on that service, `ecs:DescribeTaskDefinition`). It takes the cart, receipt
  and payment settings from the revision the service runs, so a failover never moves the carts: not between an apply and its release, and not after a release that was taken back.
- The template waits for the table, the bucket policy, the role's policy and the grant of the host, so a release never takes settings that do not work yet.

| Host | How the API gets the role |
| --- | --- |
| Spot | ECS task role |
| On-Demand | `ec-portfolio-api-credentials.timer` assumes it as root and writes one-hour credentials to a file the container reads ([runtime README](../../runtime/demo/README.md)) |

The IMDS guard, the hop limit and the host's roles stay as they are, and there is no static key.

### Plan delta

`Plan: 10 to add, 2 to change, 1 to destroy.`: the 9 new resources, the task template replaced, and `aws_iam_role_policy.ec2_deployment_state` and
`aws_iam_role_policy.runtime_api_release` updated. The service and what runs do not change. A switch later is 1 / 0 / 1: the template.

### Order

1. An API image that has both features is released and settled, and #187 is applied.
2. The [Access change](../access/README.md#standby-bundle-and-api-storage-permissions), merged and made before this change.
3. `api-storage`: plan, gate, apply. The refresh-only plan of `api-storage-settle` follows at once: an apply does not store the copies that the
   three roles and the bucket keep of their policies and settings, and every other mode would refuse them as drift. **Before any release**: the settle takes no moved revision.
4. A settings release: the template on the service, both features off.
5. The host files are installed, in the same maintenance as those of #187. `deploy-api-from-ssm.sh` needs the two reads of step 3, so not before it.
   Then one start of the host shows that the credentials work.
6. `api-switch` for one feature, then its settings release, on a weekday between 08:05 and 21:30. The members' carts move with the release, not with the apply, and the standby
   follows the service. Not before step 5: the scripts it replaces know neither feature and would serve Valkey after a failover.
7. Turning `cart-store` on or back leaves the carts where they were: a member starts with the cart the other store has, mostly an empty one.

### Plan gate (`api-storage`, `api-storage-settle`, `api-switch`)

```bash
scripts/cold-standby-plan-gate.sh api-storage "$PRIVATE_DIR/api-storage.tfplan" "$PRIVATE_DIR/api-storage.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh api-storage-settle "$PRIVATE_DIR/settle.tfplan" "$PRIVATE_DIR/settle.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh api-switch "$PRIVATE_DIR/switch.tfplan" "$PRIVATE_DIR/switch.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version> cart-store=dynamodb
```

- `api-storage` holds every value of the 9 creates to the reviewed ones, the policies as documents, and what is left to the apply to the source it comes
  from. The two grants gain exactly the reviewed statements and the service stays as it is. It takes the drift a PAY.JP step leaves in the two roles.
- `api-storage-settle` takes only a refresh-only plan, and in it only those copies, each equal to the policy or setting it is a copy of.
- `api-switch` takes the drift a PAY.JP step leaves in the two roles as well. It takes the feature and the new value from the command line, `cart-store=valkey|dynamodb`, `receipt-storage=none|s3` or
  [`cognito=<stage>`](#plan-gate-api-switch-cognito), and refuses a plan that changes another feature, another value or the image.
- All three take `--runtime-posture`, and judge the state after the adoption only.
  `measurement-plan-gate.sh` still refuses any task role.

### Tests

- `scripts/cold-standby-plan-test.py` (493 tests): `ApiStorageTests`, `ApiStorageSettleTests`, `ApiSwitchTests` and `ApiStorageEntryTests`, on
  creates as the provider plans them (`fixtures/terraform116-provider662-api-storage.json`).
- `refresh-api-credentials.test.sh` and the tests of the deployment scripts, with stubs.
- `../access/scripts/standby-storage-policy.test.sh`: the Access statements against the names of this root.

Not confirmed: anything on AWS or on a real host, among it the role on the On-Demand host and the time a renewal takes.

### Rollback

- A feature: `api-switch` with the old value, then its settings release. Members see the other store's cart again. A release that fails goes back by itself, and the template
  stays ahead: put it back with the opposite switch. Until then `api-release` refuses every new image (`SETTINGS_PENDING`).
- The host files: the previous ones go back, as for #187, and the timer is disabled ([runtime README](../../runtime/demo/README.md)).
- The resources stay. The table has deletion protection, and the Apply role may delete none of them.

## Operator recovery of a failover stopped by the promotion limit (#206)

A prepare whose promote-od child is refused by the limit of two promotions in 30 minutes does not complete. The mode stays
`failover-prep`, the On-Demand host runs and the Elastic IP stays on the failing Spot. No workflow completes it after the limit frees.
80 minutes after the start, the next origin-guard run marks it `degraded` (no alert), and then each tick ends `FAILED` (alert).

It ends without an operator when the Spot leaves (origin-guard adopts the running On-Demand host) or at `day-close` (22:00). To
recover earlier, an operator runs the two executions below. **Each needs its own approval**: a start of `od-standby` by hand is not
part of the scheduled operation. Confirmed by replay only, not on AWS. The mode item is never edited by hand. The inputs are those of
P3-c9 and P3-c8. Since P3-c8 the stop checks the address and the mode, so it refuses to stop the On-Demand host while it is the
holder (#220).

**1. Check, read-only.** Go on only when all of these hold.

| Check | Required | Otherwise |
| --- | --- | --- |
| `mode.state` | `degraded` | in `failover-prep`, wait for the first tick after 80 minutes, or, with its own approval, run `origin-guard` once then (`{"trigger":"manual","scheduledTime":"manual-<new value>","intent":"reconcile"}`). A prepare or a stop before that changes nothing |
| Elastic IP holder | the failing Spot | the On-Demand host: it serves, no recovery is needed and the stop is refused. No holder: origin-guard adopts the host by itself |
| `ready#<Spot>.validUntil` | in the past | valid: the Spot is healthy again and origin-guard returns to `spot-active` |
| `promotion.times` in the last 30 minutes, `dayMoves` | fewer than 2, fewer than 6 | the prepare is refused at the promotion again and has spent a start |
| `day#<date>.starts` | fewer than 3 | no prepare is possible today; `day-close` ends the day |
| Time (JST) | weekday, 07:00 to 21:40 | refused. A failover stuck after about 20:00 leaves no time for the stop and the prepare: leave it to `day-close` |
| Database, `standby-hold` | `available`, absent | refused |
| Running executions | none of the runtime machines | wait for it to end |

**2. Stop the On-Demand host** (`od-standby`), naming the Spot that holds the address. The prepare needs it stopped. Wait for `SUCCEEDED` and the host `stopped`. When it is already
stopped, skip this step.

```json
{"trigger":"manual","scheduledTime":"manual-<new value>","action":"stop","expectedHolder":"<the Spot holding the address>"}
```

**3. Prepare again** (`od-standby`), naming the Spot that holds the address. It uses one start and one promotion of the day. The input has
exactly these four fields: another one, such as `reason`, is refused as `BadInput`.

```json
{"trigger":"manual","scheduledTime":"manual-<another new value>","action":"prepare","expectedHolder":"<the Spot holding the address>"}
```

**4. Confirm.** The execution `SUCCEEDED`, the mode `od-active`, the Elastic IP on the On-Demand host, no `lock#runtime`, and the public API
healthy.

- A tick (every 30 minutes) between steps 2 and 3 ends `FAILED` with one alert and writes nothing. It does not block step 3.
- Start step 3 soon after the check: steps 2 and 3 read the holder again, and only step 3 the `ready#`. A refusal there changes no mode,
  start or host.
- When step 3 fails after it started the host, do not repeat it: read the state again from step 1.
- The procedure takes at least 80 minutes. When the Spot leaves in that time, the running On-Demand host is adopted only after them.
- `stuckFailoverTests` in `runtime-asl.test.mjs` replays the procedure, each unmet condition and the ends without an operator.

## Backend release: the `api-release` workflow

**Applied on 2026-12-25; the apply finished at 11:04:23 JST** (7 added / 2 changed / 0 destroyed; state serial 85); the convergence plan at 11:04 reported `No changes`. `api_release.tf` takes the API image out of Terraform. A merge to `main` releases an image: no pull request that pins it, no plan and no apply. Terraform keeps everything else about the task.

| Before | After |
| --- | --- |
| a pull request pins the image, then a saved plan, gate, apply, convergence plan, `od-standby` run and refresh-only apply | one execution of `api-release`, started by the CI run of the merge |
| `aws_ecs_task_definition.api` is the revision that runs | the workflow registers the revision that runs; `aws_ecs_task_definition.api_template` is the template it copies |
| the service follows the pin | the service ignores `task_definition` in Terraform |

### The template and the images

- **Template.** `aws_ecs_task_definition.api_template`, family `ec-portfolio-demo-api-template`: every setting of the API task, with `set-by-api-release` as the tag of the API image. The tag does not exist in the repository, so a task started from the template by mistake fails at the pull and runs nothing. A family of its own keeps a changed template from becoming the latest revision of `ec-portfolio-demo-api`.
- **The revision that runs.** Family `ec-portfolio-demo-api`, as today. A `removed` block with `destroy = false` takes the current revision out of the state without deregistering it.
- **A setting changed in Terraform** changes the template alone. It reaches the service with a release of the image that already runs (`Run workflow`, `settings`), and only with that one: see `SETTINGS_PENDING` below. The On-Demand standby follows the service, not the template, for the payment, cart and receipt settings.
- **Measurement.** `aws_ecs_task_definition.measurement[0]` has a pin of its own, `measurement_api_image_sha`. It changes in the pull request that enables a measurement, to the image in service, and `measurement-plan-gate.sh` compares it with `desired-image-sha`. A release therefore never touches the measurement stack.

### One release

Input: `trigger`, `scheduledTime`, `imageSha`, `expectedCurrentSha` and `migration`, and nothing else.

1. Refuse without a change (`NOT_NOW`) unless production is armed, it is a weekday between 08:05 and 21:30 JST, the mode is `spot-active` and the lease is free (it waits up to 120 seconds for the lease). An approval outside those hours is refused, not queued.
2. Take the lease, read again, and compare the image in service with `expectedCurrentSha` (`BASE_CHANGED`). With another image than the one in service, the settings of the template must be those of the service (`SETTINGS_PENDING`). Both images must be in ECR (`NO_IMAGE`). With `migration`, the last restorable time of the database must be at most 15 minutes old (`NO_BACKUP`).
3. Register a revision from the template with the new image and move the service to it. The DAEMON service stops the old task first, so the API is away for one to two minutes.
4. Pass only when the new revision runs and answers end to end through the origin, within 240 seconds. Then record `desired-image-sha`.
5. Otherwise set the previous revision back, wait until it is healthy and end `FAILED` with `ROLLED_BACK`. When that fails too, `ROLLBACK_FAILED`: the failure mail goes out and an operator takes over.

**One release changes the image or the settings, never both.** Without this, a setting that was applied and not released yet, or one that a release took back, would go live with the next image, unseen by the person who merges that image. The comparison is the whole template against the revision in service, except the tag of the API image and the order of the variables.

| Situation | Image release or rollback to an earlier image | `settings` |
| --- | --- | --- |
| right after the adoption: the template is the revision in service | runs | `ALREADY_LIVE`, nothing restarts |
| a setting was applied and not released | `SETTINGS_PENDING` | runs; then the image release runs |
| a `settings` release ended `ROLLED_BACK` | `SETTINGS_PENDING` | tries the same settings again. To go on without them, put the template back by an apply |
| a release goes back by itself | sets the previous revision, image and settings; nothing is compared | the same |

An image that needs a new setting comes after that setting, so the image in service has to accept it first. ECS has not been seen to describe a registered copy of the template exactly like the template: run `settings` once after the first image release and expect `ALREADY_LIVE`. A `RELEASED` there means that the two differ at every release, and the next image would be refused.

When the Spot leaves during a release, the workflow sets the previous revision back and gives the lease up at once, so the failover starts with the previous image. `origin-guard` does not fail its refresh while a release holds the lease; a Spot notice or a launch still does.

The On-Demand standby takes the released image at its next boot (`desired-image-sha`), so `last-known-good-image-sha` follows later.

**Migrations.** Flyway runs them when the new image starts. They must only add. After a rollback the schema keeps them: the previous image starts on the newer schema with a Flyway warning. A migration that fails half-way stops the new image, not the previous one.

### Roles

| Role | Can |
| --- | --- |
| `ec-portfolio-demo-runtime-api-release` | what the steps above need: the lease and mode items, a revision of the API family, the API service, the smoke document on the Spot hosts, `desired-image-sha` |
| `ec-portfolio-demo-github-api-publish` | push an image from `main` and read `desired-image-sha`; no release |
| `ec-portfolio-demo-github-backend-deploy` (existing) | in addition, start `api-release` and read its execution |

### Plan gate (`release-workflow`)

```bash
scripts/cold-standby-plan-gate.sh release-workflow <saved.tfplan> <plan.json> <account sha256> <desired SHA>@<version>
```

The adoption is **7 to add, 2 to change, 0 to destroy**, and one resource Terraform forgets:

- created: the template, the workflow, its role and policy, the publish role and policy, and the policy that starts the workflow. Every value the plan knows is the source's; only what AWS assigns is unknown;
- the template is the revision that runs, attribute by attribute, except the family, its name tag and the image tag;
- changed: `origin_guard` (three states and one branch) and the pattern of the failure rule (one more workflow);
- forgotten: `aws_ecs_task_definition.api`, the revision the service runs, not destroyed;
- no-op: the API service and both measurement resources. Nothing restarts.

The shapes come from an offline plan of these resources with AWS provider 6.62.0 and Terraform 1.16.0 (`fixtures/terraform116-provider662-release-workflow.json`), not from a plan of the Demo root. A first real plan with any other shape is a STOP.

After the adoption every other mode reads the state without that revision. The modes with the read-back of `desired-image-sha` as their last argument also take what a release leaves, so no release needs a refresh-only apply:

- the `task_definition` of the API service, from one revision of its family to another;
- `desired-image-sha`: from one SHA to another with the version up. The refreshed value and version are exactly the ones read back right before the plan (the mode's last argument);
- `last-known-good-image-sha`: from one SHA to another with the version up. It moves when the On-Demand standby next boots.

Of both parameters nothing but the value and the version may differ, as in the real plan of 2026-12-08, the one saved plan in which both values had moved. The marker `pending-migration-image-sha` is not taken: a drift of it is refused. Before the adoption nothing of this applies. The `api-*` and `api-code-*` modes below refuse this source, which has no pin; a later change removes them. The PAY.JP gate (`payjp-plan-gate.py`) judges the template and refuses a state from before the adoption.

#### The two image parameters after the adoption (#183)

The gate chooses the contract by the state, not by the mode: `aws_ecs_task_definition.api_template` is in it and `aws_ecs_task_definition.api` is not. Where another section of this README names the rule or the read-back argument of `p3c1`, the right-hand column is what holds today, for the PAY.JP gate too.

| In the plan | Before the adoption ([`p3c1`](#plan-gate-p3c1)) | Since the adoption (2026-12-25) |
| --- | --- | --- |
| the same SHA written again, with the version up | accepted, `desired-image-sha` only | accepted, both parameters |
| another SHA than at the last apply | refused | accepted, both parameters |
| `desired-image-sha` moved between the read-back and the plan, in SHA or version | refused | refused |
| `desired-image-sha` equal to `last-known-good-image-sha` and to the running image | required | not compared: the running revision is not in the state, and the standby follows at its next boot |
| a planned change of either parameter | refused | refused |

The gate judges the shape of the change and not its origin. It does **not** verify:

- **Who wrote the SHA.** Any well-formed SHA passes when it is the one read back, whether a release wrote it or not. `api-release` and `od-standby` write the parameter. The role `ec-portfolio-demo-github-backend-deploy` still may, although no job does; that grant goes with the clean-up of #235.
- **The versions in between.** One new version and ten look the same. The Plan role cannot read the parameter's history, and nothing explains each version.
- **A write after the plan.** `verify` compares the saved file and the commit, not the parameter. The operator's apply script, which is not in this repository, reads it again right before the apply and stops when it moved. An apply without that script needs the same comparison by hand.
- **When `last-known-good-image-sha` moved.** It has no read-back: only the refreshed state holds its value.

What a wrong SHA can and cannot do:

- No apply writes it or puts it back: Terraform ignores the `value` of both parameters.
- It does not reach a failover. `od-standby` writes the image of the running service before every start of the On-Demand host, and without that write it starts no host.
- It does reach the next release, because CI takes the parameter as the image in service. The release is then refused, by `api-release` with `BASE_CHANGED` at the latest, or CI finds no change to release and skips it.
- It also reaches a start of the On-Demand host by hand, outside `od-standby`: compare the parameter with the image of the running service first.

`od-standby` writes the parameter even when the SHA is the same, so its version goes up with every failover. Skipping that write was considered in #183 and left out: the read-back already covers it.

### Adoption

1. The Access statements (`infra/terraform/access`, one administrator session).
2. The marker `pending-migration-image-sha` is `none`, and the last release by pin has ended with its refresh-only apply. `measurement_api_image_sha` names the image in service.
3. Merge, saved plan, `release-workflow`, apply and convergence. Nothing restarts, so it needs no maintenance window: between two `origin-guard` ticks, with no workflow running.
4. The GitHub side: the Environment `demo-backend` accepts only `main` before the release role is used, then the workflow change.
5. The first release through it, on a weekday between 08:05 and 21:30.

### Not verified

- The way back after a failed release (`ROLLED_BACK`), and a release that waits for the service hours (`NOT_NOW`): no release needed them yet. The six of 2026-12-25 took the straight path ([record](../../../docs/architecture/aws-demo.md#2026-12-25-automatic-releases)).
- The condition `ecs:task-definition` on `ecs:UpdateService` with the revision wildcard. It fails closed: the policy simulation before the first release checks it.
- An outage longer than the measured 37 to 44 seconds, for example with a slow migration.

### Rollback

A release goes back by itself, or by a release of the previous image. The adoption is not undone by reverting the pull request: Terraform would register a new revision. Unused, the workflow changes nothing, and the pin would need an import of the running revision and a review of its own.

## Backend release: the API image pin

**Used once, on 2026-12-24** (the release of #193, below), and replaced by the workflow above. The API release was a pull request that changed only `local.ecs_api_image_sha` in `ecs_application.tf` to an image the Publish job has already pushed, then a saved plan, gate, apply and convergence plan, each with its own approval. A release whose migrations differ from the running image's is a manual migration release (the [Flyway migration gate](#flyway-migration-gate)): the Publish of its commit records the SHA as `pending-migration-image-sha`, and the Publish of a later `main` commit clears it once the release is complete (#197, a change of its own). Four gate modes check the plans of that sequence; the other modes are unchanged and refuse these plans.

### Plan delta

From the shapes of the real saved plan of 2026-12-07 (AWS provider 6.62.0, Terraform 1.16.0); the plan of the release of 2026-12-24 passed `api-release` with the same shape:

```
Plan: 2 to add, 2 to change, 2 to destroy.
```

`aws_ecs_task_definition.api` and `aws_ecs_task_definition.measurement[0]` are replaced (`container_definitions`: the `api` container's image tag alone), and `aws_ecs_service.api` and `aws_ecs_service.measurement[0]` are updated in place (`task_definition` alone). A plan with any other shape is a STOP, not a reason to widen the gate.

The order the apply replaces a task definition in is **not** part of the contract. The 2026-12-07 plan said `["delete","create"]` for both task definitions; that apply created the new revisions and updated the services without deleting either old one, and a failed step left a deposed `measurement` object that only a separate recovery plan removed. That recovery order is not taken as the order of a normal release. The post-check reads every revision of both families instead (below).

### Release of #193 (migrations V14–V18)

**Applied on 2026-12-24 at 22:47 JST** (2 added / 2 changed / 2 destroyed; state serial 82). The convergence plan at 22:55 reported `No changes`, and the post-check read the services on the new revisions and the previous revisions `INACTIVE`. `ecs_api_image_sha` pins `05d5f4de42e5ea273fc986874e5c486d42c48ddb`, the merge commit of #193, in place of `151f8751a909eb586dc19925a78afb687f1f6774` (V1–V13). The Publish job of that commit had pushed the image and recorded it as `pending-migration-image-sha`; a manual RDS snapshot was taken before the merge. The day-open of 2026-12-25 ran V14–V18 on the Demo database (0.96 s in the API log). One manual od-standby run (08:16–08:20) then put the image on the On-Demand host, so `desired-image-sha` and `last-known-good-image-sha` hold it, the Publish of the pin commit set the marker back to `none`, and the refresh-only plan (`api-settle`) was applied at 09:46 and ended `No changes` at 09:48 (state serial 83).

V14–V18 only add tables, columns, constraints and indexes and make one column nullable. `151f8751` starts and takes an order on that schema, with V18 complete and with the release stopped after each of its statements: a local check, not done on the Demo. `api-rollback` has not been used in production.

### Gate modes

```bash
# R4: the release plan, after the pin PR is merged and the Publish of the release commit recorded the marker
scripts/cold-standby-plan-gate.sh api-release   <saved.tfplan> <plan.json> <account sha256> <desired SHA>@<version> <pending SHA>@<version>
# R5: the convergence plan right after the apply (also after an api-rollback apply)
scripts/cold-standby-plan-gate.sh api-converged <saved.tfplan> <plan.json> <account sha256> <desired SHA>@<version> <pending SHA>@<version>
# rollback before the release finished: the pin reverted to the previous SHA
scripts/cold-standby-plan-gate.sh api-rollback  <saved.tfplan> <plan.json> <account sha256> <desired SHA>@<version> <pending SHA>@<version>
# R9: the refresh-only plan after od-standby (R7) and the marker clear (R8)
scripts/cold-standby-plan-gate.sh api-settle    <saved-refresh-only.tfplan> <plan.json> <account sha256> <previous SHA> <desired SHA>@<version> <last-known-good SHA>@<version> none@<version>
scripts/cold-standby-plan-gate.sh verify        <saved.tfplan> <saved_plan_sha256> <source_commit>
```

Each read-back is the value and version read from Parameter Store right before the plan, and the release SHA is always the one line of `ecs_application.tf` in the committed source the plan was made from, never an argument. `--runtime-posture` is accepted as in every mode.

- `api-release`: exactly the two replacements and two updates above, on the state the earlier applies left (every definition and document the reviewed source, the P3-c schedules on), from the SHA `desired-image-sha` and `last-known-good-image-sha` both hold (the running image) to the pinned SHA, in the same repository; every other attribute and container as refreshed. Beyond the allow-list, exactly one drift: the marker `none` → the pinned SHA (value and version only). `desired-image-sha` may drift only as the same SHA written again, and the two roles PAY.JP extends only as [a PAY.JP step left them](#plan-gate-a-roles-copy-of-its-policies-previous_inline_policies). The allow-list holds a higher patch of the database (#213): when the database is upgraded before a release, that release's plan shows it and its apply stores it.
- `api-converged`: every resource and output no-op, both task definitions hold the pinned image and the services run them, and no drift beyond the allow-list. After a release, `desired-image-sha` and `last-known-good-image-sha` are still the previous SHA and the marker is the pin; after a rollback, both are the pin and the marker is the abandoned release. A plan passes as at most one of the two (`direction` in the result).
- `api-rollback`: the same two replacements and updates, from the SHA the marker holds back to the pin, which `desired-image-sha` and `last-known-good-image-sha` already hold. The marker stays as it is: the database keeps the release's migrations.
- `api-settle`: a refresh-only plan. Terraform writes no `resource_changes` and no planned resource for one, and a normal plan, even with no change, has both: the mode refuses a plan with either. `desired-image-sha` and `last-known-good-image-sha` both name the release, the marker is `none` (an open marker is refused, not settled), both task definitions hold the release image and the services run them, every output is unchanged, and the drift beyond the allow-list is exactly three transitions with the version up: `desired-image-sha` and `last-known-good-image-sha` from the previous SHA to the release, the marker from the release to `none`. The runner also requires `This is a refresh-only plan` in the plan output.

### Post-check after an apply

Read both families' revisions and the services: the services run the new revision; a previous revision that is `INACTIVE` is the expected end, one still `ACTIVE` is recorded (it costs nothing and runs nothing, but it is not removed by hand), and a deposed object in the state or a failed apply is a STOP. Nothing is retried: each partial state (nothing changed; old revision deregistered and the new one not created; the new one created and the service not updated; a deposed object) gets its own reviewed recovery plan and approval.

### Tests

`scripts/cold-standby-plan-test.py`: 385 tests (360 before). `ApiReleaseTests`, `ApiConvergedTests`, `ApiRollbackTests`, `ApiSettleTests` and `ApiEntryTests` check the modes on synthetic plans on the state P3-c8 leaves, in the shapes of the 2026-12-07 plan and the refresh-only plan of 2026-12-04, one violation at a time, with the release SHA read from the real `ecs_application.tf`. The modes' 56 checks and 20 scope mutants are in the mutation run (1200 mutants, 1124 before), and `cold-standby-plan-gate.killers.json` is recorded again with them.

## Cognito user pool

`cognito.tf` defines the Amazon Cognito user pool of the Store and Admin sign-in
([ADR-002](../../../docs/adr/ADR-002-cognito-authentication.md)). The pool alone changes
nothing for a user: what the API and the frontends do with it is switched by
[its own stage](#cognito-settings-of-the-api-and-the-frontends).

The definition was outside the root from #139 until then, because every plan of the root
creates the pool until it exists. For the same reason it returns right before its own apply:
in between, the gate refuses every other plan of the Demo, and `-target` is not used.

| Address | What it is |
|---|---|
| `aws_cognito_user_pool.demo` | `ec-portfolio-demo-users`: Essentials tier, deletion protection, email as the sign-in name, MFA required with TOTP only, the password as the only first factor, Cognito's own email sender |
| `aws_cognito_user_pool_domain.demo` | prefix domain `ec-portfolio-demo` with managed login (version 2) |
| `aws_cognito_user_pool_client.app["store"]` / `["admin"]` | public clients: no secret, OAuth authorization code grant only, scopes `openid` and `email`, Cognito users only, SDK flow `ALLOW_USER_AUTH` only, refresh token rotation |
| `aws_cognito_managed_login_branding.app["store"]` / `["admin"]` | Cognito's default managed login style, one per client |
| `aws_cognito_user_group.admin` | the `admin` group: one of the three conditions for administrator access |

| Client | Callback URL | Sign-out URL | Access / ID token | Refresh token |
|---|---|---|---|---|
| store | `https://demo.yoonec.dev/auth/callback` | `https://demo.yoonec.dev/` | 60 minutes | 480 minutes, rotated |
| admin | `https://admin.yoonec.dev/auth/callback` | `https://admin.yoonec.dev/` | 30 minutes | 60 minutes, rotated |

- Refresh token rotation needs `ALLOW_REFRESH_TOKEN_AUTH` off, so the clients
  list `explicit_auth_flows = ["ALLOW_USER_AUTH"]` explicitly: left out, Cognito
  turns on `ALLOW_REFRESH_TOKEN_AUTH`, `ALLOW_USER_SRP_AUTH` and
  `ALLOW_CUSTOM_AUTH`, and the provider keeps them (the attribute is optional
  and computed). Tokens are refreshed through the token endpoint's
  `refresh_token` grant. A rotated refresh token keeps the first one's expiry.
- PKCE is what the frontends send with the authorization code grant; this
  configuration does not make Cognito require it. `ALLOW_USER_AUTH` also lets a
  caller sign in through the SDK (`InitiateAuth`), outside OAuth and PKCE, still
  with the password and TOTP. The API is to reject those tokens by `scope` and
  `client_id` (ADR-002).
- MFA is required for every user while the first checks run (TOTP only; SMS and
  email MFA need SNS or SES, which are not granted). `CreateUserPool` (in the
  create document, so only during the create window), `UpdateUserPool` and
  `SetUserPoolMfaConfig` are all in the reviewed grants, so no grant changes.
  Administrator rights are enabled only after TOTP and a second sign-in with it
  are confirmed (ADR-002).

- Grants: only what `ECPortfolioTerraformApplyCognito` and the Plan read allow
  ([Cognito user pool permissions](../access/README.md#cognito-user-pool-permissions)).
  The tag keys are the four the role's conditions accept (`Project`,
  `Environment` and `Owner` from `default_tags`, plus `Name`). The role cannot
  delete any of these resources, so each has `prevent_destroy`; a replacement
  stops at plan time.
- No user, password or group membership is managed here. Administrator
  accounts and their `admin` membership are created by hand, each with its own
  approval, so no credential reaches the state.
- Self sign-up is closed (`allow_admin_create_user_only = true`) until the first
  checks on the Demo pass. Opening it is an in-place update.
- A precondition keeps each client's callback and sign-out URLs on that
  client's own HTTPS custom domain (`domain.tf`): no `localhost`, plain HTTP,
  wildcard or other host.
- Outputs: `cognito_user_pool_id`, `cognito_issuer`,
  `cognito_managed_login_url` and `cognito_app_client_ids`. None is secret.
- Cost: none expected at Demo scale. The Essentials tier has a monthly free
  allowance of active users; the domain, managed login and Cognito's email
  sender carry no charge (estimate from the public price list, not measured).

### Apply

Only through the reviewed create window of the Access root
([Order after merge](../access/README.md#order-after-merge-8), steps 4 to 10),
after its steps 1 to 3. Expected, not from a real plan:

```
Plan: 7 to add, 0 to change, 0 to destroy.
```

The seven addresses above, plus the four new outputs. Any change to an
existing resource, a replacement or a destroy is a STOP. Before the window,
`aws cognito-idp describe-user-pool-domain --domain ec-portfolio-demo` (read
only) must show the prefix is free; a taken prefix would fail the apply after
the pool exists.

### Not verified offline

- That managed login signs users in with a password while the clients list
  only `ALLOW_USER_AUTH`. A change of the flows is an in-place
  `UpdateUserPoolClient`; `ALLOW_REFRESH_TOKEN_AUTH` stays excluded.
- Whether the provider sends `mfa_configuration = "ON"` in `CreateUserPool` or
  sets it afterwards with `SetUserPoolMfaConfig`. Both are granted.
- How managed login handles a new user's first sign-in while MFA is required
  (Cognito's documentation says it may issue tokens before MFA is set up).
- That the prefix `ec-portfolio-demo` is free (checked right before the window).
- Everything the Access root lists as not verified for the grants themselves.

### Plan gate (`cognito`)

```bash
scripts/cold-standby-plan-gate.sh cognito "$PRIVATE_DIR/cognito.tfplan" "$PRIVATE_DIR/cognito.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
scripts/cold-standby-plan-gate.sh verify "$PRIVATE_DIR/cognito.tfplan" <saved_plan_sha256> <source_commit>
```

The saved plan of step 4 of the Access root's order goes through this mode
before its review. The mode accepts only the following plan, and the other
modes are unchanged:

- the checks every mode makes: PG0 (the saved plan and its JSON, the source
  commit, the account, the provider configuration with the us-east-1 alias
  only on the ACM blocks), the runtime definitions, documents and grants
  against the reviewed source, the fencing, the EIP writer and the arming;
- the state P3-c1 left, read as `p3c1` reads it: the legacy schedules at the
  production values, the new schedules and rules on, the backstop,
  `desired_capacity` owned by the runtime;
- exactly the seven creates above, each new: not in the state, not imported
  or moved, from the `aws` provider, with `for_each` only on the clients
  (`local.cognito_app_clients`) and the brandings (the clients). No Cognito
  resource or data source is in the state before;
- the known values of each create equal the reviewed ones as a whole: the
  Essentials tier, deletion protection `ACTIVE`, email as the sign-in name,
  MFA `ON` with TOTP only, no self sign-up, the password policy, the clients'
  code grant, scopes, `ALLOW_USER_AUTH` alone, refresh token rotation, token
  lifetimes and URLs, the domain prefix and managed login version, the
  `admin` group, and the `Project` / `Environment` / `Owner` tags (the owner
  from its variable);
- the unknown values of each create are exactly the reviewed set: what only
  AWS assigns (IDs, ARNs, the endpoint, dates, the domain's CloudFront
  values, the settings the client defaults) and the pool and client IDs the
  other creates take, whose references the configuration must name. Any
  other unknown value is refused; no resource is allowed unknown as a whole;
- every existing resource no-op with the values in the state, every existing
  output unchanged, and exactly the four outputs above added:
  `cognito_managed_login_url` known, `cognito_issuer`,
  `cognito_user_pool_id` and `cognito_app_client_ids` from the pool and the
  clients. The refreshed state in the plan has none of the four, or
  `cognito_managed_login_url` alone with exactly that URL: its value does not
  wait for AWS, so the refresh can store it before the apply. The plan still
  creates all four, and shows every other output of that state unchanged;
- no drift beyond the allow-list, but the `version` of the desired image
  parameter, with the rule and the read-back argument of `p3c1`; and, after a PAY.JP
  step, the copies `aws_iam_role.ec2` and `aws_iam_role.ecs_task_execution`
  keep of their policies, only as that step left them
  (["a role's copy of its policies"](#plan-gate-a-roles-copy-of-its-policies-previous_inline_policies)).

**The source.** `prevent_destroy` and the precondition are not in the plan
JSON. The mode runs the checks of `scripts/cognito.test.py` on the source of
the plan's commit and refuses if any fails.

**Where the unknown set comes from.** Not from a real plan.
`scripts/fixtures/provider662-cognito-create.json` is the Cognito part of an
offline plan of `cognito.tf` and `outputs.tf` with provider 6.62.0 and
Terraform 1.16.0: fake credentials, no backend, no state, no network. The
credentialed plan of step 4 is the first real one. If its unknown set or
planned values differ, the gate refuses it; that is a STOP, and the set is
widened only in a reviewed change, never to let a plan through. The values
AWS assigns are known only after the apply, from the read-back.
The first real plan (2027-01-01, 7 / 0 / 0, not applied) was refused with
`COGNITO output set`: its refreshed state had the login URL, which the fixture,
made without a state, could not show. The rule above is that reviewed change.

`scripts/cold-standby-plan-test.py` (`CognitoTests`) checks the mode on that
fixture: the exact plan passes, also with the allowed drifts; each of these
is refused: a create added or missing, an existing resource changed,
replaced or destroyed, an existing output changed, a change to the security
settings, the URLs or the token lifetimes, an unexpected unknown value, a
provider alias outside the ACM blocks, a source that breaks
`scripts/cognito.test.py`, a drift outside the allow-list, and a P3-c1 plan.
Each check of the mode and 23 scope mutants are killed (502 mutants, 461
before).

### Tests

`scripts/cognito.test.py` (CI: "Test the Cognito user pool configuration")
reads `cognito.tf` and checks the resource types, `prevent_destroy`, the pool
and client settings, the SDK flows against rotation, the tag keys, the URLs and
the token lifetimes against the grants and ADR-002. Each of its broken variants
of the real source must fail with the problem it was written for, among them
the flow list of the first version of this change (`ALLOW_REFRESH_TOKEN_AUTH`
with rotation on) and a client that leaves the list out. `terraform fmt` and an
offline `terraform validate` with provider 6.62.0 pass.

### Rollback

Until an application uses the pool, nothing depends on it: a revert removes it
from the code, and the plan then fails on `prevent_destroy` instead of deleting
it. An unused pool costs nothing. Deleting it needs deletion protection turned
off and the administrator's own access, with its own approval.

## Plan gate: the runtime posture (#161)

Two capacities belong to the runtime, not to Terraform, which ignores them after the create: the Spot group's `desired_capacity` and the API service's `desired_count` (`DAEMON`). The state keeps the values of the last apply, so a plan made in the other posture refreshes them as drift: 1 → 0 in a plan at rest (after `day-close`) against a daytime apply, as on 2026-12-07 at 22:38 JST, and 0 → 1 in a daytime plan against an apply at rest, as on 2026-12-07 at 12:38 and 2026-12-08 at 09:15 JST. No mode accepts either, so after an apply at rest (#155 Stage 1), every daytime plan is refused with `PG4 unexpected drift` ([#161](https://github.com/nagi4757/ec-portfolio/issues/161)).

Every mode but `verify` takes `--runtime-posture day|rest` right after the mode:

```bash
scripts/cold-standby-plan-gate.sh cognito --runtime-posture day "$PRIVATE_DIR/cognito.tfplan" "$PRIVATE_DIR/cognito.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
```

Before the mode judges the plan, the gate takes out the drift of those two capacities, and only when each of these holds:

- `day` accepts exactly 0 → 1 and `rest` exactly 1 → 0, of `desired_capacity` on `aws_autoscaling_group.ecs_spot` and of `desired_count` on `aws_ecs_service.api`. Any other value, the other direction, or a second entry for one of them is refused (`POSTURE drift …`).
- the drift is an update with no unknown, import or move, in that one field alone, bound to the refreshed state, and the planned change of that resource is a no-op. A plan that changes the resource itself is refused.
- every other drift stays in the plan, and the mode judges it as before; the shared allow-list is unchanged.

Without the option, every mode judges exactly as before, and its output is unchanged. With it, the output records `runtime_posture`. The posture is what the operator states about the moment of the plan; the gate checks only that the drift matches it, not the time of day or the state of the hosts, which each mode checks where it needs them. `spot-mixed` (#155 Stage 1) is made at rest and takes out the night drift of the same two capacities itself, so it judges its plan without the option; with `rest`, the posture refuses the group's drift, because that plan updates the group.

Tests (`scripts/cold-standby-plan-test.py`, 265 tests, 255 on main): in each of the 15 modes other than `spot-mixed`, a plan refreshed in a posture with no drift is judged as before, and the same plan with the drift of an apply in the other posture is judged exactly the same with the matching posture, refused without one (`PG4 unexpected drift` where the plan otherwise passes) and refused with the other one; the Cognito daytime plan after an apply at rest (the case of #161); each refused value, field, shape and binding; the command line. Mutants: each of the 6 `POSTURE` checks, and 12 for the direction, the values, the field, the binding, the order in the gate, the output and the command line: 18/18 killed.

## Plan gate: the distribution's ETag

CloudFront gives a distribution a new ETag also when a policy it uses changes. The PAY.JP steps `off → parameters` and back update the origin request policy, so the next plan finds `etag` of `aws_cloudfront_distribution.api` moved and nothing else, first seen in the convergence plan of 2026-12-25 18:04 JST. Every mode and `payjp-plan-gate.py` accept that one field (`DRIFT_ALLOWLIST`), bound to the refreshed state and to a no-op planned change; any other field of the distribution is refused. The next apply stores the new value.

Tests: `DistributionEtagTests` in `scripts/cold-standby-plan-test.py`, and the drift tables of `scripts/payjp-plan-gate.test.py`.

## Plan gate: the database's patch version (#213)

RDS raises the database's patch version by itself (`auto_minor_version_upgrade = true`), or an operator does ahead of it. `engine_version = "10.11"` then stays as it is in the state and AWS provider 6.62 refreshes only the computed `engine_version_actual`, which no mode accepted: every later plan would have been refused with `PG4 unexpected drift fields`, also one that has nothing to do with the database ([#213](https://github.com/nagi4757/ec-portfolio/issues/213)).

Every mode now accepts that drift of `aws_db_instance.demo` under one rule (`DATABASE_DRIFT_RULES` in `scripts/cold-standby-plan-addresses.json`):

- both values are `10.11.<number>` and the second number is the higher one, compared as a number (10.11.9 → 10.11.10 is higher). An equal or lower patch, another family on either side, a missing value or any other text is refused (`PG4 database patch upgrade`).
- `status` and `latest_restorable_time` may drift with it or alone, as before. Any other field of the database is refused, `engine_version` included (`PG4 unexpected drift fields`).
- as for every drift of the allow-list, it is an update bound to the refreshed state, and the planned change of the database is a no-op.

The gate changes no plan and upgrades nothing; the next apply stores the new version with every other refreshed value. That a real upgrade moves only this field was read in the provider's source, not observed: if another field moves with it, the gate refuses the plan and the field is reviewed then.

Tests: `DatabasePatchTests` in `scripts/cold-standby-plan-test.py` (6 tests), with `p3c9`, `p3c8` and `cognito` as the modes still ahead. Mutants: the check, and 10 for the rule, the direction, the number, the family on each side and the shape of the version.

## Plan gate: a change of the state machines' definitions alone (`definitions`)

From #252 on, a change of the definitions alone has no mode of its own. The modes before (`p3c1` to `p3c9`) each name the states of one
reviewed change; here the pull request is that review, and the gate holds the plan to the committed definitions and to nothing else moving:

```
scripts/cold-standby-plan-gate.sh definitions "$PRIVATE_DIR/change.tfplan" "$PRIVATE_DIR/change.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
```

- 0 add / 1 to 6 change / 0 destroy: one or more of the six machines (the five runtime workflows and `api-release`), updated in place, the
  `definition` field alone, each to exactly the committed definition, compared as JSON.
- A machine that does not change is on the committed definition already. So a merge that changed two machines cannot be applied as one.
- Every other resource and every output is a no-op with its refreshed value. A create, delete, replacement, import, move or forget is refused.
- The definition that is replaced is the one the last apply left: a machine edited outside Terraform shows as a drift, and no machine may
  drift. The other drifts are those `api-switch` takes: the image parameters and the revision a release left, a PAY.JP step's role copies.
- The result lists the added, removed and changed states of each machine (`states`). Compare them with the pull request before the apply.
- The way back is the same mode, on the commit that reverts the change.

It does not read what the states do: that is the replay's part (`runtime-asl.test.mjs`, `api-release.test.mjs`). A change that also touches a
policy, a rule, a schedule or any other resource is refused and needs a mode that names it.

The older modes stay judged on the definitions they were written for. `fixtures/runtime-definitions-earlier-states.json` has the states changed
since, as they were (`null` for one that was not there), and `DefinitionsTests.test_the_earlier_states` fails until a change of the
definitions adds its states there.

### Tests

`cold-standby-plan-test.py`: `DefinitionsTests` (12 tests), 19 mutants (9 checks, 10 scope). The checks are shared with `documents`.

## Plan gate: a new version of the readiness documents (`documents`)

The two SSM documents embed `scripts/ssm/ssm_runtime.py`, and each definition that sends one names its exact version. So a change of the
check moves both documents and every such definition in one apply, which `definitions` refuses:

```
scripts/cold-standby-plan-gate.sh documents "$PRIVATE_DIR/change.tfplan" "$PRIVATE_DIR/change.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version>
```

- 0 add / 3 to 8 change / 0 destroy: both documents, and the machines, held to the same rules as in `definitions`.
- Each document: the committed content, from the version before the one the definitions name, and no field moves but the content and what
  SSM derives from it. A shared document is refused.
- Every machine that sends a document changes with it, and all commands name one version. Terraform updates the documents first
  (`depends_on`), so a document update that fails leaves the old pins, whose version stays.
- The way back is the same mode, on a commit with the content before and the **next** version number: SSM never goes back to a number.

The version is in one place, `DOCUMENT_VERSIONS` of `scripts/runtime-asl-build.py`; the gate reads it from the definitions. The older modes
stay judged on version 2, which they were written for (`before_definition_changes` in the tests).

### Tests

`cold-standby-plan-test.py`: `DocumentsTests` (7 tests), 17 mutants of its own (8 checks, 9 scope).

## A Spot host that ends without a warning (#252)

`origin-guard` asked for the failover at an interruption warning, or at the terminate hook of a host that still held the Elastic IP. A host
that ends with no warning has lost the address when its hook is delivered, so the run only recorded it, and the On-Demand host waited for the
next 30-minute tick. On 2026-12-25 the hook was handled at 14:44:41, the 15:00 run started the host, and the API was away for 21 minutes.

`SignalDispatch` has a second branch to the same fenced prepare: the terminate hook (`terminatingAt`), the address held by no instance, and the
mode `spot-active`. It is taken only if the prepare can succeed, with the limits `od-standby` checks itself: the On-Demand host stopped, fewer
than 3 starts that day, and the prepare window. Otherwise the run records the signal and ends, as before.

| Case | Result (replay) |
| --- | --- |
| the hook of 2026-12-25 14:44:41 | one prepare at once, then the whole failover |
| a warning already started the failover | the hook only records; of two prepares at the same moment the later one ends as `PrepareOwnedByPeer`, and the host starts once |
| `day-close`, a time outside the window, a Saturday | nothing is written beyond the record |
| the old host's hook after a replacement | the new host holds the address: the hook only records |
| 3 starts already that day, or the On-Demand host not stopped | the hook only records |

The scheduled run stays the second line: a hook that never arrives is still handled at the next tick. 20 replay tests and 17 mutants are new.

Applied on 2026-12-26 at 02:40 JST: one plan, 0 / 1 / 0 (`origin_guard`, `states`: `SignalDispatch` changed), judged with `definitions`; state
serial 94, then `No changes`. The new branch has not run in production yet.

## The image of a Spot host that replaced another one (#253)

ECS resolves the image tag with the first task of a deployment and keeps the digest for the deployment (`versionConsistency`, on by
default). The first task runs `<repository>:<tag>`, every later one `<repository>:<tag>@sha256:<digest>`. `spot-smoke` compared the whole
reference with `<repository>:<tag>`, so after a release a host that replaced another one was refused. On 2026-12-25 the Spot host was
replaced at 14:42 after the release of 14:31, and the return at 16:30 failed with `running-image-mismatch`. The On-Demand host kept serving.
The same check runs when the day opens, on a host that is always new.

`runs_image` in `scripts/ssm/ssm_runtime.py` accepts both forms for the Spot host. The tag still has to be the expected one, and what
follows it can only be `@sha256:` and 64 hexadecimal digits. The On-Demand host is started from the tag, not by ECS, and is checked as before.

| Case | Result (`scripts/ssm/ssm_test.py`) |
| --- | --- |
| the first task of a deployment, `<tag>` | accepted, as before |
| the host is replaced after the release, `<tag>@sha256:<digest>` | accepted |
| another tag, with or without a digest; a digest alone; a digest of another length; text after it | `running-image-mismatch` |
| the On-Demand host with a digest | `running-image-mismatch`, as before |

The other way was `versionConsistency: disabled` in the task definition. It would take effect only at the next release, and it would let ECS
resolve the tag again for each task. Before this was applied, a new deployment of the same revision (`update-service --force-new-deployment`)
was needed after a release.

Applied on 2026-12-26 at 03:05 JST: one plan, 0 / 5 / 0 (both documents, now at version 3; `day_open`, `od_standby` and `api-release`), judged
with `documents`; state serial 95, then `No changes`. No host has been checked with version 3 in production yet: the first is the one of the
next day-open.

## A Spot host that fails its check in the morning (#263)

At 07:15 `day-open` starts a Spot host, checks it (`SpotSmoke`) and only then gives it the Elastic IP. A morning with no Spot capacity, or with
a check that passes after 07:50, asks `od-standby` for the On-Demand host (`OpenMissed`). A check that did not pass ended the run instead: the
mode stayed `spot-active`, the address stayed on the stopped On-Demand host, no later run handles that state, and the Demo stayed closed all day.
Found by replay. Whether it has happened in production has not been checked.

`SpotSmokeChoice` now takes the same fenced request. Its `Default` is `FenceOpenMissed`, and a result that says nothing about the host is held
back before it:

| The check | Result (replay) |
| --- | --- |
| `Success` with code 0 | as before |
| `Failed`, `TimedOut`, or not ended after 36 polls (6 minutes; delivery and execution may take 5 minutes each) | one request, then the whole start on the On-Demand host |
| `Cancelled`, `Cancelling`, a status not named, no status | the run fails and alerts, no request, as before |
| the command cannot be sent, or its result cannot be read (no permission, host not known to SSM, timeout) | the same |
| `maintenance`, disarmed, another mode or another lease when the check ends | the fence refuses the request |
| 3 starts already that day | `od-standby` refuses it, as on a morning with no Spot |
| the On-Demand host does not become ready | `degraded`, one start, the lease free, as on a morning with no Spot |
| the Spot host is interrupted during its check | its events only record; the check times out and asks once |

The Spot host never gets the address or a `ready#` on this path. `day-open` still ends as failed, so the alert stays, and `day-close` ends in
`off`. 32 replay tests and 18 mutants are new.

Not changed: a Spot host lost before its check can be sent, or after it passed and before the address moved, still leaves the Demo closed until
an operator's prepare (["P3-c9"](#phase-6c-5c-p3-c9-a-refresh-and-an-operators-prepare-on-a-healthy-spot-208)). A Spot host that keeps failing is tried again by every half-hourly
supervision from an hour after the start, and each failed try alerts, as after any failover.

The apply finished on 2026-12-27 at 11:08:23 JST: one plan, 0 / 1 / 0 (`day_open`, `states`: `SpotSmokeChoice` changed), judged with
`definitions`; state serial 96, then `No changes`. No new permission. The new branch has not run in production yet.

## Plan gate: a role's copy of its policies (`previous_inline_policies`)

`aws_iam_role` reads the separate policies attached to it back as `inline_policy`. An apply that changes an `aws_iam_role_policy` does not store that copy again, so the next plan shows the role as drifted. It was seen twice here: `aws_iam_role.ecs_spot` after P3-a2 and `aws_iam_role.scheduler` after P3-c0. `observed_inline_policy` and `policy_mirror` accept it for a role with one policy; the roles PAY.JP extends have three and six.

`drift_check` takes a third form from its caller, with the role's address: `{"fields": ["inline_policy"], "previous_inline_policies": [{policy address: document}, ...]}`, one entry for each apply that can have been the last, with the documents that apply replaced. It is accepted only if:

- the copy is now exactly the role's `aws_iam_role_policy` resources in the refreshed state, by name and JSON content, and the plan starts from them (it may change them again);
- the copy was before the same but for the policies of one entry, each with exactly the document named there (`null` for a policy that apply created, which the copy did not have);
- nothing else of the role drifts, and the configuration does not set `inline_policy`.

`scripts/payjp-plan-gate.py` passes it for the PAY.JP steps. Of the modes of this gate, the nine that can be the first plan of another change after a step pass it, by themselves and with no argument: `api-release`, `cognito`, `spot-alerts`, `origin-bundle`, `origin-bundle-rollback`, `api-storage`, `api-switch`, `definitions` and `documents` (`role_policy_copies`). Every other mode still refuses such a drift, the converged, rollback and settle modes of a release included: the release's apply stored the copies, so a copy that moves after it was moved by someone else.

The ten modes take the drift for `aws_iam_role.ec2` and `aws_iam_role.ecs_task_execution` alone, and only if, beside the conditions above:

- the role's policies in the state are exactly the reviewed ones by address and name (`PAYJP_ROLES`, seven and three; `payjp-plan-gate.test.py` compares the list with the `.tf` files), but one the plan itself creates (`origin-bundle` creates the seventh);
- the plan leaves each of them as it is, nothing unknown: their content is what the reviewed source, the commit the plan was made from, renders to (`api-storage` updates one of the host's and judges that update itself);
- the PAY.JP parameters in the state are exactly the ones of one stage, and one step from a stage next to it explains every role that moved. The documents of that stage are built from the stored ones with its PAY.JP ARNs, as `payjp-plan-gate.py` does with the same functions;
- or `aws_iam_role.ec2` moved alone and its copy differs by `origin-runtime-bundle-read` only, missing before and there now: what the [`origin-bundle` apply](#on-demand-origin-bundle-187) leaves. `payjp-plan-gate.py` takes it too.

The [`release-workflow` apply](#plan-gate-release-workflow) leaves the same drift in three other roles, each for the policy it created: `aws_iam_role.runtime_api_release`, `aws_iam_role.github_api_publish` and `aws_iam_role.github_backend_deploy` (`RELEASE_ROLES`, `RELEASE_ROLE_CREATED`, compared with the `.tf` files). The same modes take it, under the same first two conditions: the policies are the reviewed ones, the plan leaves them as they are, and the copy differed only by lacking the created policy. The result lists them as `release_roles`.

The result then names the stage and the roles (`role_policy_copies`); a plan without the drift is judged, and reported, as before. The apply stores the copies, so only the first plan after a step shows them. A release whose apply stopped before it stored them is a STOP with its own recovery plan, not a reason to widen the other modes.

**Not seen in a real plan yet**: the convergence plan right after the `parameters` step is the first one with this drift. Its shape is compared with the rule before a plan of one of the eight modes relies on it.

Tests: `RolePoliciesTests` and `RolePolicyCopyTests` in `scripts/cold-standby-plan-test.py` (404 tests when it was added), and `SourceTests` in `scripts/payjp-plan-gate.test.py` for the list of the two roles' policies. The 18 mutants added with the first two modes are the checks and each condition above.

## PAY.JP test mode (`payjp_demo_stage`)

The Demo is at stage `on` since 2026-12-25: `parameters` applied at 18:05 JST
(2 added / 3 changed / 0 destroyed; state serial 90), `on` at 18:49 (1 / 0 / 1;
serial 91), each with `No changes` after it, and in service at 18:56. The steps are below (`payjp.tf`;
design: `docs/payjp-demo-activation.md`, ADR-004). The default of the variable
stays `off`, so every plan of this root now needs the stage and its values: a
plan without them would take PAY.JP away, and the plan gates refuse it. Live mode is never accepted: the variables
take only `sk_test_` and `pk_test_` keys, the API refuses anything but mode
`test`, and the `prod` profile refuses PAY.JP altogether.

| Stage | What exists |
| --- | --- |
| `off` (default) | Nothing PAY.JP. Every list, map and header it would extend is today's. |
| `parameters` | The SecureString parameters `/ec-portfolio/demo/payjp/secret-key` and `/ec-portfolio/demo/payjp/webhook-token` (`alias/aws/ssm`, values write-only), the read of exactly those two ARNs for the ECS execution role and for the On-Demand host's role, and `X-Payjp-Webhook-Token` in the API origin request policy. The task template is unchanged. |
| `on` | Also the API settings, in the task template alone: `APP_PAYMENT_PROVIDER=payjp`, mode `test`, `APP_PAYMENT_PAYJP_DEMOTESTENABLED=true`, the public key and the new-checkout switch as environment, and the two secrets as parameter references. The measurement task and service do not change: they stay on the mock provider at every stage (`ecs_measurement.tf`). |

**An apply changes what is configured, a settings release what serves.** After an apply that changes the template, `api-release` puts it on the service, and the On-Demand
standby takes the payment settings from the revision the service runs (`deploy-api-from-ssm.sh`). So both hosts are on the same payment provider at every moment, a failover
between the apply and its release and a release that was taken back included.

The secret values are ephemeral variables (`payjp_secret_key`,
`payjp_webhook_token`), written through `value_wo` and raised by their
`*_version` variables: never in the state, never in a plan file. They are
supplied from a protected local source for an approved plan or apply only,
never on the command line, in a log or in a workflow. The policies and the
task definition name the parameters by ARNs built from the names, so the plan
shows them in full; a postcondition on each parameter checks the ARN AWS
returns against the built one.

### Steps, each approved and applied on its own

1. Access (#216): the Apply role's grants for the two parameter names, as a
   new version of its existing customer managed policy
   `ECPortfolioTerraformApplyPhase5F2a`, written by an administrator. The
   inline policy has no room, and a new policy would take the last of the 20
   the "Managed policies per role" quota allows. Create, read, update and tag;
   no delete. Then the Plan role's tag read of the same names. Document and
   steps: "PAY.JP parameter permissions" in `infra/terraform/access/README.md`.
2. `payjp_demo_stage=parameters`, with both secrets. The webhook token is one
   per PAY.JP account, shown in the account settings, not something a webhook
   URL brings: it is stored in the protected local source before this step.
   `payjp-plan-gate.py` must PASS with `add 2 / change 3 / destroy 0`. No
   release follows: the template did not change.
3. Install the reviewed `deploy-api-from-ssm.sh` and `deploy-api.sh` on the
   On-Demand standby (no CI job delivers them), **after the apply of
   [`api-storage`](#carts-and-receipts-on-aws-230-229)**, which brings
   the host's two ECS reads they need, **and before step 5**: the scripts they
   replace know nothing of PAY.JP and would serve the mock after a failover.
   Then check one convergence: it logs the revision it took the settings from
   and `The Demo uses the mock payment provider.`, and succeeds.
4. PAY.JP dashboard: the webhook URL
   `https://api.yoonec.dev/api/webhooks/payjp`, for test mode. No value changes
   here. The API still runs the mock, so a test event is answered with 404.
5. On one weekday between 08:05 and 21:30. Between the two steps `api-release` refuses a new image (`SETTINGS_PENDING`):
   1. `payjp_demo_stage=on` with `payjp_public_key`. The gate must PASS with
      `add 1 / change 0 / destroy 1`: the task template replaced, and nothing
      else. The API still runs the mock.
   2. A settings release. The API is away for one to two minutes. Go on only
      after `RELEASED`; after `ROLLED_BACK` both hosts are on the mock, and no new
      image is released until the template goes back (`on -> parameters`) or the
      same settings are released after all.
6. The store build: a reviewed PR that sets the two literals of the "Build
   Store for production" step in `ci.yml` (`VITE_PAYJP_DEMO_TEST_ENABLED:
   'true'` and the `pk_test_` public key) and the expectation in
   `apps/store-web/.../payjp/contract.test.ts`. Merge it only after
   the settings release of step 5 ended `RELEASED`: the merge deploys the Store
   by itself, and starts no API release, because nothing in the API image
   changes. The store's build guard still refuses a secret or
   live key. Between the release of step 5 and this deploy, the API refuses the store's mock
   payment methods with 400 `VALIDATION_FAILED` before anything is reserved
   (#195): keep the gap short.

### Drain and back

- **Drain**: `payjp_new_checkouts_enabled=false` at stage `on`. Gate:
  `add 1 / change 0 / destroy 1` (the template), then a settings release. From
  the release on, new checkouts get 503 `NEW_PAYMENTS_SUSPENDED`; open orders
  keep every other path. Undoing it is the same step with `true`, and its
  release.
- **Back to the mock**, after the drain is complete (design, section 6): set
  the two `ci.yml` literals back to `'false'` and `''` and deploy the store
  first (the drained API answers its mock methods with 503
  `NEW_PAYMENTS_SUSPENDED`, as before), remove the
  dashboard webhook URL, then `on -> parameters` (gate:
  `add 1 / change 0 / destroy 1`) and its settings release, then
  `parameters -> off` (gate: `add 0 / change 3 / destroy 2`). The gate refuses
  `off -> on` and `on -> off` in one plan, and any step while the one before it
  is not released.
- **What stays until the release**: `on -> parameters` changes the template
  alone. The secrets and both roles' reads of them stay, because the service,
  and a standby that takes over, run PAY.JP until the release.
- **Who may delete**: the Apply role may delete no PAY.JP parameter (#216).
  `parameters -> off` deletes the two secrets. It is an administrator's separate
  operation, approved on its own.

### A new secret key or webhook token

For a leaked key, or a value that was stored wrong. The stage and every other
setting stay as they are.

1. The new value.
   - Secret key: reissue it in the PAY.JP dashboard. PAY.JP offers to stop the
     old key at once or 12 hours later, and neither can be undone
     ([help](https://help.pay.jp/ja/articles/3438149)). At once if it leaked.
   - Webhook token: PAY.JP documents no way to reissue it.
2. Replace the value in the protected local source and raise its version by
   exactly 1: `payjp_secret_key_version` or `payjp_webhook_token_version`.
   Terraform cannot see a changed value: without the raised version the plan
   shows no change and nothing is delivered. Every later plan of this root
   passes the raised version; with the old number it would write the value
   again, and the gate refuses that.
3. The saved plan. The gate must PASS with `add 0 / change 1 / destroy 0`
   (`change 2` for both), and `new_secrets` names the parameters. It accepts
   nothing else in the same plan: no stage step, no drain, no other setting.
4. Apply, convergence `No changes`, then what the table below says for the
   stage. A settings release does not help here: with the image and the template
   unchanged it answers `ALREADY_LIVE` and restarts nothing. Leave `TF_LOG` unset: a debug log can hold the request.

The apply changes the stored value only. A container keeps the values it
started with:

| Stage | Spot task (ECS) | On-Demand standby |
| --- | --- | --- |
| `parameters` | Reads neither secret: the API runs the mock. No restart. It takes the new value when stage `on` replaces the task. | Reads neither secret while its provider is `mock`. No restart. It takes the new value at its first convergence at stage `on`, which replaces the container. |
| `on` | ECS reads the secrets when a task starts, and a new value makes no new task definition revision. The running task keeps the old value until it is replaced: by the next `day-open`, or by the restart below. | A stop and start of the host keep the container, and the convergence at boot compares the image and the non-secret settings only, so **it keeps the old value**, also after a failover, until its container is replaced: by the next image or setting change, or by the restart below. |

At stage `on`, make the change after `day-close` (22:00): no API runs, the next
`day-open` (07:15 on weekdays) starts a new Spot task by itself, and that is
within the 12 hours. What is left is the standby. Each restart is a separate
approval, the standby first:

- **Standby.** On the host, while it does not serve the origin. Starting the
  stopped host for it is part of that approval:

  ```shell
  sudo docker rm -f ec-portfolio-demo-api
  sudo systemctl start ec-portfolio-api-converge.service
  ```

  With no container the convergence deploys the current image again and reads
  both secrets. If it fails there is no old container to go back to; the
  standby stays not ready, and od-readiness refuses it. Until this is done, a
  failover serves the old value.
- **Spot task by day**, only if the key cannot wait for the night, and after
  the standby: a new deployment of the same revision.

  ```shell
  aws ecs update-service --cluster ec-portfolio-demo --service ec-portfolio-demo-api \
    --force-new-deployment --profile ec-portfolio-apply
  ```

  It is not a Terraform change; the next plan must still say `No changes`. The
  service is a DAEMON on a fixed host port, so the old task stops before the new
  one starts: the API is down until the new task is ready. The stopped task is
  also a signal for `origin-guard` and `od-standby`, which may bring up the
  standby. This has not been tried on the Demo.

What a container with an old value does: once PAY.JP stops the old key, its
calls to PAY.JP are refused, so no payment, refund or lookup works on that
host; with an old webhook token every delivery gets 401, and reconciliation
settles the payments later. Open orders are settled by the lookups once the new
value serves.

### Checks

- `scripts/payjp-plan-gate.py`: every saved plan of a step, before its apply.
  Its second argument is the revision the API service runs, as
  `aws ecs describe-task-definition` prints it: the template of the state must be
  what runs, before or after this very step, so an unreleased step is a refusal.
  It judges the step from the prior state and `payjp_demo_stage`: the
  parameters created, kept or deleted with their reviewed name, type and key,
  the secrets write-only, the two policy statements extended by exactly the
  stage's ARNs, only the webhook header in the origin request policy, the task
  template replaced only for the `APP_PAYMENT_` environment and the two
  secrets, the template waiting for both roles' grants, the service untouched,
  nothing else changed, moved or imported, no drift beyond the ones below, and no
  secret key anywhere in the plan. At the same stage it also accepts a new
  value of the two secrets, alone and with the version up by exactly 1. A
  refusal names the parameter, never a value.
  Null in a planned replacement counts as the stored `""` only for the five
  settings of `API_TASK_EMPTY_TO_NULL` in the cold standby gate.
  The empty lists AWS adds to a stored container (`API_AWS_DEFAULTS`) may be
  missing from the planned one, as in the real plan of 2026-12-07.
  A secret key is the prefix with something after it: the plan repeats the
  descriptions, which name the prefix. The two secret variables are listed with
  the value null, as in the real plan of 2026-12-25; any other value is refused.
  `scripts/payjp-plan-gate.test.py --mutation`: 58 tests, and 93 mutants (each
  `check()` call disabled, and single conditions of its rules), all of which the
  tests must catch.
  The role rule is shared with `cold-standby-plan-gate.py`, and so are its
  mutants.
- Drift: the two runtime-owned capacities (#161), each only from 0 to 1 or
  from 1 to 0 and with no other field, and what the runtime, the
  backups or AWS move with no Terraform change, judged by the allow-list and
  the functions of `scripts/cold-standby-plan-gate.py` itself: the next
  occurrence in the `start_time` of the Spot and the measurement backstop, the
  origin address's association, the standby's state and public address, the
  database's `status` and `latest_restorable_time`, the distribution's `etag`,
  and the two image parameters, by
  [the contract after the adoption](#the-two-image-parameters-after-the-adoption-183).
  The database's engine version is
  refused here (#213), and so is every other address of that allow-list.
  `od-standby` writes the desired image parameter before it starts the
  On-Demand host, and `api-release` after a release, so a plan after either
  needs the gate's third argument, `<SHA>@<version>` of that parameter as read
  right before the plan (the read-back argument of `p3c1`).
- Drift of the two roles whose policies a step changes
  (`aws_iam_role.ecs_task_execution`, `aws_iam_role.ec2`): an apply stores the
  policy but not the role's own copy of it (`inline_policy`), so the plan after
  a step shows the role as moved: the first plan after `off -> parameters` or its
  way back. The gate accepts
  that copy only when it is now exactly the role's policies in the state, and
  before was the same but for the policies the previous step changed, each with
  exactly the document of the stage before (built from the stored one, with the
  PAY.JP ARNs of that stage). One step must explain both roles. A grant added,
  removed or changed by anyone else, on either side, is refused, and so is any
  other field of a role. The rule is `previous_inline_policies` in the cold
  standby gate; below.
- `tests/payjp.tftest.hcl`: each stage, the drain, the way back to the mock
  and 8 refused inputs,
  planned and applied by `terraform test` against mock providers (no
  credential, no AWS call): 14 runs.
- `infra/runtime/demo/deploy-api-payjp.test.sh` and
  `deploy-api-from-ssm.test.sh`: the host path, including the IAM contract
  that what the wrapper reads and the host role's grants match exactly.

### Remaining limits

- The plan after a step of any other change (a runtime apply after `on`, say)
  shows the same moved roles. The cold standby gate takes them in nine modes,
  `api-release`, `cognito`, `spot-alerts`, `origin-bundle`, `origin-bundle-rollback`, `api-storage`, `api-switch`, `definitions` and `documents`, and refuses them in every
  other one (["a role's copy of its policies"](#plan-gate-a-roles-copy-of-its-policies-previous_inline_policies)).
  Any apply, a later PAY.JP step and the drain included, stores the copies and
  ends that drift.
- The gate's plans are synthetic (the SecureString shapes were taken from a
  provider-local plan of the same arguments, and the stored ones from the
  Demo's other write-only parameters). The first real plan of each step
  goes through the gate before anything is applied; a refusal is a stop, not
  an edit to the gate.
- The standby never takes unreadable settings for the mock (#217): with the
  service or its revision unreadable, the grant lost or the read throttled, its
  convergence fails, its API container and the last known good image stay as
  they are, and od-readiness refuses it. The cost: if the Spot host is gone at
  that moment, the Demo is down until the read works again, instead of serving
  the mock.
- **No setting changes while the standby serves.** A release answers `NOT_NOW`
  then, and the store is not deployed without its API release. So a drain waits
  until the Spot serves again. Until then the only stop for new payments is to
  stop the Demo.
- The order "scripts before `on`" (step 3 before step 5) is held by the
  approvals: no plan shows what is installed on the host. What a plan does show
  is the grant the scripts need, and the gate refuses `parameters -> on` without
  it (`PJ standby cannot read the settings of the service`). The drain and the
  way back do not ask for it.
- The Apply role can write a wrong plan's changes before a refused delete stops
  it. The gate and the reviewed stage guard against that, not the missing grant.
- From step 2 on, every plan and apply of this root needs the applied
  `payjp_demo_stage` and the two secrets, not only the PAY.JP steps: the cold
  standby, bundle and convergence plans too. The secret variables refuse to be
  unset while the stage is not `off`, and a plan left at the default `off`
  deletes what the stage created. Update every local wrapper before step 2.

## Cognito settings of the API and the frontends

`cognito_settings.tf` gives the API the user pool's settings. The stage is one line of that file, `cognito_stage`, as the switches of
[carts and receipts](#carts-and-receipts-on-aws-230-229) are: main always says what runs, and no `-var` can be left out.

| `cognito_stage` | The API gets | What it does |
| --- | --- | --- |
| `off` | nothing | its own sign-in only |
| `on` | the issuer, the managed login URL and the two client IDs of the pool, `APP_AUTH_COGNITO_ENABLED=true` | Cognito sign-in beside its own |
| `legacy-admin-off` | and `APP_AUTH_LEGACY_ADMIN_ENABLED=false` | refuses its own sign-in to an `ADMIN` |
| `legacy-signup-off` | and `APP_AUTH_LEGACY_SIGNUP_ENABLED=false` | refuses its own sign-up (#146) |

- **One line in this order, not three switches.** Legacy sign-in off without Cognito would leave nobody a way in, and the API refuses to start with it. No stage can say that.
- **Spot and On-Demand.** A stage changes the environment of the task template and nothing else: no parameter, no grant, no role. The settings release brings it to the
  service, and the On-Demand host takes every `APP_AUTH_` setting from the revision the service runs. If it cannot read that revision, it does not start the API, so a lost
  grant never brings back a host without Cognito and with legacy `ADMIN` sign-in open (#221). `deploy-api.sh` refuses a setting it does not know.
- **Frontends.** The Store and Admin production builds set `VITE_AUTH_COGNITO_ENABLED`, `VITE_COGNITO_MANAGED_LOGIN_URL` and `VITE_COGNITO_CLIENT_ID` as literals on the build
  step, copied from the outputs `cognito_managed_login_url` and `cognito_app_client_ids` in a reviewed change. The Store keeps `VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED`
  (#145) and `VITE_COGNITO_SIGN_UP_ENABLED` false: self sign-up is closed in `cognito.tf`, and `/signup` stays the legacy form.
  `infra/runtime/demo/check-frontend-auth.sh` refuses a malformed or half-set value before the build.

None of these values is a secret: the issuer and the client IDs are in every token, and the app clients are public clients with PKCE.

### Order

1. The pool exists (the create window above).
2. The host files with this reading are on the On-Demand host. Older ones know no Cognito setting, and a failover would take Cognito sign-in away without a word.
3. `cognito_stage = "on"`: plan, gate, apply (1 / 0 / 1), settings release. Then the frontends' build with their values.
4. After the checks of the [rollout](../../../docs/cognito-rollout.md), `legacy-admin-off` the same way.

Back: the earlier stage, the same way. The frontends first, when Cognito itself goes off.

### Plan gate (`api-switch cognito=...`)

```bash
scripts/cold-standby-plan-gate.sh api-switch "$PRIVATE_DIR/switch.tfplan" "$PRIVATE_DIR/switch.plan.json" <sha256 of the 12-digit account id> <desired image SHA>@<its version> cognito=on
```

The mode of the carts and receipts, with the stage as the value. The settings before and after the plan are each exactly those of a stage, with the values of the pool in the
state, and every other setting stays. A stage may be skipped, in both directions: both sides are exact.

The user pool then moves by itself in the state: `domain`, once its domain exists, and `estimated_number_of_users` and `last_modified_date`. Every mode, and the gate of PAY.JP, takes
that drift of `aws_cognito_user_pool.demo` (`DRIFT_ALLOWLIST`, `COGNITO_DRIFT_RULES`), the domain only from empty to `ec-portfolio-demo`. Any other field of it is refused.
**Not seen in a real plan yet**: these are the fields the provider's schema computes alone and AWS can move (`custom_domain` stays empty). If the first plan after the create shows another one, the gate
refuses it and the field is reviewed then.

### Tests

- `scripts/cold-standby-plan-test.py`: each move between the stages, and what is refused.
- `tests/cognito_settings.tftest.hcl` (CI: "PAY.JP and Cognito offline tests"): the template at each of the four stages, applied against mock providers.
- `../../runtime/demo/deploy-api-from-ssm.test.sh` and `deploy-api-auth.test.sh`: the standby's reading and what it refuses.
- `../../runtime/demo/check-frontend-auth.test.sh`: the frontend check and the literals of the build steps.

## Local validation

Run static checks in the isolated code worktree without AWS credentials or runtime input files:

```shell
node --test functions/frontend-spa-rewrite.test.mjs
../../runtime/demo/deploy-frontends.test.sh
../../runtime/demo/publish-api-image.test.sh
python3 -I -B scripts/cognito.test.py
../../runtime/demo/deploy-api-auth.test.sh
../../runtime/demo/check-frontend-auth.test.sh
terraform init -backend=false -input=false -lockfile=readonly
terraform fmt -check -recursive
terraform validate
```

Static validation does not require real DB, JWT, or either origin verification input. `db_master_password`, `auth_jwt_secret`, and `origin_verify_token` remain ephemeral and must use a protected non-logging input channel during a future approved operation. `cloudfront_origin_verify_token` uses the same existing token but is non-ephemeral: its retention in a saved plan and encrypted remote state is the accepted Phase 4C-2B boundary above. Never supply any of these values through committed tfvars, shell history, or logs; do not load Keychain secrets for static validation.

Static validation also does not require `alert_email`. A future approved plan/apply must supply it through an ignored runtime variable source or protected environment variable. Do not add a personal address to `terraform.tfvars.example` or commit it in any `.tfvars` file.

The existing public hosted zone ID must likewise be supplied only at runtime as `route53_public_hosted_zone_id`. Do not add the real ID to `terraform.tfvars.example`, documentation, outputs, logs, or the PR description.

`terraform plan` needs AWS credentials because it resolves AWS-managed data and the remote state. Phase 5E and Phase 5F-1 both use `ec-portfolio-plan`, the existing `demo/terraform.tfstate` backend/workspace, and the same protected runtime inputs. Both origin token variables must use the identical existing Keychain token. Do not rotate inputs, print secrets, create a saved plan, use `-target`/`-refresh=false`, change permissions, switch to the apply profile, or mutate state. Run `terraform plan -input=false -detailed-exitcode`. With Phase 5E applied and Phase 5F-1 still code only, the expected result is exit code `2` listing exactly the five Phase 5F-1 creates with zero delta on every existing resource; exit code `0` would mean the Phase 5F-1 configuration is missing. Once Phase 5F-1 is applied and converged, exit code `0` (`No changes`) becomes the expected result again. AccessDenied, any existing resource delta, replacement, destroy, or unexpected address requires immediate stop and a report. Static validation alone cannot prove a zero-drift plan.

## State and deployment gates

The main worktree's Demo partial S3 backend is initialized and remote state exists. Phase 1 network, Phase 3 runtime/guardrail resources, Phase 4A deployment-foundation resources, Phase 4C origin/API resources, Phase 5A frontend hosting resources, and the Phase 5E GitHub deployment identity are applied and converged. Phase 5B artifacts and Phase 5C runtime CORS are deployed. Main's ignored backend configuration, runtime metadata, recovery artifacts, and untracked `AGENTS.md` must not be modified. An approved isolated plan may read the existing backend configuration while initializing only its own worktree metadata; it must not create/select a different workspace or migrate state.

Before any future state-changing AWS operation, separately verify:

- Remote state location and bootstrap ownership
- Encryption at rest and in transit
- State locking and recovery procedure
- Least-privilege state access and auditability
- State backup, retention, and break-glass access

The independent [bootstrap root](../bootstrap/README.md) owns the S3 bucket and native lockfile strategy. `backend.hcl.example` documents the `demo/terraform.tfstate` runtime configuration without committing account-specific values.

Phase 5E's apply is complete and converged; its plan, exact OIDC trust, and object-only permissions were reviewed before it ran. In any later Terraform operation, all existing resources, especially the API and frontend CloudFront distributions, S3 bucket configuration, DNS/SSM/runtime IAM, EC2/EIP/network/SG, RDS, Scheduler/SNS/Alarm/Budget, Phase 4, and the Phase 5E identity resources, must remain `no-op`. Any change/replacement/destroy, unexpected address, or secret rotation requires stopping for Architecture review; never hide drift with a targeted or refresh-disabled plan.

Terraform apply, GitHub Environment configuration, and the first automated frontend deployment are complete for Phase 5E. Phase 5F-1 is applied too ([record](../../../docs/architecture/aws-demo.md#phase-5f-1-and-5f-2a-records-history)); each later apply and each image publication still needs its own approval.
