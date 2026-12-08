# Phase 5F-3c boot smoke

## Conclusion

Using the natural start by the existing Scheduler on 2026-09-14, we confirmed the real-environment boot convergence of `ec-portfolio-api-converge.service`.

No manual EC2 / RDS start, stop or reboot, no Terraform apply, no additional deployment and no workflow rerun was performed.

Base main:

```text
6b189db6598c1417c856d979a34af1db49997631
```

## Natural start gate

- RDS was started ahead of time by the existing Scheduler at 09:50 JST and was `available`
- The Demo EC2 instance (the host that is now the On-Demand cold standby) was started by the existing Scheduler at 10:00 JST
- The SSM managed instance was `Online`
- The pinned AMI (`demo_ami_id` in `infra/terraform/demo/locals.tf`) was retained
- All 4 Schedulers were `ENABLED`, and their cron / timezone matched the Terraform source

## Measured boot chain

From the UTC journal / systemd timestamps, the following was confirmed.

```text
01:00:33  EC2 boot
01:00:40  network-online.target active
01:00:43  docker.service active
01:00:43  ec-portfolio-api-converge.service ExecMainStart
01:00:43  existing API container restored by Docker restart policy
01:00:49  desired image reference resolved
01:01:13  already converged and ready; nothing to deploy
01:01:13  oneshot completed successfully
```

Confirmed execution order:

```text
Scheduler start
  -> EC2 boot
  -> network-online.target
  -> docker.service
  -> ec-portfolio-api-converge.service
  -> deploy-api-from-ssm.sh
  -> desired SHA resolution
  -> already-converged readiness check
  -> success
```

## systemd verdict

The success condition required all of the following 3 points at once.

- `Result=success`
- `ExecMainStatus=0`
- The convergence / readiness success log exists in the journal

Because the unit is `Type=oneshot` without `RemainAfterExit`, `ActiveState=inactive` / `SubState=dead` after success is normal.

The run took about 30 seconds, using only a part of `TimeoutStartSec=20min`.

## already-converged path

This boot was in the following state.

```text
desired SHA == last-known-good SHA == running image SHA
pending migration SHA == none
```

Therefore no redeployment was performed; the readiness of the existing container was checked and the run ended normally with `Nothing to deploy`.

No stale `-rollback` / `-candidate` container existed, and no deployment lock contention was observed.

## Demonstration of the boot readiness budget

The existing API container was restored at 01:00:43, and readiness probing took about 24 seconds, from 01:00:49 to 01:01:13.

The readiness budget of the CI/default wrapper remains `3 attempts / 2 seconds`, but the boot unit injects the following.

```text
CONVERGED_READINESS_ATTEMPTS=36
CONVERGED_READINESS_INTERVAL_SECONDS=5
```

The measurement showed that application cold start needs longer than the old budget. The boot-specific `36 / 5` budget added in Phase 5F-3a was therefore confirmed in the real environment to be necessary to prevent a normal cold boot from being misjudged as a readiness failure.

## runtime verification

- The running API image tag matches the desired SHA
- The `latest` tag is not used
- The API container is running
- No stale rollback / candidate container
- host readiness: `UP`
- CloudFront `/actuator/health/readiness`: HTTP 200
- CloudFront `/actuator/health`: HTTP 200
- No flock contention log
- No SSM command timeout / failure

## Unverified boundary

What was confirmed this time is the **already-converged path**.

The following drift convergence path is not yet verified in the real environment.

```text
EC2 offline
  -> main push advances desired SHA
  -> CI does not start EC2
  -> next scheduled boot
  -> desired SHA != running SHA
  -> boot convergence deploys desired image
  -> readiness succeeds
  -> last-known-good SHA advances
```

This path will be verified by using an occasion when a normal main push happens while EC2 is stopped by the Scheduler. It is not created by manually altering Parameter Store or by manually stopping/starting EC2.

The SIGKILL path remains a design boundary that does not guarantee rollback completion, and no intentional real-environment test of it will be performed.
