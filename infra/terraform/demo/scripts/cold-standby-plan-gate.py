#!/usr/bin/env python3
"""Fail-closed offline gate for the P3-a saved plan of the cold standby.

It reads `terraform show -json <saved plan>` and accepts it only when the plan
creates exactly the 25 reviewed resources, inert, with the values the reviewed
HCL/ASL/SSM source renders to, and leaves every existing resource, output and
drift observation as it is. Every new schedule and rule must be DISABLED even
if the source said otherwise.

AWS provider 6.62.0 plans a few Optional+Computed settings it is not given as
unknown. Only the exact addresses and attributes of PROVIDER_COMPUTED_UNKNOWN
may be unknown, and only when the attribute is unknown as a whole, has no
planned value and is absent from the configuration; their final values are
read back after the apply.

The plan JSON must be `terraform show -json` of the saved plan it is given
with, and the Demo root must be committed; the result records both digests,
the approved account digest and the source commit. Right before the separately
approved apply, `verify` checks that the file to apply is still the reviewed
one and the checkout is still the reviewed commit. Terraform itself refuses a
saved plan whose state changed after the plan.

It makes no AWS call and runs no Terraform plan or apply. Its subprocesses are
a provider-free `terraform console` render, `terraform show -json` of the given
saved plan without AWS variables, and read-only `git rev-parse` / `git status`.
"""
import base64
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("p3a_export", HERE / "cold-standby-plan-export.py")
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)
# The Cognito source contract (Issue #120). It is also what decides where the reviewed cognito.tf is.
cognito_spec = importlib.util.spec_from_file_location("cognito_contract", HERE / "cognito.test.py")
cognito_contract = importlib.util.module_from_spec(cognito_spec)
cognito_spec.loader.exec_module(cognito_contract)
ADDRESSES = json.loads((HERE / "cold-standby-plan-addresses.json").read_text())
NEW = set(ADDRESSES["P3A_ADDRESSES"])
EXISTING = set(ADDRESSES["EXISTING_ADDRESSES"])
DRIFT = ADDRESSES["DRIFT_ALLOWLIST"]
COMPUTED_UNKNOWN = ADDRESSES["PROVIDER_COMPUTED_UNKNOWN"]
# P3-a creates the control plane inert whatever the source says: a schedule or
# rule that the reviewed source itself switched on still fails the gate.
INERT_TYPES = ("aws_scheduler_schedule", "aws_cloudwatch_event_rule")
# The two capacities the runtime owns (Terraform ignores them after the create). The state keeps the value of the last
# apply, so a plan made in the other runtime posture refreshes one or both of them (#161). With --runtime-posture, the
# gate takes out only that drift, in the one direction the posture names; no other drift, field or value is accepted.
RUNTIME_OWNED = {"aws_autoscaling_group.ecs_spot": "desired_capacity", "aws_ecs_service.api": "desired_count"}
RUNTIME_POSTURES = {"day": (0, 1), "rest": (1, 0)}
DEMO_PATH = "infra/terraform/demo"
# The runtime directory the Demo root reads files from (locals.tf spot_runtime_source_directory): the Spot bundle
# (runtime_artifacts.tf) and the measurement commands (ecs_measurement.tf). A plan depends on it as on the Demo root.
RUNTIME_PATH = "infra/runtime/demo"
# CloudFront takes a viewer certificate only from ACM in us-east-1 (#107), so the
# Demo root has one more AWS provider configuration. PG0 accepts it only exactly
# as Terraform writes it into the plan, and only for the two ACM resource blocks
# of domain.tf; any other alias, setting or binding still fails.
AWS_PROVIDER = "registry.terraform.io/hashicorp/aws"
US_EAST_1_PROVIDER_KEY = "aws.us_east_1"
US_EAST_1_PROVIDER = {"name": "aws", "full_name": AWS_PROVIDER, "alias": "us_east_1", "expressions": {
    "region": {"constant_value": "us-east-1"}, "default_tags": [{"tags": {"references": ["local.common_tags"]}}]}}
US_EAST_1_RESOURCES = frozenset({"aws_acm_certificate.custom_domain", "aws_acm_certificate_validation.custom_domain"})
# P3-a2: the one change between P3-a and the rehearsals. A host stops moving the
# origin Elastic IP to itself and the group stops replacing on a rebalance
# recommendation; every other resource and output stays as it is.
P3A2_TEMPLATE = "aws_launch_template.ecs_spot"
P3A2_GROUP = "aws_autoscaling_group.ecs_spot"
P3A2_POLICY = "aws_iam_role_policy.ecs_spot_origin_eip_promotion"
P3A2_CHANGED = {P3A2_TEMPLATE, P3A2_GROUP, P3A2_POLICY}
P3A2_OUTPUT = "ecs_spot_launch_template_version"
P3A2_VERSION = 4
P3A2_ALLOCATION_LINE = "readonly EIP_ALLOCATION_ID_VALUE="
# The first refresh of five P3-a resources: no apply has stored what it reads yet.
# Only validate_p3a2 passes these rules; the P3-a mode still rejects any drift on
# a resource it creates.
P3A2_DRIFT_RULES = ADDRESSES["P3A2_DRIFT_RULES"]
# P3-a3: the On-Demand readiness check learns to report a boot still converging.
# Both documents embed the same host source, and only the two workflows that send
# commands pin their versions. Everything else stays as it is.
P3A3_DOCUMENTS = {"aws_ssm_document.od_readiness": "ec-portfolio-demo-od-readiness", "aws_ssm_document.spot_smoke": "ec-portfolio-demo-spot-smoke"}
P3A3_MACHINES = {'aws_sfn_state_machine.runtime["day_open"]', 'aws_sfn_state_machine.runtime["od_standby"]'}
P3A3_CHANGED = set(P3A3_DOCUMENTS) | P3A3_MACHINES
P3A3_VERSION_BEFORE = "1"
# The exact version the definitions pin. It holds only if the stored documents are
# at P3A3_VERSION_BEFORE: SSM numbers an update as the next version.
P3A3_VERSION_AFTER = "2"
# AWS provider 6.62.0 internal/service/ssm/document.go marks these when content changes.
P3A3_DOCUMENT_UNKNOWN = {"/default_version", "/document_version", "/hash", "/latest_version", "/parameter"}
# The convergence after P3-a2 is never applied, so the stored role still lists the
# deleted policy until the next apply. Only validate_p3a3 passes this rule.
P3A3_DRIFT_RULES = ADDRESSES["P3A3_DRIFT_RULES"]
# P3-a4 is applied together with P3-a3: the same exact updates, and origin_guard, which
# sends no command and pins no document.
P3A4_COMMANDLESS = {'aws_sfn_state_machine.runtime["origin_guard"]'}
# P3-a5 joins them with day_close, which sends no command either.
P3A5_COMMANDLESS = P3A4_COMMANDLESS | {'aws_sfn_state_machine.runtime["day_close"]'}
# P3-a6 is applied on the converged P3-a5 state: only the three workflows whose re-acquire waits for
# an origin-guard child change. The documents are already at the pinned version and stay as they are.
P3A6_MACHINES = {'aws_sfn_state_machine.runtime["day_open"]', 'aws_sfn_state_machine.runtime["od_standby"]', 'aws_sfn_state_machine.runtime["day_close"]'}
P3A6_COMMANDLESS = {'aws_sfn_state_machine.runtime["day_close"]'}
# P3-c0, on the converged P3-a6 state: the scheduler role may start exactly the four scheduled workflows
# and the alert topic accepts exactly the two notification rules. Both documents keep their statements and
# gain one; every schedule and rule stays as it is, the new ones DISABLED, so nothing uses either grant.
P3C0_POLICIES = {"aws_iam_role_policy.scheduler_runtime_control": ("ControlDemoEc2", "ControlDemoRds"),
                 "aws_sns_topic_policy.alerts": ("AllowBudgetNotifications", "AllowSchedulerAlarmNotifications")}
P3C0_NEW_SID = {"aws_iam_role_policy.scheduler_runtime_control": "StartRuntimeWorkflows", "aws_sns_topic_policy.alerts": "AllowRuntimeOrchestrationNotifications"}
P3C0_SCHEDULED = ("day_close", "day_open", "origin_guard", "ready_check")
P3C0_MACHINES = tuple('aws_sfn_state_machine.runtime["' + key + '"]' for key in ("day_open", "ready_check", "day_close", "origin_guard", "od_standby"))
P3C0_NOTIFYING_RULES = ("aws_cloudwatch_event_rule.spot_capacity_unavailable", "aws_cloudwatch_event_rule.runtime_orchestration_failed")
P3C0_NEW_INERT = tuple('aws_scheduler_schedule.runtime_orchestration["' + key + '"]' for key in ("day_open", "ready_check", "day_close", "origin_guard_tick")) + \
    ("aws_cloudwatch_event_rule.origin_guard_signals",) + P3C0_NOTIFYING_RULES
P3C0_LEGACY = {'aws_scheduler_schedule.runtime["rds_start"]': "cron(50 9 ? * MON-FRI *)", 'aws_scheduler_schedule.runtime["ec2_start"]': "cron(0 10 ? * MON-FRI *)",
               'aws_scheduler_schedule.runtime["ec2_stop"]': "cron(0 17 ? * MON-FRI *)", 'aws_scheduler_schedule.runtime["rds_stop"]': "cron(10 17 ? * MON-FRI *)"}
# P3-a7, on the converged P3-c0 state: day_open alone changes, and only in which statuses its wait for the database
# start reads again (REHEARSAL-20261115 ended at configuring-enhanced-monitoring). The stored definition must be the
# previous reviewed one: it and the new one differ in that single condition. The bounds of the wait, its one way on
# (available alone) and its fail-closed default are checked by content, independent of the render.
P3A7_MACHINE = 'aws_sfn_state_machine.runtime["day_open"]'
P3A7_STATE = "RdsAvailable"
P3A7_OPEN = "{% $dbStatus='available' and $millis()<=$rdsWaitUntil %}"
P3A7_WAIT_BEFORE = "{% $dbStatus in ['starting','stopped'] and $polls<40 and $millis()<$rdsWaitUntil %}"
P3A7_WAIT_AFTER = "{% $dbStatus in ['starting','stopped','configuring-enhanced-monitoring','backing-up'] and $polls<40 and $millis()<$rdsWaitUntil %}"
# The P3-c0 apply stored both grants, but not the attributes that mirror them: the scheduler role's inline_policy and
# the alert topic's policy still hold each document without its new statement, and the P3-c0 convergence was a plan,
# so nothing has stored them since. Its refresh of 2026-11-07 shows both as drift. Only validate_p3a7 passes these
# rules; drift_check accepts a mirror only by content, as the stored grant before and after its reviewed statement.
P3A7_DRIFT_RULES = {"aws_iam_role.scheduler": {"fields": ["inline_policy"], "policy_mirror": "aws_iam_role_policy.scheduler_runtime_control"},
                    "aws_sns_topic.alerts": {"fields": ["policy"], "policy_mirror": "aws_sns_topic_policy.alerts"}}
# P3-a8, on the converged P3-a7 state (convergence 2026-11-19, State serial 56): day_close alone changes, and only in
# how ReadPark reads the holder of the parked EIP (REHEARSAL-20261122: the park child was still moving the EIP, the read
# had no InstanceId, the Assign failed and the close ended in Failure). The stored definition must be the previous
# reviewed one: it and the new one differ in that single expression. The read, its bounded poll and the On-Demand-only
# way on are checked by content, independent of the render.
P3A8_MACHINE = 'aws_sfn_state_machine.runtime["day_close"]'
P3A8_WAIT, P3A8_READ, P3A8_CHOICE = "WaitPark", "ReadPark", "ParkChoice"
P3A8_HOLDER_BEFORE = "{% $states.result.Addresses[0].InstanceId %}"
P3A8_HOLDER_AFTER = "{% $exists($states.result.Addresses[0].InstanceId) ? $states.result.Addresses[0].InstanceId : '' %}"
P3A8_ATTEMPTS = "{% $attempts+1 %}"
P3A8_POLL = "{% $attempts<8 %}"
P3A8_ON = re.compile(r"\{% \$actualHolder='i-[0-9a-f]{8,17}' %\}")
# P3-c, on the converged state after P3-c0 (every later definition change applied and converged): the cutover. The two
# legacy starts are DISABLED and the two legacy stops move to the night, exactly to what day-open accepts in production;
# the four new schedules and the three rules are enabled after them; the night Spot backstop is created; the workflows
# own desired_capacity.
P3C_LEGACY = tuple(P3C0_LEGACY)
P3C_LEGACY_VARIABLES = {"legacyRdsStart": 'aws_scheduler_schedule.runtime["rds_start"]', "legacyEc2Start": 'aws_scheduler_schedule.runtime["ec2_start"]',
                        "legacyEc2Stop": 'aws_scheduler_schedule.runtime["ec2_stop"]', "legacyRdsStop": 'aws_scheduler_schedule.runtime["rds_stop"]'}
P3C_STARTS = ('aws_scheduler_schedule.runtime["rds_start"]', 'aws_scheduler_schedule.runtime["ec2_start"]')
P3C_NEW = P3C0_NEW_INERT
P3C_ORDERED = ("aws_scheduler_schedule.runtime_orchestration", "aws_cloudwatch_event_rule.origin_guard_signals",
               "aws_cloudwatch_event_rule.spot_capacity_unavailable", "aws_cloudwatch_event_rule.runtime_orchestration_failed")
P3C_BACKSTOP = "aws_autoscaling_schedule.ecs_spot_backstop"
P3C_GROUP = "aws_autoscaling_group.ecs_spot"
P3C_UPDATES = set(P3C_LEGACY) | set(P3C_NEW)
P3C_BACKSTOP_UNKNOWN = {"/arn", "/id", "/start_time", "/end_time"}
P3C_BACKSTOP_COMPUTED = ("arn", "id", "start_time", "end_time")
# Asia/Tokyo hours in which the service may be opening, open or closing (day-open 07:15 to day-close 22:00).
P3C_SERVICE_HOURS = range(7, 22)
# P3-c1: the first definition update on the P3-c state (Issue #138). origin_guard retries an association refused only
# because the EIP still names the interrupted Spot's deleted interface, and hands an On-Demand that is running and
# proven while the EIP is unheld to od_standby, which adopts it. The two definitions change by exactly these states
# and branches; every other state, the other three machines and every other resource stay as stored.
P3C1_GUARD = 'aws_sfn_state_machine.runtime["origin_guard"]'
P3C1_STANDBY = 'aws_sfn_state_machine.runtime["od_standby"]'
P3C1_ADDED = {P3C1_GUARD: {"ClassifyAssociateError", "ReadAdoptReady", "AdoptChoice", "BootstrapAdopt", "FenceRequestAdopt", "RequestAdopt"},
              P3C1_STANDBY: {"AdoptGate", "ReadAdoptReady", "AdoptChoice", "AdoptDeclined", "AdoptPath", "AdoptMode"}}
P3C1_CHANGED = {P3C1_GUARD: {"Associate", "Dispatch", "Reconcile", "OrphanRecheck"}, P3C1_STANDBY: {"PathChoice", "Supervision"}}
# The one branch each changed Choice gains, by its Next.
P3C1_BRANCHES = {P3C1_GUARD: {"Dispatch": "FenceRequestAdopt", "Reconcile": "ReadAdoptReady"},
                 P3C1_STANDBY: {"PathChoice": "AdoptMode", "Supervision": "AdoptGate"}}
# Associate keeps its three named retries and its fail-closed catch-all. Step Functions names every EC2 error code
# Ec2.Ec2Exception here, so the one new catch passes its Error and Cause to a classifier that retries only the
# reviewed stale-interface refusal of a Spot that is going or gone, and fails everything else.
P3C1_RETRIED = ["Ec2.InvalidNetworkInterfaceID.NotFoundException", "Ec2.RequestLimitExceededException", "Ec2.ThrottlingException"]
P3C1_EC2_ERROR = "Ec2.Ec2Exception"
P3C1_CLASSIFIER = "ClassifyAssociateError"
P3C1_STALE_CAUSE = (r"/^The networkInterface ID 'eni-[0-9a-f]{8,17}' does not exist \(Service: Ec2, Status Code: 400, Request ID: "
                    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\)( \(SDK Attempt Count: [0-9]+\))?$/")
P3C1_CLASSIFIED = ("$associateError = 'Ec2.Ec2Exception'", "$contains($associateCause, " + P3C1_STALE_CAUSE + ")",
                   "$count($addresses) = 1 and $addresses[0].NetworkInterfaceId = $eni",
                   "$not($eni in $instances[InstanceId=$target].NetworkInterfaces.NetworkInterfaceId) and $holder != $target",
                   "($holder = '' or $instances[InstanceId=$holder][0].State.Name in ['shutting-down','terminated'])")
# An orphaned failover-prep is judged from the later of the recorded start and an adoption, no longer the start alone.
P3C1_ORPHAN = {"Reconcile": "$tickDay", "OrphanRecheck": "$orphanDay"}
P3C1_SINCE_BEFORE = "$millis()>=$number({day}.odStartedAt.N)+"
P3C1_SINCE_AFTER = "$millis()>=$max([$number({day}.odStartedAt.N), $exists({day}.adoptedAt.N) ? $number({day}.adoptedAt.N) : 0])+"
# The only calls the new states make, each with the bounded retry every such call has (None: no retry): control-table
# reads and transactions and the child start. No EC2, SSM, Auto Scaling or RDS call arrives through them.
P3C1_APIS = {"arn:aws:states:::dynamodb:getItem": [{"ErrorEquals": ["States.TaskFailed"], "IntervalSeconds": 2, "MaxAttempts": 2, "BackoffRate": 2}],
             "arn:aws:states:::aws-sdk:dynamodb:transactWriteItems": [{"ErrorEquals": ["DynamoDb.TransactionCanceledException"], "IntervalSeconds": 1, "MaxAttempts": 2,
                                                                       "BackoffRate": 2, "JitterStrategy": "FULL"}],
             "arn:aws:states:::aws-sdk:sfn:startExecution": None}
# The desired image SHA is rewritten outside Terraform (day-open, every failover). The only runtime drift p3c1 accepts
# beyond the allow-list is that parameter written again with the same SHA: its version up, nothing else. The
# last-known-good parameter may not drift. The SHA must match the last-known-good one and the task definition running.
P3C1_DESIRED = "aws_ssm_parameter.deploy_desired_image_sha"
P3C1_LAST_GOOD = "aws_ssm_parameter.deploy_last_known_good_image_sha"
P3C1_TASK = "aws_ecs_task_definition.api"
# The desired parameter as read back from AWS right before the plan: <40-hex SHA>@<version>.
P3C1_READ_BACK = re.compile(r"([0-9a-f]{40})@([1-9][0-9]{0,9})")
# P3-c2 (#152) changes od_standby alone, on the definition P3-c1 applied: a holder refresh whose failure record is
# cancelled only because the holder-loss failover already moved the mode ends refresh-superseded. It adds these states
# and the first catch of RecordHealthFailure, and nothing else.
P3C2_STANDBY = P3C1_STANDBY
P3C2_READS = {"ReadSupersedeMode": "arn:aws:states:::dynamodb:getItem", "ReadSupersedeMaintenance": "arn:aws:states:::dynamodb:getItem",
              "ReadSupersedeRecord": "arn:aws:states:::dynamodb:getItem", "ReadSupersedeAddress": "arn:aws:states:::aws-sdk:ec2:describeAddresses",
              "ReadSupersedeLease": "arn:aws:states:::dynamodb:getItem"}
P3C2_READ_RETRY = [{"ErrorEquals": ["States.TaskFailed"], "IntervalSeconds": 2, "MaxAttempts": 2, "BackoffRate": 2}]
P3C2_RECORD = "RecordHealthFailure"
P3C2_CLASSIFIER = "ClassifyRefreshConflict"
P3C2_CHOICE = "SupersededChoice"
P3C2_RELEASE = "ReleaseRefreshSuperseded"
P3C2_END = "RefreshSuperseded"
P3C2_ADDED = frozenset(P3C2_READS) | {P3C2_CLASSIFIER, P3C2_CHOICE, P3C2_RELEASE, P3C2_END}
# The one cancellation the classifier takes: the cause observed on 2026-12-10, the mode check (the second item) alone refused.
P3C2_CLASSIFIED = ("{% $refreshError = 'DynamoDb.TransactionCanceledException' and $contains($refreshCause, /^Transaction cancelled, please refer "
                   "cancellation reasons for specific reasons \\[None, ConditionalCheckFailed, None, None\\] \\(Service: DynamoDb, Status Code: 400, "
                   "Request ID: [A-Z0-9]{52}\\)( \\(SDK Attempt Count: [0-9]+\\))?$/) %}")
# P3-c3 (#154) changes origin_guard and od_standby on the definitions P3-c2 left: the Spot launch loop breaker.
# origin_guard tells real launch failures from successes (LaunchTally and the day update of RecordLaunchDay). od_standby
# reads the record of the one healthy Spot (ReadCandidateRecord), keeps it during its readiness grace (CooldownPath),
# resumes only while a failback is possible (ResumePath), ends the cooldown 60 minutes after the last real failure
# (RecordCooldown) and clears the new counters on resume (ResetCooldown). A Spot no tick has observed yet is kept from
# its LaunchTime. Under the lease the cooldown is decided again (R1/R2): the day, hold, mode, group, instances and the
# candidate record are read again (ReadCooldownDay to ReadCooldownRecord), the same condition is evaluated on those reads
# (CooldownRecheck), and the cooldown end uses that day; when the condition no longer holds the lease is released and
# nothing is written (CooldownSuperseded). Every piece is written out here, before and after; nothing else may change.
P3C3_GUARD, P3C3_STANDBY = P3C1_GUARD, P3C1_STANDBY
P3C3_ADDED = {P3C3_GUARD: frozenset({"LaunchTally"}),
              P3C3_STANDBY: frozenset({"ReadCandidateRecord", "ReadCooldownDay", "ReadCooldownHold", "ReadCooldownMode", "ReadCooldownRecord", "CooldownRecheck",
                                       "ReleaseCooldownSuperseded", "CooldownSuperseded"})}
P3C3_CHANGED = {P3C3_GUARD: frozenset({"ReadLaunchDay", "RecordLaunchDay"}), P3C3_STANDBY: frozenset({"ReadHold", "Supervision", "RecordCooldown", "ResetCooldown", "PathChoice", "ReadCooldownInstances"})}
P3C3_DAY_KEY = {"pk": {"S": "{% $dayKey %}"}}
P3C3_TALLY = "{% ($d:=$launchDay; $now:=$millis(); $n:=function($a){$exists($a.N) ? $number($a.N) : 0}; $t:=$min([$toMillis($request.scheduledTime), $now]); $current:=$exists($d.launchWindowStart.N) and $number($d.launchWindowStart.N)>$now-3600000; $failed:=$event.\"detail-type\"='EC2 Instance Launch Unsuccessful'; $abandon:=$failed and $contains($lowercase(($exists($event.detail.StatusMessage) ? $string($event.detail.StatusMessage) : '') & ' ' & ($exists($event.detail.Cause) ? $string($event.detail.Cause) : '')),'abandon'); $since:=$failed ? $n($d.launchFailuresSince) : $max([$n($d.launchFailuresSince), $t]); $kept:=$current ? $append([], $split($d.launchFailureTimes.S, ',')[$!=''].$number($)) : []; $times:=$sort($append([], $append($kept, $failed ? [$t] : [])[$>$since])); $newest:=$count($times)>10 ? $times[[$count($times)-10..$count($times)-1]] : $times; {'window':$current ? $number($d.launchWindowStart.N) : $now, 'count':($current ? $n($d.launchCount) : 0)+1, 'abandon':($current ? $n($d.abandonCount) : 0)+($abandon ? 1 : 0), 'failureTimes':$join($append([], $newest.$string($)), ','), 'failures':$count($newest), 'since':$since, 'successes':($current ? $n($d.launchSuccesses) : 0)+($failed ? 0 : 1), 'lastFailure':$failed ? $max([$n($d.lastLaunchFailureAt), $t]) : $n($d.lastLaunchFailureAt), 'lastEvent':$max([$n($d.lastLaunchEventAt), $t])}) %}"
P3C3_LAUNCH_DAY = {"before": {"UpdateExpression": "SET launchWindowStart=:window, launchCount=:count, abandonCount=:abandon, #ttl=:ttl", "ExpressionAttributeValues": {":window": {"N": "{% $string($exists($launchDay.launchWindowStart.N) and $number($launchDay.launchWindowStart.N)>$millis()-3600000 ? $number($launchDay.launchWindowStart.N) : $millis()) %}"}, ":count": {"N": "{% $string(($exists($launchDay.launchWindowStart.N) and $number($launchDay.launchWindowStart.N)>$millis()-3600000 ? $number($launchDay.launchCount.N) : 0)+1) %}"}, ":abandon": {"N": "{% $string(($exists($launchDay.launchWindowStart.N) and $number($launchDay.launchWindowStart.N)>$millis()-3600000 and $exists($launchDay.abandonCount.N) ? $number($launchDay.abandonCount.N) : 0)+($event.\"detail-type\"='EC2 Instance Launch Unsuccessful' and $contains($lowercase(($exists($event.detail.StatusMessage) ? $string($event.detail.StatusMessage) : '') & ' ' & ($exists($event.detail.Cause) ? $string($event.detail.Cause) : '')),'abandon') ? 1 : 0)) %}"}, ":ttl": {"N": "{% $string($floor($millis()/1000)+172800) %}"}}},
                   "after": {"UpdateExpression": "SET launchWindowStart=:window, launchCount=:count, abandonCount=:abandon, launchFailures=:failures, launchFailureTimes=:failureTimes, launchFailuresSince=:since, launchSuccesses=:successes, lastLaunchFailureAt=:lastFailure, lastLaunchEventAt=:lastEvent, #ttl=:ttl", "ExpressionAttributeValues": {":window": {"N": "{% $string($launchTally.window) %}"}, ":count": {"N": "{% $string($launchTally.count) %}"}, ":abandon": {"N": "{% $string($launchTally.abandon) %}"}, ":failures": {"N": "{% $string($launchTally.failures) %}"}, ":failureTimes": {"S": "{% $launchTally.failureTimes %}"}, ":since": {"N": "{% $string($launchTally.since) %}"}, ":successes": {"N": "{% $string($launchTally.successes) %}"}, ":lastFailure": {"N": "{% $string($launchTally.lastFailure) %}"}, ":lastEvent": {"N": "{% $string($launchTally.lastEvent) %}"}, ":ttl": {"N": "{% $string($floor($millis()/1000)+172800) %}"}}}}
P3C3_CANDIDATE_KEY = "{% 'instance#' & ($count($group.Instances[LifecycleState='InService' and HealthStatus='Healthy'])=1 ? $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'][0].InstanceId : 'none') %}"
P3C3_CANDIDATE_ASSIGN = {"candidateRecord": "{% $exists($states.result.Item) ? $states.result.Item : {} %}"}
P3C3_RESUME = {"before": "{% $mode.state.S='od-active' and $exists($day.cooldownUntil.N) and $number($day.cooldownUntil.N)>0 and $number($day.cooldownUntil.N)<=$millis() and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:00' %}",
               "after": "{% $mode.state.S='od-active' and $exists($day.cooldownUntil.N) and $number($day.cooldownUntil.N)>0 and $number($day.cooldownUntil.N)<=$millis() and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:00' and ($not($exists($day.starts.N)) or $number($day.starts.N)<3) and ($not($exists($day.failbacks.N)) or $number($day.failbacks.N)<2) and ($not($exists($day.failbackBanUntil.N)) or $number($day.failbackBanUntil.N)<=$millis()) %}"}
# The reviewed cooldown condition names the Spot instance profile as FailbackIdentity does (P3C3_PROFILE).
P3C3_COOLDOWN = {"before": "{% $mode.state.S='od-active' and $number($day.launchWindowStart.N)>$millis()-3600000 and ($number($day.launchCount.N)>=3 or $number($day.abandonCount.N)>=2) %}",
                 "after": "{% $mode.state.S='od-active' and $exists($day.launchWindowStart.N) and $number($day.launchWindowStart.N)>$millis()-3600000 and (($exists($day.launchFailures.N) and $number($day.launchFailures.N)>=3) or ($exists($day.abandonCount.N) and $number($day.abandonCount.N)>=2) or ($exists($day.launchSuccesses.N) and $number($day.launchSuccesses.N)>=3)) and $not(($c:=$group.Instances[LifecycleState='InService' and HealthStatus='Healthy']; $i:=$instances[InstanceId=$c[0].InstanceId][0]; $since:=$exists($candidateRecord.firstInServiceAt.N) ? $number($candidateRecord.firstInServiceAt.N) : $toMillis($i.LaunchTime); $count($c)=1 and $i.State.Name='running' and $i.InstanceLifecycle='spot' and $i.IamInstanceProfile.Arn='${spot_instance_profile_arn}' and ($candidateRecord.pk.S='instance#'&$c[0].InstanceId or $not($exists($candidateRecord.pk))) and $exists($since) and $millis()-$since<3000000 and $not($exists($candidateRecord.interruptionAt)) and $not($exists($candidateRecord.terminatingAt)) and ($not($exists($candidateRecord.rebalanceAt.N)) or $millis()-$number($candidateRecord.rebalanceAt.N)>1800000) and $hold=false and ($not($exists($day.starts.N)) or $number($day.starts.N)<3) and ($not($exists($day.failbacks.N)) or $number($day.failbacks.N)<2) and ($not($exists($day.failbackBanUntil.N)) or $number($day.failbackBanUntil.N)<=$millis()) and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:00' and $exists($day.odDeadline.N) and $number($day.odDeadline.N)>$millis())) %}"}
P3C3_PROFILE = "${spot_instance_profile_arn}"
# The reads taken under the lease, named as the reviewed conditions name the reads before it.
P3C3_FRESH = {"mode": "coolMode", "day": "coolDay", "hold": "coolHold", "group": "coolGroup", "instances": "coolInstances", "candidateRecord": "coolRecord"}
P3C3_ITEM = "{% $exists($states.result.Item) ? $states.result.Item : {} %}"
# (state, key, variable, value, next): the control table reads under the lease. The group and instance reads between
# ReadCooldownMode and ReadCooldownRecord are those P3-c2 left (ReadCooldownGroup, ReadCooldownInstances).
P3C3_LEASE_READS = (("ReadCooldownDay", "{% $dayKey %}", "coolDay", P3C3_ITEM, "ReadCooldownHold"),
                    ("ReadCooldownHold", "standby-hold", "coolHold", "{% $exists($states.result.Item.pk) %}", "ReadCooldownMode"),
                    ("ReadCooldownMode", "mode", "coolMode", P3C3_ITEM, "ReadCooldownGroup"),
                    ("ReadCooldownRecord", None, "coolRecord", P3C3_ITEM, "CooldownRecheck"))
P3C3_COOLDOWN_BRANCH = "{% $path='cooldown' %}"
P3C3_SUPERSEDED = {"Type": "Succeed", "Comment": "The cooldown condition no longer holds on the reads taken under the lease. Nothing written, lease released.",
                   "Output": {"outcome": "cooldown-superseded"}}
P3C3_UNTIL = {"before": {":until": {"N": "{% $string($millis()+3600000) %}"}},
              "after": {":until": {"N": "{% $string(($at:=(($exists($coolDay.launchFailures.N) and $number($coolDay.launchFailures.N)>=3) or ($exists($coolDay.abandonCount.N) and $number($coolDay.abandonCount.N)>=2)) ? $coolDay.lastLaunchFailureAt.N : $coolDay.lastLaunchEventAt.N; ($exists($at) and $number($at)>0 ? $number($at) : $millis())+3600000)) %}"}}}
P3C3_RESET = {"before": {"UpdateExpression": "SET cooldownUntil=:zero, launchCount=:zero, abandonCount=:zero, launchWindowStart=:now", "ExpressionAttributeValues": {":zero": {"N": "0"}, ":now": {"N": "{% $string($millis()) %}"}}},
              "after": {"UpdateExpression": "SET cooldownUntil=:zero, launchCount=:zero, abandonCount=:zero, launchWindowStart=:now, launchFailures=:zero, launchFailureTimes=:none, launchFailuresSince=:now, launchSuccesses=:zero", "ExpressionAttributeValues": {":zero": {"N": "0"}, ":none": {"S": ""}, ":now": {"N": "{% $string($millis()) %}"}}}}
# #155 Stage 1: the Spot group draws from two instance types in its one subnet. The template stops requesting Spot
# itself (a group with a MixedInstancesPolicy refuses one that does) and the group's launch_template block becomes a
# MixedInstancesPolicy on the same template, all Spot. Both update in place on the state P3-c3 left; nothing else.
# AWS provider 6.62.0 (internal/service/autoscaling/group.go) keeps the group's launch_template Optional + Computed, so
# the plan carries the refreshed reference unchanged in after and only mixed_instances_policy changes; the update sends
# LaunchTemplate only when launch_template changes, and the read after it clears launch_template when AWS returns none.
SPOTMIX_TEMPLATE, SPOTMIX_GROUP, SPOTMIX_OUTPUT = P3A2_TEMPLATE, P3A2_GROUP, P3A2_OUTPUT
# The template version the group runs today: P3-a2 made it (P3A2_VERSION + 1), and nothing has changed it since.
SPOTMIX_VERSION = 5
SPOTMIX_NAME = "ec-portfolio-demo-ecs-spot"
SPOTMIX_MARKET = [{"market_type": "spot", "spot_options": []}]
SPOTMIX_TYPES = ["t3a.medium", "t3.medium"]
SPOTMIX_DISTRIBUTION = {"on_demand_base_capacity": 0, "on_demand_percentage_above_base_capacity": 0, "spot_allocation_strategy": "price-capacity-optimized"}
SPOTMIX_POLICY = "/mixed_instances_policy/0/"
SPOTMIX_SPEC = SPOTMIX_POLICY + "launch_template/0/launch_template_specification/0/"
SPOTMIX_DIST = SPOTMIX_POLICY + "instances_distribution/0/"
# Settings the source leaves to AWS. The version is always unknown in the plan (the template's next version); each of
# the others is unknown, null (provider 6.62.0 plans the new nested block with them null, as the saved plan of
# 2026-12-15 showed), or the one value AWS gives it for this source.
SPOTMIX_UNKNOWN = SPOTMIX_SPEC + "version"
SPOTMIX_COMPUTED = {SPOTMIX_DIST + "on_demand_allocation_strategy": "prioritized", SPOTMIX_DIST + "spot_instance_pools": 0,
                    SPOTMIX_SPEC + "launch_template_name": SPOTMIX_NAME}
# Optional settings the source does not set: the plan may show them as null, "" or [].
SPOTMIX_EMPTY = (None, "", [])
# The plan is made at rest, after day-close. The state P3-c3 left recorded the daytime posture, so the refresh sees the
# night value of the two capacities the runtime owns: each may drift once, in that one field, from 1 to 0, and nothing
# else. This mode alone takes them; the shared allow-list and every other mode are unchanged.
SPOTMIX_SERVICE = "aws_ecs_service.api"
SPOTMIX_NIGHT = {SPOTMIX_GROUP: "desired_capacity", SPOTMIX_SERVICE: "desired_count"}
# #177: a new Spot runtime bundle (configure-origin.sh with the origin Nginx limits). Terraform rebuilds the archive the
# template's loader pins from the reviewed runtime files, so the bundle object takes the new digest and a new S3 version,
# the template a new loader and its next version, and the group that version: three updates in place on the state P3-c5
# left, nothing else. The shapes are those of the real 6C-5c-2 bundle plan (2026-10-07, Terraform 1.16.0) on the group
# #155 Stage 1 left; a first real plan that differs is a STOP, never a reason to widen this.
BUNDLE_OBJECT = "aws_s3_object.spot_runtime_bundle"
BUNDLE_TEMPLATE, BUNDLE_GROUP, BUNDLE_TEMPLATE_OUTPUT = SPOTMIX_TEMPLATE, SPOTMIX_GROUP, SPOTMIX_OUTPUT
BUNDLE_VERSION_OUTPUT, BUNDLE_DIGEST_OUTPUT = "spot_runtime_bundle_version_id", "spot_runtime_bundle_sha256"
BUNDLE_OUTPUTS = frozenset({BUNDLE_TEMPLATE_OUTPUT, BUNDLE_VERSION_OUTPUT, BUNDLE_DIGEST_OUTPUT})
# The template version the group runs once #155 Stage 1 is applied: its apply made the one after SPOTMIX_VERSION.
BUNDLE_TEMPLATE_VERSION = SPOTMIX_VERSION + 1
BUNDLE_FIXED = {"key": "runtime/spot-runtime.tar.gz", "source": "./.terraform/ec-portfolio/spot-runtime.tar.gz", "content_type": "application/gzip"}
# The lines of the loader (templates/ecs-spot-user-data.sh.tftpl) that pin the bundle object it fetches.
BUNDLE_PINS = {"bucket": "readonly RUNTIME_BUCKET=", "key": "readonly RUNTIME_OBJECT_KEY=",
               "version_id": "readonly RUNTIME_OBJECT_VERSION_ID=", "source_hash": "readonly RUNTIME_ARCHIVE_SHA256="}
BUNDLE_SPEC = {"launch_template_id", "launch_template_name", "version"}
# The measurement stack (ecs_measurement.tf) runs the production loader against its own cluster, group and hook, so its
# template pins the same bundle object. With the stack on, the bundle also moves that template (a new loader, its next
# version) and its group (a plain launch template reference, no MixedInstancesPolicy) to that version: 0 / 5 / 0, as the
# first real #177 saved plan (2026-12-21) showed. The switch is the literal local of the reviewed source, and the state
# must agree with it. Off, the shared root contract (EXISTING_ADDRESSES) still refuses the state before this mode reads
# it: turning the stack off is its own reviewed change.
BUNDLE_MEASURE_FILE, BUNDLE_MEASURE_SWITCH = "ecs_measurement.tf", "measurement_stack_enabled"
BUNDLE_MEASURE_TEMPLATE = "aws_launch_template.ecs_spot_measurement[0]"
BUNDLE_MEASURE_GROUP = "aws_autoscaling_group.ecs_spot_measurement[0]"
BUNDLE_MEASURED = frozenset({BUNDLE_MEASURE_TEMPLATE, BUNDLE_MEASURE_GROUP})
BUNDLE_MEASURE_NAME = "ec-portfolio-demo-ecs-spot-measure"
# The measurement template's one version so far, and the group's min / desired / max between measurement runs.
BUNDLE_MEASURE_VERSION = 1
BUNDLE_MEASURE_SIZES = (0, 0, 1)
# The template settings that are the measurement stack's own; every other one (AMI, instance type, network interface,
# metadata options, credits, root volume) is the production template's.
BUNDLE_MEASURE_OWN = frozenset({"arn", "description", "iam_instance_profile", "id", "instance_market_options", "latest_version", "name",
                                "tag_specifications", "tags", "tags_all", "user_data"})
# The loader lines the measurement stack points at its own cluster, group and hook; every other line, the bundle pins
# and the empty Elastic IP allocation included, is the production loader's.
BUNDLE_MEASURE_LINES = {"readonly ECS_CLUSTER_NAME_VALUE=": "ec-portfolio-demo-measure", "readonly AUTOSCALING_GROUP_NAME=": BUNDLE_MEASURE_NAME,
                        "readonly LIFECYCLE_HOOK_NAME=": BUNDLE_MEASURE_NAME + "-launching"}

# Cognito (Issue #120): the seven creates of the reviewed cognito.tf and its four outputs, on the converged runtime
# state. The Apply role can create them only inside the reviewed create window of the Access root, so this mode is the
# gate of that one saved plan. The contract below is every value the plan knows for each create, exactly, so a setting
# added, changed or left out fails. It is what AWS provider 6.62.0 plans for the reviewed source
# (fixtures/provider662-cognito-create.json, an offline scratch plan of it).
COGNITO_POOL = "aws_cognito_user_pool.demo"
COGNITO_DOMAIN = "aws_cognito_user_pool_domain.demo"
COGNITO_CLIENT = "aws_cognito_user_pool_client.app"
COGNITO_BRANDING = "aws_cognito_managed_login_branding.app"
COGNITO_GROUP = "aws_cognito_user_group.admin"
# Per client: the frontend's custom domain and the token lifetimes in minutes (access, ID, refresh).
COGNITO_CLIENTS = {"store": ("demo.yoonec.dev", 60, 60, 480), "admin": ("admin.yoonec.dev", 30, 30, 60)}
COGNITO_CREATES = (COGNITO_POOL, COGNITO_DOMAIN, COGNITO_GROUP) + tuple(
    base + '["' + key + '"]' for base in (COGNITO_CLIENT, COGNITO_BRANDING) for key in COGNITO_CLIENTS)
COGNITO_NAME = "ec-portfolio-demo"
COGNITO_REGION = "ap-northeast-1"
# Unknown in the plan, whole attributes only. First what AWS assigns, or the source leaves to the provider (computed,
# not configured); the apply's read-back shows their values.
COGNITO_COMPUTED = {
    COGNITO_POOL: ("arn", "creation_date", "custom_domain", "domain", "email_verification_message", "email_verification_subject", "endpoint",
                   "estimated_number_of_users", "id", "last_modified_date", "sms_configuration", "sms_verification_message", "verification_message_template"),
    COGNITO_DOMAIN: ("aws_account_id", "cloudfront_distribution", "cloudfront_distribution_arn", "cloudfront_distribution_zone_id", "id", "s3_bucket", "version"),
    COGNITO_CLIENT: ("auth_session_validity", "client_secret", "default_redirect_uri", "enable_propagate_additional_user_context_data", "id"),
    COGNITO_BRANDING: ("managed_login_branding_id", "settings_all"),
    COGNITO_GROUP: ("id",),
}
# Then the references to the new pool and client, unknown until they exist: exactly these references in the configuration.
COGNITO_POOL_ID = {"user_pool_id": ["aws_cognito_user_pool.demo.id"]}
COGNITO_REFERENCES = {COGNITO_POOL: {}, COGNITO_DOMAIN: COGNITO_POOL_ID, COGNITO_CLIENT: COGNITO_POOL_ID,
                      COGNITO_BRANDING: {**COGNITO_POOL_ID, "client_id": ["each.value.id"]}, COGNITO_GROUP: COGNITO_POOL_ID}
COGNITO_FOR_EACH = {COGNITO_CLIENT: ["local.cognito_app_clients"], COGNITO_BRANDING: ["aws_cognito_user_pool_client.app"]}
COGNITO_LOGIN_URL = "https://" + COGNITO_NAME + ".auth." + COGNITO_REGION + ".amazoncognito.com"
# The four new outputs as the plan shows them, none sensitive: the pool ID, issuer and client IDs are unknown until the
# pool and the clients exist, and each comes from exactly these references.
COGNITO_OUTPUTS = {
    "cognito_app_client_ids": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {"admin": True, "store": True},
                               "before_sensitive": False, "after_sensitive": False},
    "cognito_issuer": {"actions": ["create"], "before": None, "after_unknown": True, "before_sensitive": False, "after_sensitive": False},
    "cognito_managed_login_url": {"actions": ["create"], "before": None, "after": COGNITO_LOGIN_URL, "after_unknown": False,
                                  "before_sensitive": False, "after_sensitive": False},
    "cognito_user_pool_id": {"actions": ["create"], "before": None, "after_unknown": True, "before_sensitive": False, "after_sensitive": False},
}
COGNITO_PLANNED_OUTPUTS = {"cognito_app_client_ids": {"sensitive": False}, "cognito_issuer": {"sensitive": False},
                           "cognito_managed_login_url": {"sensitive": False, "type": "string", "value": COGNITO_LOGIN_URL},
                           "cognito_user_pool_id": {"sensitive": False}}
# The one of the four whose value does not wait for AWS: the refresh of the plan already stores it in the prior state.
COGNITO_KNOWN_OUTPUT = "cognito_managed_login_url"
COGNITO_OUTPUT_REFERENCES = {"cognito_app_client_ids": ["aws_cognito_user_pool_client.app"], "cognito_issuer": ["aws_cognito_user_pool.demo.endpoint"],
                             "cognito_managed_login_url": ["aws_cognito_user_pool_domain.demo.domain", "local.aws_region"],
                             "cognito_user_pool_id": ["aws_cognito_user_pool.demo.id"]}
# Releases without Terraform (api_release.tf): the apply that hands the API image to the api-release workflow.
RELEASE_GUARD = P3C1_GUARD
RELEASE_RULE = "aws_cloudwatch_event_rule.runtime_orchestration_failed"
RELEASE_SERVICE = "aws_ecs_service.api"
RELEASE_MACHINE = "aws_sfn_state_machine.api_release"
RELEASE_TEMPLATE = "aws_ecs_task_definition.api_template"
RELEASE_FAMILY, RELEASE_TAG = "ec-portfolio-demo-api-template", "set-by-api-release"
RELEASE_CREATES = frozenset(exporter.RELEASE_RESOURCES[exporter.RELEASE_FILE]) | {RELEASE_TEMPLATE}
RELEASE_GUARD_ADDED = frozenset({"ReadBusyLease", "BusyLeaseChoice", "ReleaseInProgress"})
RELEASE_BUSY = {"Condition": "{% $dispatch='refresh' %}", "Next": "ReadBusyLease"}
# What AWS provider 6.62.0 plans for these creates (an offline plan of the reviewed source, 2026-12-24): unknown because
# AWS assigns it or the source leaves it to the provider, unknown because the role is created with it, and the defaults.
RELEASE_COMPUTED = {
    "aws_iam_role": ("arn", "create_date", "id", "inline_policy", "managed_policy_arns", "name_prefix", "unique_id"),
    "aws_iam_role_policy": ("id", "name_prefix"),
    "aws_sfn_state_machine": ("arn", "creation_date", "description", "encryption_configuration", "id", "logging_configuration", "name_prefix", "revision_id",
                              "state_machine_version_arn", "status", "tracing_configuration", "version_description")}
RELEASE_REFERENCES = {"aws_iam_role_policy.runtime_api_release": ("role",), "aws_iam_role_policy.github_api_publish": ("role",), RELEASE_MACHINE: ("role_arn",)}
RELEASE_DEFAULTS = {
    "aws_iam_role": {"force_detach_policies": False, "max_session_duration": 3600, "path": "/", "permissions_boundary": None},
    "aws_iam_role_policy": {},
    "aws_sfn_state_machine": {"publish": False, "region": "ap-northeast-1", "timeouts": None}}
USAGE = ("usage: cold-standby-plan-gate.sh p3a <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3a2 <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3a3 <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3a4 <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3a5 <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3a6 <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3c0 <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3a7 <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3a8 <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3c <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3r <saved.tfplan> <plan.json> <approved-account-sha256>\n"
         "       cold-standby-plan-gate.sh p3c1 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh p3c2 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh p3c3 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh spot-mixed <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh p3c4 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh p3c5 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh spot-bundle <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh p3c6 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh p3c7 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh p3c9 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh p3c8 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh spot-alerts <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh release-workflow <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh origin-bundle <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh origin-bundle-rollback <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh cognito <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh definitions <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh documents <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh api-release <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version> <pending-migration-image-sha>@<pending-version>\n"
         "       cold-standby-plan-gate.sh api-converged <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version> <pending-migration-image-sha|none>@<pending-version>\n"
         "       cold-standby-plan-gate.sh api-rollback <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version> <pending-migration-image-sha>@<pending-version>\n"
         "       cold-standby-plan-gate.sh api-settle <saved-refresh-only.tfplan> <plan.json> <approved-account-sha256> <previous-image-sha> <desired-image-sha>@<desired-version> <last-known-good-image-sha>@<last-known-good-version> none@<pending-version>\n"
         "       cold-standby-plan-gate.sh api-storage <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh api-storage-settle <saved-refresh-only.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>\n"
         "       cold-standby-plan-gate.sh api-switch <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version> cart-store=valkey|dynamodb, receipt-storage=none|s3 or cognito=off|on|legacy-admin-off|legacy-signup-off\n"
         "       cold-standby-plan-gate.sh verify <saved.tfplan> <saved-plan-sha256> <source-commit>\n"
         "Every mode but verify also takes --runtime-posture day|rest right after the mode: the posture the plan was made in.\n"
         "It accepts the drift of the Spot group's desired_capacity and the API service's desired_count toward it (day 0 -> 1,\n"
         "rest 1 -> 0) and nothing else; without it, every mode judges exactly as before.")


class Rejected(Exception):
    pass


def check(value, code):
    if not value:
        raise Rejected(code)


def strict_json(text):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            check(key not in result, "PG0 duplicate JSON key")
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=unique)


def load(path):
    return strict_json(Path(path).read_text())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def resources(module):
    check(isinstance(module, dict), "PG0 missing module")
    result = list(module.get("resources", []))
    for child in module.get("child_modules", []):
        result += resources(child)
    return result


def indexed(items, code):
    result = {}
    for item in items:
        check(isinstance(item, dict) and isinstance(item.get("address"), str), code)
        check(item["address"] not in result, code + " duplicate address")
        result[item["address"]] = item
    return result


def context_from_plan(plan, approved_account_sha):
    prior = indexed(resources(plan["prior_state"]["values"]["root_module"]), "PG0 prior resources")
    scheduler = prior.get("aws_iam_role.scheduler", {}).get("values", {}).get("arn", "")
    match = re.fullmatch(r"arn:aws:iam::([0-9]{12}):role/ec-portfolio-demo-scheduler", scheduler)
    check(match, "PG0 account/scheduler identity")
    account = match[1]
    # The reviewer passes the SHA-256 of the 12-digit Demo account, so the
    # account ID itself never has to be written into the repository.
    check(re.fullmatch(r"[0-9a-f]{64}", approved_account_sha or "") and hashlib.sha256(account.encode()).hexdigest() == approved_account_sha, "PG0 unapproved account")
    prior_caller = prior.get("data.aws_caller_identity.current", {})
    check(prior_caller.get("mode") == "data" and prior_caller.get("values", {}).get("account_id") == account,
          "PG0 refreshed caller account mismatch")
    planned = indexed(resources(plan.get("planned_values", {}).get("root_module", {})), "PG0 planned identity")
    caller = planned.get("data.aws_caller_identity.current", {})
    check(not caller or (caller.get("mode") == "data" and caller.get("values", {}).get("account_id") == account), "PG0 planned caller account mismatch")
    configuration = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "PG0 identity configuration")
    check(configuration.get("data.aws_caller_identity.current", {}).get("provider_config_key") == "aws",
          "PG0 caller provider binding")
    provider_identity_config(plan, configuration)
    context = {"data": {"aws_partition": {"current": {"partition": "aws"}}, "aws_caller_identity": {"current": {"account_id": account}}}}
    needed = exporter.fixture_context(account)
    for resource_type, names in needed.items():
        if resource_type == "data":
            continue
        for name, attrs in names.items():
            address = resource_type + "." + name
            value = prior.get(address, {}).get("values", {})
            check(all(key in value and isinstance(value[key], str) and value[key] for key in attrs), "PG0 context missing " + address)
            context.setdefault(resource_type, {})[name] = {key: value[key] for key in attrs}
    c = context
    instance = c["aws_instance"]["demo"]
    check(re.fullmatch(r"i-[0-9a-f]{17}", instance["id"]) and instance["arn"] == "arn:aws:ec2:ap-northeast-1:" + account + ":instance/" + instance["id"], "PG0 instance context")
    check(re.fullmatch(r"eni-[0-9a-f]{17}", instance["primary_network_interface_id"]), "PG0 ENI context")
    check(re.fullmatch(r"eipalloc-[0-9a-f]{17}", c["aws_eip"]["ec2_origin"]["allocation_id"]), "PG0 EIP context")
    # Every identity/ARN comes from prior state, with a fixed production scope.
    reference = exporter.fixture_context(account)
    for resource_type, name, attr in (("aws_ecs_cluster", "demo", "arn"), ("aws_ecs_service", "api", "name"),
                                      ("aws_ecs_service", "api", "id"), ("aws_iam_instance_profile", "ecs_spot", "arn"),
                                      ("aws_iam_instance_profile", "ec2", "arn"), ("aws_ecr_repository", "demo_api", "repository_url"),
                                      ("aws_scheduler_schedule_group", "runtime", "name"), ("aws_sns_topic", "alerts", "arn"),
                                      ("aws_ssm_parameter", "deploy_desired_image_sha", "name"), ("aws_ssm_parameter", "deploy_desired_image_sha", "arn"),
                                      ("aws_ecr_repository", "demo_api", "name"), ("aws_ecr_repository", "demo_api", "arn"),
                                      ("aws_iam_openid_connect_provider", "github_actions", "arn"), ("aws_iam_role", "ecs_task_execution", "arn"),
                                      ("aws_iam_role", "github_backend_deploy", "id")):
        check(c[resource_type][name][attr] == reference[resource_type][name][attr], "PG0 scope " + resource_type + "." + name)
    db = c["aws_db_instance"]["demo"]
    check(db["identifier"] == "ec-portfolio-demo-mariadb" and db["arn"] == "arn:aws:rds:ap-northeast-1:" + account + ":db:" + db["identifier"], "PG0 database scope")
    asg = c["aws_autoscaling_group"]["ecs_spot"]
    check(asg["name"] == "ec-portfolio-demo-ecs-spot" and re.fullmatch(r"arn:aws:autoscaling:ap-northeast-1:" + account + r":autoScalingGroup:[0-9a-f-]{36}:autoScalingGroupName/ec-portfolio-demo-ecs-spot", asg["arn"]), "PG0 ASG scope")
    check(re.fullmatch(r"d[a-z0-9]{1,62}\.cloudfront\.net", c["aws_cloudfront_distribution"]["api"]["domain_name"]), "PG0 CloudFront context")
    return context


def provider_identity_config(plan, configuration):
    providers = plan.get("configuration", {}).get("provider_config", {})
    aws = providers.get("aws", {})
    check(aws.get("full_name") == AWS_PROVIDER and
          set(aws.get("expressions", {})) == {"region", "default_tags"} and
          aws["expressions"]["region"] == {"references": ["local.aws_region"]} and
          not any(key.startswith("aws.") and key != US_EAST_1_PROVIDER_KEY for key in providers), "PG0 provider credential override")
    aliased = US_EAST_1_PROVIDER_KEY in providers
    us_east_1 = providers.get(US_EAST_1_PROVIDER_KEY)
    # Every setting is compared, so a credential, role, endpoint or region
    # setting fails here. The version constraint is the root's one
    # required_providers entry, which both configurations share.
    check(not aliased or (isinstance(us_east_1, dict) and
                          {key: value for key, value in us_east_1.items() if key != "version_constraint"} == US_EAST_1_PROVIDER and
                          us_east_1.get("version_constraint") == aws.get("version_constraint")), "PG0 us-east-1 provider config")
    # Bound per resource block: every instance of a for_each block uses the
    # block's provider, and resource_changes do not name the alias at all.
    bound = {address for address, resource in configuration.items() if resource.get("provider_config_key") == US_EAST_1_PROVIDER_KEY}
    if aliased:
        check(bound == US_EAST_1_RESOURCES, "PG0 us-east-1 provider scope")
    else:
        check(not bound and not US_EAST_1_RESOURCES & set(configuration), "PG0 us-east-1 provider scope")


def stamp(text):
    check(isinstance(text, str) and text.endswith("Z"), "PG4 plan time")
    return datetime.datetime.fromisoformat(text[:-1] + "+00:00").timestamp()


def config_check(specification, actual, expected, label):
    if isinstance(specification, list):
        check(isinstance(actual, list) and len(actual) == len(specification), "PG5 configuration block " + label)
        for i, child in enumerate(specification):
            config_check(child, actual[i], expected[i], label + "/" + str(i))
    elif isinstance(specification, dict) and set(specification) == {"refs"}:
        check(isinstance(actual, dict), "PG5 configuration expression " + label)
        wanted = specification["refs"]
        if wanted:
            check(set(actual) == {"references"} and exporter.canonical_refs(actual["references"]) == wanted, "PG5 configuration references " + label)
        else:
            check(set(actual) == {"constant_value"} and actual["constant_value"] == expected, "PG5 configuration constant " + label)
    else:
        check(isinstance(actual, dict) and set(actual) == set(specification), "PG5 configuration attributes " + label)
        for key in specification:
            config_check(specification[key], actual[key], expected[key], label + "/" + key)


def values_check(expected, actual, unknown, specification, label):
    if unknown is True:
        allowed = label.endswith(("/arn", "/role_arn", "/role")) and isinstance(specification, dict) and "refs" in specification and any(re.match(r"aws_(?:iam_role|sfn_state_machine)\.runtime", ref) for ref in specification["refs"])
        check(allowed and actual is None, "PG5 unverifiable unknown " + label)
        return
    if isinstance(specification, dict) and set(specification) == {"refs"} and isinstance(expected, (dict, list)):
        check(not unknown and actual == expected, "PG5 reviewed source collection " + label)
        return
    if isinstance(expected, dict):
        check(isinstance(actual, dict), "PG5 value object " + label)
        for key, value in expected.items():
            values_check(value, actual.get(key), (unknown or {}).get(key, False), specification[key], label + "/" + key)
    elif isinstance(expected, list):
        check(isinstance(actual, list) and len(actual) == len(expected), "PG5 value list " + label)
        for i, value in enumerate(expected):
            values_check(value, actual[i], unknown[i] if isinstance(unknown, list) and i < len(unknown) else False,
                         specification[i] if isinstance(specification, list) else specification, label + "/" + str(i))
    else:
        check(not unknown, "PG5 unknown configured value " + label)
        if label.endswith(("/policy", "/assume_role_policy", "/definition", "/event_pattern", "/input")):
            try:
                check(isinstance(actual, str) and strict_json(actual) == strict_json(expected), "PG5 reviewed JSON content " + label)
            except (ValueError, TypeError):
                raise Rejected("PG5 invalid JSON content " + label)
        else:
            check(actual == expected, "PG5 reviewed source value " + label)


def normalize_unknown(value, unknown):
    # HashiCorp JSON values representation may omit unknown leaves or encode
    # them as null. Only leaves explicitly marked unknown may be normalized.
    if unknown is True:
        check(value is None, "PG2 unknown leaf has concrete value")
        return "P3A_UNKNOWN_LEAF"
    if isinstance(value, dict):
        unknown = unknown if isinstance(unknown, dict) else {}
        return {key: normalize_unknown(value.get(key), unknown.get(key, False)) for key in set(value) | {k for k, v in unknown.items() if v}}
    if isinstance(value, list):
        return [normalize_unknown(v, unknown[i] if isinstance(unknown, list) and i < len(unknown) else False) for i, v in enumerate(value)]
    return value


def changed_leaves(before, after, path=""):
    if isinstance(before, dict) and isinstance(after, dict):
        check(set(before) == set(after), "PG4 drift object keys")
        return [item for key in sorted(before) for item in changed_leaves(before[key], after[key], path + "/" + key)]
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        return [item for i, (a, b) in enumerate(zip(before, after)) for item in changed_leaves(a, b, path + "/" + str(i))]
    return [] if type(before) is type(after) and before == after else [(path, before, after)]


def computed_unknown(base_address, change, configuration_resource, key):
    """True when `key` of a new resource is planned unknown as a provider-computed
    setting the reviewed source leaves unset: the exact address and attribute
    are listed, the whole attribute is unknown, it has no planned value, and the
    configuration does not set it. Any other unknown of a checked attribute is
    rejected; False when it is not unknown at all."""
    unknown = change.get("after_unknown", {}).get(key, False)
    if not unknown:
        return False
    label = base_address + "/" + key
    check(key in COMPUTED_UNKNOWN.get(base_address, ()), "PG5 unexpected unknown " + label)
    check(unknown is True, "PG5 partially unknown computed setting " + label)
    check(change.get("after", {}).get(key) in (None, []), "PG5 computed setting with a planned value " + label)
    check(key not in (configuration_resource.get("expressions") or {}), "PG5 computed setting configured " + label)
    return True


def drift_check(plan, first_refresh=None):
    first_refresh = first_refresh or {}
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "PG4 prior")
    changes = indexed(plan.get("resource_changes", []), "PG4 changes")
    drifts = indexed(plan.get("resource_drift", []), "PG4 duplicate drift")
    rules = {**ADDRESSES["MEASUREMENT_DRIFT_RULES"], **ADDRESSES["DATABASE_DRIFT_RULES"], **ADDRESSES["COGNITO_DRIFT_RULES"], **ADDRESSES["CUTOVER_DRIFT_RULES"], **first_refresh}
    for address, drift in drifts.items():
        check(address in first_refresh or (address in DRIFT and address not in NEW), "PG4 unexpected drift")
        change = drift.get("change", {})
        check(change.get("actions") == ["update"] and not change.get("after_unknown") and
              not change.get("importing") and not drift.get("previous_address"), "PG4 drift action/unknown")
        before, after = change.get("before"), change.get("after")
        check(isinstance(before, dict) and isinstance(after, dict), "PG4 drift shape")
        check(prior.get(address, {}).get("values") == after and
              changes.get(address, {}).get("change", {}).get("actions") == ["no-op"] and
              changes[address]["change"].get("before") == changes[address]["change"].get("after") == after,
              "PG4 drift refreshed no-op binding")
        leaves = changed_leaves(before, after)
        check(bool(leaves), "PG4 empty drift")
        changed = {key for key in set(before) | set(after) if before.get(key) != after.get(key)}
        allowed = first_refresh[address]["fields"] if address in first_refresh else DRIFT.get(address, ())
        check(changed <= set(allowed), "PG4 unexpected drift fields")
        rule = rules.get(address)
        if not rule:
            # Preserve the existing OD/EIP field boundary. New resources
            # and every unlisted field remain rejected, including all IAM.
            continue
        if "null_to_empty" in rule:
            check(all(path in rule["null_to_empty"] and a is None and b == [] for path, a, b in leaves), "PG4 exact null-to-empty normalization")
        elif "observed_inline_policy" in rule:
            check(changed == {"inline_policy"} and before["inline_policy"] == [] and
                  isinstance(after["inline_policy"], list) and len(after["inline_policy"]) == 1 and
                  isinstance(after["inline_policy"][0], dict), "PG4 inline observation shape")
            observation = after["inline_policy"][0]
            policy_address = rule["observed_inline_policy"]
            policy = prior.get(policy_address, {}).get("values", {})
            policy_change = changes.get(policy_address, {}).get("change", {})
            check(set(observation) == {"name", "policy"} and observation["name"] == policy.get("name") == rule["policy_name"] and
                  policy.get("role") == after.get("name") and
                  policy_change.get("actions") == ["no-op"] and policy_change.get("before") == policy_change.get("after") == policy,
                  "PG4 inline separate-policy binding")
            check(strict_json(observation["policy"]) == strict_json(policy["policy"]), "PG4 inline policy content")
            config = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "PG4 config")
            check("inline_policy" not in config.get(address.split("[")[0], {}).get("expressions", {}), "PG4 configured inline policy")
        elif "previous_inline_policies" in rule:
            # The same observation for a role with several separate policies, after an apply that changed some of them: an
            # apply stores each policy but not the role's copy of it, so the next refresh moves the copy. Now it is exactly
            # the role's policies in the refreshed state; before it was that but for the policies the last apply changed,
            # each with exactly the document it had. The caller names them: one {policy address: that document} for each
            # apply that can have been the last, None for a policy that apply created. The plan itself may change those
            # policies again, from the refreshed state.
            separate = {name: item.get("values", {}) for name, item in prior.items()
                        if name.startswith("aws_iam_role_policy.") and item.get("values", {}).get("role") == after.get("name")}
            check(changed == {"inline_policy"} and bool(separate) and
                  all(changes.get(name, {}).get("change", {}).get("before") == values for name, values in separate.items()), "PG4 role policies binding")
            stored = inline_documents([{key: values.get(key) for key in ("name", "policy")} for values in separate.values()])
            check(inline_documents(after["inline_policy"]) == stored, "PG4 role policies refreshed value")
            old = inline_documents(before["inline_policy"])
            check(any(bool(last) and set(last) <= set(separate) and
                      old == {name: document for name, document in {**stored, **{separate[name]["name"]: document for name, document in last.items()}}.items()
                              if document is not None}
                      for last in rule["previous_inline_policies"]), "PG4 role policies previous value")
            config = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "PG4 config")
            check("inline_policy" not in config.get(address, {}).get("expressions", {}), "PG4 configured role policies")
        elif "removed_inline_policy" in rule:
            old, new = before.get("inline_policy"), after.get("inline_policy")
            check(isinstance(old, list) and isinstance(new, list) and len(old) == len(new) + 1 and
                  [item for item in old if item.get("name") != rule["removed_inline_policy"]] == new, "PG4 removed inline exact policy")
            config = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "PG4 config")
            check(rule["removed_policy_address"] not in prior and rule["removed_policy_address"] not in changes and
                  rule["removed_policy_address"] not in config and "inline_policy" not in config.get(address, {}).get("expressions", {}), "PG4 removed inline separate-policy")
        elif "empty_permissions_document" in rule:
            # Any share, public or to one account, is a value here and fails.
            check(changed == {"permissions"} and before.get("permissions") is None and
                  after.get("permissions") == {} and after.get("name") == rule["empty_permissions_document"], "PG4 document permissions")
            config = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "PG4 config")
            check("permissions" not in config.get(address, {}).get("expressions", {}), "PG4 configured document permissions")
        elif "patch_upgrade" in rule:
            # AWS raises the database's patch version by itself (auto_minor_version_upgrade, #213), or an operator does
            # ahead of it. The other listed fields may drift with it or alone, as before.
            field = rule["patch_upgrade"]
            check(field not in changed or patch_raised(before[field], after[field], rule["family"]), "PG4 database patch upgrade")
        elif "attached_domain" in rule:
            # The pool learns of its domain after both exist, and counts its users and dates its last change by itself.
            check("domain" not in changed or (before["domain"] in (None, "") and after["domain"] == rule["attached_domain"]), "PG4 user pool domain")
        elif "policy_mirror" in rule:
            # A refreshed copy of a grant in the role or topic it is attached to: now the stored grant, and before it
            # exactly that grant without the statement P3-c0 added. Any other statement added, removed or changed fails.
            field, policy_address = rule["fields"][0], rule["policy_mirror"]
            policy = prior.get(policy_address, {}).get("values", {})
            policy_change = changes.get(policy_address, {}).get("change", {})
            check(changed == {field} and policy_change.get("actions") == ["no-op"] and
                  policy_change.get("before") == policy_change.get("after") == policy, "PG4 mirror separate-policy binding")
            old, new = before[field], after[field]
            if field == "inline_policy":
                check(isinstance(old, list) and isinstance(new, list) and len(old) == len(new) == 1 and
                      all(isinstance(item, dict) and set(item) == {"name", "policy"} and item["name"] == policy.get("name") for item in old + new) and
                      policy.get("role") == after.get("name"), "PG4 mirror inline binding")
                old, new = old[0]["policy"], new[0]["policy"]
            else:
                check(policy.get("arn") == after.get("arn"), "PG4 mirror topic binding")
            check(isinstance(old, str) and isinstance(new, str) and isinstance(policy.get("policy"), str), "PG4 mirror document shape")
            stored = strict_json(policy["policy"])
            check(strict_json(new) == stored, "PG4 mirror refreshed value")
            check(isinstance(stored, dict) and set(stored) == {"Version", "Statement"} and isinstance(stored["Statement"], list) and
                  [statement.get("Sid") for statement in stored["Statement"]] == [*P3C0_POLICIES[policy_address], P3C0_NEW_SID[policy_address]] and
                  strict_json(old) == {**stored, "Statement": stored["Statement"][:-1]}, "PG4 mirror previous value")
            config = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "PG4 config")
            check(field not in config.get(address, {}).get("expressions", {}), "PG4 configured mirror")
        else:
            minute, hours = backstop_times(rule)
            check(changed == {"start_time"} and all(after.get(k) == rule[k] for k in ("recurrence", "time_zone")) and
                  [after.get("min_size"), after.get("max_size"), after.get("desired_capacity")] == rule["sizes"] and
                  after.get("end_time") is None, "PG4 backstop schedule contract")
            config = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "PG4 config")
            expressions = config.get(address.split("[")[0], {}).get("expressions", {})
            check("start_time" not in expressions and "end_time" not in expressions and
                  expressions.get("recurrence") == {"constant_value": rule["recurrence"]} and
                  expressions.get("time_zone") == {"constant_value": rule["time_zone"]}, "PG4 backstop unconfigured time")
            timestamp = stamp(plan.get("timestamp"))
            old, new = stamp(before["start_time"]), stamp(after["start_time"])
            candidate = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc).replace(minute=minute, second=0, microsecond=0)
            while candidate.timestamp() <= timestamp or (candidate.hour + 9) % 24 not in hours:
                candidate += datetime.timedelta(hours=1)
            old_time = datetime.datetime.fromtimestamp(old, datetime.timezone.utc)
            check(old <= timestamp < new and new == candidate.timestamp() and old_time.minute == minute and old_time.second == 0 and
                  old_time.microsecond == 0 and (old_time.hour + 9) % 24 in hours, "PG4 backstop next occurrence")


def inline_documents(policies):
    """{name: document} of a role's inline policies, in whatever order and spacing AWS returned them."""
    check(isinstance(policies, list) and all(isinstance(item, dict) and set(item) == {"name", "policy"} and
                                             all(isinstance(value, str) for value in item.values()) for item in policies), "PG4 role policies shape")
    documents = {item["name"]: strict_json(item["policy"]) for item in policies}
    check(len(documents) == len(policies), "PG4 role policies duplicate name")
    return documents


# The PAY.JP stages (payjp.tf, #179): the two secrets that exist from the stage parameters on, the one statement of each
# role policy that names them from then on, and the two roles of those policies. The stage on is the task template's
# settings alone. payjp-plan-gate.py judges the stage steps with the same tables. Here
# they say what the last step left behind: an apply stores the policies it changes but not the copy each role keeps of
# them (inline_policy), so the next plan, of whatever change, shows the role as drifted.
PAYJP_STAGES = ["off", "parameters", "on"]
PAYJP_PARAMETERS = {
    "aws_ssm_parameter.payjp_secret_key[0]": "/ec-portfolio/demo/payjp/secret-key",
    "aws_ssm_parameter.payjp_webhook_token[0]": "/ec-portfolio/demo/payjp/webhook-token",
}
# address: Sid of the statement that names both secrets
PAYJP_POLICIES = {
    "aws_iam_role_policy.ecs_task_execution_runtime_secrets": "ReadApiRuntimeSecrets",
    "aws_iam_role_policy.ec2_runtime_deployment": "ReadDemoApplicationSecrets",
}
# The two roles, each with every separate policy the reviewed source gives it (address: name).
PAYJP_ROLES = {
    "aws_iam_role.ecs_task_execution": {
        "aws_iam_role_policy.ecs_task_execution_ecr_pull": "ecr-image-pull",
        "aws_iam_role_policy.ecs_task_execution_runtime_secrets": "runtime-secrets-read",
        "aws_iam_role_policy.ecs_task_execution_logs": "api-task-logs-write",
    },
    "aws_iam_role.ec2": {
        "aws_iam_role_policy.ec2_session_manager": "session-manager-core",
        "aws_iam_role_policy.ec2_runtime_deployment": "runtime-deployment-read",
        "aws_iam_role_policy.ec2_deployment_state": "deployment-state",
        "aws_iam_role_policy.ec2_origin_tls_backup": "origin-tls-backup",
        "aws_iam_role_policy.ec2_origin_verification": "origin-verification-read",
        "aws_iam_role_policy.ec2_acme_dns_route53": "acme-dns-route53",
        "aws_iam_role_policy.ec2_origin_runtime_bundle": "origin-runtime-bundle-read",
    },
}
# The last policy above is not PAY.JP's: mode origin-bundle (#187) creates it. The first plan after that apply shows the
# same kind of copy, without the policy before and with it now.
ORIGIN_BUNDLE_ROLE, ORIGIN_BUNDLE_POLICY = "aws_iam_role.ec2", "aws_iam_role_policy.ec2_origin_runtime_bundle"
# The three roles the release-workflow apply gives a policy (api_release.tf), the same way: every separate policy of the
# role (address: name), and the one that apply created.
RELEASE_ROLES = {
    "aws_iam_role.runtime_api_release": {"aws_iam_role_policy.runtime_api_release": "api-release"},
    "aws_iam_role.github_api_publish": {"aws_iam_role_policy.github_api_publish": "api-image-publish"},
    "aws_iam_role.github_backend_deploy": {
        "aws_iam_role_policy.github_backend_deploy": "api-image-publish",
        "aws_iam_role_policy.github_backend_deploy_runtime": "runtime-deploy-command",
        "aws_iam_role_policy.github_backend_release": "api-release",
    },
}
RELEASE_ROLE_CREATED = {"aws_iam_role.runtime_api_release": "aws_iam_role_policy.runtime_api_release",
                        "aws_iam_role.github_api_publish": "aws_iam_role_policy.github_api_publish",
                        "aws_iam_role.github_backend_deploy": "aws_iam_role_policy.github_backend_release"}
PAYJP_PARAMETER_ARN = re.compile(r"(arn:[a-z-]+:ssm:[a-z0-9-]+:[0-9]{12}:parameter)/ec-portfolio/demo/")


def payjp_list(value):
    return value if isinstance(value, list) else [value]


def payjp_statements(document, label):
    try:
        parsed = json.loads(document)
    except (TypeError, ValueError):
        raise Rejected(label + " not JSON")
    check(isinstance(parsed, dict) and isinstance(parsed.get("Statement"), list), label + " shape")
    return parsed


def payjp_provider(prior):
    """The payment provider of the task template, or None: a state without the template (before api_release.tf) or a
    template without the setting is the mock."""
    containers = json.loads((prior.get(RELEASE_TEMPLATE) or {}).get("container_definitions") or "[]")
    return next((item.get("value") for container in containers if container.get("name") == "api"
                 for item in container.get("environment") or [] if item.get("name") == "APP_PAYMENT_PROVIDER"), None)


def payjp_stage(prior):
    """The stage of the state: whether both secrets are there, and whether the template runs PAY.JP."""
    present, provider = {address for address in PAYJP_PARAMETERS if address in prior}, payjp_provider(prior)
    if not present and provider is None:
        return "off"
    if present == set(PAYJP_PARAMETERS) and provider in (None, "payjp"):
        return "parameters" if provider is None else "on"
    raise Rejected("PJ prior state")


def payjp_arns(prior):
    """{address: ARN} of the PAY.JP parameters, under the one prefix of the Demo parameters the two policies name."""
    prefixes = set()
    for address in PAYJP_POLICIES:
        for statement in payjp_statements((prior.get(address) or {}).get("policy"), "PJ policy before " + address)["Statement"]:
            matches = [PAYJP_PARAMETER_ARN.match(str(arn)) for arn in payjp_list(statement.get("Resource"))]
            prefixes |= {match[1] for match in matches if match}
    check(len(prefixes) == 1, "PJ parameter ARN prefix")
    return {address: min(prefixes) + name for address, name in PAYJP_PARAMETERS.items()}


def payjp_resources(statement, stage, arns):
    """What the statement a policy extends names at `stage`: what it names beside PAY.JP, then both secrets."""
    payjp = set(arns.values())
    return [arn for arn in payjp_list(statement.get("Resource")) if arn not in payjp] + ([] if stage == "off" else list(arns.values()))


def payjp_previous_policies(stage, prior, arns):
    """The policies the step from `stage` to the stage of the state changed, each with the document it had at `stage`."""
    changed = {}
    for address, sid in PAYJP_POLICIES.items():
        document = payjp_statements(prior[address].get("policy"), "PJ policy before " + address)
        before = {**document, "Statement": [{**statement, "Resource": payjp_resources(statement, stage, arns)}
                                            if statement.get("Sid") == sid else statement for statement in document["Statement"]]}
        if before != document:
            changed[address] = before
    return changed


def payjp_role_rules(prior, stage, arns, roles):
    """The drift_check rule of each of the moved `roles`. The last step came from a neighbour of the state's stage, and
    one such step explains every role that moved. The On-Demand role alone can also have been moved by the apply that
    created ORIGIN_BUNDLE_POLICY."""
    steps = [payjp_previous_policies(previous, prior, arns) for previous in PAYJP_STAGES
             if abs(PAYJP_STAGES.index(previous) - PAYJP_STAGES.index(stage)) == 1]
    if set(roles) == {ORIGIN_BUNDLE_ROLE}:
        steps.append({ORIGIN_BUNDLE_POLICY: None})
    return {role: {"fields": ["inline_policy"], "previous_inline_policies": [
        {address: document for address, document in step.items() if address in PAYJP_ROLES[role]} for step in steps]} for role in roles}


def role_policy_copies(plan, prior_managed, updating=frozenset()):
    """For the first plan of another change after a PAY.JP step or the origin-bundle apply (api-release, cognito,
    spot-alerts, origin-bundle, origin-bundle-rollback, api-storage, api-switch, definitions, documents; every other mode refuses the drift): the
    drift_check rules of the two roles that moved, and the entry for the result. Both are empty when neither did, and the mode then judges the plan as without
    this rule.
    A moved role has exactly the reviewed policies, by address and name, but one the plan is about to create (the mode
    judges a create itself), and the plan leaves each as it is: the
    refreshed document is the one the reviewed source renders to. drift_check then holds the role's copy to those
    documents now, and to the ones of the stage before. A policy the mode itself updates (`updating`) is judged by the
    mode, from that same refreshed document.
    The release-workflow apply leaves the same drift in three other roles (RELEASE_ROLES): their copies lack the policy
    it created."""
    reviewed = {**PAYJP_ROLES, **RELEASE_ROLES}
    roles = sorted({drift.get("address") for drift in plan.get("resource_drift", []) if isinstance(drift, dict)} & set(reviewed))
    if not roles:
        return {}, {}
    prior = {address: item.get("values") or {} for address, item in prior_managed.items()}
    changes = indexed(plan.get("resource_changes", []), "ROLECOPY changes")
    for role in roles:
        separate = {address: values for address, values in prior.items()
                    if address.startswith("aws_iam_role_policy.") and values.get("role") == prior.get(role, {}).get("name")}
        expected = {address: name for address, name in reviewed[role].items() if changes.get(address, {}).get("change", {}).get("actions") != ["create"]}
        check({address: values.get("name") for address, values in separate.items()} == expected, "ROLECOPY reviewed policies " + role)
        for address, values in separate.items():
            if address in updating:
                continue
            change = changes.get(address, {}).get("change", {})
            check(change.get("actions") == ["no-op"] and change.get("before") == change.get("after") == values and not change.get("after_unknown"),
                  "ROLECOPY policy not as reviewed " + address)
    released, extended = [role for role in roles if role in RELEASE_ROLES], [role for role in roles if role in PAYJP_ROLES]
    rules = {role: {"fields": ["inline_policy"], "previous_inline_policies": [{RELEASE_ROLE_CREATED[role]: None}]} for role in released}
    copies = {"release_roles": released} if released else {}
    if extended:
        stage = payjp_stage(prior)
        rules.update(payjp_role_rules(prior, stage, payjp_arns(prior), extended))
        copies.update(payjp_stage=stage, roles=extended)
    return rules, {"role_policy_copies": copies}


def patch_raised(old, new, family):
    """Whether both versions are a patch of `family` ("10.11": 10.11.<number>) and the new patch is the higher number."""
    patches = [re.fullmatch(re.escape(family) + r"\.(0|[1-9][0-9]*)", version) if isinstance(version, str) else None for version in (old, new)]
    return all(patches) and int(patches[0][1]) < int(patches[1][1])


def backstop_times(rule):
    """(minute, Asia/Tokyo hours) of a daily backstop recurrence 'M H * * *'; anything else is not a backstop."""
    fields = rule["recurrence"].split()
    check(len(fields) == 5 and fields[2:] == ["*", "*", "*"] and fields[0].isdigit() and rule["time_zone"] == "Asia/Tokyo"
          and re.fullmatch(r"[0-9]+(-[0-9]+)?(,[0-9]+(-[0-9]+)?)*", fields[1]), "PG4 backstop recurrence shape")
    hours = set()
    for part in fields[1].split(","):
        low, _, high = part.partition("-")
        hours |= set(range(int(low), int(high or low) + 1))
    return int(fields[0]), hours


def plan_format_check(plan):
    check(plan.get("format_version") == "1.2" and plan.get("terraform_version") == "1.16.0", "PG0 plan format/version")
    check(plan.get("complete") is True, "PG0 incomplete plan")
    check(plan.get("errored") is False, "PG0 errored plan")
    check(plan.get("applyable") is True, "PG0 non-applyable plan")


def validate(plan, rendered):
    plan_format_check(plan)
    changes = indexed(plan.get("resource_changes", []), "PG1 changes")
    managed = {address: value for address, value in changes.items() if value.get("mode") == "managed"}
    creates = {address for address, value in managed.items() if value.get("change", {}).get("actions") != ["no-op"]}
    check(creates == NEW and len(NEW) == 25, "PG1 exact 25 creates")
    for address in NEW:
        check(managed[address]["change"]["actions"] == ["create"] and managed[address]["change"].get("before") is None, "PG1 replace/delete/update")
        check(not managed[address]["change"].get("importing") and not managed[address].get("previous_address"), "PG1 import/move")
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "PG2 prior")
    prior_managed = {address: value for address, value in prior.items() if value.get("mode") == "managed"}
    check(EXISTING <= set(prior_managed), "PG2 wrong/incomplete root")
    check(set(managed) == set(prior_managed) | NEW, "PG2 all prior resources represented")
    for address, resource in prior_managed.items():
        change = managed[address]["change"]
        check(change.get("actions") == ["no-op"] and change.get("before") == change.get("after") == resource.get("values"), "PG2 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "PG2 existing unknown/moved")
    planned = indexed(resources(plan.get("planned_values", {}).get("root_module", {})), "PG2 planned")
    check({a for a, r in planned.items() if r.get("mode") == "managed"} == set(managed), "PG2 planned resource coverage")
    for address, resource in managed.items():
        unknown = resource["change"].get("after_unknown", {})
        check(normalize_unknown(planned[address].get("values"), unknown) == normalize_unknown(resource["change"].get("after"), unknown), "PG2 planned value inconsistency")
    outputs = plan.get("output_changes")
    check(isinstance(outputs, dict) and all(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown") for value in outputs.values()), "PG3 output changed")
    check(plan.get("planned_values", {}).get("outputs", {}) == plan.get("prior_state", {}).get("values", {}).get("outputs", {}), "PG3 output snapshot changed")
    drift_check(plan)
    check(set(rendered["resources"]) == NEW, "PG5 actual source resource count")
    configuration = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "PG5 configuration")
    for address, expected in rendered["resources"].items():
        base_address = address.split("[")[0]
        configuration_resource = configuration.get(base_address, {})
        config_check(rendered["expressions"][base_address], configuration_resource.get("expressions"), expected, address)
        check(configuration_resource.get("provider_config_key") == "aws" and configuration_resource.get("mode") == "managed", "PG5 configuration provider/mode")
        if "[" in address:
            for_each = "local.runtime_workflows" if base_address == "aws_sfn_state_machine.runtime" else "local.runtime_orchestration_schedules"
            check(exporter.canonical_refs(configuration_resource.get("for_each_expression", {}).get("references", [])) == [for_each] and "count_expression" not in configuration_resource, "PG5 for_each mapping")
        change = managed[address]["change"]
        values_check(expected, change.get("after"), change.get("after_unknown", {}), rendered["expressions"][base_address], address)
        actual = change["after"]
        if base_address.split(".")[0] in INERT_TYPES:
            check(actual.get("state") == "DISABLED" and expected.get("state") == "DISABLED" and
                  not change.get("after_unknown", {}).get("state"), "PG5 new schedule/rule not DISABLED")
        if base_address.startswith("aws_iam_role."):
            # AWS provider 6.62.0 schema: managed_policy_arns alone is
            # Optional+Computed. A new role without that source attribute can
            # legitimately expose an unknown observational attachment set.
            # Exact configuration matching above proves it is unconfigured.
            # Inline policies and boundaries have no such computed exemption.
            managed_policies = actual.get("managed_policy_arns")
            managed_unknown = change.get("after_unknown", {}).get("managed_policy_arns", False)
            computed_observation = managed_policies is None and managed_unknown is True
            no_managed_grant = (managed_policies is None or managed_policies == []) and (not managed_unknown or computed_observation)
            # inline_policy is Optional+Computed too; it may be unknown only as
            # computed_unknown allows, and never carry a planned policy.
            check(no_managed_grant and not any(actual.get(k) or (change.get("after_unknown", {}).get(k) and not computed_unknown(base_address, change, configuration_resource, k))
                                               for k in ("inline_policy", "permissions_boundary", "force_detach_policies")), "PG5 role extra permissions")
        if base_address == "aws_sfn_state_machine.runtime":
            logging = actual.get("logging_configuration") or []
            tracing = actual.get("tracing_configuration") or []
            logging_off = logging == [] or (isinstance(logging, list) and len(logging) == 1 and logging[0].get("level") == "OFF" and logging[0].get("include_execution_data") is False and not logging[0].get("log_destination") and set(logging[0]) <= {"level", "include_execution_data", "log_destination"})
            tracing_off = tracing == [] or (isinstance(tracing, list) and len(tracing) == 1 and tracing[0] == {"enabled": False})
            encryption = actual.get("encryption_configuration") or []
            encryption_default = encryption == [] or (isinstance(encryption, list) and len(encryption) == 1 and encryption[0].get("type") == "AWS_OWNED_KEY" and not encryption[0].get("kms_key_id") and not encryption[0].get("kms_data_key_reuse_period_seconds") and set(encryption[0]) <= {"type", "kms_key_id", "kms_data_key_reuse_period_seconds"})
            check(not actual.get("publish") and not actual.get("version_description") and logging_off and tracing_off and encryption_default and
                  not any(change.get("after_unknown", {}).get(k) and not computed_unknown(base_address, change, configuration_resource, k)
                          for k in ("publish", "version_description", "logging_configuration", "tracing_configuration", "encryption_configuration")), "PG5 SM logging/tracing/version")
        if base_address == "aws_dynamodb_table.runtime_control":
            pitr = actual.get("point_in_time_recovery") or []
            pitr_off = pitr == [] or (isinstance(pitr, list) and len(pitr) == 1 and pitr[0].get("enabled") is False and pitr[0].get("recovery_period_in_days", 35) == 35 and set(pitr[0]) <= {"enabled", "recovery_period_in_days"})
            check(pitr_off and not any(actual.get(key) or (change.get("after_unknown", {}).get(key) and not computed_unknown(base_address, change, configuration_resource, key))
                                       for key in ("stream_enabled", "replica", "global_secondary_index", "local_secondary_index")) and
                  not (change.get("after_unknown", {}).get("point_in_time_recovery") and not computed_unknown(base_address, change, configuration_resource, "point_in_time_recovery")), "PG5 table extras")
        if base_address.startswith("aws_ssm_document."):
            check(not actual.get("permissions") and not change.get("after_unknown", {}).get("permissions"), "PG5 shared SSM document")
        if base_address.startswith("aws_cloudwatch_event_target."):
            check(not actual.get("dead_letter_config") and not actual.get("retry_policy"), "PG5 target extras")
    return {"result": "PASS", "mode": "p3a", "creates": 25, "changes": 0, "destroys": 0,
            "scope": "saved-plan gate only; apply still requires separate approval"}


def unknown_leaves(unknown, path=""):
    """The paths marked unknown. Terraform also writes empty structures here for
    nested blocks, and those say nothing about any value."""
    if unknown is True:
        return {path}
    if isinstance(unknown, dict):
        items = unknown.items()
    elif isinstance(unknown, list):
        items = enumerate(unknown)
    else:
        return set()
    return {leaf for key, child in items for leaf in unknown_leaves(child, path + "/" + str(key))}


def p3a2_update(managed, prior, address, unknown):
    resource = managed[address]
    change = resource["change"]
    check(change.get("actions") == ["update"], "P3A2 update action " + address)
    check(not change.get("importing") and not resource.get("previous_address"), "P3A2 update import/move " + address)
    check(change.get("before") == prior[address].get("values"), "P3A2 update not bound to refreshed state " + address)
    check(unknown_leaves(change.get("after_unknown")) == unknown, "P3A2 update unknown " + address)
    return change["before"], change["after"]


def p3a2_changed_keys(before, after):
    return {key for key in set(before) | set(after) if before.get(key) != after.get(key)}


def p3a2_user_data(before, after, allocation):
    """The rendered loader differs in the allocation line and nowhere else, so the
    pinned bundle version, its digest, the group and the hook cannot move with it."""
    old, new = [base64.b64decode(value, validate=True).decode().split("\n") for value in (before, after)]
    check(len(old) == len(new), "P3A2 loader line count")
    changed = [pair for pair in zip(old, new) if pair[0] != pair[1]]
    check(changed == [(P3A2_ALLOCATION_LINE + '"' + allocation + '"', P3A2_ALLOCATION_LINE + '""')], "P3A2 loader change")


def validate_p3a2(plan):
    plan_format_check(plan)
    changes = indexed(plan.get("resource_changes", []), "P3A2 changes")
    managed = {address: value for address, value in changes.items() if value.get("mode") == "managed"}
    changed = {address for address, value in managed.items() if value.get("change", {}).get("actions") != ["no-op"]}
    check(changed == P3A2_CHANGED, "P3A2 exact 2 updates and 1 delete")
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "P3A2 prior")
    prior_managed = {address: value for address, value in prior.items() if value.get("mode") == "managed"}
    check(EXISTING | NEW <= set(prior_managed), "P3A2 wrong/incomplete root")
    check(set(managed) == set(prior_managed), "P3A2 all prior resources represented")
    for address, resource in prior_managed.items():
        if address in P3A2_CHANGED:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3A2 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3A2 existing unknown/moved")

    before, after = p3a2_update(managed, prior, P3A2_TEMPLATE, {"/latest_version"})
    check(p3a2_changed_keys(before, after) == {"user_data", "latest_version"}, "P3A2 template changed fields")
    check(before.get("latest_version") == P3A2_VERSION and after.get("latest_version") is None, "P3A2 template version")
    p3a2_user_data(before["user_data"], after["user_data"], prior["aws_eip.ec2_origin"]["values"]["allocation_id"])

    before, after = p3a2_update(managed, prior, P3A2_GROUP, {"/launch_template/0/version"})
    check(p3a2_changed_keys(before, after) == {"capacity_rebalance", "launch_template"}, "P3A2 group changed fields")
    check(before.get("capacity_rebalance") is True and after.get("capacity_rebalance") is False, "P3A2 capacity rebalance")
    check((after.get("min_size"), after.get("desired_capacity"), after.get("max_size")) == (0, 0, 2), "P3A2 group capacity")
    old, new = before["launch_template"], after["launch_template"]
    check(len(old) == len(new) == 1 and old[0].get("version") == str(P3A2_VERSION) and new[0].get("version") is None and
          {key: value for key, value in old[0].items() if key != "version"} == {key: value for key, value in new[0].items() if key != "version"},
          "P3A2 group template reference")

    policy = managed[P3A2_POLICY]
    change = policy["change"]
    check(change.get("actions") == ["delete"] and change.get("after") is None and policy.get("action_reason") == "delete_because_no_resource_config", "P3A2 policy delete")
    check(change.get("before") == prior[P3A2_POLICY].get("values") and change["before"].get("name") == "origin-eip-promotion" and
          change["before"].get("role") == "ec-portfolio-demo-ecs-spot", "P3A2 policy identity")
    configuration = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "P3A2 configuration")
    check(P3A2_POLICY not in configuration, "P3A2 policy still configured")

    planned = indexed(resources(plan.get("planned_values", {}).get("root_module", {})), "P3A2 planned")
    check({a for a, r in planned.items() if r.get("mode") == "managed"} == set(managed) - {P3A2_POLICY}, "P3A2 planned resource coverage")
    for address, resource in planned.items():
        if resource.get("mode") == "managed":
            unknown = managed[address]["change"].get("after_unknown", {})
            check(normalize_unknown(resource.get("values"), unknown) == normalize_unknown(managed[address]["change"].get("after"), unknown), "P3A2 planned value inconsistency")

    outputs = plan.get("output_changes")
    version = outputs.get(P3A2_OUTPUT) if isinstance(outputs, dict) else None
    check(isinstance(version, dict) and version.get("actions") == ["update"] and version.get("before") == P3A2_VERSION and version.get("after_unknown") is True, "P3A2 version output")
    check(all(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown")
              for name, value in outputs.items() if name != P3A2_OUTPUT), "P3A2 output changed")
    others = lambda values: {name: value for name, value in values.items() if name != P3A2_OUTPUT}
    check(others(plan.get("planned_values", {}).get("outputs", {})) == others(plan.get("prior_state", {}).get("values", {}).get("outputs", {})), "P3A2 output snapshot changed")
    drift_check(plan, P3A2_DRIFT_RULES)
    return {"result": "PASS", "mode": "p3a2", "creates": 0, "changes": 2, "destroys": 1,
            "scope": "saved-plan gate only; apply still requires separate approval"}


def p3a3_update(managed, prior, address, unknown):
    resource = managed[address]
    change = resource["change"]
    check(change.get("actions") == ["update"], "P3A3 update action " + address)
    check(not change.get("importing") and not resource.get("previous_address"), "P3A3 update import/move " + address)
    check(change.get("before") == prior[address].get("values"), "P3A3 update not bound to refreshed state " + address)
    check(unknown_leaves(change.get("after_unknown")) == unknown, "P3A3 update unknown " + address)
    return change["before"], change["after"]


def p3a3_pins(definition):
    """The (document name, version) of every command a definition sends."""
    pins = []
    for state in definition.get("States", {}).values():
        if state.get("Resource", "").endswith(":sendCommand"):
            arguments = state["Arguments"]
            names = [name for name in P3A3_DOCUMENTS.values() if '"' + name + '"' in arguments["DocumentName"]]
            # An unreviewed document keeps its raw text, so the coverage check refuses it.
            pins.append((names[0] if len(names) == 1 else arguments["DocumentName"], arguments.get("DocumentVersion")))
    return pins


def validate_p3a3(plan, rendered, commandless=frozenset(), mode="p3a3"):
    plan_format_check(plan)
    changes = indexed(plan.get("resource_changes", []), "P3A3 changes")
    managed = {address: value for address, value in changes.items() if value.get("mode") == "managed"}
    changed = {address for address, value in managed.items() if value.get("change", {}).get("actions") != ["no-op"]}
    check(changed == P3A3_CHANGED | set(commandless), "P3A3 exact updates")
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "P3A3 prior")
    prior_managed = {address: value for address, value in prior.items() if value.get("mode") == "managed"}
    check((EXISTING | NEW) - {P3A2_POLICY} <= set(prior_managed), "P3A3 wrong/incomplete root")
    check(set(managed) == set(prior_managed), "P3A3 all prior resources represented")
    check(P3A2_POLICY not in prior_managed, "P3A3 promotion policy returned")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3A3 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3A3 existing unknown/moved")

    for address, name in P3A3_DOCUMENTS.items():
        before, after = p3a3_update(managed, prior, address, P3A3_DOCUMENT_UNKNOWN)
        check(p3a2_changed_keys(before, after) == {"content", "default_version", "document_version", "hash", "latest_version", "parameter"}, "P3A3 document changed fields " + address)
        check(all(before.get(key) == P3A3_VERSION_BEFORE for key in ("default_version", "document_version", "latest_version")), "P3A3 document version before " + address)
        check(before.get("name") == name and not before.get("permissions"), "P3A3 document identity " + address)
        check(after.get("content") == rendered["resources"][address]["content"], "P3A3 document reviewed content " + address)
    configuration = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "P3A3 configuration")
    check(set(P3A3_DOCUMENTS) <= set(configuration.get("aws_sfn_state_machine.runtime", {}).get("depends_on", [])), "P3A3 document ordering")
    for address in P3A3_MACHINES:
        before, after = p3a3_update(managed, prior, address, set())
        check(p3a2_changed_keys(before, after) == {"definition"}, "P3A3 machine changed fields " + address)
        definition = strict_json(after["definition"])
        check(definition == strict_json(rendered["resources"][address]["definition"]), "P3A3 machine reviewed definition " + address)
        pins = p3a3_pins(definition)
        check(pins and all(version == P3A3_VERSION_AFTER for _, version in pins), "P3A3 machine document pin " + address)
        check({name for name, _ in pins} == set(P3A3_DOCUMENTS.values()), "P3A3 machine document coverage " + address)
    for address in commandless:
        before, after = p3a3_update(managed, prior, address, set())
        check(p3a2_changed_keys(before, after) == {"definition"}, "P3A3 machine changed fields " + address)
        definition = strict_json(after["definition"])
        check(definition == strict_json(rendered["resources"][address]["definition"]), "P3A3 machine reviewed definition " + address)
        check(p3a3_pins(definition) == [], "P3A3 commandless machine sends a command " + address)

    planned = indexed(resources(plan.get("planned_values", {}).get("root_module", {})), "P3A3 planned")
    check({a for a, r in planned.items() if r.get("mode") == "managed"} == set(managed), "P3A3 planned resource coverage")
    for address, resource in planned.items():
        if resource.get("mode") == "managed":
            unknown = managed[address]["change"].get("after_unknown", {})
            check(normalize_unknown(resource.get("values"), unknown) == normalize_unknown(managed[address]["change"].get("after"), unknown), "P3A3 planned value inconsistency")

    outputs = plan.get("output_changes")
    check(isinstance(outputs, dict) and all(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown") for value in outputs.values()), "P3A3 output changed")
    check(plan.get("planned_values", {}).get("outputs", {}) == plan.get("prior_state", {}).get("values", {}).get("outputs", {}), "P3A3 output snapshot changed")
    drift_check(plan, P3A3_DRIFT_RULES)
    return {"result": "PASS", "mode": mode, "creates": 0, "changes": len(changed), "destroys": 0,
            "scope": "saved-plan gate only; apply still requires separate approval"}


def validate_p3a4(plan, rendered):
    return validate_p3a3(plan, rendered, P3A4_COMMANDLESS, "p3a4")


def validate_p3a5(plan, rendered):
    return validate_p3a3(plan, rendered, P3A5_COMMANDLESS, "p3a5")


def validate_p3a6(plan, rendered):
    """Exactly three definition updates on the converged P3-a5 state, every other resource no-op and no drift."""
    plan_format_check(plan)
    changes = indexed(plan.get("resource_changes", []), "P3A6 changes")
    managed = {address: value for address, value in changes.items() if value.get("mode") == "managed"}
    changed = {address for address, value in managed.items() if value.get("change", {}).get("actions") != ["no-op"]}
    check(changed == P3A6_MACHINES, "P3A6 exact updates")
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "P3A6 prior")
    prior_managed = {address: value for address, value in prior.items() if value.get("mode") == "managed"}
    check((EXISTING | NEW) - {P3A2_POLICY} <= set(prior_managed), "P3A6 wrong/incomplete root")
    check(set(managed) == set(prior_managed), "P3A6 all prior resources represented")
    check(P3A2_POLICY not in prior_managed, "P3A6 promotion policy returned")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3A6 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3A6 existing unknown/moved")
    # The definitions pin version 2: the stored documents must already be at it, with the reviewed content.
    for address, name in P3A3_DOCUMENTS.items():
        stored = prior_managed[address].get("values", {})
        versions = [stored.get("default_version"), stored.get("document_version"), stored.get("latest_version")]
        check(stored.get("name") == name and versions == [P3A3_VERSION_AFTER] * 3, "P3A6 document version " + address)
        check(stored.get("content") == rendered["resources"][address]["content"], "P3A6 document reviewed content " + address)
    for address in P3A6_MACHINES:
        before, after = p3a3_update(managed, prior, address, set())
        check(p3a2_changed_keys(before, after) == {"definition"}, "P3A6 machine changed fields " + address)
        definition = strict_json(after["definition"])
        check(definition == strict_json(rendered["resources"][address]["definition"]), "P3A6 machine reviewed definition " + address)
        pins = p3a3_pins(definition)
        if address in P3A6_COMMANDLESS:
            check(pins == [], "P3A6 commandless machine sends a command " + address)
        else:
            # A set comparison: a machine sending no command has no version and fails it too.
            check({version for _, version in pins} == {P3A3_VERSION_AFTER}, "P3A6 machine document pin " + address)
            check(sorted({name for name, _ in pins}) == sorted(P3A3_DOCUMENTS.values()), "P3A6 machine document coverage " + address)

    planned = indexed(resources(plan.get("planned_values", {}).get("root_module", {})), "P3A6 planned")
    check({a for a, r in planned.items() if r.get("mode") == "managed"} == set(managed), "P3A6 planned resource coverage")
    for address, resource in planned.items():
        if resource.get("mode") == "managed":
            unknown = managed[address]["change"].get("after_unknown", {})
            check(normalize_unknown(resource.get("values"), unknown) == normalize_unknown(managed[address]["change"].get("after"), unknown), "P3A6 planned value inconsistency")

    outputs = plan.get("output_changes")
    check(isinstance(outputs, dict) and all(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown") for value in outputs.values()), "P3A6 output changed")
    check(plan.get("planned_values", {}).get("outputs", {}) == plan.get("prior_state", {}).get("values", {}).get("outputs", {}), "P3A6 output snapshot changed")
    # The P3-a5 convergence showed no drift; no first-refresh rule is accepted beyond the existing allow-list.
    drift_check(plan, {})
    return {"result": "PASS", "mode": "p3a6", "creates": 0, "changes": len(changed), "destroys": 0,
            "scope": "saved-plan gate only; apply still requires separate approval"}


def validate_p3c0(plan, rendered, grants):
    """Exactly two policy-document updates on the converged P3-a6 state, each keeping its statements and
    gaining exactly the reviewed one; every other resource no-op, the new schedules and rules DISABLED."""
    plan_format_check(plan)
    changes = indexed(plan.get("resource_changes", []), "P3C0 changes")
    managed = {address: value for address, value in changes.items() if value.get("mode") == "managed"}
    changed = {address for address, value in managed.items() if value.get("change", {}).get("actions") != ["no-op"]}
    check(changed == set(P3C0_POLICIES), "P3C0 exact updates")
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "P3C0 prior")
    prior_managed = {address: value for address, value in prior.items() if value.get("mode") == "managed"}
    check((EXISTING | NEW) - {P3A2_POLICY} <= set(prior_managed), "P3C0 wrong/incomplete root")
    check(set(managed) == set(prior_managed), "P3C0 all prior resources represented")
    check(P3A2_POLICY not in prior_managed, "P3C0 promotion policy returned")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C0 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C0 existing unknown/moved")
    # The state P3-a6 left: documents at the pinned version, all five definitions the reviewed source.
    for address, name in P3A3_DOCUMENTS.items():
        stored = prior_managed[address].get("values", {})
        versions = [stored.get("default_version"), stored.get("document_version"), stored.get("latest_version")]
        check(stored.get("name") == name and versions == [P3A3_VERSION_AFTER] * 3, "P3C0 document version " + address)
        check(stored.get("content") == rendered["resources"][address]["content"], "P3C0 document reviewed content " + address)
    for address in P3C0_MACHINES:
        stored = prior_managed[address].get("values", {})
        check(strict_json(stored.get("definition") or "null") == strict_json(rendered["resources"][address]["definition"]), "P3C0 machine definition " + address)
    # Nothing can use the new grants yet: every new schedule and rule DISABLED, the legacy four as they run today.
    for address in P3C0_NEW_INERT:
        check(prior_managed[address].get("values", {}).get("state") == "DISABLED", "P3C0 schedule/rule not DISABLED " + address)
    for address, expression in P3C0_LEGACY.items():
        values = prior_managed[address].get("values", {})
        check(values.get("state") == "ENABLED" and values.get("schedule_expression") == expression and values.get("schedule_expression_timezone") == "Asia/Tokyo", "P3C0 legacy schedule " + address)
    added = {}
    for address, kept in P3C0_POLICIES.items():
        before, after = p3a3_update(managed, prior, address, set())
        check(p3a2_changed_keys(before, after) == {"policy"}, "P3C0 policy changed fields " + address)
        old, new = strict_json(before["policy"]), strict_json(after["policy"])
        check(new == strict_json(grants["resources"][address]["policy"]), "P3C0 reviewed policy " + address)
        check(set(old) == set(new) == {"Version", "Statement"} and old["Version"] == new["Version"] == "2012-10-17", "P3C0 policy document shape " + address)
        check(isinstance(old["Statement"], list) and [s.get("Sid") for s in old["Statement"]] == list(kept), "P3C0 existing statements " + address)
        check(isinstance(new["Statement"], list) and len(new["Statement"]) == len(kept) + 1 and new["Statement"][:len(kept)] == old["Statement"], "P3C0 existing statements kept " + address)
        added[address] = new["Statement"][-1]
        check(added[address].get("Sid") == P3C0_NEW_SID[address], "P3C0 new statement id " + address)
    # The two new statements by content, independent of the render: exact principal, action and scope.
    start = added["aws_iam_role_policy.scheduler_runtime_control"]
    workflows = [prior_managed['aws_sfn_state_machine.runtime["' + key + '"]'].get("values", {}).get("arn") for key in P3C0_SCHEDULED]
    check(set(start) == {"Sid", "Effect", "Action", "Resource"} and start["Effect"] == "Allow" and start["Action"] == "states:StartExecution", "P3C0 start action")
    check(isinstance(start["Resource"], list) and len(start["Resource"]) == len(set(start["Resource"])) == len(workflows) and set(start["Resource"]) == set(workflows) and None not in workflows, "P3C0 start scope")
    account = prior.get("data.aws_caller_identity.current", {}).get("values", {}).get("account_id")
    topic = prior_managed["aws_sns_topic.alerts"].get("values", {}).get("arn")
    rules = [prior_managed[address].get("values", {}).get("arn") for address in P3C0_NOTIFYING_RULES]
    notify = added["aws_sns_topic_policy.alerts"]
    check(set(notify) == {"Sid", "Effect", "Principal", "Action", "Resource", "Condition"} and notify["Effect"] == "Allow" and notify["Principal"] == {"Service": "events.amazonaws.com"}
          and notify["Action"] == "sns:Publish" and notify["Resource"] == topic and topic, "P3C0 notification principal")
    condition = notify["Condition"]
    check(set(condition) == {"StringEquals", "ArnEquals"} and condition["StringEquals"] == {"aws:SourceAccount": account} and account
          and set(condition["ArnEquals"]) == {"aws:SourceArn"} and isinstance(condition["ArnEquals"]["aws:SourceArn"], list)
          and sorted(condition["ArnEquals"]["aws:SourceArn"]) == sorted(rules) and None not in rules and len(rules) == 2, "P3C0 notification scope")
    for address in P3C0_NOTIFYING_RULES:
        target = prior_managed[address.replace("aws_cloudwatch_event_rule", "aws_cloudwatch_event_target")].get("values", {})
        check(target.get("arn") == topic, "P3C0 notification target " + address)

    planned = indexed(resources(plan.get("planned_values", {}).get("root_module", {})), "P3C0 planned")
    check({a for a, r in planned.items() if r.get("mode") == "managed"} == set(managed), "P3C0 planned resource coverage")
    for address, resource in planned.items():
        if resource.get("mode") == "managed":
            unknown = managed[address]["change"].get("after_unknown", {})
            check(normalize_unknown(resource.get("values"), unknown) == normalize_unknown(managed[address]["change"].get("after"), unknown), "P3C0 planned value inconsistency")
    outputs = plan.get("output_changes")
    check(isinstance(outputs, dict) and all(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown") for value in outputs.values()), "P3C0 output changed")
    check(plan.get("planned_values", {}).get("outputs", {}) == plan.get("prior_state", {}).get("values", {}).get("outputs", {}), "P3C0 output snapshot changed")
    drift_check(plan, {})
    return {"result": "PASS", "mode": "p3c0", "creates": 0, "changes": len(changed), "destroys": 0,
            "scope": "saved-plan gate only; apply still requires separate approval"}


def p3a7_wait(definition, side):
    """The condition under which day_open reads the database start again. The choice is checked before it is read:
    available alone goes on to OpenMode, the wait returns to WaitRds, and every other status is Failure."""
    choice = definition.get("States", {}).get(P3A7_STATE) if isinstance(definition, dict) else None
    check(isinstance(choice, dict) and set(choice) == {"Type", "Choices", "Default"} and choice["Type"] == "Choice"
          and choice["Default"] == "Failure"
          and isinstance(choice["Choices"], list) and all(isinstance(branch, dict) and set(branch) == {"Condition", "Next"} for branch in choice["Choices"])
          and [branch["Next"] for branch in choice["Choices"]] == ["OpenMode", "WaitRds"], "P3A7 wait shape " + side)
    check(choice["Choices"][0]["Condition"] == P3A7_OPEN, "P3A7 open condition " + side)
    return choice["Choices"][1]["Condition"]


def validate_p3a7(plan, rendered, grants):
    """Exactly one definition update, of day_open, on the converged P3-c0 state: the stored definition and the new
    one differ only in the statuses its wait for the database start reads again. Every other resource no-op, no drift."""
    plan_format_check(plan)
    changes = indexed(plan.get("resource_changes", []), "P3A7 changes")
    managed = {address: value for address, value in changes.items() if value.get("mode") == "managed"}
    changed = {address for address, value in managed.items() if value.get("change", {}).get("actions") != ["no-op"]}
    check(changed == {P3A7_MACHINE}, "P3A7 exact updates")
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "P3A7 prior")
    prior_managed = {address: value for address, value in prior.items() if value.get("mode") == "managed"}
    check((EXISTING | NEW) - {P3A2_POLICY} <= set(prior_managed), "P3A7 wrong/incomplete root")
    check(set(managed) == set(prior_managed), "P3A7 all prior resources represented")
    check(P3A2_POLICY not in prior_managed, "P3A7 promotion policy returned")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3A7 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3A7 existing unknown/moved")
    # The state P3-c0 left: documents at the pinned version, the other four definitions and both grants the reviewed source.
    for address, name in P3A3_DOCUMENTS.items():
        stored = prior_managed[address].get("values", {})
        versions = [stored.get("default_version"), stored.get("document_version"), stored.get("latest_version")]
        check(stored.get("name") == name and versions == [P3A3_VERSION_AFTER] * 3, "P3A7 document version " + address)
        check(stored.get("content") == rendered["resources"][address]["content"], "P3A7 document reviewed content " + address)
    for address in P3C0_MACHINES:
        if address != P3A7_MACHINE:
            stored = prior_managed[address].get("values", {})
            check(strict_json(stored.get("definition") or "null") == strict_json(rendered["resources"][address]["definition"]), "P3A7 machine definition " + address)
    for address in P3C0_POLICIES:
        stored = prior_managed[address].get("values", {})
        check(strict_json(stored.get("policy") or "null") == strict_json(grants["resources"][address]["policy"]), "P3A7 reviewed policy " + address)
    # Nothing starts a workflow while its definition changes: every new schedule and rule DISABLED, the legacy four as they run today.
    for address in P3C0_NEW_INERT:
        check(prior_managed[address].get("values", {}).get("state") == "DISABLED", "P3A7 schedule/rule not DISABLED " + address)
    for address, expression in P3C0_LEGACY.items():
        values = prior_managed[address].get("values", {})
        check(values.get("state") == "ENABLED" and values.get("schedule_expression") == expression and values.get("schedule_expression_timezone") == "Asia/Tokyo", "P3A7 legacy schedule " + address)

    before, after = p3a3_update(managed, prior, P3A7_MACHINE, set())
    check(p3a2_changed_keys(before, after) == {"definition"}, "P3A7 machine changed fields")
    old, new = strict_json(before["definition"]), strict_json(after["definition"])
    check(new == strict_json(rendered["resources"][P3A7_MACHINE]["definition"]), "P3A7 machine reviewed definition")
    pins = p3a3_pins(new)
    pinned, covered = {version for _, version in pins}, sorted({name for name, _ in pins})
    check(pinned == {P3A3_VERSION_AFTER}, "P3A7 machine document pin")
    check(covered == sorted(P3A3_DOCUMENTS.values()), "P3A7 machine document coverage")
    # The one reviewed change, by content: the wait reads two more statuses again inside the same bounds, and nothing else differs.
    check(p3a7_wait(old, "before") == P3A7_WAIT_BEFORE, "P3A7 wait condition before")
    check(p3a7_wait(new, "after") == P3A7_WAIT_AFTER, "P3A7 wait condition after")
    old["States"][P3A7_STATE]["Choices"][1]["Condition"] = P3A7_WAIT_AFTER
    check(old == new, "P3A7 definition changes beyond the wait condition")

    planned = indexed(resources(plan.get("planned_values", {}).get("root_module", {})), "P3A7 planned")
    check({a for a, r in planned.items() if r.get("mode") == "managed"} == set(managed), "P3A7 planned resource coverage")
    for address, resource in planned.items():
        if resource.get("mode") == "managed":
            unknown = managed[address]["change"].get("after_unknown", {})
            check(normalize_unknown(resource.get("values"), unknown) == normalize_unknown(managed[address]["change"].get("after"), unknown), "P3A7 planned value inconsistency")
    outputs = plan.get("output_changes")
    check(isinstance(outputs, dict) and all(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown") for value in outputs.values()), "P3A7 output changed")
    check(plan.get("planned_values", {}).get("outputs", {}) == plan.get("prior_state", {}).get("values", {}).get("outputs", {}), "P3A7 output snapshot changed")
    # The P3-c0 convergence plan (2026-11-07, State serial 55) showed four drifts: the backstop start_time and the
    # database latest_restorable_time, on the allow-list, and the two grant mirrors of P3A7_DRIFT_RULES. Nothing else.
    drift_check(plan, P3A7_DRIFT_RULES)
    return {"result": "PASS", "mode": "p3a7", "creates": 0, "changes": len(changed), "destroys": 0,
            "scope": "saved-plan gate only; apply still requires separate approval"}


def p3a8_park(definition, side):
    """How day_close reads the parked EIP: the 15 s wait, one describeAddresses that assigns the holder and the attempt
    count and fails closed, then ParkChoice: the On-Demand holder alone goes on, at most 8 reads, everything else Failure."""
    states = definition.get("States") if isinstance(definition, dict) else None
    states = states if isinstance(states, dict) else {}
    wait, read, choice = states.get(P3A8_WAIT), states.get(P3A8_READ), states.get(P3A8_CHOICE)
    check(wait == {"Type": "Wait", "Seconds": 15, "Next": P3A8_READ}, "P3A8 park wait " + side)
    check(isinstance(read, dict) and read.get("Type") == "Task" and read.get("Resource") == "arn:aws:states:::aws-sdk:ec2:describeAddresses"
          and read.get("Next") == P3A8_CHOICE and isinstance(read.get("Assign"), dict) and set(read["Assign"]) == {"actualHolder", "attempts"}
          and read["Assign"]["attempts"] == P3A8_ATTEMPTS and read.get("Catch") == [{"ErrorEquals": ["States.ALL"], "Next": "Failure"}],
          "P3A8 park read shape " + side)
    check(isinstance(choice, dict) and choice.get("Type") == "Choice" and set(choice) == {"Type", "Choices", "Default"} and choice["Default"] == "Failure"
          and isinstance(choice["Choices"], list) and all(isinstance(entry, dict) and set(entry) == {"Condition", "Next"} for entry in choice["Choices"])
          and [entry["Next"] for entry in choice["Choices"]] == ["ReacquireClose", P3A8_WAIT]
          and isinstance(choice["Choices"][0]["Condition"], str) and P3A8_ON.fullmatch(choice["Choices"][0]["Condition"]) is not None
          and choice["Choices"][1]["Condition"] == P3A8_POLL, "P3A8 park choice " + side)
    return read["Assign"]["actualHolder"]


def validate_p3a8(plan, rendered, grants):
    """Exactly one definition update, of day_close, on the converged P3-a7 state: the stored definition and the new one
    differ only in how ReadPark reads the EIP holder. Every other resource no-op, the other four definitions (day_open with
    its P3-a7 wait) the reviewed source, no drift beyond the allow-list."""
    plan_format_check(plan)
    changes = indexed(plan.get("resource_changes", []), "P3A8 changes")
    managed = {address: value for address, value in changes.items() if value.get("mode") == "managed"}
    changed = {address for address, value in managed.items() if value.get("change", {}).get("actions") != ["no-op"]}
    check(changed == {P3A8_MACHINE}, "P3A8 exact updates")
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "P3A8 prior")
    prior_managed = {address: value for address, value in prior.items() if value.get("mode") == "managed"}
    check((EXISTING | NEW) - {P3A2_POLICY} <= set(prior_managed), "P3A8 wrong/incomplete root")
    check(set(managed) == set(prior_managed), "P3A8 all prior resources represented")
    check(P3A2_POLICY not in prior_managed, "P3A8 promotion policy returned")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3A8 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3A8 existing unknown/moved")
    # The state P3-a7 left: documents at the pinned version, the other four definitions and both grants the reviewed source.
    for address, name in P3A3_DOCUMENTS.items():
        stored = prior_managed[address].get("values", {})
        versions = [stored.get("default_version"), stored.get("document_version"), stored.get("latest_version")]
        check(stored.get("name") == name and versions == [P3A3_VERSION_AFTER] * 3, "P3A8 document version " + address)
        check(stored.get("content") == rendered["resources"][address]["content"], "P3A8 document reviewed content " + address)
    for address in P3C0_MACHINES:
        if address != P3A8_MACHINE:
            stored = prior_managed[address].get("values", {})
            check(strict_json(stored.get("definition") or "null") == strict_json(rendered["resources"][address]["definition"]), "P3A8 machine definition " + address)
    for address in P3C0_POLICIES:
        stored = prior_managed[address].get("values", {})
        check(strict_json(stored.get("policy") or "null") == strict_json(grants["resources"][address]["policy"]), "P3A8 reviewed policy " + address)
    # Nothing starts a workflow while its definition changes: every new schedule and rule DISABLED, the legacy four as they run today.
    for address in P3C0_NEW_INERT:
        check(prior_managed[address].get("values", {}).get("state") == "DISABLED", "P3A8 schedule/rule not DISABLED " + address)
    for address, expression in P3C0_LEGACY.items():
        values = prior_managed[address].get("values", {})
        check(values.get("state") == "ENABLED" and values.get("schedule_expression") == expression and values.get("schedule_expression_timezone") == "Asia/Tokyo", "P3A8 legacy schedule " + address)

    before, after = p3a3_update(managed, prior, P3A8_MACHINE, set())
    check(p3a2_changed_keys(before, after) == {"definition"}, "P3A8 machine changed fields")
    old, new = strict_json(before["definition"]), strict_json(after["definition"])
    check(new == strict_json(rendered["resources"][P3A8_MACHINE]["definition"]), "P3A8 machine reviewed definition")
    # The one reviewed change, by content: an unassociated read is holder '' inside the same 8 reads, and nothing else differs.
    check(p3a8_park(old, "before") == P3A8_HOLDER_BEFORE, "P3A8 holder read before")
    check(p3a8_park(new, "after") == P3A8_HOLDER_AFTER, "P3A8 holder read after")
    old["States"][P3A8_READ]["Assign"]["actualHolder"] = P3A8_HOLDER_AFTER
    check(old == new, "P3A8 definition changes beyond the holder read")

    planned = indexed(resources(plan.get("planned_values", {}).get("root_module", {})), "P3A8 planned")
    check({a for a, r in planned.items() if r.get("mode") == "managed"} == set(managed), "P3A8 planned resource coverage")
    for address, resource in planned.items():
        if resource.get("mode") == "managed":
            unknown = managed[address]["change"].get("after_unknown", {})
            check(normalize_unknown(resource.get("values"), unknown) == normalize_unknown(managed[address]["change"].get("after"), unknown), "P3A8 planned value inconsistency")
    outputs = plan.get("output_changes")
    check(isinstance(outputs, dict) and all(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown") for value in outputs.values()), "P3A8 output changed")
    check(plan.get("planned_values", {}).get("outputs", {}) == plan.get("prior_state", {}).get("values", {}).get("outputs", {}), "P3A8 output snapshot changed")
    # The P3-a7 convergence plan (2026-11-19, State serial 56) showed one drift, the backstop start_time, on the allow-list;
    # no first-refresh rule applies any more (the P3-a7 apply stored the grant mirrors).
    drift_check(plan, {})
    return {"result": "PASS", "mode": "p3a8", "creates": 0, "changes": len(changed), "destroys": 0,
            "scope": "saved-plan gate only; apply still requires separate approval"}


def legacy_interlock(definition):
    """What day-open's LegacyInterlock accepts per scope: {'production'|'rehearsal': {address: (state, cron)}}."""
    result = {"production": {}, "rehearsal": {}}
    for variable, address in P3C_LEGACY_VARIABLES.items():
        branch = r"\$" + variable + r"\.State = '(ENABLED|DISABLED)' and \$" + variable + r"\.ScheduleExpression = '(cron\([^)]*\))'"
        match = re.search(r"\$mode\.scope\.S = 'production' \? \(" + branch + r"\) : \(" + branch + r"\)", definition)
        check(match, "P3C legacy interlock unreadable " + address)
        result["production"][address], result["rehearsal"][address] = (match[1], match[2]), (match[3], match[4])
    return result


def eip_writer(definition):
    return any(re.search(r"(?i)(dis)?associateAddress", state.get("Resource", "")) for state in strict_json(definition).get("States", {}).values())


def group_ignores():
    """The Spot group's ignore_changes in the reviewed source, one entry per lifecycle block."""
    _, blocks = exporter.body((exporter.DEMO / "compute_spot.tf").read_text())
    group = [contents for kind, labels, contents in blocks if kind == "resource" and labels == ["aws_autoscaling_group", "ecs_spot"]]
    check(len(group) == 1, "P3C group source")
    return [re.sub(r"\s+", "", nested[0].get("ignore_changes", "")) for name, labels, nested in group[0][1] if name == "lifecycle"]


def reviewed(source, address, change, label):
    """The planned values equal the reviewed source for every configured attribute; computed ones are judged by the caller."""
    values_check(source["resources"][address], change.get("after"), change.get("after_unknown", {}), source["expressions"][address.split("[")[0]], label + " " + address)


def release_adopted(addresses):
    """True once api-release owns the API image: the state has the template and no longer the revision that runs."""
    return RELEASE_TEMPLATE in addresses and P3C1_TASK not in addresses


def required_root(addresses):
    """What the refreshed state must hold: every existing and P3-a resource, and since the adoption the template in place
    of the task definition the service ran."""
    required = (EXISTING | NEW) - {P3A2_POLICY}
    return (required - {P3C1_TASK}) | RELEASE_CREATES if release_adopted(addresses) else required


def pinned_version(rendered, name, label):
    """The one version of a document that every command of the source names."""
    pins = [pin for address in P3C0_MACHINES for pin in p3a3_pins(strict_json(rendered["resources"][address]["definition"]))]
    versions = {version for document, version in pins if document == name}
    check(len(versions) == 1, label + " document pins " + name)
    return versions.pop()


def cutover_common(plan, rendered, grants, label, updating=frozenset()):
    """The state every cutover plan starts from: every definition and document the reviewed source, P3-c0 applied, one EIP writer.
    A definition or document the mode itself updates (`updating`) is judged by the mode against what it replaces."""
    plan_format_check(plan)
    changes = indexed(plan.get("resource_changes", []), label + " changes")
    managed = {address: value for address, value in changes.items() if value.get("mode") == "managed"}
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), label + " prior")
    prior_managed = {address: value for address, value in prior.items() if value.get("mode") == "managed"}
    check(required_root(prior_managed) <= set(prior_managed), label + " wrong/incomplete root")
    check(P3A2_POLICY not in prior_managed, label + " promotion policy returned")
    for address, name in P3A3_DOCUMENTS.items():
        if address in updating:
            continue
        stored = prior_managed[address].get("values", {})
        versions = [stored.get("default_version"), stored.get("document_version"), stored.get("latest_version")]
        check(stored.get("name") == name and versions == [pinned_version(rendered, name, label)] * 3 and stored.get("content") == rendered["resources"][address]["content"], label + " document " + address)
    for address in P3C0_MACHINES:
        definition = rendered["resources"][address]["definition"]
        if address not in updating:
            check(strict_json(prior_managed[address].get("values", {}).get("definition") or "null") == strict_json(definition), label + " machine definition " + address)
        check(eip_writer(definition) == (address == 'aws_sfn_state_machine.runtime["origin_guard"]'), label + " EIP writer " + address)
    for address in P3C0_POLICIES:
        check(strict_json(prior_managed[address].get("values", {}).get("policy") or "null") == strict_json(grants["resources"][address]["policy"]), label + " P3-c0 grant not applied " + address)
    # Production arming is a runtime item written by a separate approved step, never by Terraform.
    check(not any(address.startswith("aws_dynamodb_table_item.") for address in set(changes) | set(prior)), label + " arming item in Terraform")
    return changes, managed, prior, prior_managed


def planned_check(plan, managed, label):
    planned = indexed(resources(plan.get("planned_values", {}).get("root_module", {})), label + " planned")
    present = {a for a, r in managed.items() if r["change"].get("actions") not in (["delete"], ["forget"])}
    check({a for a, r in planned.items() if r.get("mode") == "managed"} == present, label + " planned resource coverage")
    for address, resource in planned.items():
        if resource.get("mode") == "managed":
            unknown = managed[address]["change"].get("after_unknown", {})
            check(normalize_unknown(resource.get("values"), unknown) == normalize_unknown(managed[address]["change"].get("after"), unknown), label + " planned value inconsistency")


def cutover_tail(plan, managed, label):
    planned_check(plan, managed, label)
    outputs = plan.get("output_changes")
    check(isinstance(outputs, dict) and all(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown") for value in outputs.values()), label + " output changed")
    check(plan.get("planned_values", {}).get("outputs", {}) == plan.get("prior_state", {}).get("values", {}).get("outputs", {}), label + " output snapshot changed")


def validate_p3c(plan, rendered, grants, cutover, ignores=None):
    """1 create and 11 updates: legacy to the production interlock values, the new schedules and rules on
    after them, the night backstop, and Terraform giving up desired_capacity. Everything else no-op, and no
    drift beyond the allow-list."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3C")
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == P3C_UPDATES | {P3C_BACKSTOP}, "P3C exact changes")
    check(all(actions[a] == ["update"] for a in P3C_UPDATES) and actions[P3C_BACKSTOP] == ["create"], "P3C exact actions")
    check(set(managed) == set(prior_managed) | {P3C_BACKSTOP} and P3C_BACKSTOP not in prior_managed, "P3C all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C existing unknown/moved")
    # Legacy: from today's values to exactly what day-open accepts in production, and nothing else.
    accepted = legacy_interlock(rendered["resources"]['aws_sfn_state_machine.runtime["day_open"]']["definition"])
    for address in P3C_LEGACY:
        before, after = p3a3_update(managed, prior, address, set())
        check((before.get("state"), before.get("schedule_expression")) == accepted["rehearsal"][address], "P3C legacy before " + address)
        check((after.get("state"), after.get("schedule_expression")) == accepted["production"][address], "P3C legacy after " + address)
        check(p3a2_changed_keys(before, after) <= {"state", "schedule_expression"}, "P3C legacy changed fields " + address)
        reviewed(cutover, address, managed[address]["change"], "P3C legacy reviewed")
    check(all(managed[a]["change"]["after"].get("state") == ("DISABLED" if a in P3C_STARTS else "ENABLED") for a in P3C_LEGACY), "P3C legacy start owner")
    # The new schedules and rules: DISABLED to ENABLED, nothing else, and only after the legacy schedules.
    for address in P3C_NEW:
        before, after = p3a3_update(managed, prior, address, set())
        check(before.get("state") == "DISABLED" and after.get("state") == "ENABLED" and p3a2_changed_keys(before, after) == {"state"}, "P3C new state " + address)
        reviewed(rendered, address, managed[address]["change"], "P3C new reviewed")
    configuration = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "P3C configuration")
    for base in P3C_ORDERED:
        check("aws_scheduler_schedule.runtime" in configuration.get(base, {}).get("depends_on", []), "P3C apply order " + base)
    # The night backstop: exactly the reviewed action; AWS computes its times.
    change = managed[P3C_BACKSTOP]["change"]
    after = change.get("after") or {}
    check(not managed[P3C_BACKSTOP].get("previous_address") and not change.get("importing") and change.get("before") is None, "P3C backstop create")
    check(set(unknown_leaves(change.get("after_unknown"))) <= P3C_BACKSTOP_UNKNOWN, "P3C backstop unknown")
    # The AWS provider includes its resolved region in the planned values.
    check(after.get("region") == "ap-northeast-1", "P3C backstop region")
    allowed_fields = set(cutover["resources"][P3C_BACKSTOP]) | {"region"} | set(P3C_BACKSTOP_COMPUTED)
    check(set(after) <= allowed_fields and all(after.get(k) is None for k in P3C_BACKSTOP_COMPUTED), "P3C backstop computed values")
    reviewed(cutover, P3C_BACKSTOP, change, "P3C backstop reviewed")
    rule = ADDRESSES["CUTOVER_DRIFT_RULES"].get(P3C_BACKSTOP, {})
    check(after.get("recurrence") == rule.get("recurrence")
          and after.get("time_zone") == rule.get("time_zone") == "Asia/Tokyo" and [after.get("min_size"), after.get("max_size"), after.get("desired_capacity")] == rule.get("sizes") == [0, 2, 0]
          and after.get("autoscaling_group_name") == prior_managed[P3C_GROUP].get("values", {}).get("name"), "P3C backstop values")
    minute, hours = backstop_times(rule)
    check(not hours & set(P3C_SERVICE_HOURS), "P3C backstop in service hours")
    expressions = configuration.get(P3C_BACKSTOP, {}).get("expressions", {})
    check("start_time" not in expressions and "end_time" not in expressions and ADDRESSES["DRIFT_ALLOWLIST"].get(P3C_BACKSTOP) == ["start_time"], "P3C backstop drift rule")
    # The group: at rest now, and from this apply on Terraform no longer writes desired_capacity.
    group = prior_managed[P3C_GROUP].get("values", {})
    check([group.get("min_size"), group.get("desired_capacity"), group.get("max_size")] == [0, 0, 2], "P3C group at rest")
    check((group_ignores() if ignores is None else ignores) == ["[desired_capacity]"], "P3C group desired owner")
    cutover_tail(plan, managed, "P3C")
    # The P3-a7 apply stored the two P3-c0 grant mirrors (State serial 56 on); no first-refresh rule applies.
    drift_check(plan, {})
    return {"result": "PASS", "mode": "p3c", "creates": 1, "changes": len(P3C_UPDATES), "destroys": 0,
            "scope": "saved-plan gate only; apply and production arming still require separate approval"}


def validate_p3r(plan, rendered, grants, cutover, ignores=None):
    """The rollback of P3-c: the same 11 updates the other way, the backstop destroyed, and Terraform owning
    desired_capacity again, only while the group is at rest. P3-c0 stays."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3R")
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == P3C_UPDATES | {P3C_BACKSTOP}, "P3R exact changes")
    check(all(actions[a] == ["update"] for a in P3C_UPDATES) and actions[P3C_BACKSTOP] == ["delete"], "P3R exact actions")
    check(set(managed) == set(prior_managed) and P3C_BACKSTOP in prior_managed, "P3R all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3R existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3R existing unknown/moved")
    accepted = legacy_interlock(rendered["resources"]['aws_sfn_state_machine.runtime["day_open"]']["definition"])
    for address in P3C_LEGACY:
        before, after = p3a3_update(managed, prior, address, set())
        check((before.get("state"), before.get("schedule_expression")) == accepted["production"][address], "P3R legacy before " + address)
        check((after.get("state"), after.get("schedule_expression")) == accepted["rehearsal"][address], "P3R legacy after " + address)
        check(p3a2_changed_keys(before, after) <= {"state", "schedule_expression"}, "P3R legacy changed fields " + address)
        reviewed(cutover, address, managed[address]["change"], "P3R legacy reviewed")
    for address in P3C_NEW:
        before, after = p3a3_update(managed, prior, address, set())
        check(before.get("state") == "ENABLED" and after.get("state") == "DISABLED" and p3a2_changed_keys(before, after) == {"state"}, "P3R new state " + address)
        reviewed(rendered, address, managed[address]["change"], "P3R new reviewed")
    entry = managed[P3C_BACKSTOP]
    check(entry["change"].get("before") == prior_managed[P3C_BACKSTOP].get("values") and entry["change"].get("after") is None
          and entry.get("action_reason") == "delete_because_no_resource_config", "P3R backstop destroy")
    configuration = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "P3R configuration")
    check(P3C_BACKSTOP not in configuration and P3C_BACKSTOP not in cutover["resources"], "P3R backstop still in source")
    group = prior_managed[P3C_GROUP].get("values", {})
    check([group.get("min_size"), group.get("desired_capacity"), group.get("max_size")] == [0, 0, 2], "P3R group at rest")
    check((group_ignores() if ignores is None else ignores) == [], "P3R group desired owner")
    cutover_tail(plan, managed, "P3R")
    # The backstop goes away: its own hourly start_time observation is checked here, not by the allow-list.
    drifts = [d for d in plan.get("resource_drift", []) if d.get("address") == P3C_BACKSTOP]
    check(len(drifts) <= 1, "P3R backstop drift duplicate")
    for drift in drifts:
        before, after = drift.get("change", {}).get("before") or {}, drift.get("change", {}).get("after") or {}
        check(drift.get("change", {}).get("actions") == ["update"] and p3a2_changed_keys(before, after) == {"start_time"} and after == prior_managed[P3C_BACKSTOP].get("values"), "P3R backstop drift")
    drift_check({**plan, "resource_drift": [d for d in plan.get("resource_drift", []) if d.get("address") != P3C_BACKSTOP]}, {})
    return {"result": "PASS", "mode": "p3r", "creates": 0, "changes": len(P3C_UPDATES), "destroys": 1,
            "scope": "saved-plan gate only; set maintenance first and apply outside 07:15-08:00 and 09:50-10:00"}


def p3c1_states(definition, side):
    states = definition.get("States") if isinstance(definition, dict) else None
    check(isinstance(states, dict) and bool(states), "P3C1 definition shape " + side)
    return states


def p3c1_reviewed(address, states):
    """What the gate reads in the new content itself: the new states call only control-table and child-start APIs, with
    the usual bounded retry, and fail closed, and Associate hands an Ec2.Ec2Exception only to the classifier, which retries nothing but the reviewed
    stale-interface refusal and fails everything else."""
    for name in sorted(P3C1_ADDED[address]):
        state = states[name]
        if state.get("Type") == "Task":
            check(state.get("Resource") in P3C1_APIS and state.get("Retry") == P3C1_APIS[state.get("Resource")]
                  and state.get("Catch") == [{"ErrorEquals": ["States.ALL"], "Next": "Failure"}],
                  "P3C1 added task " + address + " " + name)
        else:
            check(state.get("Type") in ("Choice", "Pass", "Succeed"), "P3C1 added state type " + address + " " + name)
    if address != P3C1_GUARD:
        return
    catch = states["Associate"].get("Catch")
    check(isinstance(catch, list) and len(catch) == 3 and catch[0] == {"ErrorEquals": P3C1_RETRIED, "Next": "AssociateFailure"}
          and catch[2] == {"ErrorEquals": ["States.ALL"], "Next": "Failure"} and isinstance(catch[1], dict) and set(catch[1]) == {"ErrorEquals", "Assign", "Next"}
          and catch[1]["ErrorEquals"] == [P3C1_EC2_ERROR] and catch[1]["Next"] == P3C1_CLASSIFIER
          and isinstance(catch[1]["Assign"], dict) and set(catch[1]["Assign"]) == {"associateError", "associateCause"}, "P3C1 associate catch")
    classifier = states[P3C1_CLASSIFIER]
    choices = classifier.get("Choices")
    check(set(classifier) == {"Type", "Choices", "Default"} and classifier["Type"] == "Choice" and classifier["Default"] == "Failure"
          and isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict) and set(choices[0]) == {"Condition", "Next"}
          and choices[0]["Next"] == "AssociateFailure" and isinstance(choices[0]["Condition"], str)
          and all(part in choices[0]["Condition"] for part in P3C1_CLASSIFIED), "P3C1 associate classifier")


def p3c1_previous(address, definition):
    """The definition the reviewed one replaces: without the new states, each new Choice branch and the Ec2.Ec2Exception
    catch, and with the orphan quiet time counted from the start alone."""
    document = json.loads(json.dumps(definition))
    states = document["States"]
    for name in P3C1_ADDED[address]:
        del states[name]
    for name, target in P3C1_BRANCHES[address].items():
        choices = states[name].get("Choices")
        check(isinstance(choices, list) and sum(isinstance(choice, dict) and choice.get("Next") == target for choice in choices) == 1, "P3C1 new branch " + address + " " + name)
        states[name]["Choices"] = [choice for choice in choices if choice.get("Next") != target]
    if address == P3C1_GUARD:
        states["Associate"]["Catch"] = [entry for entry in states["Associate"]["Catch"] if entry.get("ErrorEquals") != [P3C1_EC2_ERROR]]
        for name, day in P3C1_ORPHAN.items():
            after, before = P3C1_SINCE_AFTER.format(day=day), P3C1_SINCE_BEFORE.format(day=day)
            check(sum(after in choice.get("Condition", "") for choice in states[name]["Choices"]) == 1, "P3C1 orphan quiet time " + name)
            for choice in states[name]["Choices"]:
                choice["Condition"] = choice["Condition"].replace(after, before)
    return document


def p3c1_running_image(values):
    """The image SHA of the API task definition in the refreshed state: the tag of its one `api` container."""
    definitions = strict_json(values.get("container_definitions") or "null")
    images = [entry.get("image") for entry in definitions if isinstance(entry, dict) and entry.get("name") == "api"] if isinstance(definitions, list) else []
    check(len(images) == 1 and isinstance(images[0], str) and re.fullmatch(r"[^:]+:[0-9a-f]{40}", images[0]) is not None, "P3C1 running image")
    return images[0].rsplit(":", 1)[1]


def p3c1_desired(plan, prior_managed, read_back):
    """The desired image parameter: in the refreshed state the SHA and version read back from AWS right before the plan,
    and the SHA of the last-known-good parameter and of the running task definition. At most one drift of it, the same
    SHA written again (version up, nothing else, bound to the refreshed state). Returns the plan without that drift.
    Once api-release owns the image, released_parameters takes what a release left on the two parameters instead."""
    match = P3C1_READ_BACK.fullmatch(read_back) if isinstance(read_back, str) else None
    check(match is not None, "P3C1 desired read-back format")
    desired = prior_managed[P3C1_DESIRED].get("values", {})
    check(desired.get("value") == match[1] and type(desired.get("version")) is int and desired["version"] == int(match[2]), "P3C1 desired read-back")
    if release_adopted(prior_managed):  # The running image is not in the state any more, and the standby follows a release later.
        plan = released_parameters(plan, prior_managed)
    else:
        check(desired["value"] == prior_managed[P3C1_LAST_GOOD].get("values", {}).get("value") == p3c1_running_image(prior_managed[P3C1_TASK].get("values", {})), "P3C1 desired image")
    drifts = [drift for drift in plan.get("resource_drift", []) if isinstance(drift, dict) and drift.get("address") == P3C1_DESIRED]
    check(len(drifts) <= 1, "P3C1 desired drift duplicate")
    for drift in drifts:
        change = drift.get("change", {})
        before, after = change.get("before"), change.get("after")
        check(change.get("actions") == ["update"] and not change.get("after_unknown") and not change.get("importing") and not drift.get("previous_address")
              and isinstance(before, dict) and isinstance(after, dict) and set(before) == set(after) and p3a2_changed_keys(before, after) == {"version"}
              and after == desired and type(before.get("version")) is int and before["version"] < after["version"], "P3C1 desired drift")
    return {**plan, "resource_drift": [drift for drift in plan.get("resource_drift", []) if not (isinstance(drift, dict) and drift.get("address") == P3C1_DESIRED)]}


def released_parameters(plan, prior_managed):
    """The plan without what the releases since the last apply left on the desired image parameter and, from the next boot
    of the On-Demand standby on, on the last-known-good one: at most one drift each, from a SHA to a SHA (or the same one
    written again), with the version up and nothing else, bound to the refreshed state. Called by p3c1_desired alone: only
    once api-release owns the image, and after the desired one is exactly the SHA and version read back from AWS. The
    marker of a pending migration is not one of them: api-release never writes it."""
    for address in (P3C1_DESIRED, P3C1_LAST_GOOD):
        drift, plan = api_take_drift(plan, address, "RELEASED " + address)
        if drift is None:
            continue
        values = [(drift.get("change", {}).get(side) or {}).get("value") for side in ("before", "after")]
        check(all(isinstance(value, str) and API_SHA.fullmatch(value) for value in values), "RELEASED parameter value " + address)
        api_parameter_drift(drift, prior_managed[address].get("values", {}), *values, "RELEASED " + address)
    return plan


def p3c_state(prior_managed, rendered, ignores, label):
    """The state P3-c left: the legacy four at the production interlock values, the new schedules and rules on, the
    night backstop, and the group's desired_capacity owned by the runtime."""
    accepted = legacy_interlock(rendered["resources"]['aws_sfn_state_machine.runtime["day_open"]']["definition"])
    for address in P3C_LEGACY:
        values = prior_managed[address].get("values", {})
        check((values.get("state"), values.get("schedule_expression")) == accepted["production"][address], label + " legacy schedule " + address)
    for address in P3C_NEW:
        check(prior_managed[address].get("values", {}).get("state") == "ENABLED", label + " schedule/rule not ENABLED " + address)
    check(P3C_BACKSTOP in prior_managed, label + " backstop missing")
    check((group_ignores() if ignores is None else ignores) == ["[desired_capacity]"], label + " group desired owner")


def validate_p3c1(plan, rendered, grants, read_back, ignores=None):
    """0 add / 2 change / 0 destroy on the P3-c state: origin_guard and od_standby update in place, definition only,
    from exactly the definitions they replace to the reviewed source. Every other resource no-op, and no drift beyond
    the allow-list except the desired image parameter written again with the same SHA it was read back with."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3C1", updating=set(P3C1_ADDED))
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == set(P3C1_ADDED), "P3C1 exact updates")
    check(set(managed) == set(prior_managed), "P3C1 all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C1 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C1 existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "P3C1")
    for address in sorted(P3C1_ADDED):
        before, after = p3a3_update(managed, prior, address, set())
        check(p3a2_changed_keys(before, after) == {"definition"}, "P3C1 machine changed fields " + address)
        old, new = strict_json(before["definition"]), strict_json(after["definition"])
        check(new == strict_json(rendered["resources"][address]["definition"]), "P3C1 machine reviewed definition " + address)
        old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
        check(set(new_states) - set(old_states) == P3C1_ADDED[address] and set(old_states) <= set(new_states), "P3C1 added states " + address)
        check({name for name in old_states if old_states[name] != new_states[name]} == P3C1_CHANGED[address], "P3C1 changed states " + address)
        p3c1_reviewed(address, new_states)
        check(p3c1_previous(address, new) == old, "P3C1 definition changes beyond the reviewed states " + address)
    cutover_tail(plan, managed, "P3C1")
    drift_check(p3c1_desired(plan, prior_managed, read_back), {})
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "p3c1", "creates": 0, "changes": len(changed), "destroys": 0,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}

# P3-c4 (#141) changes origin_guard alone, on the definition P3-c3 left: with the address held by no instance, the one
# healthy Spot of the group is promoted in place of the prepare when PromotionPolicy accepts it. It adds these states, one
# branch of Reconcile just before the prepare (to UnheldSpot) and one branch of StablePromotionPolicy, after the promote-od
# recovery (to Release), and nothing else.
P3C4_GUARD = P3C1_GUARD
P3C4_READS = (("ReadUnheldReady", "{% 'ready#' & $target %}", "ready", "ReadUnheldRecord"),
              ("ReadUnheldRecord", "{% 'instance#' & $target %}", "instanceRecord", "ReadUnheldPromotion"),
              ("ReadUnheldPromotion", "promotion", "promotion", "UnheldSpotPolicy"))
P3C4_ADDED = frozenset(read[0] for read in P3C4_READS) | {"UnheldSpot", "UnheldSpotPolicy", "RecoverUnheld"}
P3C4_CHANGED = frozenset({"Reconcile", "StablePromotionPolicy"})
P3C4_HEALTHY = "$group.Instances[LifecycleState='InService' and HealthStatus='Healthy']"
P3C4_SPOT = "$instances[InstanceId=" + P3C4_HEALTHY + "[0].InstanceId][0]"
P3C4_PICK = {"Type": "Pass", "Assign": {"target": "{% " + P3C4_HEALTHY + "[0].InstanceId %}"}, "Next": "ReadUnheldReady"}
P3C4_RECOVER = {"Type": "Pass", "Assign": {"request": "{% $merge([$request, {'intent':'promote-spot','target':$target,'recovery':'unheld-spot'}]) %}",
                                           "dispatch": "associate"}, "Next": "PromotionPolicy"}
P3C4_STABLE_GUARD = {"Condition": "{% $request.recovery='unheld-spot' and $not($holder in ['', $target]) %}", "Next": "Release"}
P3C4_WINDOW = ("($mode.scope.S='rehearsal' or ($number($fromMillis($millis(),'[F1]','+0900'))<=5 and $fromMillis($millis(),'[H01]:[m01]','+0900')>='07:00'"
               " and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:40'))")


def p3c4_eligible(profile):
    """The new Reconcile branch, with the Spot instance profile the rendered source names."""
    return ("{% $mode.state.S in ['spot-active','degraded'] and $holder='' and $count(" + P3C4_HEALTHY + ")=1 and " + P3C4_SPOT + ".State.Name='running'"
            " and " + P3C4_SPOT + ".InstanceLifecycle='spot' and " + P3C4_SPOT + ".IamInstanceProfile.Arn='" + profile + "' and " + P3C4_WINDOW + " %}")


def p3c2_reviewed(states):
    """What the gate reads in the new content itself: five reads with the usual bounded retry that fail closed, a
    classifier that takes only the reviewed cancellation, a choice that fails anything it does not match, the existing
    fenced release before the new end, and RecordHealthFailure keeping its catch-all after the new catch."""
    for name, api in sorted(P3C2_READS.items()):
        state = states[name]
        check(state.get("Type") == "Task" and state.get("Resource") == api and state.get("Retry") == P3C2_READ_RETRY
              and state.get("Catch") == [{"ErrorEquals": ["States.ALL"], "Next": "Failure"}], "P3C2 added read " + name)
    for name, target in ((P3C2_CLASSIFIER, "ReadSupersedeMode"), (P3C2_CHOICE, P3C2_RELEASE)):
        state = states[name]
        choices = state.get("Choices")
        check(set(state) == {"Type", "Choices", "Default"} and state["Type"] == "Choice" and state["Default"] == "Failure"
              and isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict) and set(choices[0]) == {"Condition", "Next"}
              and choices[0]["Next"] == target, "P3C2 added choice " + name)
    check(states[P3C2_CLASSIFIER]["Choices"][0]["Condition"] == P3C2_CLASSIFIED, "P3C2 refresh classifier")
    release, existing = states[P3C2_RELEASE], states.get("Release")
    check(isinstance(existing, dict) and release.get("Next") == P3C2_END
          and {key: value for key, value in release.items() if key != "Next"} == {key: value for key, value in existing.items() if key != "Next"},
          "P3C2 fenced release")
    end = states[P3C2_END]
    check(set(end) <= {"Type", "Comment", "Output"} and end.get("Type") == "Succeed" and end.get("Output") == {"outcome": "refresh-superseded"}, "P3C2 superseded end")
    catch = states[P3C2_RECORD].get("Catch")
    check(isinstance(catch, list) and len(catch) == 2 and catch[1] == {"ErrorEquals": ["States.ALL"], "Next": "Failure"}
          and isinstance(catch[0], dict) and set(catch[0]) == {"ErrorEquals", "Assign", "Next"} and catch[0]["ErrorEquals"] == ["DynamoDb.TransactionCanceledException"]
          and catch[0]["Next"] == P3C2_CLASSIFIER and isinstance(catch[0]["Assign"], dict) and set(catch[0]["Assign"]) == {"refreshError", "refreshCause"},
          "P3C2 record catch")


def p3c2_previous(definition):
    """The definition the reviewed one replaces: without the new states and the first catch of RecordHealthFailure."""
    document = json.loads(json.dumps(definition))
    states = document["States"]
    for name in P3C2_ADDED:
        del states[name]
    states[P3C2_RECORD]["Catch"] = states[P3C2_RECORD]["Catch"][1:]
    return document


def validate_p3c2(plan, rendered, grants, read_back, ignores=None):
    """0 add / 1 change / 0 destroy on the state P3-c1 left: od_standby alone updates in place, definition only, from
    exactly the definition P3-c1 applied to the reviewed source. Every other resource and output no-op, and no drift
    beyond the allow-list except the desired image parameter written again with the same SHA it was read back with."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3C2", updating={P3C2_STANDBY})
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == {P3C2_STANDBY}, "P3C2 exact updates")
    check(set(managed) == set(prior_managed), "P3C2 all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C2 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C2 existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "P3C2")
    before, after = p3a3_update(managed, prior, P3C2_STANDBY, set())
    check(p3a2_changed_keys(before, after) == {"definition"}, "P3C2 machine changed fields")
    old, new = strict_json(before["definition"]), strict_json(after["definition"])
    check(new == strict_json(rendered["resources"][P3C2_STANDBY]["definition"]), "P3C2 machine reviewed definition")
    old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
    check(set(new_states) - set(old_states) == P3C2_ADDED and set(old_states) <= set(new_states), "P3C2 added states")
    check({name for name in old_states if old_states[name] != new_states[name]} == {P3C2_RECORD}, "P3C2 changed states")
    p3c2_reviewed(new_states)
    check(p3c2_previous(new) == old, "P3C2 definition changes beyond the reviewed states")
    cutover_tail(plan, managed, "P3C2")
    undrifted = p3c1_desired(plan, prior_managed, read_back)
    drift_check(undrifted)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "p3c2", "creates": 0, "changes": len(changed), "destroys": 0,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}


def p3c3_day_update(state):
    """The one update of the day item in a fenced transaction of the launch loop breaker."""
    updates = [item["Update"] for item in state["Arguments"]["TransactItems"] if "Update" in item and item["Update"].get("Key") == P3C3_DAY_KEY]
    check(len(updates) == 1, "P3C3 day update")
    return updates[0]


def p3c3_branch(states, target):
    """The one Supervision branch to `target`."""
    branches = [choice for choice in states["Supervision"]["Choices"] if choice.get("Next") == target]
    check(len(branches) == 1, "P3C3 supervision branch " + target)
    return branches[0]


def p3c3_profile(states):
    """The Spot instance profile the definition already names in FailbackIdentity (unchanged since P3-c1)."""
    profiles = set(re.findall(r"IamInstanceProfile\.Arn='([^']*)'", states["FailbackIdentity"]["Choices"][0]["Condition"]))
    check(len(profiles) == 1, "P3C3 spot instance profile")
    return profiles.pop()


def p3c3_fresh(text):
    """The reviewed text on the reads taken under the lease."""
    return re.sub(r"\$(" + "|".join(P3C3_FRESH) + r")\b", lambda match: "$" + P3C3_FRESH[match.group(1)], text)


def p3c3_cooldown_path(states):
    """The one PathChoice branch of the cooldown."""
    branches = [choice for choice in states["PathChoice"]["Choices"] if choice.get("Condition") == P3C3_COOLDOWN_BRANCH]
    check(len(branches) == 1, "P3C3 cooldown path")
    return branches[0]


def p3c3_reviewed(address, states):
    """What the gate reads in the new content itself. origin_guard: the tally is a Pass between the day read and the
    fenced day update, which writes only the reviewed attributes. od_standby: the candidate read is a read only of the
    control table with the usual bounded retry that fails closed, and the resume, cooldown, cooldown end and reset are
    the reviewed ones. Under the lease the cooldown path reads the control table the same way, then evaluates the same
    cooldown condition on those reads; otherwise it releases the lease as Release does and ends."""
    if address == P3C3_GUARD:
        check(states["LaunchTally"] == {"Type": "Pass", "Assign": {"launchTally": P3C3_TALLY}, "Next": "RecordLaunchDay"}, "P3C3 launch tally")
        check(states["ReadLaunchDay"].get("Next") == "LaunchTally", "P3C3 launch day read")
        update = p3c3_day_update(states["RecordLaunchDay"])
        check({key: update.get(key) for key in ("UpdateExpression", "ExpressionAttributeValues")} == P3C3_LAUNCH_DAY["after"], "P3C3 launch day record")
        return
    hold = states["ReadHold"]
    check(hold.get("Next") == "ReadCandidateRecord", "P3C3 hold read")
    check(states["ReadCandidateRecord"] == {"Type": "Task", "Resource": "arn:aws:states:::dynamodb:getItem",
                                            "Arguments": {"TableName": hold["Arguments"]["TableName"], "Key": {"pk": {"S": P3C3_CANDIDATE_KEY}}, "ConsistentRead": True},
                                            "Next": "ActionChoice", "Retry": P3C2_READ_RETRY, "Assign": P3C3_CANDIDATE_ASSIGN, "TimeoutSeconds": 60,
                                            "Catch": [{"ErrorEquals": ["States.ALL"], "Next": "Failure"}]}, "P3C3 candidate read")
    check(p3c3_branch(states, "ResumePath")["Condition"] == P3C3_RESUME["after"], "P3C3 resume condition")
    cooldown = P3C3_COOLDOWN["after"].replace(P3C3_PROFILE, p3c3_profile(states))
    check(p3c3_branch(states, "CooldownPath")["Condition"] == cooldown, "P3C3 cooldown condition")
    check(p3c3_cooldown_path(states)["Next"] == "ReadCooldownDay" and states["ReadCooldownInstances"].get("Next") == "ReadCooldownRecord", "P3C3 lease reads order")
    for name, key, variable, value, following in P3C3_LEASE_READS:
        check(states[name] == {"Type": "Task", "Resource": "arn:aws:states:::dynamodb:getItem",
                               "Arguments": {"TableName": hold["Arguments"]["TableName"], "Key": {"pk": {"S": key or p3c3_fresh(P3C3_CANDIDATE_KEY)}}, "ConsistentRead": True},
                               "Next": following, "Retry": P3C2_READ_RETRY, "Assign": {variable: value}, "TimeoutSeconds": 60,
                               "Catch": [{"ErrorEquals": ["States.ALL"], "Next": "Failure"}]}, "P3C3 lease read " + name)
    check(states["CooldownRecheck"] == {"Type": "Choice", "Choices": [{"Condition": p3c3_fresh(cooldown), "Next": "CooldownReIpGate"}], "Default": "ReleaseCooldownSuperseded"},
          "P3C3 cooldown recheck")
    check(states["ReleaseCooldownSuperseded"] == {**states["Release"], "Next": "CooldownSuperseded"} and states["CooldownSuperseded"] == P3C3_SUPERSEDED, "P3C3 cooldown superseded")
    check(p3c3_day_update(states["RecordCooldown"]).get("ExpressionAttributeValues") == P3C3_UNTIL["after"], "P3C3 cooldown end")
    reset = p3c3_day_update(states["ResetCooldown"])
    check({key: reset.get(key) for key in ("UpdateExpression", "ExpressionAttributeValues")} == P3C3_RESET["after"], "P3C3 cooldown reset")


def p3c3_previous(address, definition):
    """The definition the reviewed one replaces: the new states removed and every reviewed piece back to its before."""
    document = json.loads(json.dumps(definition))
    states = document["States"]
    if address == P3C3_GUARD:
        del states["LaunchTally"]
        states["ReadLaunchDay"]["Next"] = "RecordLaunchDay"
        p3c3_day_update(states["RecordLaunchDay"]).update(P3C3_LAUNCH_DAY["before"])
    else:
        del states["ReadCandidateRecord"]
        for name in ("ReadCooldownDay", "ReadCooldownHold", "ReadCooldownMode", "ReadCooldownRecord", "CooldownRecheck", "ReleaseCooldownSuperseded", "CooldownSuperseded"):
            del states[name]
        states["ReadHold"]["Next"] = "ActionChoice"
        p3c3_cooldown_path(states)["Next"] = "ReadCooldownGroup"
        states["ReadCooldownInstances"]["Next"] = "CooldownReIpGate"
        p3c3_branch(states, "ResumePath")["Condition"] = P3C3_RESUME["before"]
        p3c3_branch(states, "CooldownPath")["Condition"] = P3C3_COOLDOWN["before"]
        p3c3_day_update(states["RecordCooldown"])["ExpressionAttributeValues"] = P3C3_UNTIL["before"]
        p3c3_day_update(states["ResetCooldown"]).update(P3C3_RESET["before"])
    return document


def validate_p3c3(plan, rendered, grants, read_back, ignores=None):
    """0 add / 2 change / 0 destroy on the state P3-c2 left: origin_guard and od_standby update in place, definition
    only, from exactly the definitions P3-c2 left to the reviewed source. Every other resource and output no-op, and no
    drift beyond the allow-list except the desired image parameter written again with the same SHA it was read back with."""
    updating = {P3C3_GUARD, P3C3_STANDBY}
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3C3", updating=updating)
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == updating, "P3C3 exact updates")
    check(set(managed) == set(prior_managed), "P3C3 all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C3 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C3 existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "P3C3")
    for address in sorted(updating):
        before, after = p3a3_update(managed, prior, address, set())
        check(p3a2_changed_keys(before, after) == {"definition"}, "P3C3 machine changed fields " + address)
        old, new = strict_json(before["definition"]), strict_json(after["definition"])
        check(new == strict_json(rendered["resources"][address]["definition"]), "P3C3 machine reviewed definition " + address)
        old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
        check(set(new_states) - set(old_states) == P3C3_ADDED[address] and set(old_states) <= set(new_states), "P3C3 added states " + address)
        check({name for name in old_states if old_states[name] != new_states[name]} == P3C3_CHANGED[address], "P3C3 changed states " + address)
        p3c3_reviewed(address, new_states)
        check(p3c3_previous(address, new) == old, "P3C3 definition changes beyond the reviewed states " + address)
    cutover_tail(plan, managed, "P3C3")
    refreshed = p3c1_desired(plan, prior_managed, read_back)
    drift_check(refreshed)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "p3c3", "creates": 0, "changes": len(changed), "destroys": 0,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}


def spotmix_leaf(values, path):
    """The value at a "/a/0/b" path of the planned values, None when any step is missing."""
    for step in path.strip("/").split("/"):
        if isinstance(values, list) and step.isdigit() and int(step) < len(values):
            values = values[int(step)]
        elif isinstance(values, dict):
            values = values.get(step)
        else:
            return None
    return values


def spotmix_template(managed, prior):
    """The template: instance_market_options removed and the next version, nothing else."""
    resource, change = managed[SPOTMIX_TEMPLATE], managed[SPOTMIX_TEMPLATE]["change"]
    check(change.get("actions") == ["update"] and not change.get("importing") and not resource.get("previous_address"), "SPOTMIX template update in place")
    before, after = change.get("before"), change.get("after")
    check(isinstance(before, dict) and before == prior[SPOTMIX_TEMPLATE].get("values") and isinstance(after, dict), "SPOTMIX template not bound to refreshed state")
    check(unknown_leaves(change.get("after_unknown")) == {"/latest_version"}, "SPOTMIX template unknown")
    check(p3a2_changed_keys(before, after) == {"instance_market_options", "latest_version"}, "SPOTMIX template changed fields")
    check(before.get("latest_version") == SPOTMIX_VERSION and after.get("latest_version") is None, "SPOTMIX template version")
    check(before.get("instance_market_options") == SPOTMIX_MARKET and after.get("instance_market_options") in SPOTMIX_EMPTY, "SPOTMIX template market")
    check(before.get("name") == SPOTMIX_NAME, "SPOTMIX template identity")


def spotmix_group(managed, prior):
    """The group: the reviewed MixedInstancesPolicy on the same template, nothing else. The refreshed launch_template
    reference (version 5 of the template) stays in after exactly as it was: the provider keeps it computed and does not
    send it. Every setting the policy has is read: two types in the source order, all Spot, no max price, no weights."""
    resource, change = managed[SPOTMIX_GROUP], managed[SPOTMIX_GROUP]["change"]
    check(change.get("actions") == ["update"] and not change.get("importing") and not resource.get("previous_address"), "SPOTMIX group update in place")
    before, after = change.get("before"), change.get("after")
    check(isinstance(before, dict) and before == prior[SPOTMIX_GROUP].get("values") and isinstance(after, dict), "SPOTMIX group not bound to refreshed state")
    # At rest, and the update keeps it: the runtime owns the capacity, and this plan neither reads nor sets another.
    check(before.get("desired_capacity") == 0 and after.get("desired_capacity") == 0, "SPOTMIX group desired")
    check(p3a2_changed_keys(before, after) == {"mixed_instances_policy"}, "SPOTMIX group changed fields")
    check((before.get("min_size"), before.get("max_size"), before.get("capacity_rebalance"), before.get("instance_refresh")) == (0, 2, False, []), "SPOTMIX group settings")
    template = before.get("launch_template")
    check(isinstance(template, list) and len(template) == 1 and isinstance(template[0], dict) and isinstance(template[0].get("id"), str) and template[0]["id"] != ""
          and template[0] == {"id": template[0]["id"], "name": SPOTMIX_NAME, "version": str(SPOTMIX_VERSION)}
          and before.get("mixed_instances_policy") in SPOTMIX_EMPTY and after.get("launch_template") == template, "SPOTMIX group template reference")
    unknown = unknown_leaves(change.get("after_unknown"))
    check(SPOTMIX_UNKNOWN in unknown and unknown - {SPOTMIX_UNKNOWN} <= set(SPOTMIX_COMPUTED), "SPOTMIX group unknown")
    for path, value in SPOTMIX_COMPUTED.items():
        check(path in unknown or spotmix_leaf(after, path) in (None, value), "SPOTMIX group computed " + path)
    policy = after.get("mixed_instances_policy")
    check(isinstance(policy, list) and len(policy) == 1 and isinstance(policy[0], dict) and set(policy[0]) == {"instances_distribution", "launch_template"}, "SPOTMIX policy shape")
    distribution, launch = policy[0]["instances_distribution"], policy[0]["launch_template"]
    check(isinstance(distribution, list) and len(distribution) == 1 and isinstance(distribution[0], dict)
          and {key: distribution[0].get(key) for key in SPOTMIX_DISTRIBUTION} == SPOTMIX_DISTRIBUTION, "SPOTMIX distribution")
    check(distribution[0].get("spot_max_price") in SPOTMIX_EMPTY and set(distribution[0]) <= set(SPOTMIX_DISTRIBUTION) | {"spot_max_price", "on_demand_allocation_strategy", "spot_instance_pools"},
          "SPOTMIX distribution extras")
    check(isinstance(launch, list) and len(launch) == 1 and isinstance(launch[0], dict) and set(launch[0]) == {"launch_template_specification", "override"}, "SPOTMIX launch shape")
    specification = launch[0]["launch_template_specification"]
    check(isinstance(specification, list) and len(specification) == 1 and isinstance(specification[0], dict)
          and specification[0].get("launch_template_id") == template[0]["id"] and specification[0].get("version") is None
          and set(specification[0]) <= {"launch_template_id", "launch_template_name", "version"}, "SPOTMIX template specification")
    overrides = launch[0]["override"]
    check(isinstance(overrides, list) and [entry.get("instance_type") if isinstance(entry, dict) else None for entry in overrides] == SPOTMIX_TYPES, "SPOTMIX instance types")
    check(all(value in SPOTMIX_EMPTY for entry in overrides for key, value in entry.items() if key != "instance_type"), "SPOTMIX override extras")


def spotmix_configuration(plan):
    """The source the plan was made from: the group sets no top-level launch_template (the provider keeps the refreshed
    one only because it is computed) and no launch configuration, and its one policy names the template by its id and
    latest version."""
    configuration = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "SPOTMIX configuration")
    expressions = configuration.get(SPOTMIX_GROUP, {}).get("expressions")
    check(isinstance(expressions, dict) and "launch_template" not in expressions and "launch_configuration" not in expressions,
          "SPOTMIX configuration launch_template")
    policy = expressions.get("mixed_instances_policy")
    launch = policy[0].get("launch_template") if isinstance(policy, list) and len(policy) == 1 and isinstance(policy[0], dict) else None
    specification = launch[0].get("launch_template_specification") if isinstance(launch, list) and len(launch) == 1 and isinstance(launch[0], dict) else None
    check(specification == [{"launch_template_id": {"references": [SPOTMIX_TEMPLATE + ".id", SPOTMIX_TEMPLATE]},
                             "version": {"references": [SPOTMIX_TEMPLATE + ".latest_version", SPOTMIX_TEMPLATE]}}],
          "SPOTMIX configuration template specification")


def spotmix_night(plan, prior_managed):
    """The plan without the runtime's night drift of the two capacities, once each drift is checked: one entry per
    address, an update with no unknown, bound to the refreshed state, exactly that one field from 1 to 0. Then the
    refreshed state at rest beyond the group: the API service DAEMON at 0, the On-Demand host and RDS stopped. Every
    other drift is left in the plan for the shared check."""
    drifts = plan.get("resource_drift", [])
    night = [drift for drift in drifts if isinstance(drift, dict) and drift.get("address") in SPOTMIX_NIGHT] if isinstance(drifts, list) else []
    for address, field in SPOTMIX_NIGHT.items():
        entries = [drift for drift in night if drift.get("address") == address]
        check(len(entries) <= 1, "SPOTMIX night drift duplicate")
        for drift in entries:
            change = drift.get("change", {})
            before, after = change.get("before"), change.get("after")
            check(change.get("actions") == ["update"] and not change.get("after_unknown") and not change.get("importing") and not drift.get("previous_address"),
                  "SPOTMIX night drift action/unknown")
            check(isinstance(before, dict) and isinstance(after, dict) and after == prior_managed[address].get("values"), "SPOTMIX night drift refreshed binding")
            check({key for key in set(before) | set(after) if before.get(key) != after.get(key)} == {field} and (before.get(field), after.get(field)) == (1, 0),
                  "SPOTMIX night drift " + field)
    service = prior_managed[SPOTMIX_SERVICE].get("values", {})
    check((service.get("scheduling_strategy"), service.get("desired_count")) == ("DAEMON", 0), "SPOTMIX at rest service")
    check((prior_managed["aws_instance.demo"].get("values", {}).get("instance_state"), prior_managed["aws_db_instance.demo"].get("values", {}).get("status")) == ("stopped", "stopped"),
          "SPOTMIX at rest hosts")
    # Malformed drift is left to the shared check, which refuses it.
    return {**plan, "resource_drift": [drift for drift in drifts if not any(drift is entry for entry in night)]} if night else plan


def validate_spot_mixed(plan, rendered, grants, read_back, ignores=None):
    """0 add / 2 change / 0 destroy on the state P3-c3 left (#155 Stage 1): the Spot template and group update in place
    to the reviewed MixedInstancesPolicy. The template version output follows the template; every other resource and
    output no-op. Made at rest: the runtime's night drift of the two capacities is checked and taken out here, and no other
    drift beyond the allow-list except the desired image parameter written again with the same SHA."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "SPOTMIX")
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == {SPOTMIX_TEMPLATE, SPOTMIX_GROUP}, "SPOTMIX exact updates")
    check(set(managed) == set(prior_managed), "SPOTMIX all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "SPOTMIX existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "SPOTMIX existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "SPOTMIX")
    spotmix_template(managed, prior)
    spotmix_group(managed, prior)
    spotmix_configuration(plan)
    planned_check(plan, managed, "SPOTMIX")
    outputs = plan.get("output_changes")
    version = outputs.get(SPOTMIX_OUTPUT) if isinstance(outputs, dict) else None
    check(isinstance(version, dict) and version.get("actions") == ["update"] and version.get("before") == SPOTMIX_VERSION and version.get("after_unknown") is True, "SPOTMIX version output")
    check(all(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown")
              for name, value in outputs.items() if name != SPOTMIX_OUTPUT), "SPOTMIX output changed")
    others = lambda values: {name: value for name, value in values.items() if name != SPOTMIX_OUTPUT}
    planned_outputs = plan.get("planned_values", {}).get("outputs", {})
    check(others(planned_outputs) == others(plan.get("prior_state", {}).get("values", {}).get("outputs", {})) and "value" not in planned_outputs.get(SPOTMIX_OUTPUT, {}),
          "SPOTMIX output snapshot changed")
    settled = p3c1_desired(spotmix_night(plan, prior_managed), prior_managed, read_back)
    drift_check(settled)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "spot-mixed", "creates": 0, "changes": len(changed), "destroys": 0,
            "instance_types": SPOTMIX_TYPES, "spot_allocation_strategy": SPOTMIX_DISTRIBUTION["spot_allocation_strategy"],
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}



def p3c4_reviewed(states):
    """What the gate reads in the new content itself: the pick of the one healthy Spot, three consistent reads with the
    usual bounded retry that fail closed, a pre-lease policy that is PromotionPolicy itself and falls back to the prepare,
    the promote-spot request marked as this recovery, and the two new branches in place."""
    check(states["UnheldSpot"] == P3C4_PICK, "P3C4 pick")
    for name, key, variable, nxt in P3C4_READS:
        state = states[name]
        check(state == {"Type": "Task", "Resource": "arn:aws:states:::dynamodb:getItem", "Arguments": {"TableName": states["ReadPromotion"]["Arguments"]["TableName"],
                                                                                                    "Key": {"pk": {"S": key}}, "ConsistentRead": True},
                        "Next": nxt, "Retry": P3C2_READ_RETRY, "Assign": {variable: "{% $exists($states.result.Item) ? $states.result.Item : {} %}"},
                        "TimeoutSeconds": 60, "Catch": [{"ErrorEquals": ["States.ALL"], "Next": "Failure"}]}, "P3C4 added read " + name)
    policy = states["UnheldSpotPolicy"]
    check(policy == {"Type": "Choice", "Choices": [{"Condition": states["PromotionPolicy"]["Choices"][0]["Condition"], "Next": "RecoverUnheld"}],
                     "Default": "BootstrapPrepare"}, "P3C4 policy")
    check(states["RecoverUnheld"] == P3C4_RECOVER, "P3C4 recovery request")
    reconcile = states["Reconcile"]["Choices"]
    index = [choice.get("Next") for choice in reconcile].index("UnheldSpot")
    profile = re.search(r"IamInstanceProfile\.Arn='([^']+)'", states["TargetPrecheck"]["Choices"][0]["Condition"])
    check(profile is not None and reconcile[index] == {"Condition": p3c4_eligible(profile.group(1)), "Next": "UnheldSpot"}
          and reconcile[index + 1].get("Next") == "BootstrapPrepare", "P3C4 reconcile branch")
    stable = states["StablePromotionPolicy"]["Choices"]
    check(len(stable) == 3 and stable[0].get("Next") == "AbortOdMode" and stable[1] == P3C4_STABLE_GUARD, "P3C4 stable branch")


def p3c4_previous(definition):
    """The definition the reviewed one replaces: without the new states and the two new branches."""
    document = json.loads(json.dumps(definition))
    states = document["States"]
    for name in P3C4_ADDED:
        del states[name]
    states["Reconcile"]["Choices"] = [choice for choice in states["Reconcile"]["Choices"] if choice.get("Next") != "UnheldSpot"]
    states["StablePromotionPolicy"]["Choices"] = [choice for choice in states["StablePromotionPolicy"]["Choices"] if choice != P3C4_STABLE_GUARD]
    return document


def validate_p3c4(plan, rendered, grants, read_back, ignores=None):
    """0 add / 1 change / 0 destroy on the state P3-c3 left: origin_guard alone updates in place, definition only, from
    exactly the definition P3-c3 applied to the reviewed source. Every other resource and output no-op, and no drift
    beyond the allow-list except the desired image parameter written again with the same SHA it was read back with."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3C4", updating={P3C4_GUARD})
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == {P3C4_GUARD}, "P3C4 exact updates")
    check(set(managed) == set(prior_managed), "P3C4 all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C4 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C4 existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "P3C4")
    before, after = p3a3_update(managed, prior, P3C4_GUARD, set())
    check(p3a2_changed_keys(before, after) == {"definition"}, "P3C4 machine changed fields")
    old, new = strict_json(before["definition"]), strict_json(after["definition"])
    check(new == strict_json(rendered["resources"][P3C4_GUARD]["definition"]), "P3C4 machine reviewed definition")
    old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
    check(set(new_states) - set(old_states) == P3C4_ADDED and set(old_states) <= set(new_states), "P3C4 added states")
    check({name for name in old_states if old_states[name] != new_states[name]} == P3C4_CHANGED, "P3C4 changed states")
    p3c4_reviewed(new_states)
    check(p3c4_previous(new) == old, "P3C4 definition changes beyond the reviewed states")
    cutover_tail(plan, managed, "P3C4")
    settled = p3c1_desired(plan, prior_managed, read_back)
    drift_check(settled)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "p3c4", "creates": 0, "changes": len(changed), "destroys": 0,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}

# P3-c5 (#124) changes origin_guard alone, on the definition P3-c4 left: a promote-od child skips WaitStable only when the
# Spot holder has an interruption or terminating signal of the last 10 minutes and nothing else can change the outcome,
# confirms that once under the lease, and otherwise waits as before. It adds five states, moves three edges and one
# variable, and widens the associate retry to the deleted interface of that confirmed holder; nothing else.
P3C5_GUARD = P3C1_GUARD
P3C5_ADDED = frozenset({"StableSkipChoice", "SkipStable", "StableSkipConfirm", "StableSkipConfirmed", "StableSkipRevoked"})
P3C5_CHANGED = frozenset({"Init", "Dispatch", "ReadHolderRecord", "ClassifyAssociateError"})
P3C5_HOLDER_BEFORE = "($holder = '' or $instances[InstanceId=$holder][0].State.Name in ['shutting-down','terminated'])"
P3C5_HOLDER_AFTER = ("(($holder = '' or $instances[InstanceId=$holder][0].State.Name in ['shutting-down','terminated'])"
                     " or ($stableSkip = 'confirmed' and $holder in $group.Instances.InstanceId and $instances[InstanceId=$holder][0].InstanceLifecycle = 'spot'"
                     " and ($exists($holderRecord.interruptionAt.N) or $exists($holderRecord.terminatingAt.N))))")
# Each clause the skip needs, read in the condition itself with what bounds it on both sides (so no clause can be
# extended in place): the child and its target, the Spot holder, a recent signal, the API stopped, and the On-Demand
# host ready in this boot. The condition has no disjunction, so none of them can be bypassed.
P3C5_SKIP_CLAUSES = ("{% $request.intent='promote-od' and $mode.state.S='failover-prep' and $target='",
                     " and $holder!='' and $holder!='",
                     " and $holder in $group.Instances.InstanceId and $instances[InstanceId=$holder][0].State.Name='running' and ",
                     " and $instances[InstanceId=$holder][0].InstanceLifecycle='spot' and ",
                     "; $signalAt>0 and $signalAt<=$millis() and $millis()-$signalAt<600000) and ",
                     " and $service.DesiredCount=0 and $service.RunningCount=0 and $service.PendingCount=0 and ",
                     " and $ready.sha.S=$liveSha and $ready.taskDefinition.S=$tdArn and $number($ready.validUntil.N)>$millis() and ",
                     " and $number($ready.readyAt.N)>=$number($tickDay.odStartedAt.N) %}")


def p3c5_mark(value, nxt):
    return {"Type": "Pass", "Assign": {"stableSkip": value}, "Next": nxt}


def p3c5_reviewed(states):
    """What the gate reads in the new content itself: the skip condition with every clause, the same condition again under
    the lease, the three marks and where each leads, the edges moved, and the retry clause bound to the confirmed skip."""
    choice = states["StableSkipChoice"]
    check(isinstance(choice.get("Choices"), list) and len(choice["Choices"]) == 1 and set(choice) == {"Type", "Choices", "Default"}
          and choice["Type"] == "Choice" and choice["Default"] == "WaitStable" and choice["Choices"][0].get("Next") == "SkipStable", "P3C5 skip choice")
    condition = choice["Choices"][0].get("Condition")
    check(isinstance(condition, str) and condition.startswith(P3C5_SKIP_CLAUSES[0]) and condition.endswith(P3C5_SKIP_CLAUSES[-1])
          and all(condition.count(clause) == 1 for clause in P3C5_SKIP_CLAUSES) and " or " not in condition, "P3C5 skip condition")
    check(states["StableSkipConfirm"] == {"Type": "Choice", "Choices": [{"Condition": "{% $stableSkip!='pending' %}", "Next": "StablePromotionPolicy"},
                                                                        {"Condition": condition, "Next": "StableSkipConfirmed"}],
                                          "Default": "StableSkipRevoked"}, "P3C5 confirm")
    check(states["SkipStable"] == p3c5_mark("pending", "ReReadTarget") and states["StableSkipConfirmed"] == p3c5_mark("confirmed", "StablePromotionPolicy")
          and states["StableSkipRevoked"] == p3c5_mark("revoked", "WaitStable"), "P3C5 marks")
    check(states["Dispatch"].get("Default") == "StableSkipChoice" and states["ReadHolderRecord"].get("Next") == "StableSkipConfirm"
          and states["Init"]["Assign"].get("stableSkip") == "", "P3C5 edges")
    check(states["ClassifyAssociateError"]["Choices"][0]["Condition"].count(P3C5_HOLDER_AFTER) == 1, "P3C5 associate retry")


def p3c5_previous(definition):
    """The definition the reviewed one replaces: without the five states, with the edges, the variable and the retry clause
    as P3-c4 left them."""
    document = json.loads(json.dumps(definition))
    states = document["States"]
    for name in P3C5_ADDED:
        del states[name]
    states["Dispatch"]["Default"] = "WaitStable"
    states["ReadHolderRecord"]["Next"] = "StablePromotionPolicy"
    del states["Init"]["Assign"]["stableSkip"]
    choice = states["ClassifyAssociateError"]["Choices"][0]
    choice["Condition"] = choice["Condition"].replace(P3C5_HOLDER_AFTER, P3C5_HOLDER_BEFORE)
    return document


def validate_p3c5(plan, rendered, grants, read_back, ignores=None):
    """0 add / 1 change / 0 destroy on the state P3-c4 left: origin_guard alone updates in place, definition only, from
    exactly the definition P3-c4 applied to the reviewed source. Every other resource and output no-op, and no drift
    beyond the allow-list except the desired image parameter written again with the same SHA it was read back with."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3C5", updating={P3C5_GUARD})
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == {P3C5_GUARD}, "P3C5 exact updates")
    check(set(managed) == set(prior_managed), "P3C5 all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C5 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C5 existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "P3C5")
    before, after = p3a3_update(managed, prior, P3C5_GUARD, set())
    check(p3a2_changed_keys(before, after) == {"definition"}, "P3C5 machine changed fields")
    old, new = strict_json(before["definition"]), strict_json(after["definition"])
    check(new == strict_json(rendered["resources"][P3C5_GUARD]["definition"]), "P3C5 machine reviewed definition")
    old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
    check(set(new_states) - set(old_states) == P3C5_ADDED and set(old_states) <= set(new_states), "P3C5 added states")
    check({name for name in old_states if old_states[name] != new_states[name]} == P3C5_CHANGED, "P3C5 changed states")
    p3c5_reviewed(new_states)
    check(p3c5_previous(new) == old, "P3C5 definition changes beyond the reviewed states")
    cutover_tail(plan, managed, "P3C5")
    settled = p3c1_desired(plan, prior_managed, read_back)
    drift_check(settled)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "p3c5", "creates": 0, "changes": len(changed), "destroys": 0,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}


def bundle_update(managed, prior, address, unknown):
    """One of the three: an update in place, bound to the refreshed state, with exactly these unknown leaves."""
    resource, change = managed[address], managed[address]["change"]
    check(change.get("actions") == ["update"] and not change.get("importing") and not resource.get("previous_address"), "BUNDLE update in place " + address)
    before, after = change.get("before"), change.get("after")
    check(isinstance(before, dict) and before == prior[address].get("values") and isinstance(after, dict), "BUNDLE not bound to refreshed state " + address)
    check(unknown_leaves(change.get("after_unknown")) == unknown, "BUNDLE unknown " + address)
    return before, after


def bundle_object(managed, prior):
    """The bundle object: the new archive digest and a new S3 version, on the same bucket and key; nothing else."""
    before, after = bundle_update(managed, prior, BUNDLE_OBJECT, {"/version_id"})
    check(p3a2_changed_keys(before, after) == {"source_hash", "version_id"}, "BUNDLE object changed fields")
    digests = (before.get("source_hash"), after.get("source_hash"))
    check(all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) for value in digests), "BUNDLE object digest")
    check(isinstance(before.get("version_id"), str) and before["version_id"] not in ("", "null"), "BUNDLE object version")
    check({key: before.get(key) for key in BUNDLE_FIXED} == BUNDLE_FIXED and isinstance(before.get("bucket"), str) and before["bucket"] != "", "BUNDLE object identity")
    return before, after


def bundle_lines(user_data):
    """A template's loader as lines, or None."""
    try:
        return base64.b64decode(user_data, validate=True).decode().split("\n")
    except (ValueError, UnicodeDecodeError):
        return None


def bundle_loader(user_data, bundle):
    """The loader the template runs today fetches exactly this bundle object: each pin line once, with its value. Returns
    its lines."""
    lines = bundle_lines(user_data)
    check(lines is not None, "BUNDLE loader encoding")
    for field, prefix in BUNDLE_PINS.items():
        check([line for line in lines if line.startswith(prefix)] == [prefix + '"' + bundle[field] + '"'], "BUNDLE loader pin " + field)
    return lines


def bundle_template(managed, prior, bundle, version=BUNDLE_TEMPLATE_VERSION):
    """The template: a new loader and its next version, nothing else. The loader it replaces pinned the bundle object
    being replaced; the new one is unknown until the new S3 version exists."""
    before, after = bundle_update(managed, prior, BUNDLE_TEMPLATE, {"/latest_version", "/user_data"})
    check(p3a2_changed_keys(before, after) == {"latest_version", "user_data"}, "BUNDLE template changed fields")
    check(before.get("latest_version") == version and before.get("name") == SPOTMIX_NAME and before.get("instance_market_options") in SPOTMIX_EMPTY
          and isinstance(before.get("id"), str) and before["id"] != "" and isinstance(before.get("user_data"), str), "BUNDLE template identity")
    bundle_loader(before["user_data"], bundle)
    return before["id"]


def bundle_policy(values):
    """The group's MixedInstancesPolicy without the template version (a copy)."""
    policy = json.loads(json.dumps(values["mixed_instances_policy"]))
    spotmix_leaf({"mixed_instances_policy": policy}, SPOTMIX_SPEC).pop("version", None)
    return policy


def bundle_group(managed, prior, template, version=BUNDLE_TEMPLATE_VERSION):
    """The group: the #155 Stage 1 MixedInstancesPolicy names the template's next version, nothing else changes. The
    capacity the runtime owns stays as refreshed: this plan neither reads nor sets another."""
    before, after = bundle_update(managed, prior, BUNDLE_GROUP, {SPOTMIX_UNKNOWN})
    check(p3a2_changed_keys(before, after) == {"mixed_instances_policy"}, "BUNDLE group changed fields")
    check(before.get("desired_capacity") in (0, 1), "BUNDLE group desired")
    check((before.get("min_size"), before.get("max_size"), before.get("capacity_rebalance"), before.get("instance_refresh")) == (0, 2, False, [])
          and before.get("launch_template") in SPOTMIX_EMPTY, "BUNDLE group settings")
    distribution, overrides = spotmix_leaf(before, SPOTMIX_DIST), spotmix_leaf(before, SPOTMIX_POLICY + "launch_template/0/override")
    check(isinstance(distribution, dict) and {key: distribution.get(key) for key in SPOTMIX_DISTRIBUTION} == SPOTMIX_DISTRIBUTION
          and isinstance(overrides, list) and [entry.get("instance_type") if isinstance(entry, dict) else None for entry in overrides] == SPOTMIX_TYPES, "BUNDLE group policy")
    old, new = spotmix_leaf(before, SPOTMIX_SPEC), spotmix_leaf(after, SPOTMIX_SPEC)
    check(isinstance(old, dict) and old == {"launch_template_id": template, "launch_template_name": SPOTMIX_NAME, "version": str(version)},
          "BUNDLE group template reference")
    check(isinstance(new, dict) and new.get("version") is None and set(new) <= BUNDLE_SPEC, "BUNDLE group next version")
    check(bundle_policy(before) == bundle_policy(after), "BUNDLE group policy beyond the version")


def bundle_measurement_switch():
    """The measurement switch of the reviewed source: the literal `true` or `false` it is written as, nothing else."""
    _, blocks = exporter.body((exporter.DEMO / BUNDLE_MEASURE_FILE).read_text())
    values = [contents[0][BUNDLE_MEASURE_SWITCH] for kind, labels, contents in blocks if kind == "locals" and BUNDLE_MEASURE_SWITCH in contents[0]]
    check(values in (["true"], ["false"]), "BUNDLE measurement switch")
    return values == ["true"]


def bundle_measurement(managed, prior, production, bundle, version=BUNDLE_MEASURE_VERSION):
    """With the stack on: the measurement template takes a new loader and its next version, nothing else. Its settings
    are the production template's but its own, Spot by its own market options (the production template has none: its
    group's MixedInstancesPolicy asks for Spot), and its loader is the production one, the same bundle pins and no
    Elastic IP, but the cluster, group and hook lines. Its group names that version, nothing else, at the sizes the
    measurement runs leave."""
    before, after = bundle_update(managed, prior, BUNDLE_MEASURE_TEMPLATE, {"/latest_version", "/user_data"})
    check(p3a2_changed_keys(before, after) == {"latest_version", "user_data"}, "BUNDLE measurement template changed fields")
    check((before.get("latest_version"), before.get("default_version")) == (version, BUNDLE_MEASURE_VERSION) and before.get("name") == BUNDLE_MEASURE_NAME
          and before.get("instance_market_options") == SPOTMIX_MARKET and isinstance(before.get("iam_instance_profile"), list)
          and [entry.get("name") if isinstance(entry, dict) else None for entry in before["iam_instance_profile"]] == [BUNDLE_MEASURE_NAME]
          and isinstance(before.get("id"), str) and before["id"] not in ("", production["id"]) and isinstance(before.get("user_data"), str),
          "BUNDLE measurement template identity")
    check({key for key in set(before) | set(production) if before.get(key) != production.get(key)} <= BUNDLE_MEASURE_OWN,
          "BUNDLE measurement template beyond its own settings")
    # The production loader was checked by bundle_template before; here it is only the text to compare with.
    lines, production_lines = bundle_loader(before["user_data"], bundle), bundle_lines(production["user_data"])
    own, theirs = ({prefix: [line for line in text if line.startswith(prefix)] for prefix in BUNDLE_MEASURE_LINES} for text in (lines, production_lines))
    check(own == {prefix: [prefix + '"' + value + '"'] for prefix, value in BUNDLE_MEASURE_LINES.items()}
          and all(theirs[prefix] != own[prefix] for prefix in BUNDLE_MEASURE_LINES), "BUNDLE measurement loader target")
    check(len(lines) == len(production_lines) and all(line == other or any(line.startswith(prefix) and other.startswith(prefix) for prefix in BUNDLE_MEASURE_LINES)
                                                      for line, other in zip(lines, production_lines)), "BUNDLE measurement loader beyond its target")
    check([line for line in lines if line.startswith(P3A2_ALLOCATION_LINE)] == [P3A2_ALLOCATION_LINE + '""'], "BUNDLE measurement loader Elastic IP")
    group, planned = bundle_update(managed, prior, BUNDLE_MEASURE_GROUP, {"/launch_template/0/version"})
    check(p3a2_changed_keys(group, planned) == {"launch_template"}, "BUNDLE measurement group changed fields")
    check((group.get("min_size"), group.get("desired_capacity"), group.get("max_size")) == BUNDLE_MEASURE_SIZES and group.get("name") == BUNDLE_MEASURE_NAME
          and (group.get("capacity_rebalance"), group.get("instance_refresh")) == (False, []) and group.get("mixed_instances_policy") in SPOTMIX_EMPTY,
          "BUNDLE measurement group settings")
    check(group.get("launch_template") == [{"id": before["id"], "name": BUNDLE_MEASURE_NAME, "version": str(version)}],
          "BUNDLE measurement group template reference")
    new = planned.get("launch_template")
    check(isinstance(new, list) and len(new) == 1 and isinstance(new[0], dict) and new[0].get("version") is None
          and {key: value for key, value in new[0].items() if key != "version"} == {"id": before["id"], "name": BUNDLE_MEASURE_NAME}, "BUNDLE measurement group next version")


def bundle_outputs(plan, old, new, version_before=BUNDLE_TEMPLATE_VERSION):
    """The template version and the bundle version follow their resources (unknown); the bundle digest is the new one,
    known. Every other output no-op, and its planned value the prior one."""
    outputs = plan.get("output_changes")
    check(isinstance(outputs, dict) and BUNDLE_OUTPUTS <= set(outputs), "BUNDLE outputs")
    template, version, digest = outputs[BUNDLE_TEMPLATE_OUTPUT], outputs[BUNDLE_VERSION_OUTPUT], outputs[BUNDLE_DIGEST_OUTPUT]
    check(isinstance(template, dict) and template.get("actions") == ["update"] and template.get("before") == version_before
          and template.get("after_unknown") is True, "BUNDLE template version output")
    check(isinstance(version, dict) and version.get("actions") == ["update"] and version.get("before") == old["version_id"]
          and version.get("after_unknown") is True, "BUNDLE version output")
    check(isinstance(digest, dict) and digest.get("actions") == ["update"] and (digest.get("before"), digest.get("after")) == (old["source_hash"], new["source_hash"])
          and digest.get("after_unknown") is False, "BUNDLE digest output")
    check(all(isinstance(value, dict) and value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown")
              for name, value in outputs.items() if name not in BUNDLE_OUTPUTS), "BUNDLE output changed")
    planned = plan.get("planned_values", {}).get("outputs", {})
    others = lambda values: {name: value for name, value in values.items() if name not in BUNDLE_OUTPUTS}
    check(others(planned) == others(plan.get("prior_state", {}).get("values", {}).get("outputs", {})), "BUNDLE output snapshot changed")
    check(all(name in planned and "value" not in planned[name] for name in (BUNDLE_TEMPLATE_OUTPUT, BUNDLE_VERSION_OUTPUT))
          and planned.get(BUNDLE_DIGEST_OUTPUT, {}).get("value") == new["source_hash"], "BUNDLE planned outputs")


def validate_spot_bundle(plan, rendered, grants, read_back, ignores=None, measurement=None):
    """0 add / 3 change / 0 destroy on the state P3-c5 left (#177): the Spot runtime bundle object, the template and the
    group update in place to the rebuilt bundle; with the measurement stack on, 0 / 5 / 0: its template and group follow
    the bundle too. `measurement` is the switch of the reviewed source unless a test gives it. Every definition is the
    reviewed source; every other resource no-op; the three outputs that follow the bundle change, every other output
    no-op. No drift beyond the allow-list except the desired image parameter written again with the same SHA; the group's
    own capacity cannot drift (it is updated), so the plan is made in the posture the last apply recorded."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "BUNDLE")
    measured = BUNDLE_MEASURED if (bundle_measurement_switch() if measurement is None else measurement) else frozenset()
    check(BUNDLE_MEASURED & set(prior_managed) == measured, "BUNDLE measurement switch vs state")
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == {BUNDLE_OBJECT, BUNDLE_TEMPLATE, BUNDLE_GROUP} | measured, "BUNDLE exact updates")
    check(set(managed) == set(prior_managed), "BUNDLE all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "BUNDLE existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "BUNDLE existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "BUNDLE")
    old, new = bundle_object(managed, prior)
    bundle_group(managed, prior, bundle_template(managed, prior, old))
    if measured:
        bundle_measurement(managed, prior, prior_managed[BUNDLE_TEMPLATE]["values"], old)
    planned_check(plan, managed, "BUNDLE")
    bundle_outputs(plan, old, new)
    settled = p3c1_desired(plan, prior_managed, read_back)
    drift_check(settled)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "spot-bundle", "creates": 0, "changes": len(changed), "destroys": 0,
            "bundle_sha256_before": old["source_hash"], "bundle_sha256_after": new["source_hash"], "template_version_before": BUNDLE_TEMPLATE_VERSION,
            "measurement_template_version_before": BUNDLE_MEASURE_VERSION if measured else None,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval; the post-check compares the live bundle with bundle_sha256_after"}


# #203 (N1, 2026-12-21): od_standby moved the mode to failover-prep on the holder's interruption notice it received itself,
# while origin_guard's run for the same notice waited for the lease before it recorded the notice; for 21 s origin_guard
# read failover-prep with no notice and missed PrepareOwnsFailover. On its own holder-loss event od_standby now records the
# notice first (RecordHolderLoss), then moves the mode. od_standby alone changes, by that one state and the one PathChoice
# branch to it, on the state the runtime bundle (#177, spot-bundle) left; the other four machines and every other resource
# stay as that apply left them.
P3C6_STANDBY = P3C1_STANDBY
P3C6_ADDED = frozenset({"RecordHolderLoss"})
P3C6_CHANGED = frozenset({"PathChoice"})
# The branch: a prepare from an event, on exactly the holder-loss events PrepareGate prepares on (its test of an event,
# unchanged by this change, read from it): a manual prepare, a rebalance recommendation or another host never records.
P3C6_GATE_EVENT = " and ($request.trigger!='event' or "
P3C6_BRANCH = "{% $path='prepare' and $request.trigger='event' and ("
# The one write: the notice field of the event's kind on the holder's record, kept when one is already there.
P3C6_SIGNAL = "{% $event.source='aws.ec2' ? 'interruptionAt' : 'terminatingAt' %}"
P3C6_RECORD = {"Key": {"pk": {"S": "{% 'instance#' & $holder %}"}}, "UpdateExpression": "SET #signal = if_not_exists(#signal, :now)",
               "ExpressionAttributeNames": {"#signal": P3C6_SIGNAL}, "ExpressionAttributeValues": {":now": {"N": "{% $string($millis()) %}"}}}
# The state the runtime bundle left: each template at the version after the one spot-bundle replaced.
P3C6_TEMPLATE_VERSION = BUNDLE_TEMPLATE_VERSION + 1
P3C6_MEASURE_VERSION = BUNDLE_MEASURE_VERSION + 1


def p3c6_loss_event(states):
    """PrepareGate's test of an event (a state this change leaves as it was): the text after its `trigger!='event' or `."""
    condition = states["PrepareGate"]["Choices"][0].get("Condition")
    check(isinstance(condition, str) and condition.count(P3C6_GATE_EVENT) == 1 and condition.endswith(") %}"), "P3C6 prepare gate event")
    return condition.split(P3C6_GATE_EVENT, 1)[1][:-len(") %}")]


def p3c6_mode(update):
    """FailoverMode's mode update read as a check: the same condition, names and values, without the state it sets."""
    condition = {key: value for key, value in update.items() if key != "UpdateExpression"}
    condition["ExpressionAttributeValues"] = {key: value for key, value in update["ExpressionAttributeValues"].items() if key not in (":newState", ":updated")}
    return {"ConditionCheck": condition}


def p3c6_lease(lease):
    """FailoverMode's lease update (a copy) under this state's label."""
    lease = json.loads(json.dumps(lease))
    lease["Update"]["ExpressionAttributeValues"][":label"] = {"S": "RecordHolderLoss"}
    return lease


def p3c6_reviewed(states):
    """What the gate reads in the new content itself: the one branch, on PrepareGate's own holder-loss events; the record
    fenced as FailoverMode is (maintenance, the same mode condition, the lease) with its retry, a refusal to the peer check
    and every other error to Failure, then FailoverMode; and its one write, the notice of the event's kind on the holder's
    record, never overwritten."""
    branches = [choice for choice in states["PathChoice"].get("Choices", []) if isinstance(choice, dict) and choice.get("Next") == "RecordHolderLoss"]
    check(branches == [{"Condition": P3C6_BRANCH + p3c6_loss_event(states) + ") %}", "Next": "RecordHolderLoss"}], "P3C6 branch")
    record, failover = states["RecordHolderLoss"], states["FailoverMode"]
    check(set(record) == set(failover) - {"Assign"} and record["Next"] == "FailoverMode"
          and all(record[key] == failover[key] for key in ("Type", "Comment", "Resource", "Retry", "Catch", "TimeoutSeconds")), "P3C6 record task")
    items, fence = record["Arguments"].get("TransactItems"), failover["Arguments"]["TransactItems"]
    check(set(record["Arguments"]) == {"TransactItems"} and isinstance(items, list) and len(items) == len(fence) + 1 == 4, "P3C6 record items")
    check(items[0] == fence[0] and items[1] == p3c6_mode(fence[1]["Update"]) and items[2] == p3c6_lease(fence[2]), "P3C6 record fence")
    check(items[3] == {"Update": {"TableName": fence[0]["ConditionCheck"]["TableName"], **P3C6_RECORD}}, "P3C6 record write")


def p3c6_previous(definition):
    """The definition the reviewed one replaces: without the record and its PathChoice branch."""
    document = json.loads(json.dumps(definition))
    states = document["States"]
    del states["RecordHolderLoss"]
    states["PathChoice"]["Choices"] = [choice for choice in states["PathChoice"]["Choices"] if choice.get("Next") != "RecordHolderLoss"]
    return document


def p3c6_bundle_state(prior_managed):
    """The state the runtime bundle left: the production template at P3C6_TEMPLATE_VERSION, its group naming that version
    and its loader pinning the stored bundle object; with the measurement stack on, the measurement template at
    P3C6_MEASURE_VERSION, its group naming that version and its loader pinning the same object. Returns the object."""
    bundle, template = prior_managed[BUNDLE_OBJECT].get("values", {}), prior_managed[BUNDLE_TEMPLATE].get("values", {})
    check(template.get("latest_version") == P3C6_TEMPLATE_VERSION and isinstance(template.get("user_data"), str)
          and spotmix_leaf(prior_managed[BUNDLE_GROUP].get("values", {}), SPOTMIX_SPEC + "version") == str(P3C6_TEMPLATE_VERSION), "P3C6 bundle template version")
    bundle_loader(template["user_data"], bundle)
    if bundle_measurement_switch():
        measure = prior_managed[BUNDLE_MEASURE_TEMPLATE].get("values", {})
        check(measure.get("latest_version") == P3C6_MEASURE_VERSION and isinstance(measure.get("user_data"), str)
              and prior_managed[BUNDLE_MEASURE_GROUP].get("values", {}).get("launch_template")
              == [{"id": measure.get("id"), "name": BUNDLE_MEASURE_NAME, "version": str(P3C6_MEASURE_VERSION)}], "P3C6 bundle measurement version")
        bundle_loader(measure["user_data"], bundle)
    return bundle


def validate_p3c6(plan, rendered, grants, read_back, ignores=None):
    """0 add / 1 change / 0 destroy on the state the runtime bundle left: od_standby alone updates in place, definition
    only, from exactly the definition P3-c3 applied to the reviewed source. Every other resource and output no-op, and no
    drift beyond the allow-list except the desired image parameter written again with the same SHA it was read back with."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3C6", updating={P3C6_STANDBY})
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == {P3C6_STANDBY}, "P3C6 exact updates")
    check(set(managed) == set(prior_managed), "P3C6 all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C6 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C6 existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "P3C6")
    bundle = p3c6_bundle_state(prior_managed)
    before, after = p3a3_update(managed, prior, P3C6_STANDBY, set())
    check(p3a2_changed_keys(before, after) == {"definition"}, "P3C6 machine changed fields")
    old, new = strict_json(before["definition"]), strict_json(after["definition"])
    check(new == strict_json(rendered["resources"][P3C6_STANDBY]["definition"]), "P3C6 machine reviewed definition")
    old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
    check(set(new_states) - set(old_states) == P3C6_ADDED and set(old_states) <= set(new_states), "P3C6 added states")
    check({name for name in old_states if old_states[name] != new_states[name]} == P3C6_CHANGED, "P3C6 changed states")
    p3c6_reviewed(new_states)
    check(p3c6_previous(new) == old, "P3C6 definition changes beyond the reviewed states")
    cutover_tail(plan, managed, "P3C6")
    settled = p3c1_desired(plan, prior_managed, read_back)
    drift_check(settled)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "p3c6", "creates": 0, "changes": len(changed), "destroys": 0,
            "bundle_sha256": bundle["source_hash"], "bundle_version_id": bundle["version_id"], "template_version": P3C6_TEMPLATE_VERSION,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval; bundle_sha256 and bundle_version_id are the ones the bundle apply recorded"}


# #204 (2026-12-21): a guard-health prepare (od_standby's, on the Spot holder's second failed refresh) leaves no notice on the
# holder. While the On-Demand host booted, origin_guard read failover-prep with that Spot still in the group and its ready#
# from before the failures: RecoverObserved moved the mode back to spot-active and the promote-od child kept the Spot
# (AbortOdMode). Each revert counted as a promotion, so a third prepare met the 30-minute limit and stayed in failover-prep
# with the address on the failing Spot. origin_guard now reads instance#.healthFailures at the count od_standby prepares on
# as the holder going away (Reconcile's branch to PrepareOwnsFailover) and as not recovered (StablePromotionPolicy's branch
# to AbortOdMode). A run that read the mode after a prepare's FailoverMode and the day before its RecordStart still moved the
# prepare back once its boot release freed the lease: under the lease origin_guard reads the mode and the day again and takes
# the branch to PrepareOwnsFailover on them (StablePrepareChoice), ending with no write. Only a promote-spot reads them: the
# intent is decided before the first read (StableIntentChoice), so a promote-od child and its #124 SkipStable path read
# nothing more. origin_guard alone changes, by those two conditions, that state's Comment, ReadHolderReady's Next and the five
# states it now leads through, on the state P3-c6 (#203) left: od_standby is the one P3-c6 applied, judged as an unchanged
# machine, and every other resource stays as it was.
P3C7_GUARD = P3C1_GUARD
P3C7_CHANGED = frozenset({"Reconcile", "StablePromotionPolicy", "PrepareOwnsFailover", "ReadHolderReady"})
P3C7_ADDED = frozenset({"StableIntentChoice", "ReadStableMode", "ReadStableDay", "StablePrepareChoice", "StablePrepareOwns"})
P3C7_HEALTH = "($exists($holderRecord.healthFailures.N) and $number($holderRecord.healthFailures.N)>=2)"
# The branch to PrepareOwnsFailover: the count beside the two notices it read before, inside the same parentheses.
P3C7_NOTICE = "($exists($holderRecord.interruptionAt.N) or $exists($holderRecord.terminatingAt.N)"
P3C7_LEAVING = (P3C7_NOTICE + ")", P3C7_NOTICE + " or " + P3C7_HEALTH + ")")
# The branch to AbortOdMode: the count, negated, as its last clause.
P3C7_RECOVERED = " and $not(" + P3C7_HEALTH + ") %}"
P3C7_COMMENT = ("A prepare is replacing a Spot holder that is going away; ",
                "A prepare is replacing a Spot holder that is going away or failed its refresh twice; ")
# The re-read under the lease: a Choice before it sends a promote-spot alone there and every other intent on to
# ReadHolderRecord; each read is ReadHolderRecord's own Task (Resource, Retry, Catch, timeout, consistent read) with another
# key and variable; the choice after them is the branch to PrepareOwnsFailover on those variables.
P3C7_READS = (("ReadStableMode", "mode", "stableMode", "ReadStableDay"),
              ("ReadStableDay", "{% $dayKey %}", "stableDay", "StablePrepareChoice"))
P3C7_ITEM = "{% $exists($states.result.Item) ? $states.result.Item : {} %}"
P3C7_STABLE = (("$mode.state.S", "$stableMode.state.S"), ("$tickDay.", "$stableDay."))
P3C7_STABLE_INTENT = {"Type": "Choice", "Choices": [{"Condition": "{% $request.intent='promote-spot' %}", "Next": "ReadStableMode"}],
                      "Default": "ReadHolderRecord"}
P3C7_STABLE_OWNS = {"Type": "Pass", "Comment": "A prepare that started after this run read the day is replacing the Spot holder, which is going "
                    "away or failed its refresh twice; nothing is recovered to it. No write; the lease is released.", "Next": "Release"}


def p3c7_branches(states, name, target):
    """The choices of `name` that lead to `target`."""
    return [choice for choice in states[name].get("Choices", []) if isinstance(choice, dict) and choice.get("Next") == target]


def p3c7_reviewed(states):
    """What the gate reads in the new content itself: the count once, beside the notices, in the one branch to
    PrepareOwnsFailover; once, negated and joined by `and`, as the last clause of the one branch to AbortOdMode; and the
    re-read under the lease: for a promote-spot alone, ReadHolderRecord's read of the mode and of the day, then that branch on
    them, ending with no write."""
    leaving = p3c7_branches(states, "Reconcile", "PrepareOwnsFailover")
    check(len(leaving) == 1 and isinstance(leaving[0].get("Condition"), str) and leaving[0]["Condition"].count(P3C7_LEAVING[1]) == 1
          and leaving[0]["Condition"].count(P3C7_HEALTH) == 1, "P3C7 owns failover")
    recovered = p3c7_branches(states, "StablePromotionPolicy", "AbortOdMode")
    check(len(recovered) == 1 and isinstance(recovered[0].get("Condition"), str) and recovered[0]["Condition"].endswith(P3C7_RECOVERED)
          and recovered[0]["Condition"].count(P3C7_HEALTH) == 1, "P3C7 recovered")
    holder = states["ReadHolderRecord"]
    reads = []
    for name, key, variable, after in P3C7_READS:
        expected = json.loads(json.dumps(holder))
        expected["Arguments"] = {**expected.get("Arguments", {}), "Key": {"pk": {"S": key}}}
        expected["Assign"], expected["Next"] = {variable: P3C7_ITEM}, after
        reads.append(states[name] == expected)
    check(states["ReadHolderReady"].get("Next") == "StableIntentChoice" and states["StableIntentChoice"] == P3C7_STABLE_INTENT, "P3C7 stable intent")
    check(all(reads), "P3C7 stable reads")
    # The branch to PrepareOwnsFailover is pinned by the two checks above and the previous compare below; the choice is
    # that branch on the variables read under the lease.
    fresh = leaving[0]["Condition"][len("{% "):]
    for old, new in P3C7_STABLE:
        fresh = fresh.replace(old, new)
    check(states["StablePrepareChoice"] == {"Type": "Choice", "Choices": [{"Condition": "{% " + fresh, "Next": "StablePrepareOwns"}],
                                            "Default": "ReadHolderRecord"}, "P3C7 stable owns")
    check(states["StablePrepareOwns"] == P3C7_STABLE_OWNS, "P3C7 stable released")


def p3c7_previous(definition):
    """The definition the reviewed one replaces: the two branches without the count, the Comment as P3-c5 applied it, and
    no re-read under the lease."""
    document = json.loads(json.dumps(definition))
    states = document["States"]
    leaving = p3c7_branches(states, "Reconcile", "PrepareOwnsFailover")[0]
    leaving["Condition"] = leaving["Condition"].replace(P3C7_LEAVING[1], P3C7_LEAVING[0])
    recovered = p3c7_branches(states, "StablePromotionPolicy", "AbortOdMode")[0]
    recovered["Condition"] = recovered["Condition"].replace(P3C7_RECOVERED, " %}")
    states["PrepareOwnsFailover"]["Comment"] = states["PrepareOwnsFailover"]["Comment"].replace(P3C7_COMMENT[1], P3C7_COMMENT[0])
    for name in P3C7_ADDED:
        del states[name]
    states["ReadHolderReady"]["Next"] = "ReadHolderRecord"
    return document


def p3c7_definition(old, new):
    """The definition change itself: the added states exactly, the changed ones exactly, their reviewed content, and nothing
    else once the reviewed change is taken back."""
    old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
    check(set(old_states) <= set(new_states) and set(new_states) - set(old_states) == P3C7_ADDED, "P3C7 added states")
    check({name for name in old_states if old_states[name] != new_states[name]} == P3C7_CHANGED, "P3C7 changed states")
    p3c7_reviewed(new_states)
    check(p3c7_previous(new) == old, "P3C7 definition changes beyond the reviewed states")


def validate_p3c7(plan, rendered, grants, read_back, ignores=None):
    """0 add / 1 change / 0 destroy on the state P3-c6 left: origin_guard alone updates in place, definition only, from
    exactly the definition P3-c5 applied (kept by the runtime bundle and P3-c6) to the reviewed source. od_standby must be
    the one P3-c6 applied. Every other resource and output no-op, and no drift beyond the allow-list except the desired
    image parameter written again with the same SHA it was read back with."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3C7", updating={P3C7_GUARD})
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == {P3C7_GUARD}, "P3C7 exact updates")
    check(set(managed) == set(prior_managed), "P3C7 all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C7 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C7 existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "P3C7")
    before, after = p3a3_update(managed, prior, P3C7_GUARD, set())
    check(p3a2_changed_keys(before, after) == {"definition"}, "P3C7 machine changed fields")
    old, new = strict_json(before["definition"]), strict_json(after["definition"])
    check(new == strict_json(rendered["resources"][P3C7_GUARD]["definition"]), "P3C7 machine reviewed definition")
    p3c7_definition(old, new)
    cutover_tail(plan, managed, "P3C7")
    settled = p3c1_desired(plan, prior_managed, read_back)
    drift_check(settled)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "p3c7", "creates": 0, "changes": len(changed), "destroys": 0,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}


# P3-c9, on the state P3-c7 left and before P3-c8. An operator's planned prepare on a healthy Spot holder could be moved back
# to spot-active by origin_guard after it spent a start of the day, whenever that Spot had a valid ready#: one a refresh
# wrote after it had read spot-active (F1), or one that had not lapsed yet (F2). F1: the refresh's smoke and its proof are
# fenced on spot-active, as its count (ResetHealthFailures) already was, and a refusal of the smoke's fence on the mode alone
# takes the #152 reads, so a refresh under a holder-loss failover still ends refresh-superseded. F2: a prepare is accepted
# only from an event, from one of the three child starts of the definitions, or from an operator who names the holder this
# run reads; anything else ends in BadInput before the lease. An operator's prepare on a Spot reads the address again under
# the lease and moves the mode in one transaction with that Spot's own ready# present and lapsed. od_standby alone changes,
# definition only, by those states; every other machine is the one P3-c7 left, and every other resource stays as it was.
P3C9_STANDBY = P3C1_STANDBY
P3C9_ADDED = frozenset({"ClassifyRefreshFence", "ReadPlannedHolder", "PlannedHolderChoice", "PlannedFailoverMode"})
P3C9_CHANGED = frozenset({"ActionChoice", "FenceRefreshSpotSmoke", "PathChoice", "RefreshSpotAttest"})
P3C9_FENCED = ("FenceRefreshSpotSmoke", "RefreshSpotAttest")
# The prepare input: an event, the three child starts by reason and scheduledTime, or an operator's four fields.
P3C9_PREPARE = ("{% ($request.trigger='event' and ($not($exists($request.action))"
                " or $request.action='prepare'))"
                " or ($request.trigger='manual' and $request.action='prepare' and $not($exists($request.expectedHolder)) and (($request.reason='guard-signal' and $contains($request.scheduledTime, /^manual-arn:[^:]+:states:[^:]+:[^:]+:execution:[^:]+:[^:]+-Prepare$/))"
                " or ($request.reason='health-failed-twice' and $contains($request.scheduledTime, /^manual-arn:[^:]+:states:[^:]+:[^:]+:execution:[^:]+:[^:]+-RequestHealthFailover$/))"
                " or ($request.reason='open-missed' and $contains($request.scheduledTime, /^manual-arn:[^:]+:states:[^:]+:[^:]+:execution:[^:]+:[^:]+-OpenMissed$/))))"
                " or ($request.trigger='manual' and $request.action='prepare' and $count($keys($request))=4 and $request.expectedHolder=($holder='' ? 'none' : $holder)) %}")
P3C9_ACTIONS = ({"Condition": "{% $request.action='stop' %}", "Next": "BootstrapStop"}, {"Condition": "{% $request.action='supervise' %}", "Next": "Supervision"})
P3C9_ACTION = {"Type": "Choice", "Choices": [*P3C9_ACTIONS, {"Condition": P3C9_PREPARE, "Next": "PrepareGate"}], "Default": "BadInput"}
P3C9_ACTION_BEFORE = {"Type": "Choice", "Choices": [*P3C9_ACTIONS, {"Condition": "{% $not($exists($request.action)) or $request.action='prepare' %}",
                                                                   "Next": "PrepareGate"}], "Default": "Failed"}
P3C9_PLANNED = {"Condition": "{% $path='prepare' and $exists($request.expectedHolder) and $not($request.expectedHolder in ['none','<host>']) %}",
                "Next": "ReadPlannedHolder"}
# The On-Demand host, from PrepareGate's own test of it (a state this change leaves as it was).
P3C9_HOST = re.compile(r"\$instances\[InstanceId='([^']+)'\]\[0\]\.State\.Name='stopped'")
P3C9_HOLDER = {"Type": "Choice", "Choices": [{"Condition": "{% $plannedHolder=$request.expectedHolder %}", "Next": "PlannedFailoverMode"}],
               "Default": "Failure"}
P3C9_PROOF = {"Key": {"pk": {"S": "{% 'ready#' & $request.expectedHolder %}"}}, "ConditionExpression": "instanceId = :expected AND validUntil < :now",
              "ExpressionAttributeValues": {":expected": {"S": "{% $request.expectedHolder %}"}, ":now": {"N": "{% $string($millis()) %}"}}}


def p3c9_mode(states, name):
    """The mode check of the transaction of `name`."""
    items = states[name].get("Arguments", {}).get("TransactItems")
    modes = [item for item in items or [] if isinstance(item, dict) and item.get("ConditionCheck", {}).get("Key") == {"pk": {"S": "mode"}}]
    check(len(modes) == 1, "P3C9 mode check " + name)
    return modes[0]["ConditionCheck"]


def p3c9_planned(states):
    """The PathChoice branches of an operator's prepare on a Spot."""
    return [choice for choice in states["PathChoice"].get("Choices", []) if isinstance(choice, dict) and choice.get("Next") == "ReadPlannedHolder"]


def p3c9_reviewed(states):
    """What the gate reads in the new content itself. F1: both refresh writes have ResetHealthFailures' own mode check
    (spot-active alone), and a refusal of the smoke's fence goes through a classifier that is P3-c2's for three items. F2:
    the input choice; the one branch to the second address read (P3-c2's own read under another variable); the choice on it;
    and FailoverMode's own Task under its label with one more check, the Spot's lapsed ready#."""
    fence = p3c9_mode(states, "ResetHealthFailures")
    check("#state IN (:s0)" in fence.get("ConditionExpression", "") and fence.get("ExpressionAttributeValues", {}).get(":s0") == {"S": "spot-active"}
          and all(p3c9_mode(states, name) == fence for name in P3C9_FENCED), "P3C9 refresh fence")
    caught = json.loads(json.dumps(states[P3C2_RECORD]["Catch"]))
    caught[0]["Next"] = "ClassifyRefreshFence"
    check(states["FenceRefreshSpotSmoke"].get("Catch") == caught, "P3C9 refresh fence catch")
    classified = P3C2_CLASSIFIED.replace("[None, ConditionalCheckFailed, None, None\\]", "[None, ConditionalCheckFailed, None\\]")
    check(states["ClassifyRefreshFence"] == {"Type": "Choice", "Choices": [{"Condition": classified, "Next": "ReadSupersedeMode"}], "Default": "Failure"},
          "P3C9 refresh fence classified")
    check(states["ActionChoice"] == P3C9_ACTION, "P3C9 prepare input")
    host = P3C9_HOST.findall(states["PrepareGate"]["Choices"][0].get("Condition", ""))
    check(len(host) == 1 and p3c9_planned(states) == [{**P3C9_PLANNED, "Condition": P3C9_PLANNED["Condition"].replace("<host>", host[0])}], "P3C9 planned branch")
    read = json.loads(json.dumps(states["ReadSupersedeAddress"]))
    read["Assign"], read["Next"] = {"plannedHolder": read["Assign"]["supersedeHolder"]}, "PlannedHolderChoice"
    check(states["ReadPlannedHolder"] == read and states["PlannedHolderChoice"] == P3C9_HOLDER, "P3C9 planned holder")
    failover = json.loads(json.dumps(states["FailoverMode"]))
    items = failover["Arguments"]["TransactItems"]
    items[2]["Update"]["ExpressionAttributeValues"][":label"] = {"S": "PlannedFailoverMode"}
    items.append({"ConditionCheck": {"TableName": items[0]["ConditionCheck"]["TableName"], **P3C9_PROOF}})
    check(states["PlannedFailoverMode"] == failover, "P3C9 planned failover")


def p3c9_previous(definition):
    """The definition the reviewed one replaces: the added states, the input choice and the branch taken back, and the two
    refresh writes on every mode, as SuperviseOdAttestation still is, with the smoke's fence failing on any error."""
    document = json.loads(json.dumps(definition))
    states = document["States"]
    every = p3c9_mode(states, "SuperviseOdAttestation")
    for name in P3C9_FENCED:
        fence = p3c9_mode(states, name)
        fence.clear()
        fence.update(json.loads(json.dumps(every)))
    states["FenceRefreshSpotSmoke"]["Catch"] = states["FenceRefreshSpotSmoke"]["Catch"][1:]
    states["ActionChoice"] = json.loads(json.dumps(P3C9_ACTION_BEFORE))
    states["PathChoice"]["Choices"] = [choice for choice in states["PathChoice"]["Choices"] if choice.get("Next") != "ReadPlannedHolder"]
    for name in P3C9_ADDED:
        del states[name]
    return document


def p3c9_definition(old, new):
    """The definition change itself: the added states exactly, the changed ones exactly, their reviewed content, and nothing
    else once the reviewed change is taken back."""
    old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
    check(set(new_states) - set(old_states) == P3C9_ADDED and set(old_states) <= set(new_states), "P3C9 added states")
    check({name for name in old_states if old_states[name] != new_states[name]} == P3C9_CHANGED, "P3C9 changed states")
    p3c9_reviewed(new_states)
    check(p3c9_previous(new) == old, "P3C9 definition changes beyond the reviewed states")


def validate_p3c9(plan, rendered, grants, read_back, ignores=None):
    """0 add / 1 change / 0 destroy on the state P3-c7 left: od_standby alone updates in place, definition only, from exactly
    the definition P3-c6 applied (kept by P3-c7) to the reviewed source. origin_guard must be the one P3-c7 applied. Every
    other resource and output no-op, and no drift beyond the allow-list except the desired image parameter written again
    with the same SHA it was read back with."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3C9", updating={P3C9_STANDBY})
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == {P3C9_STANDBY}, "P3C9 exact updates")
    check(set(managed) == set(prior_managed), "P3C9 all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C9 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C9 existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "P3C9")
    before, after = p3a3_update(managed, prior, P3C9_STANDBY, set())
    check(p3a2_changed_keys(before, after) == {"definition"}, "P3C9 machine changed fields")
    old, new = strict_json(before["definition"]), strict_json(after["definition"])
    check(new == strict_json(rendered["resources"][P3C9_STANDBY]["definition"]), "P3C9 machine reviewed definition")
    p3c9_definition(old, new)
    cutover_tail(plan, managed, "P3C9")
    settled = p3c1_desired(plan, prior_managed, read_back)
    drift_check(settled)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "p3c9", "creates": 0, "changes": len(changed), "destroys": 0,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}


# P3-c8, on the state P3-c9 left. Five changes of day_open and od_standby in one apply, because they change the same two
# definitions. #205: every Spot attestation sets the holder's failed-refresh count back to 0 in the transaction that writes
# its ready#. #214: a prepare that read the mode before another prepare moved it reads it again before it is refused, and
# ends prepare-owned-by-peer on the conditions of the existing peer check; it never leads to a start. #213: day_open polls
# again while the database is upgrading after its start. #220: a stop is accepted only from origin_guard's two child starts
# or from an operator who names the holder this run reads, never the On-Demand host, and the address is read again under the
# lease. #222: a requested stop reads the mode again under the lease and does not stop the host a failover or a failback uses;
# the supervision's own stop keeps its path. The other three machines are the ones P3-c7 and P3-c9 left, and every other resource stays as it was.
P3C8_OPEN, P3C8_STANDBY = 'aws_sfn_state_machine.runtime["day_open"]', P3C1_STANDBY
P3C8_ADDED = {P3C8_OPEN: frozenset(), P3C8_STANDBY: frozenset({"ReadGateMode", "GatePeerChoice", "ReadStopMode", "StopModeChoice"})}
P3C8_CHANGED = {P3C8_OPEN: frozenset({"AttestSpot", "RdsAvailable", "RefreshReadyAttest"}),
                P3C8_STANDBY: frozenset({"ActionChoice", "AttestFailback", "PathChoice", "PlannedHolderChoice", "PrepareGate"})}
P3C8_ATTESTED = {P3C8_OPEN: ("AttestSpot", "RefreshReadyAttest"), P3C8_STANDBY: ("AttestFailback",)}
P3C8_PROVED = {"S": "{% 'ready#' & $target %}"}
P3C8_RESET = {"Key": {"pk": {"S": "{% 'instance#' & $target %}"}}, "UpdateExpression": "SET healthFailures=:none", "ExpressionAttributeValues": {":none": {"N": "0"}}}
P3C8_PENDING = ("['starting','stopped','configuring-enhanced-monitoring','backing-up']",
                "['starting','stopped','configuring-enhanced-monitoring','backing-up','upgrading']")
P3C8_POLLS = "{% $dbStatus in <pending> and $polls<40 and $millis()<$rdsWaitUntil %}"
P3C8_PEER_MODES = ("$mode.state.S='failover-prep'", "$mode.state.S in ['spot-active','degraded']")
P3C8_READ = (("$peerMode", "$gateMode"), ("$peerDay", "$day"))
# The stop input: the two child starts of origin_guard by reason and scheduledTime, or an operator's four fields.
P3C8_STOP = ("{% ($request.trigger='manual' and $request.action='stop' and $not($exists($request.expectedHolder)) and (($request.reason='guard-signal' and $contains($request.scheduledTime, /^manual-arn:[^:]+:states:[^:]+:[^:]+:execution:[^:]+:[^:]+-StopStray$/))"
             " or ($request.reason='spot-recovered' and $contains($request.scheduledTime, /^manual-arn:[^:]+:states:[^:]+:[^:]+:execution:[^:]+:[^:]+-StopPreparedOd$/))))"
             " or ($request.trigger='manual' and $request.action='stop' and $count($keys($request))=4 and $request.expectedHolder=($holder='' ? 'none' : $holder)"
             " and $request.expectedHolder!='<host>') %}")
# #222: the supervision's own stop goes on to its writes; a requested one, with the condition every stop had before, reads the
# mode again: stopped where nothing uses the host, released while a failover or a failback does, an operator's stop refused then.
P3C8_SUPERVISED, P3C8_REQUESTED = "{% $path='stop' and $request.action='supervise' %}", "{% $path='stop' %}"
P3C8_IDLE, P3C8_BUSY = "$stopMode.state.S in ['off','spot-active','day-close','degraded']", "$stopMode.state.S in ['failover-prep','od-active','failback']"
P3C8_STOP_MODES = {"Type": "Choice", "Choices": [{"Condition": "{% " + P3C8_IDLE + " and $not($exists($request.expectedHolder)) %}", "Next": "FenceStopOd"},
                                                 {"Condition": "{% " + P3C8_IDLE + " %}", "Next": "ReadPlannedHolder"},
                                                 {"Condition": "{% " + P3C8_BUSY + " and $not($exists($request.expectedHolder)) %}", "Next": "Release"}],
                   "Default": "Failure"}
# The second reads of the mode: ReadPeerMode under another variable, before another choice.
P3C8_MODE_READS = {"ReadGateMode": ("gateMode", "GatePeerChoice"), "ReadStopMode": ("stopMode", "StopModeChoice")}
P3C8_HOLDER = {"Type": "Choice", "Choices": [{"Condition": "{% $path='prepare' and $plannedHolder=$request.expectedHolder %}", "Next": "PlannedFailoverMode"},
                                             {"Condition": "{% $path='stop' and ($plannedHolder='' ? 'none' : $plannedHolder)=$request.expectedHolder %}", "Next": "FenceStopOd"}],
               "Default": "Failure"}


def p3c8_host(states):
    """The On-Demand host, from PrepareGate's own test of it (the branch to PreparePath, which this change leaves as it was)."""
    host = [found for choice in p3c7_branches(states, "PrepareGate", "PreparePath") for found in P3C9_HOST.findall(choice.get("Condition", ""))]
    check(len(host) == 1, "P3C8 host")
    return host[0]


def p3c8_open_reviewed(states):
    """#213: the one branch of RdsAvailable that polls again names the five statuses inside the bounds it had."""
    check(p3c7_branches(states, "RdsAvailable", "WaitRds") == [{"Condition": P3C8_POLLS.replace("<pending>", P3C8_PENDING[1]), "Next": "WaitRds"}], "P3C8 database statuses")


def p3c8_standby_reviewed(states):
    """#214: PrepareGate's last branch is its peer branch for a mode read before a prepare, the read is ReadPeerMode's under
    another variable, and the choice on it is PeerPrepareChoice's with this run's own day, Failed otherwise. #220: the stop
    input and the choice on the second address read. #222: the same read again before a requested stop, the choice on it, and
    PathChoice's branches to a stop and to the address read, each once and the supervision's first."""
    peer = p3c7_branches(states, "PrepareGate", "PrepareOwnedByPeer")
    check(len(peer) == 1 and isinstance(peer[0].get("Condition"), str) and peer[0]["Condition"].count(P3C8_PEER_MODES[0]) == 1, "P3C8 peer branch")
    check(states["PrepareGate"]["Choices"][-1] == {"Condition": peer[0]["Condition"].replace(*P3C8_PEER_MODES), "Next": "ReadGateMode"}
          and states["PrepareGate"].get("Default") == "Failed", "P3C8 gate branch")
    for name, (kept, follow) in P3C8_MODE_READS.items():
        read = json.loads(json.dumps(states["ReadPeerMode"]))
        read["Assign"], read["Next"] = {kept: read["Assign"]["peerMode"]}, follow
        check(states[name] == read, "P3C8 mode read " + name)
    condition = states["PeerPrepareChoice"]["Choices"][0]["Condition"]
    for old, new in P3C8_READ:
        condition = condition.replace(old, new)
    check(states["GatePeerChoice"] == {"Type": "Choice", "Choices": [{"Condition": condition, "Next": "PrepareOwnedByPeer"}], "Default": "Failed"}, "P3C8 gate peer")
    host = p3c8_host(states)
    stop = {"Condition": P3C8_STOP.replace("<host>", host), "Next": "BootstrapStop"}
    check(states["ActionChoice"] == {**P3C9_ACTION, "Choices": [stop, *P3C9_ACTION["Choices"][1:]]}, "P3C8 stop input")
    paths = [{"Condition": P3C8_SUPERVISED, "Next": "FenceStopOd"}, {"Condition": P3C8_REQUESTED, "Next": "ReadStopMode"},
             {**P3C9_PLANNED, "Condition": P3C9_PLANNED["Condition"].replace("<host>", host)}]
    targets = {path["Next"] for path in paths}
    check([choice for choice in states["PathChoice"]["Choices"] if choice.get("Next") in targets] == paths, "P3C8 stop paths")
    check(states["StopModeChoice"] == P3C8_STOP_MODES, "P3C8 stop modes")
    check(states["PlannedHolderChoice"] == P3C8_HOLDER, "P3C8 planned holder")


def p3c8_reviewed(address, states):
    """What the gate reads in the new content itself. #205: each Spot attestation is the proof of $target and, last, the
    reset of that instance's count, in the same table; then what each machine alone changes."""
    for name in P3C8_ATTESTED[address]:
        items = states[name].get("Arguments", {}).get("TransactItems")
        check(isinstance(items, list) and len(items) == 5 and items[3].get("Put", {}).get("Item", {}).get("pk") == P3C8_PROVED
              and items[4] == {"Update": {"TableName": items[3]["Put"].get("TableName"), **P3C8_RESET}}, "P3C8 count reset " + name)
    (p3c8_open_reviewed if address == P3C8_OPEN else p3c8_standby_reviewed)(states)


def p3c8_previous(address, definition):
    """The definition the reviewed one replaces, as P3-c9 left it (day_open as it was before P3-c1, which no step since has changed): the resets, the fifth
    status, the added states and the branches to them, the stop input, the condition of every stop and the choice taken back."""
    document = json.loads(json.dumps(definition))
    states = document["States"]
    for name in P3C8_ATTESTED[address]:
        states[name]["Arguments"]["TransactItems"].pop()
    if address == P3C8_OPEN:
        polls = p3c7_branches(states, "RdsAvailable", "WaitRds")[0]
        polls["Condition"] = polls["Condition"].replace(P3C8_PENDING[1], P3C8_PENDING[0])
        return document
    states["PrepareGate"]["Choices"].pop()
    states["ActionChoice"] = json.loads(json.dumps(P3C9_ACTION))
    p3c7_branches(states, "PathChoice", "FenceStopOd")[0]["Condition"] = P3C8_REQUESTED
    states["PathChoice"]["Choices"].remove(p3c7_branches(states, "PathChoice", "ReadStopMode")[0])
    states["PlannedHolderChoice"] = json.loads(json.dumps(P3C9_HOLDER))
    for name in P3C8_ADDED[address]:
        del states[name]
    return document


def p3c8_definition(address, old, new):
    """The change of one definition: the added states exactly, the changed ones exactly, their reviewed content, and nothing
    else once the reviewed change is taken back."""
    old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
    check(set(new_states) - set(old_states) == P3C8_ADDED[address] and set(old_states) <= set(new_states), "P3C8 added states " + address)
    check({name for name in old_states if old_states[name] != new_states[name]} == P3C8_CHANGED[address], "P3C8 changed states " + address)
    p3c8_reviewed(address, new_states)
    check(p3c8_previous(address, new) == old, "P3C8 definition changes beyond the reviewed states " + address)


def validate_p3c8(plan, rendered, grants, read_back, ignores=None):
    """0 add / 2 change / 0 destroy on the state P3-c9 left: day_open and od_standby alone update in place, definition only,
    each from exactly the definition P3-c9 left to the reviewed source. The other three machines must be the reviewed ones
    already. Every other resource and output no-op, and no drift beyond the allow-list except the desired image parameter
    written again with the same SHA it was read back with."""
    machines = set(P3C8_CHANGED)
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "P3C8", updating=machines)
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == machines, "P3C8 exact updates")
    check(set(managed) == set(prior_managed), "P3C8 all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "P3C8 existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C8 existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "P3C8")
    for address in sorted(machines):
        before, after = p3a3_update(managed, prior, address, set())
        check(p3a2_changed_keys(before, after) == {"definition"}, "P3C8 machine changed fields " + address)
        old, new = strict_json(before["definition"]), strict_json(after["definition"])
        check(new == strict_json(rendered["resources"][address]["definition"]), "P3C8 machine reviewed definition " + address)
        p3c8_definition(address, old, new)
    cutover_tail(plan, managed, "P3C8")
    settled = p3c1_desired(plan, prior_managed, read_back)
    drift_check(settled)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "p3c8", "creates": 0, "changes": len(changed), "destroys": 0,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}


# #184: one mail per milestone of a Spot shortage instead of one per failed launch, on the state P3-c8 left. After the work
# that records a launch, the pause of the launches and their resume, origin_guard and od_standby release their lease in a
# state of their own and can end with an outcome; the rule spot_capacity_unavailable matches those outcomes in place of
# Auto Scaling's failures, and its target sends the execution's output. No recovery step, grant or other resource changes.
SPOT_ALERTS_GUARD, SPOT_ALERTS_STANDBY = P3C1_GUARD, P3C1_STANDBY
SPOT_ALERTS_RULE, SPOT_ALERTS_TARGET = "aws_cloudwatch_event_rule.spot_capacity_unavailable", "aws_cloudwatch_event_target.spot_capacity_unavailable"
# (the last state of the work, its release, what follows the release); the work went to the shared Release before.
SPOT_ALERTS_STEPS = {SPOT_ALERTS_GUARD: (("RecordLaunchDay", "ReleaseLaunchTally", "LaunchNoticeChoice"),),
                     SPOT_ALERTS_STANDBY: (("CoolSpot", "ReleaseCooldown", "SpotCooldownStarted"), ("ResetCooldown", "ReleaseResume", "SpotResumed"))}
SPOT_ALERTS_ENDS = {SPOT_ALERTS_GUARD: {"SpotLaunchFailing": "spot-launch-failing"},
                    SPOT_ALERTS_STANDBY: {"SpotCooldownStarted": "spot-cooldown-started", "SpotResumed": "spot-resumed"}}
SPOT_ALERTS_BEFORE = {
    SPOT_ALERTS_RULE: {"description": "A production Spot launch failed", "event_pattern": {
        "source": ["aws.autoscaling"], "detail-type": ["EC2 Instance Launch Unsuccessful"], "detail": {"AutoScalingGroupName": ["ec-portfolio-demo-ecs-spot"]}}},
    SPOT_ALERTS_TARGET: {"input_path": "", "input_transformer": [{"input_paths": {"group": "$.detail.AutoScalingGroupName"}, "input_template": (
        "\"Demo Spot launch failed in <group>. The cold standby decides whether the On-Demand host takes the origin; see the group's activity history.\"")}]}}


def spot_alerts_added(address):
    """The states the change adds to one definition: the releases, the choice after a recorded launch, and the ends."""
    return {name for _, *steps in SPOT_ALERTS_STEPS[address] for name in steps} | set(SPOT_ALERTS_ENDS[address])


def spot_alerts_reviewed(address, states):
    """What the gate reads in the new content itself: each work state leads to a release that is the shared one but for its
    successor, and each end is a Succeed with its outcome. After a recorded launch the choice ends in Done or in the mail."""
    for work, release, follow in SPOT_ALERTS_STEPS[address]:
        check(states[work].get("Next") == release and states[release] == {**states["Release"], "Next": follow}, "SPOTALERTS release " + release)
    for name, outcome in SPOT_ALERTS_ENDS[address].items():
        end = states[name]
        check(set(end) == {"Type", "Comment", "Output"} and end["Type"] == "Succeed" and end["Output"].get("outcome") == outcome, "SPOTALERTS end " + name)
    if address == SPOT_ALERTS_GUARD:
        choice = states["LaunchNoticeChoice"]
        check(choice.get("Type") == "Choice" and choice.get("Default") == "Done" and [item.get("Next") for item in choice.get("Choices", [])] == ["SpotLaunchFailing"],
              "SPOTALERTS launch choice")


def spot_alerts_previous(address, definition):
    """The definition the reviewed one replaces: without the added states, the work states back on the shared Release."""
    document = json.loads(json.dumps(definition))
    for work, _, _ in SPOT_ALERTS_STEPS[address]:
        document["States"][work]["Next"] = "Release"
    for name in spot_alerts_added(address):
        del document["States"][name]
    return document


def spot_alerts_definition(address, old, new):
    old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
    check(set(new_states) - set(old_states) == spot_alerts_added(address) and set(old_states) <= set(new_states), "SPOTALERTS added states " + address)
    spot_alerts_reviewed(address, new_states)
    check(spot_alerts_previous(address, new) == old, "SPOTALERTS definition changes beyond the reviewed states " + address)


def spot_alerts_notification(address, before, after, reviewed):
    """The rule or its target: exactly the two fields, from the values P3-c left to the reviewed source."""
    kept = SPOT_ALERTS_BEFORE[address]
    check(p3a2_changed_keys(before, after) == set(kept), "SPOTALERTS changed fields " + address)
    read = lambda values: {key: strict_json(values[key]) if key == "event_pattern" else values[key] for key in kept}
    check(read(before) == kept, "SPOTALERTS previous values " + address)
    check(read(after) == read({"input_transformer": [], **reviewed}), "SPOTALERTS reviewed values " + address)


def spot_alerts_pattern(pattern):
    """The rule takes the outcomes of the ends, from the two workflows that give them, and nothing else."""
    outcomes = [outcome for ends in SPOT_ALERTS_ENDS.values() for outcome in ends.values()]
    detail = pattern.get("detail", {})
    check(pattern.get("source") == ["aws.states"] and detail.get("status") == ["SUCCEEDED"]
          and detail.get("output") == [{"wildcard": "*" + outcome + "*"} for outcome in outcomes]
          and [arn.rsplit(":", 1)[-1] for arn in detail.get("stateMachineArn", [])] == ["ec-portfolio-demo-origin-guard", "ec-portfolio-demo-od-standby"],
          "SPOTALERTS rule outcomes")


def validate_spot_alerts(plan, rendered, grants, read_back, ignores=None):
    """0 add / 4 change / 0 destroy on the state P3-c8 left: origin_guard and od_standby, definition only, and the rule and
    the target of the Spot mails, two fields each, every one from exactly the reviewed value before to the reviewed
    source. The other three machines must be the reviewed ones already. Every other resource and output no-op, and no
    drift beyond the allow-list except the desired image parameter written again with the same SHA it was read back with
    and the role copies a PAY.JP step left (role_policy_copies)."""
    machines = set(SPOT_ALERTS_STEPS)
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "SPOTALERTS", updating=machines)
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == machines | set(SPOT_ALERTS_BEFORE), "SPOTALERTS exact updates")
    check(set(managed) == set(prior_managed), "SPOTALERTS all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "SPOTALERTS existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "SPOTALERTS existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "SPOTALERTS")
    for address in sorted(changed):
        before, after = p3a3_update(managed, prior, address, set())
        reviewed = rendered["resources"][address]
        if address in SPOT_ALERTS_BEFORE:
            spot_alerts_notification(address, before, after, reviewed)
            continue
        check(p3a2_changed_keys(before, after) == {"definition"}, "SPOTALERTS machine changed fields " + address)
        old, new = strict_json(before["definition"]), strict_json(after["definition"])
        check(new == strict_json(reviewed["definition"]), "SPOTALERTS machine reviewed definition " + address)
        spot_alerts_definition(address, old, new)
    spot_alerts_pattern(strict_json(managed[SPOT_ALERTS_RULE]["change"]["after"]["event_pattern"]))
    cutover_tail(plan, managed, "SPOTALERTS")
    remaining = p3c1_desired(plan, prior_managed, read_back)
    rules, copies = role_policy_copies(remaining, prior_managed)
    drift_check(remaining, rules)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "spot-alerts", **copies, "creates": 0, "changes": len(changed), "destroys": 0,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}


def release_created(managed, configuration, rendered, address, common_tags):
    """One create of api_release.tf: the reviewed configuration, every value the plan knows, and unknown only what AWS
    assigns, the source leaves to the provider, or refers to a role created with it."""
    kind = address.split(".")[0]
    create, expected = managed[address]["change"], dict(rendered["resources"][address])
    check(create.get("actions") == ["create"] and create.get("before") is None and not create.get("importing") and not managed[address].get("previous_address"),
          "RELEASE create " + address)
    configured = configuration.get(address, {})
    check(configured.get("mode") == "managed" and configured.get("provider_config_key") == "aws" and "count_expression" not in configured and "for_each_expression" not in configured,
          "RELEASE configuration " + address)
    config_check(rendered["expressions"][address], configured.get("expressions"), expected, address)
    unknown = set(RELEASE_COMPUTED[kind]) | set(RELEASE_REFERENCES.get(address, ()))
    check(unknown_leaves(create.get("after_unknown")) == {"/" + key for key in unknown}, "RELEASE unknown " + address)
    if "tags" in expected:
        expected["tags_all"] = {**common_tags, **expected["tags"]}
    planned = {**RELEASE_DEFAULTS[kind], **expected, **dict.fromkeys(unknown, "P3A_UNKNOWN_LEAF")}
    actual = normalize_unknown(create.get("after"), create.get("after_unknown"))
    read = lambda values: {key: strict_json(value) if key in ("assume_role_policy", "policy", "definition") else value for key, value in values.items()}
    check(read(actual) == read(planned), "RELEASE planned values " + address)


def release_template(managed, prior_managed, common_tags):
    """The template: the settings of the revision that runs, attribute by attribute, in a family of its own and with the
    placeholder tag for the image. So the first release changes the image and nothing else. Returns that revision."""
    entry, stored = managed[RELEASE_TEMPLATE], prior_managed[P3C1_TASK].get("values", {})
    create = entry["change"]
    after = create.get("after")
    check(create.get("actions") == ["create"] and create.get("before") is None and not create.get("importing") and not entry.get("previous_address"), "RELEASE template create")
    check(isinstance(after, dict) and set(after) == API_TASK_AFTER and set(stored) == API_TASK_AFTER | API_TASK_COMPUTED, "RELEASE template keys")
    check(create.get("after_unknown") == API_TASK_UNKNOWN, "RELEASE template unknown")
    name = {"Name": RELEASE_FAMILY}
    own = {"family": RELEASE_FAMILY, "tags": name, "tags_all": {**common_tags, **name}}
    for key in sorted(API_TASK_AFTER - {"container_definitions"}):
        before = None if key in API_TASK_EMPTY_TO_NULL and stored.get(key) == "" else stored.get(key)
        check(after.get(key) == own.get(key, before), "RELEASE template attribute " + key)
    old, new = api_containers(stored.get("container_definitions"), "RELEASE running"), api_containers(after.get("container_definitions"), "RELEASE template")
    check([c["name"] for c in old] == [c["name"] for c in new], "RELEASE template containers")
    repository = api_image(old, "RELEASE running")[0]
    for running, planned in zip(old, new):
        check(set(running) - set(planned) <= API_AWS_DEFAULTS and set(planned) <= set(running), "RELEASE template container keys " + planned["name"])
        if planned["name"] == "api":
            check(planned["image"] == repository + ":" + RELEASE_TAG, "RELEASE template image")
            running, planned = {**running, "image": None}, {**planned, "image": None}
        check(api_canonical(running, API_AWS_DEFAULTS - set(planned)) == api_canonical(planned), "RELEASE template container " + planned["name"])
    return stored


def release_guard_previous(definition):
    """origin_guard before it: without the three states, a lease that stays busy fails every dispatch."""
    document = json.loads(json.dumps(definition))
    last = document["States"]["BootstrapBusy"]["Choices"].pop()
    check(last == RELEASE_BUSY, "RELEASE guard busy branch")
    for name in RELEASE_GUARD_ADDED:
        del document["States"][name]
    return document


def validate_release_workflow(plan, rendered, grants, release, read_back, ignores=None):
    """7 add / 2 change / 0 destroy, and one resource Terraform stops managing, on the converged runtime state: Terraform
    gives up the API image (api_release.tf). Created: the template, the api-release workflow with its role, the publish
    role and the grant to start the workflow. Changed: origin_guard, which ends quietly when a release holds the lease,
    and the failure mail, which takes the new workflow too. Forgotten and not destroyed: the revision the service runs.
    The service and both measurement resources are no-op, so nothing restarts. Every other resource and output no-op,
    and no drift beyond the allow-list but the desired image parameter written again with the same SHA (p3c1_desired)
    and the role copies a PAY.JP step left (role_policy_copies)."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "RELEASE", updating={RELEASE_GUARD})
    check(not RELEASE_CREATES & set(prior), "RELEASE resource already in the state")
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    check({address: action for address, action in actions.items() if action != ["no-op"]} ==
          {**dict.fromkeys(RELEASE_CREATES, ["create"]), RELEASE_GUARD: ["update"], RELEASE_RULE: ["update"], P3C1_TASK: ["forget"]}, "RELEASE exact changes")
    check(set(managed) == set(prior_managed) | RELEASE_CREATES, "RELEASE all prior resources represented")
    for address, resource in prior_managed.items():
        if actions[address] != ["no-op"]:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "RELEASE existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "RELEASE existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "RELEASE")
    owner = plan.get("variables", {}).get("owner", {}).get("value")
    check(isinstance(owner, str) and owner.strip() != "", "RELEASE owner variable")
    common_tags = {"Environment": "demo", "Owner": owner, "Project": "ec-portfolio"}
    configuration = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "RELEASE configuration")
    check(P3C1_TASK not in configuration, "RELEASE revision still configured")
    check(set(release["resources"]) == RELEASE_CREATES - {RELEASE_TEMPLATE}, "RELEASE source resources")
    for address in sorted(release["resources"]):
        release_created(managed, configuration, release, address, common_tags)
    check(not eip_writer(release["resources"][RELEASE_MACHINE]["definition"]), "RELEASE EIP writer")
    running = release_template(managed, prior_managed, common_tags)
    forgotten = managed[P3C1_TASK]
    check(forgotten.get("action_reason") == "delete_because_no_resource_config" and forgotten["change"].get("before") == running and forgotten["change"].get("after") is None
          and not forgotten["change"].get("after_unknown") and not forgotten.get("previous_address") and "deposed" not in forgotten, "RELEASE forgotten revision")
    check(prior_managed[RELEASE_SERVICE]["values"].get("task_definition") == running.get("arn"), "RELEASE service runs the forgotten revision")
    before, after = p3a3_update(managed, prior, RELEASE_GUARD, set())
    check(p3a2_changed_keys(before, after) == {"definition"}, "RELEASE guard changed fields")
    old, new = strict_json(before["definition"]), strict_json(after["definition"])
    check(new == strict_json(rendered["resources"][RELEASE_GUARD]["definition"]), "RELEASE guard reviewed definition")
    old_states, new_states = p3c1_states(old, "before"), p3c1_states(new, "after")
    check(set(new_states) - set(old_states) == RELEASE_GUARD_ADDED and set(old_states) <= set(new_states), "RELEASE guard added states")
    check(release_guard_previous(new) == old, "RELEASE guard changes beyond the reviewed states")
    before, after = p3a3_update(managed, prior, RELEASE_RULE, set())
    check(p3a2_changed_keys(before, after) == {"event_pattern"}, "RELEASE rule changed fields")
    pattern = strict_json(after["event_pattern"])
    check(pattern == strict_json(rendered["resources"][RELEASE_RULE]["event_pattern"]), "RELEASE rule reviewed pattern")
    check(pattern["detail"]["stateMachineArn"].pop().endswith(":stateMachine:" + release["resources"][RELEASE_MACHINE]["name"]) and pattern == strict_json(before["event_pattern"]),
          "RELEASE rule previous pattern")
    cutover_tail(plan, managed, "RELEASE")
    remaining = p3c1_desired(plan, prior_managed, read_back)
    rules, copies = role_policy_copies(remaining, prior_managed)
    drift_check(remaining, rules)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "release-workflow", **copies, "creates": len(RELEASE_CREATES), "changes": 2, "destroys": 0, "forgets": 1,
            "running_revision": running["revision"], "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}


def released_service(plan):
    """The plan without what a release since the last apply left on the API service: its task_definition, from one
    revision of the API's own family to another, in the one drift of the service, bound to the refreshed state and to a
    no-op planned change. What else that drift holds stays for the posture check, which takes desired_count alone. Only
    when api-release owns the revision; before that the plan is returned as it is, and so refused."""
    drifts = plan.get("resource_drift", [])
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "RELEASED prior")
    entries = [d for d in drifts if isinstance(d, dict) and d.get("address") == RELEASE_SERVICE] if isinstance(drifts, list) else []
    if not release_adopted(prior) or not entries:
        return plan
    check(len(entries) == 1, "RELEASED service drift duplicate")
    change = entries[0].get("change", {})
    before, after = change.get("before"), change.get("after")
    if not isinstance(before, dict) or not isinstance(after, dict) or before.get("task_definition") == after.get("task_definition"):
        return plan
    planned = indexed(plan.get("resource_changes", []), "RELEASED changes").get(RELEASE_SERVICE, {}).get("change", {})
    check(change.get("actions") == ["update"] and not change.get("after_unknown") and not change.get("importing") and not entries[0].get("previous_address"), "RELEASED service drift action")
    check(prior[RELEASE_SERVICE].get("values") == after and planned.get("actions") == ["no-op"] and planned.get("before") == planned.get("after") == after, "RELEASED service drift binding")
    account = after.get("cluster", "").split(":")[4:5]
    revisions = [re.fullmatch(r"arn:aws:ecs:ap-northeast-1:([0-9]{12}):task-definition/ec-portfolio-demo-api:[1-9][0-9]*", str(values.get("task_definition"))) for values in (before, after)]
    check(all(revisions) and [match[1] for match in revisions] == account * 2, "RELEASED service revision")
    left = {**before, "task_definition": after["task_definition"]}
    rest = [] if left == after else [{**entries[0], "change": {**change, "before": left}}]
    return {**plan, "resource_drift": [d for d in drifts if d is not entries[0]] + rest}


# #187: the On-Demand standby takes its origin configuration from the Spot runtime bundle at boot. The bundle gains the
# standby's smoke check and the repaired configure-origin.sh, so it changes as in spot-bundle (#177), from the versions that
# apply left; and Terraform creates the parameter that names the approved bundle and the role policy that lets the host read
# both. The two creates are the reviewed source, value by value (their shapes: an offline plan of provider 6.62.0).
ORIGIN_BUNDLE_PARAMETER, ORIGIN_BUNDLE_BUCKET = "aws_ssm_parameter.runtime_origin_bundle", "aws_s3_bucket.runtime_artifacts"
ORIGIN_BUNDLE_CREATES = frozenset({ORIGIN_BUNDLE_PARAMETER, ORIGIN_BUNDLE_POLICY})
ORIGIN_BUNDLE_NAME = "/ec-portfolio/demo/runtime/origin-bundle"
# An existing parameter of the same Region and account: its ARN and tags say what the new one's are.
ORIGIN_BUNDLE_SIBLING, ORIGIN_BUNDLE_SIBLING_NAME = "aws_ssm_parameter.runtime_db_host", "/ec-portfolio/demo/runtime/db-host"
ORIGIN_BUNDLE_PLANNED = {
    "name": ORIGIN_BUNDLE_NAME, "description": "Approved runtime bundle of the On-Demand origin: bucket, S3 version ID, SHA-256. Not a secret.",
    "type": "String", "tier": "Standard", "allowed_pattern": "^ec-portfolio-demo-runtime-artifacts-[0-9a-z]+ [A-Za-z0-9._-]+ [0-9a-f]{64}$",
    "tags": {"Name": "ec-portfolio-demo-runtime-origin-bundle"}, "overwrite": None, "value_wo": None, "value_wo_version": None}
ORIGIN_BUNDLE_UNKNOWN = {"/arn", "/data_type", "/has_value_wo", "/id", "/insecure_value", "/key_id", "/value", "/version"}
# The value is unknown until the new object version exists, so the plan shows only what it is made of: the bucket, the
# version and the archive digest the launch template pins, in this order.
ORIGIN_BUNDLE_VALUE = ["aws_s3_bucket.runtime_artifacts.bucket", "aws_s3_bucket.runtime_artifacts",
                       "aws_s3_object.spot_runtime_bundle.version_id", "aws_s3_object.spot_runtime_bundle",
                       "data.archive_file.spot_runtime_bundle.output_sha256", "data.archive_file.spot_runtime_bundle"]

# The bundle origin-bundle replaces, and the one a rollback returns to: the digest of the archive approved and applied on
# 2026-12-22 (spot-bundle). origin-bundle reads it too, so a bundle changed in between is found there and not in a rollback.
ORIGIN_BUNDLE_PREVIOUS = "156f3dace3c9858756025257352d091bd5264d4974fc6e02a930086ce3bcd47e"
# The loader template that goes with that bundle: it names the bundle's files, and no plan shows the loader it renders.
ORIGIN_BUNDLE_LOADER = "templates/ecs-spot-user-data.sh.tftpl"
ORIGIN_BUNDLE_LOADER_PREVIOUS = "cc17e99c591c00fc59893c3e328813aa6626ea6547547ab653a63731e28c2f1e"
# The state origin-bundle left: each template at the version after the one it replaced.
ORIGIN_BUNDLE_TEMPLATE_VERSION, ORIGIN_BUNDLE_MEASURE_VERSION = P3C6_TEMPLATE_VERSION + 1, P3C6_MEASURE_VERSION + 1


def origin_bundle_create(managed, address, unknown):
    """One of the two creates: nothing before, moved or imported, and exactly these unknown leaves. Returns the planned values."""
    change = managed[address]["change"]
    check(change.get("before") is None and not change.get("importing") and not managed[address].get("previous_address"), "ORIGINBUNDLE create " + address)
    check(unknown_leaves(change.get("after_unknown")) == unknown and isinstance(change.get("after"), dict), "ORIGINBUNDLE unknown " + address)
    return change["after"]


def origin_bundle_parameter(plan, managed, prior_managed):
    """The parameter: every known value, the tags of its siblings, and what its value is made of. Returns its ARN."""
    sibling = prior_managed[ORIGIN_BUNDLE_SIBLING].get("values", {})
    check(isinstance(sibling.get("arn"), str) and sibling["arn"].endswith(":parameter" + ORIGIN_BUNDLE_SIBLING_NAME) and isinstance(sibling.get("tags_all"), dict),
          "ORIGINBUNDLE sibling parameter")
    after = origin_bundle_create(managed, ORIGIN_BUNDLE_PARAMETER, ORIGIN_BUNDLE_UNKNOWN)
    check(after == {**ORIGIN_BUNDLE_PLANNED, "region": sibling.get("region"), "tags_all": {**sibling["tags_all"], **ORIGIN_BUNDLE_PLANNED["tags"]}},
          "ORIGINBUNDLE parameter values")
    configured = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "ORIGINBUNDLE configuration")
    check(configured.get(ORIGIN_BUNDLE_PARAMETER, {}).get("expressions", {}).get("value") == {"references": ORIGIN_BUNDLE_VALUE}, "ORIGINBUNDLE parameter value source")
    return sibling["arn"][:-len(ORIGIN_BUNDLE_SIBLING_NAME)] + ORIGIN_BUNDLE_NAME


def origin_bundle_policy(managed, prior_managed, parameter, bundle):
    """The role policy: on the On-Demand role, reading that one parameter and that one object by version, nothing else."""
    after = origin_bundle_create(managed, ORIGIN_BUNDLE_POLICY, {"/id", "/name_prefix"})
    bucket, role = prior_managed[ORIGIN_BUNDLE_BUCKET].get("values", {}), prior_managed[ORIGIN_BUNDLE_ROLE].get("values", {})
    check(bucket.get("bucket") == bundle["bucket"] and isinstance(bucket.get("arn"), str) and bucket["arn"].endswith(":::" + bundle["bucket"]), "ORIGINBUNDLE bucket")
    check(isinstance(role.get("name"), str) and set(after) == {"name", "role", "policy"}
          and (after["name"], after["role"]) == (PAYJP_ROLES[ORIGIN_BUNDLE_ROLE][ORIGIN_BUNDLE_POLICY], role["name"]), "ORIGINBUNDLE policy role")
    check(strict_json(after["policy"]) == {"Version": "2012-10-17", "Statement": [
        {"Sid": "ReadApprovedRuntimeBundle", "Effect": "Allow", "Action": "ssm:GetParameter", "Resource": parameter},
        {"Sid": "ReadPinnedRuntimeBundleVersion", "Effect": "Allow", "Action": "s3:GetObjectVersion", "Resource": bucket["arn"] + "/" + bundle["key"]}]},
        "ORIGINBUNDLE policy document")


def validate_origin_bundle(plan, rendered, grants, read_back, ignores=None, measurement=None):
    """2 add / 3 change / 0 destroy, 2 / 5 / 0 with the measurement stack on: the runtime bundle, its template and its group
    as spot-bundle judges them, from the template versions that apply left, and the two creates. Every definition is the
    reviewed source, every other resource no-op, the outputs as in spot-bundle. No drift beyond the allow-list except the
    desired image parameter written again with the same SHA and the role copies a PAY.JP step left (role_policy_copies).
    As for spot-bundle, the group's own capacity cannot drift: make the plan in the posture the last apply recorded."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "ORIGINBUNDLE")
    measured = BUNDLE_MEASURED if (bundle_measurement_switch() if measurement is None else measurement) else frozenset()
    check(BUNDLE_MEASURED & set(prior_managed) == measured, "ORIGINBUNDLE measurement switch vs state")
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    created = {address for address, action in actions.items() if action == ["create"]}
    changed = {address for address, action in actions.items() if action not in (["create"], ["no-op"])}
    check(created == ORIGIN_BUNDLE_CREATES, "ORIGINBUNDLE exact creates")
    check(changed == {BUNDLE_OBJECT, BUNDLE_TEMPLATE, BUNDLE_GROUP} | measured, "ORIGINBUNDLE exact updates")
    check(set(managed) - created == set(prior_managed), "ORIGINBUNDLE all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "ORIGINBUNDLE existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "ORIGINBUNDLE existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "ORIGINBUNDLE")
    old, new = bundle_object(managed, prior)
    check(old["source_hash"] == ORIGIN_BUNDLE_PREVIOUS, "ORIGINBUNDLE replaced bundle")
    bundle_group(managed, prior, bundle_template(managed, prior, old, P3C6_TEMPLATE_VERSION), P3C6_TEMPLATE_VERSION)
    if measured:
        bundle_measurement(managed, prior, prior_managed[BUNDLE_TEMPLATE]["values"], old, P3C6_MEASURE_VERSION)
    origin_bundle_policy(managed, prior_managed, origin_bundle_parameter(plan, managed, prior_managed), old)
    planned_check(plan, managed, "ORIGINBUNDLE")
    bundle_outputs(plan, old, new, P3C6_TEMPLATE_VERSION)
    settled = p3c1_desired(plan, prior_managed, read_back)
    rules, copies = role_policy_copies(settled, prior_managed)
    drift_check(settled, rules)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "origin-bundle", **copies, "creates": len(created), "changes": len(changed), "destroys": 0,
            "bundle_sha256_before": old["source_hash"], "bundle_sha256_after": new["source_hash"], "template_version_before": P3C6_TEMPLATE_VERSION,
            "measurement_template_version_before": P3C6_MEASURE_VERSION if measured else None,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval; the post-check compares the live bundle and the parameter's value with bundle_sha256_after"}


def origin_bundle_rollback_parameter(plan, managed, prior, bundle):
    """The parameter follows the bundle: it names the object being replaced, its new value is made of the same three, and
    nothing else of it changes."""
    before, after = bundle_update(managed, prior, ORIGIN_BUNDLE_PARAMETER, {"/value", "/version"})
    check(p3a2_changed_keys(before, after) == {"value", "version"}, "ORIGINROLLBACK parameter changed fields")
    check(before.get("name") == ORIGIN_BUNDLE_NAME and before.get("value") == " ".join((bundle["bucket"], bundle["version_id"], bundle["source_hash"])),
          "ORIGINROLLBACK parameter value")
    configured = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "ORIGINROLLBACK configuration")
    check(configured.get(ORIGIN_BUNDLE_PARAMETER, {}).get("expressions", {}).get("value") == {"references": ORIGIN_BUNDLE_VALUE}, "ORIGINROLLBACK parameter value source")


def validate_origin_bundle_rollback(plan, rendered, grants, read_back, ignores=None, measurement=None, loader=None):
    """0 add / 4 change / 0 destroy, 0 / 6 / 0 with the measurement stack on, on the state origin-bundle left: the bundle
    returns to the content approved before (ORIGIN_BUNDLE_PREVIOUS, by the archive's digest, with the loader template of
    that time), its template, its group and the parameter follow to their next versions. The parameter and the role policy
    stay. Every other resource no-op, outputs and drift as in origin-bundle. `loader` is the digest of the reviewed
    source's loader template unless a test gives it. A failed Spot start may be why the bundle goes back, so with
    --runtime-posture the group's own capacity may have drifted (api_posture_view)."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "ORIGINROLLBACK")
    measured = BUNDLE_MEASURED if (bundle_measurement_switch() if measurement is None else measurement) else frozenset()
    check(BUNDLE_MEASURED & set(prior_managed) == measured, "ORIGINROLLBACK measurement switch vs state")
    changed = {address for address, value in managed.items() if value.get("change", {}).get("actions") != ["no-op"]}
    check(changed == {BUNDLE_OBJECT, BUNDLE_TEMPLATE, BUNDLE_GROUP, ORIGIN_BUNDLE_PARAMETER} | measured, "ORIGINROLLBACK exact updates")
    check(set(managed) == set(prior_managed), "ORIGINROLLBACK all prior resources represented")
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "ORIGINROLLBACK existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "ORIGINROLLBACK existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "ORIGINROLLBACK")
    old, new = bundle_object(managed, prior)
    check(new["source_hash"] == ORIGIN_BUNDLE_PREVIOUS, "ORIGINROLLBACK bundle is not the approved one")
    check((sha(exporter.DEMO / ORIGIN_BUNDLE_LOADER) if loader is None else loader) == ORIGIN_BUNDLE_LOADER_PREVIOUS, "ORIGINROLLBACK loader is not the approved one")
    bundle_group(managed, prior, bundle_template(managed, prior, old, ORIGIN_BUNDLE_TEMPLATE_VERSION), ORIGIN_BUNDLE_TEMPLATE_VERSION)
    if measured:
        bundle_measurement(managed, prior, prior_managed[BUNDLE_TEMPLATE]["values"], old, ORIGIN_BUNDLE_MEASURE_VERSION)
    origin_bundle_rollback_parameter(plan, managed, prior, old)
    planned_check(plan, managed, "ORIGINROLLBACK")
    bundle_outputs(plan, old, new, ORIGIN_BUNDLE_TEMPLATE_VERSION)
    settled = p3c1_desired(plan, prior_managed, read_back)
    rules, copies = role_policy_copies(settled, prior_managed)
    drift_check(settled, rules)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "origin-bundle-rollback", **copies, "creates": 0, "changes": len(changed), "destroys": 0,
            "bundle_sha256_before": old["source_hash"], "bundle_sha256_after": new["source_hash"], "template_version_before": ORIGIN_BUNDLE_TEMPLATE_VERSION,
            "measurement_template_version_before": ORIGIN_BUNDLE_MEASURE_VERSION if measured else None,
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval; the post-check compares the live bundle and the parameter's value with bundle_sha256_after"}


def cognito_planned(owner):
    """Every value the plan knows for each Cognito create; the unknown ones are COGNITO_COMPUTED and COGNITO_REFERENCES.
    The pool: Essentials tier, deletion protection, email as the sign-in name, self sign-up closed, MFA required with
    TOTP only, the password as the only first factor, Cognito's own email sender, no Lambda trigger, add-on or custom
    attribute, and the four tag keys of the Apply role's conditions (Owner from the root's owner variable)."""
    name = COGNITO_NAME + "-users"
    planned = {
        COGNITO_POOL: {
            "account_recovery_setting": [{"recovery_mechanism": [{"name": "verified_email", "priority": 1}]}],
            "admin_create_user_config": [{"allow_admin_create_user_only": True, "invite_message_template": []}],
            "alias_attributes": None, "auto_verified_attributes": ["email"], "deletion_protection": "ACTIVE", "device_configuration": [],
            "email_configuration": [{"configuration_set": None, "email_sending_account": "COGNITO_DEFAULT", "from_email_address": None,
                                     "reply_to_email_address": None, "source_arn": None}],
            "email_mfa_configuration": [], "lambda_config": [], "mfa_configuration": "ON", "name": name,
            "password_policy": [{"minimum_length": 12, "password_history_size": None, "require_lowercase": True, "require_numbers": True,
                                 "require_symbols": True, "require_uppercase": True, "temporary_password_validity_days": 3}],
            "region": COGNITO_REGION, "schema": [], "sign_in_policy": [{"allowed_first_auth_factors": ["PASSWORD"]}],
            "sms_authentication_message": None, "software_token_mfa_configuration": [{"enabled": True}],
            "tags": {"Name": name}, "tags_all": {"Environment": "demo", "Name": name, "Owner": owner, "Project": "ec-portfolio"},
            "user_attribute_update_settings": [{"attributes_require_verification_before_update": ["email"]}],
            "user_pool_add_ons": [], "user_pool_tier": "ESSENTIALS", "username_attributes": ["email"],
            "username_configuration": [{"case_sensitive": False}], "web_authn_configuration": []},
        # The prefix domain with managed login version 2, no custom domain certificate.
        COGNITO_DOMAIN: {"certificate_arn": None, "domain": COGNITO_NAME, "managed_login_version": 2, "region": COGNITO_REGION},
        # The admin group, with no IAM role.
        COGNITO_GROUP: {"description": "Demo administrators. Membership alone grants nothing; the API also requires the Admin client and the ADMIN role in the database.",
                        "name": "admin", "precedence": 0, "region": COGNITO_REGION, "role_arn": None},
    }
    for key, (host, access, identity, refresh) in COGNITO_CLIENTS.items():
        # A public client (no secret): the authorization code grant only, the openid and email scopes, Cognito users only,
        # the SDK flow ALLOW_USER_AUTH only, token revocation, rotation with no grace period, and exact HTTPS URLs on the
        # frontend's own domain.
        planned[COGNITO_CLIENT + '["' + key + '"]'] = {
            "access_token_validity": access, "allowed_oauth_flows": ["code"], "allowed_oauth_flows_user_pool_client": True,
            "allowed_oauth_scopes": ["email", "openid"], "analytics_configuration": [], "callback_urls": ["https://" + host + "/auth/callback"],
            "enable_token_revocation": True, "explicit_auth_flows": ["ALLOW_USER_AUTH"], "generate_secret": False, "id_token_validity": identity,
            "logout_urls": ["https://" + host + "/"], "name": COGNITO_NAME + "-" + key, "prevent_user_existence_errors": "ENABLED",
            "read_attributes": ["email", "email_verified"], "refresh_token_rotation": [{"feature": "ENABLED", "retry_grace_period_seconds": 0}],
            "refresh_token_validity": refresh, "region": COGNITO_REGION, "supported_identity_providers": ["COGNITO"],
            "token_validity_units": [{"access_token": "minutes", "id_token": "minutes", "refresh_token": "minutes"}], "write_attributes": ["email"]}
        # Cognito's default managed login style, no asset.
        planned[COGNITO_BRANDING + '["' + key + '"]'] = {"asset": [], "region": COGNITO_REGION, "settings": None, "use_cognito_provided_values": True}
    return planned


def validate_cognito(plan, rendered, grants, read_back, source, ignores=None):
    """7 add / 0 change / 0 destroy on the converged runtime state: the seven Cognito creates with exactly the planned
    values of the contract, unknown only where AWS assigns the value, the source leaves it to the provider, or it refers
    to the new pool or client, and the four new outputs. Every other resource and output no-op, the state P3-c left with
    the reviewed definitions, documents and grants, and no drift beyond the allow-list but the desired image parameter
    written again with the same SHA (as p3c1) and the role copies a PAY.JP step left (role_policy_copies). The plan JSON
    carries no lifecycle, so the source must also keep its
    contract (cognito.test.py), prevent_destroy on every Cognito resource included."""
    check(cognito_contract.check(*source) == [], "COGNITO source contract")
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "COGNITO")
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    changed = {address for address, action in actions.items() if action != ["no-op"]}
    check(changed == set(COGNITO_CREATES), "COGNITO exact creates")
    check(not any(address.startswith(("aws_cognito_", "data.aws_cognito_")) for address in prior), "COGNITO resource already in the state")
    check(set(managed) == set(prior_managed) | set(COGNITO_CREATES), "COGNITO all prior resources represented")
    for address, resource in prior_managed.items():
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), "COGNITO existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "COGNITO existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, "COGNITO")
    owner = plan.get("variables", {}).get("owner", {}).get("value")
    check(isinstance(owner, str) and owner.strip() != "", "COGNITO owner variable")
    planned = cognito_planned(owner)
    configuration = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "COGNITO configuration")
    for address in COGNITO_CREATES:
        base = address.split("[")[0]
        change = managed[address]["change"]
        check(change.get("actions") == ["create"] and change.get("before") is None and not change.get("importing")
              and not managed[address].get("previous_address"), "COGNITO create " + address)
        block = configuration.get(base, {})
        check(block.get("mode") == "managed" and block.get("provider_config_key") == "aws" and "count_expression" not in block
              and (base in COGNITO_FOR_EACH) == ("for_each_expression" in block)
              and exporter.canonical_refs((block.get("for_each_expression") or {}).get("references", [])) == COGNITO_FOR_EACH.get(base, []),
              "COGNITO configuration " + base)
        expressions = block.get("expressions") or {}
        for key, references in COGNITO_REFERENCES[base].items():
            expression = expressions.get(key)
            check(isinstance(expression, dict) and set(expression) == {"references"} and exporter.canonical_refs(expression["references"]) == references,
                  "COGNITO reference " + address + "/" + key)
        check(not set(COGNITO_COMPUTED[base]) & set(expressions), "COGNITO computed setting configured " + address)
        unknown = set(COGNITO_COMPUTED[base]) | set(COGNITO_REFERENCES[base])
        check(unknown_leaves(change.get("after_unknown")) == {"/" + key for key in unknown}, "COGNITO unknown " + address)
        check(normalize_unknown(change.get("after"), change.get("after_unknown")) == {**planned[address], **dict.fromkeys(unknown, "P3A_UNKNOWN_LEAF")},
              "COGNITO planned values " + address)
    planned_check(plan, managed, "COGNITO")
    outputs, prior_outputs = plan.get("output_changes"), plan.get("prior_state", {}).get("values", {}).get("outputs", {})
    check(isinstance(outputs, dict) and isinstance(prior_outputs, dict) and set(outputs) == set(prior_outputs) | set(COGNITO_OUTPUTS), "COGNITO output set")
    # Before the first apply the prior state has none of the four, or the login URL alone with exactly the contract's value.
    known = {name: value for name, value in prior_outputs.items() if name in COGNITO_OUTPUTS}
    check(known in ({}, {COGNITO_KNOWN_OUTPUT: COGNITO_PLANNED_OUTPUTS[COGNITO_KNOWN_OUTPUT]}), "COGNITO output set: prior state")
    for name, value in outputs.items():
        if name in COGNITO_OUTPUTS:
            check(value == COGNITO_OUTPUTS[name], "COGNITO output " + name)
        else:
            check(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown"), "COGNITO existing output changed " + name)
    check(plan.get("planned_values", {}).get("outputs", {}) == {**prior_outputs, **COGNITO_PLANNED_OUTPUTS}, "COGNITO output snapshot")
    configured_outputs = plan.get("configuration", {}).get("root_module", {}).get("outputs", {})
    for name, references in COGNITO_OUTPUT_REFERENCES.items():
        expression = (configured_outputs.get(name) or {}).get("expression")
        check(isinstance(expression, dict) and set(expression) == {"references"} and exporter.canonical_refs(expression["references"]) == references,
              "COGNITO output reference " + name)
    rest = p3c1_desired(plan, prior_managed, read_back)
    rules, copies = role_policy_copies(rest, prior_managed)
    drift_check(rest, rules)
    desired = prior_managed[P3C1_DESIRED]["values"]
    return {"result": "PASS", "mode": "cognito", **copies, "creates": len(COGNITO_CREATES), "changes": 0, "destroys": 0, "output_creates": len(COGNITO_OUTPUTS),
            "desired_image_sha": desired["value"], "desired_version": desired["version"],
            "scope": "saved-plan gate only; apply still requires separate approval"}


# Backend release (an API image): the pin PR moves local.ecs_api_image_sha, so the plan replaces the API and the
# measurement task definitions (container_definitions, the api image tag alone) and updates their two DAEMON services
# (task_definition alone): 2 add / 2 change / 2 destroy on the state P3-c left, nothing else. The shapes are those AWS
# provider 6.62.0 / Terraform 1.16.0 gave for both task definitions in the real saved plan of 2026-12-07; a first real
# plan that differs is a STOP, never a reason to widen this. The order the apply replaces them in is not part of the
# contract (that apply created the new revisions first and left one old revision registered): the post-check reads it.
API_TASKS = {"aws_ecs_task_definition.api": "aws_ecs_service.api", "aws_ecs_task_definition.measurement[0]": "aws_ecs_service.measurement[0]"}
API_ACTIONS = {**{task: ["delete", "create"] for task in API_TASKS}, **{service: ["update"] for service in API_TASKS.values()}}
API_PENDING = "aws_ssm_parameter.deploy_pending_migration_image_sha"
API_SHA = re.compile(r"[0-9a-f]{40}")
API_READ_BACK = re.compile(r"([0-9a-f]{40}|none)@([1-9][0-9]{0,9})")
# The pin line publish-api-image.sh reads too (#197): exactly one in ecs_application.tf.
API_PIN = re.compile(r'^  ecs_api_image_sha = "([0-9a-f]{40})"$', re.M)
API_TASK_AFTER = frozenset({"container_definitions", "cpu", "ephemeral_storage", "execution_role_arn", "family", "ipc_mode", "memory", "network_mode",
                            "pid_mode", "placement_constraints", "proxy_configuration", "region", "requires_compatibilities", "runtime_platform",
                            "skip_destroy", "tags", "tags_all", "task_role_arn", "track_latest", "volume"})
API_TASK_COMPUTED = frozenset({"arn", "arn_without_revision", "enable_fault_injection", "id", "revision"})
API_TASK_UNKNOWN = {"arn": True, "arn_without_revision": True, "enable_fault_injection": True, "ephemeral_storage": [], "id": True,
                    "placement_constraints": [], "proxy_configuration": [], "requires_compatibilities": [False], "revision": True,
                    "runtime_platform": [], "tags": {}, "tags_all": {}, "volume": []}
# AWS returns "" where the configuration leaves these unset; the planned replacement has null.
API_TASK_EMPTY_TO_NULL = frozenset({"cpu", "ipc_mode", "memory", "pid_mode", "task_role_arn"})
# Container keys AWS fills with [] when it describes a task definition and the configuration leaves out.
API_AWS_DEFAULTS = frozenset({"mountPoints", "systemControls", "volumesFrom", "environment"})
API_SERVICE_UNKNOWN = {"alarms": [], "capacity_provider_strategy": [], "deployment_circuit_breaker": [{}],
                       "deployment_configuration": [{"canary_configuration": [], "lifecycle_hook": [], "linear_configuration": []}],
                       "deployment_controller": [{}], "load_balancer": [], "network_configuration": [], "ordered_placement_strategy": [],
                       "placement_constraints": [], "service_connect_configuration": [], "service_registries": [], "tags": {}, "tags_all": {},
                       "task_definition": True, "triggers": {}, "volume_configuration": [], "vpc_lattice_configurations": []}
# The API's own access to AWS (api_storage.tf, #230 and #229): the role of the API task. Its modes are api-storage,
# api-storage-settle and api-switch. The settings are on the template alone (ecs_measurement.tf leaves them out): the
# service gets them with the next api-release, and the On-Demand standby from the revision the service runs.
STORAGE_TASK = RELEASE_TEMPLATE
STORAGE_ACTIONS = {STORAGE_TASK: ["delete", "create"]}
STORAGE_ROLE, STORAGE_ROLE_NAME = "aws_iam_role.api_task", "ec-portfolio-demo-api-task"
# The extra arguments of each backend release mode, read back right before the plan (api-settle: the previous image
# SHA first): the desired image, the last-known-good image and the pending migration marker as <value>@<version>.
API_ARGUMENTS = {"api-release": ("desired", "pending"), "api-converged": ("desired", "pending"), "api-rollback": ("desired", "pending"),
                 "api-settle": ("previous", "desired", "last-known-good", "pending"),
                 "api-storage": ("desired",), "api-storage-settle": ("desired",),
                 # <cart-store, receipt-storage or cognito>=<the new value>
                 "api-switch": ("desired", "switch")}


def api_source_pin(text):
    """The API image SHA the reviewed source pins: the one local.ecs_api_image_sha line of ecs_application.tf."""
    pins = API_PIN.findall(text)
    check(len(pins) == 1, "API source pin")
    return pins[0]


def api_parameter(prior_managed, address, read_back, label):
    """A deploy parameter in the refreshed state: exactly the value and version read back from AWS right before the plan."""
    match = API_READ_BACK.fullmatch(read_back) if isinstance(read_back, str) else None
    check(match is not None, label + " read-back format")
    stored = prior_managed[address].get("values", {})
    check(stored.get("value") == match[1] and type(stored.get("version")) is int and stored["version"] == int(match[2]), label + " read-back")
    return stored


def api_containers(text, label):
    definitions = strict_json(text or "null")
    check(isinstance(definitions, list) and definitions and all(isinstance(c, dict) and isinstance(c.get("name"), str) for c in definitions), label + " container shape")
    names = [c["name"] for c in definitions]
    check(len(names) == len(set(names)), label + " container names")
    return definitions


def api_image(definitions, label):
    """(repository, tag) of the one api container: an image tag that is a commit SHA, no digest."""
    images = [c.get("image") for c in definitions if c["name"] == "api"]
    check(len(images) == 1 and isinstance(images[0], str) and re.fullmatch(r"[^:@]+:[0-9a-f]{40}", images[0]) is not None, label + " api image")
    return images[0].rsplit(":", 1)


def api_canonical(container, defaults=frozenset()):
    """A container as the configuration states it: the AWS-filled empty defaults dropped, name/value lists in one order."""
    value = {k: v for k, v in container.items() if not (k in defaults and v == [])}
    for key in ("environment", "secrets"):
        if isinstance(value.get(key), list):
            value[key] = sorted(value[key], key=lambda item: json.dumps(item, sort_keys=True))
    return value


def api_task_role(prior_managed):
    """The one task role of a task definition a mode replaces: STORAGE_ROLE from the api-storage apply on, "" (as AWS
    returns none) before it. The modes that replace the measurement task are from before the adoption, and so before it."""
    if STORAGE_ROLE not in prior_managed:
        return ""
    role = prior_managed[STORAGE_ROLE].get("values", {})
    check(role.get("name") == STORAGE_ROLE_NAME and str(role.get("arn")).endswith(":role/" + STORAGE_ROLE_NAME), "API task role")
    return role["arn"]


def api_task_settings(managed, prior_managed, address, label, attach=False):
    """One task definition replaced, and what may change beside its containers: nothing, or, when the mode attaches it, the
    task role: none before, left to the apply after. Returns the refreshed state and the containers before and after."""
    entry, stored = managed[address], prior_managed[address].get("values", {})
    change = entry.get("change", {})
    new_role = {"task_role_arn"} if attach else set()
    check(entry.get("action_reason") == "replace_because_cannot_update"
          and sorted(change.get("replace_paths") or []) == sorted([["container_definitions"], *([key] for key in new_role)]), label + " replace reason")
    check(not entry.get("previous_address") and not change.get("importing") and "deposed" not in entry, label + " moved/imported/deposed")
    before, after = change.get("before"), change.get("after")
    check(isinstance(before, dict) and isinstance(after, dict) and before == stored, label + " before is the refreshed state")
    check(set(after) == API_TASK_AFTER - new_role and set(before) == API_TASK_AFTER | API_TASK_COMPUTED, label + " keys")
    check(change.get("after_unknown") == {**API_TASK_UNKNOWN, **dict.fromkeys(new_role, True)}, label + " unknown shape")
    check(before.get("skip_destroy") is False and before.get("track_latest") is False and isinstance(before.get("revision"), int), label + " revision handling")
    role = api_task_role(prior_managed)
    check(before.get("task_role_arn") == role, label + " task role")
    for key in sorted(API_TASK_AFTER - {"container_definitions"} - new_role):
        if key in API_TASK_EMPTY_TO_NULL and not (key == "task_role_arn" and role):
            check(before.get(key) == "" and after.get(key) is None, label + " normalization " + key)
        else:
            check(after.get(key) == before.get(key), label + " attribute " + key)
    old, new = api_containers(before.get("container_definitions"), label), api_containers(after.get("container_definitions"), label)
    check([c["name"] for c in old] == [c["name"] for c in new], label + " containers")
    return before, old, new


def api_same_containers(old, new, field, label):
    """Every container as it was, but for one field of the api container, which the caller judges."""
    for previous, planned in zip(old, new):
        check(set(previous) - set(planned) <= API_AWS_DEFAULTS and set(planned) <= set(previous), label + " container keys " + planned["name"])
        if planned["name"] == "api":
            previous, planned = {**previous, field: None}, {**planned, field: None}
        check(api_canonical(previous, API_AWS_DEFAULTS - set(planned)) == api_canonical(planned), label + " container " + planned["name"])


def api_task(managed, prior_managed, address, old_sha, new_sha, label):
    """One task definition replaced for a container_definitions change alone, and within it the api image tag alone:
    old_sha -> new_sha in the same repository. Every other attribute, the task role included, and every other container as
    the refreshed state has it. Returns the refreshed state (its arn is what the service runs)."""
    before, old, new = api_task_settings(managed, prior_managed, address, label)
    (old_repository, old_tag), (new_repository, new_tag) = api_image(old, label + " before"), api_image(new, label + " after")
    check(old_repository == new_repository and old_tag == old_sha and new_tag == new_sha and old_sha != new_sha, label + " image tag")
    api_same_containers(old, new, "image", label)
    return before


def api_service(managed, prior_managed, address, task_before, label):
    """One DAEMON service updated for its task_definition alone, from the replaced task definition."""
    entry, stored = managed[address], prior_managed[address].get("values", {})
    change = entry.get("change", {})
    check(not entry.get("previous_address") and not change.get("importing") and "deposed" not in entry, label + " moved/imported/deposed")
    before, after = change.get("before"), change.get("after")
    check(isinstance(before, dict) and isinstance(after, dict) and before == stored, label + " before is the refreshed state")
    check(change.get("after_unknown") == API_SERVICE_UNKNOWN, label + " unknown shape")
    check(set(after) == set(before) - {"task_definition"} and all(after[k] == before[k] for k in after), label + " only task_definition")
    check(before.get("task_definition") == task_before.get("arn") and before.get("scheduling_strategy") == "DAEMON"
          and before.get("wait_for_steady_state") is False, label + " runs the replaced task definition")


def api_take_drift(plan, address, label):
    """The one drift of `address` (or None) and the plan without it."""
    drifts = [d for d in plan.get("resource_drift", []) if isinstance(d, dict) and d.get("address") == address]
    check(len(drifts) <= 1, label + " drift duplicate")
    return (drifts[0] if drifts else None), {**plan, "resource_drift": [d for d in plan.get("resource_drift", []) if not any(d is x for x in drifts)]}


def api_parameter_drift(drift, stored, before_value, after_value, label):
    """One drift of a deploy parameter: before_value -> after_value with the version up and nothing else, bound to the
    refreshed state. Its planned change is the refreshed no-op every mode here requires of an unchanged resource."""
    change = drift.get("change", {})
    before, after = change.get("before"), change.get("after")
    check(change.get("actions") == ["update"] and not drift.get("previous_address") and not change.get("importing") and not change.get("after_unknown")
          and isinstance(before, dict) and isinstance(after, dict) and set(before) == set(after), label + " drift action")
    changed = {key for key in before if before[key] != after[key]}
    check(changed == ({"value", "version"} if before_value != after_value else {"version"}), label + " drift fields")
    check(before.get("value") == before_value and after == stored and after.get("value") == after_value
          and type(before.get("version")) is int and before["version"] < after["version"], label + " drift values")


def api_release_posture(plan, posture, service="aws_ecs_service.api"):
    """The posture drift of the API service in a plan that updates the service itself (api-release, api-rollback):
    runtime_posture binds a capacity drift to a no-op, so here, first, the one drift of the service must be exactly its
    desired_count in the posture's direction, bound to the refreshed state and to the planned update's before (the
    update itself is judged by api_service). runtime_posture then takes the group's drift as for every mode.
    origin-bundle-rollback updates the Spot group instead: the same for the group and its desired_capacity (the update is
    judged by bundle_group)."""
    if posture is None:
        return plan
    check(posture in RUNTIME_POSTURES, "POSTURE release unknown")
    capacity, label = RUNTIME_OWNED[service], "POSTURE release " + ("group" if service == BUNDLE_GROUP else "service")
    drifts = [d for d in plan.get("resource_drift", []) if isinstance(d, dict) and d.get("address") == service]
    check(len(drifts) <= 1, label + " duplicate")
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "POSTURE prior")
    planned = indexed(plan.get("resource_changes", []), "POSTURE changes").get(service, {}).get("change", {})
    for drift in drifts:
        change = drift.get("change", {})
        before, after = change.get("before"), change.get("after")
        check(change.get("actions") == ["update"] and not drift.get("previous_address") and not change.get("importing") and not change.get("after_unknown")
              and isinstance(before, dict) and isinstance(after, dict) and prior.get(service, {}).get("values") == after
              and planned.get("actions") == ["update"] and planned.get("before") == after, label + " binding")
        changed = {key for key in set(before) | set(after) if before.get(key) != after.get(key)}
        check(changed == {capacity} and (before.get(capacity), after.get(capacity)) == RUNTIME_POSTURES[posture], label + " drift")
    return {**plan, "resource_drift": [d for d in plan.get("resource_drift", []) if not any(d is x for x in drifts)]}


def api_refresh_view(plan):
    """A refresh-only plan as the other modes read a plan. Terraform writes neither resource_changes nor a planned
    resource for one (so the real refresh-only plan of 2026-12-04): that is the proof, and a normal plan, even with
    no change, has both. Every refreshed managed resource then reads as a no-op with its refreshed values, which is
    what the drift and posture checks bind each drift to."""
    check("resource_changes" not in plan and plan.get("planned_values", {}).get("root_module") == {}, "API settle not a refresh-only plan")
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "API settle prior")
    return {**plan, "resource_changes": [{"address": address, "mode": "managed", "type": value.get("type"), "change": {
        "actions": ["no-op"], "before": value.get("values"), "after": value.get("values"), "after_unknown": {}}}
        for address, value in prior.items() if value.get("mode") == "managed"]}


def api_posture_view(plan, mode, posture):
    """The plan the posture is taken from: the refresh-only view for the settle modes, the service's own posture drift taken
    out first for the modes that update the service, the group's for origin-bundle-rollback, the plan itself for every other mode."""
    if mode in ("api-settle", "api-storage-settle"):
        return api_refresh_view(plan)
    if mode in ("api-release", "api-rollback"):
        return api_release_posture(plan, posture)
    if mode == "origin-bundle-rollback":
        return api_release_posture(plan, posture, BUNDLE_GROUP)
    return plan


def api_replacements(plan, rendered, grants, label, ignores):
    """The common part of a release and a rollback: exactly the two replacements and the two service updates on the
    state P3-c left; every other resource no-op with its refreshed state."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, label)
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    check({address: action for address, action in actions.items() if action != ["no-op"]} == API_ACTIONS, label + " exact replacements and updates")
    check(set(managed) == set(prior_managed), label + " all prior resources represented")
    for address, resource in prior_managed.items():
        if address in API_ACTIONS:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), label + " existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing")
              and "deposed" not in managed[address], label + " existing unknown/moved")
    p3c_state(prior_managed, rendered, ignores, label)
    return managed, prior_managed


def validate_api_release(plan, rendered, grants, read_back, release_sha, ignores=None):
    """2 add / 2 change / 2 destroy, made right after the Publish of the release SHA: the two task definitions from the
    previous SHA (desired == last-known-good == the running task, read back) to the pinned one, the services to them.
    The pending migration marker the Publish wrote (none -> release SHA, read back) is the one drift beyond the
    allow-list, a same-SHA rewrite of the desired image and the role copies a PAY.JP step left (role_policy_copies)."""
    check(isinstance(release_sha, str) and API_SHA.fullmatch(release_sha) is not None, "API release SHA format")
    managed, prior_managed = api_replacements(plan, rendered, grants, "API release", ignores)
    settled = p3c1_desired(plan, prior_managed, read_back[0])
    previous = prior_managed[P3C1_DESIRED]["values"]["value"]
    for task, service in API_TASKS.items():
        task_before = api_task(managed, prior_managed, task, previous, release_sha, "API release task " + task)
        api_service(managed, prior_managed, service, task_before, "API release service " + service)
    cutover_tail(plan, managed, "API release")
    pending = api_parameter(prior_managed, API_PENDING, read_back[1], "API release pending")
    drift, settled = api_take_drift(settled, API_PENDING, "API release pending")
    check(drift is not None, "API release pending drift missing")
    api_parameter_drift(drift, pending, "none", release_sha, "API release pending")
    rules, copies = role_policy_copies(settled, prior_managed)
    drift_check(settled, rules)
    return {"result": "PASS", "mode": "api-release", **copies, "creates": 2, "changes": 2, "destroys": 2, "image_sha_before": previous, "image_sha_after": release_sha,
            "task_revisions_before": {task: prior_managed[task]["values"]["revision"] for task in API_TASKS},
            "desired": read_back[0], "pending": read_back[1],
            "scope": "saved-plan gate only; apply still requires separate approval; the post-check reads every task definition revision"}


def validate_api_rollback(plan, rendered, grants, read_back, rollback_sha, ignores=None):
    """2 add / 2 change / 2 destroy back to the pinned previous SHA after a release that did not finish (R6 or R7
    failed): the task definitions from the release SHA the pending marker still holds (read back, no drift) to the pin,
    which desired and last-known-good already hold (read back). desired may drift only as the same SHA written again
    (an od-standby run that wrote the release SHA must be undone by its own approved step first); nothing else beyond
    the allow-list. The marker stays: the database keeps the release's migrations."""
    check(isinstance(rollback_sha, str) and API_SHA.fullmatch(rollback_sha) is not None, "API rollback SHA format")
    managed, prior_managed = api_replacements(plan, rendered, grants, "API rollback", ignores)
    desired = api_parameter(prior_managed, P3C1_DESIRED, read_back[0], "API rollback desired")
    pending = api_parameter(prior_managed, API_PENDING, read_back[1], "API rollback pending")
    abandoned = pending["value"]
    check(desired["value"] == prior_managed[P3C1_LAST_GOOD].get("values", {}).get("value") == rollback_sha
          and API_SHA.fullmatch(abandoned) is not None and abandoned != rollback_sha, "API rollback parameters")
    for task, service in API_TASKS.items():
        task_before = api_task(managed, prior_managed, task, abandoned, rollback_sha, "API rollback task " + task)
        api_service(managed, prior_managed, service, task_before, "API rollback service " + service)
    cutover_tail(plan, managed, "API rollback")
    drift, settled = api_take_drift(plan, P3C1_DESIRED, "API rollback desired")
    if drift is not None:
        api_parameter_drift(drift, desired, rollback_sha, rollback_sha, "API rollback desired")
    drift_check(settled)
    return {"result": "PASS", "mode": "api-rollback", "creates": 2, "changes": 2, "destroys": 2, "image_sha_before": abandoned, "image_sha_after": rollback_sha,
            "task_revisions_before": {task: prior_managed[task]["values"]["revision"] for task in API_TASKS},
            "desired": read_back[0], "pending": read_back[1],
            "scope": "saved-plan gate only; apply still requires separate approval; the pending marker is left as it is"}


def validate_api_converged(plan, rendered, grants, read_back, pin, ignores=None):
    """The convergence plan right after a release or rollback apply: every resource no-op with its refreshed state,
    every output no-op, no drift beyond the allow-list (no parameter drift at all). Both task definitions hold the
    pinned image and the services run them. After a release, desired == last-known-good is still the previous SHA
    and the marker the pinned one; after a rollback, desired == last-known-good is the pin and the marker the release
    that was abandoned. The two read the same states differently, so a plan passes as at most one of them."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "API converged")
    check(all(value.get("change", {}).get("actions") == ["no-op"] for value in managed.values()), "API converged changes")
    check(set(managed) == set(prior_managed), "API converged all prior resources represented")
    for address, resource in prior_managed.items():
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values") and not change.get("after_unknown")
              and not managed[address].get("previous_address") and "deposed" not in managed[address], "API converged existing changed " + address)
    p3c_state(prior_managed, rendered, ignores, "API converged")
    cutover_tail(plan, managed, "API converged")
    desired = api_parameter(prior_managed, P3C1_DESIRED, read_back[0], "API converged desired")
    pending = api_parameter(prior_managed, API_PENDING, read_back[1], "API converged pending")
    last_good = prior_managed[P3C1_LAST_GOOD].get("values", {}).get("value")
    for task, service in API_TASKS.items():
        values = prior_managed[task].get("values", {})
        image = api_image(api_containers(values.get("container_definitions"), "API converged " + task), "API converged " + task)[1]
        check(image == pin, "API converged image " + task)
        check(prior_managed[service].get("values", {}).get("task_definition") == values.get("arn"), "API converged service " + service)
    if desired["value"] != pin:
        check(desired["value"] == last_good and pending["value"] == pin, "API converged release parameters")
        direction = "release"
    else:
        check(last_good == pin and API_SHA.fullmatch(pending["value"]) is not None and pending["value"] != pin, "API converged rollback parameters")
        direction = "rollback"
    drift_check(plan)  # nothing beyond the allow-list: no parameter drifts here
    return {"result": "PASS", "mode": "api-converged", "direction": direction, "image_sha": pin, "desired": read_back[0], "pending": read_back[1],
            "task_revisions": {task: prior_managed[task]["values"].get("revision") for task in API_TASKS}}


def validate_api_settle(plan, rendered, grants, read_back, release_sha, ignores=None):
    """The refresh-only plan (api_refresh_view) after the release finished: the On-Demand standby converged on the
    release SHA (R7: desired and last-known-good previous -> release) and the Publish cleared the marker (R8: release ->
    none). Both task definitions hold the release image and the services run them. The drift beyond the allow-list is
    exactly those three transitions, value and version only, from the previous SHA given; no resource or output
    changes. A marker still open is not a settled release: it is refused."""
    check(isinstance(release_sha, str) and API_SHA.fullmatch(release_sha) is not None, "API settle SHA format")
    previous = read_back[0]
    check(isinstance(previous, str) and API_SHA.fullmatch(previous) is not None and previous != release_sha, "API settle previous SHA")
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "API settle")
    p3c_state(prior_managed, rendered, ignores, "API settle")
    outputs = plan.get("output_changes")
    check(isinstance(outputs, dict) and all(isinstance(value, dict) and value.get("actions") == ["no-op"] and value.get("before") == value.get("after")
                                            and not value.get("after_unknown") for value in outputs.values()), "API settle output changed")
    check(plan.get("planned_values", {}).get("outputs", {}) == plan.get("prior_state", {}).get("values", {}).get("outputs", {}), "API settle output snapshot changed")
    desired = api_parameter(prior_managed, P3C1_DESIRED, read_back[1], "API settle desired")
    last_good = api_parameter(prior_managed, P3C1_LAST_GOOD, read_back[2], "API settle last-known-good")
    pending = api_parameter(prior_managed, API_PENDING, read_back[3], "API settle pending")
    check(desired["value"] == last_good["value"] == release_sha, "API settle image parameters")
    check(pending["value"] == "none", "API settle pending marker open")
    for task, service in API_TASKS.items():
        values = prior_managed[task].get("values", {})
        image = api_image(api_containers(values.get("container_definitions"), "API settle " + task), "API settle " + task)[1]
        check(image == release_sha, "API settle image " + task)
        check(prior_managed[service].get("values", {}).get("task_definition") == values.get("arn"), "API settle service " + service)
    rest = plan
    for address, stored, before_value in ((P3C1_DESIRED, desired, previous), (P3C1_LAST_GOOD, last_good, previous), (API_PENDING, pending, release_sha)):
        drift, rest = api_take_drift(rest, address, "API settle " + address)
        check(drift is not None, "API settle drift missing " + address)
        api_parameter_drift(drift, stored, before_value, stored["value"], "API settle " + address)
    drift_check(rest)
    return {"result": "PASS", "mode": "api-settle", "image_sha_before": previous, "image_sha": release_sha, "desired": read_back[1],
            "last_known_good": read_back[2], "pending": read_back[3],
            "scope": "refresh-only saved-plan gate; its apply records the three parameters in the state and still requires separate approval"}


# The API's own access to AWS (api_storage.tf): the table of the carts (#230), the bucket of the receipts (#229) and the one
# role both hosts give the API. api-storage creates them while both features are off, api-storage-settle records the copies
# that apply leaves behind, api-switch turns one feature on or off in the template, or gives it another stage of the Cognito
# sign-in (cognito_settings.tf). None of the three changes what runs.
# The values below are the reviewed ones, not read from the source; the provider's shapes are those of an offline plan of
# AWS provider 6.62.0 / Terraform 1.16.0.
STORAGE_POLICY, STORAGE_TABLE, STORAGE_BUCKET = "aws_iam_role_policy.api_task_storage", "aws_dynamodb_table.cart", "aws_s3_bucket.receipts"
STORAGE_HOST_ROLE, STORAGE_HOST_POLICY = "aws_iam_role.ec2", "aws_iam_role_policy.ec2_deployment_state"
STORAGE_RELEASE_ROLE, STORAGE_RELEASE_POLICY = "aws_iam_role.runtime_api_release", "aws_iam_role_policy.runtime_api_release"
STORAGE_SIBLING, STORAGE_SIBLING_NAME = "aws_ssm_parameter.runtime_db_host", "/ec-portfolio/demo/runtime/db-host"
STORAGE_TABLE_NAME, STORAGE_BUCKET_NAME, STORAGE_REGION = "ec-portfolio-demo-cart", "ec-portfolio-demo-receipts-e404b47e", "ap-northeast-1"
STORAGE_ENVIRONMENT = {"APP_AWS_CREDENTIALS": "container", "APP_CART_DYNAMODB_REGION": STORAGE_REGION, "APP_CART_DYNAMODB_TABLE": STORAGE_TABLE_NAME,
                       "APP_CART_STORE": "valkey", "APP_RECEIPT_S3_BUCKET": STORAGE_BUCKET_NAME, "APP_RECEIPT_S3_REGION": STORAGE_REGION,
                       "APP_RECEIPT_STORAGE": "none"}
# switch: (the variable of the API, the two values)
STORAGE_SWITCHES = {"cart-store": ("APP_CART_STORE", ("valkey", "dynamodb")), "receipt-storage": ("APP_RECEIPT_STORAGE", ("none", "s3"))}
# The stages of cognito_settings.tf, in its order. Each adds its variables to those of the one before it (cognito_stages).
COGNITO_STAGES = ("off", "on", "legacy-admin-off", "legacy-signup-off")
# What the template waits for in every apply, so a release never takes settings whose grants or table are not there yet. Not the
# policy of api-release: it names the service, which was created from the template. A release before that grant fails at
# RegisterTaskDefinition and changes nothing.
STORAGE_FIRST = frozenset({STORAGE_HOST_POLICY, STORAGE_POLICY, STORAGE_TABLE, "aws_s3_bucket_policy.receipts"})
# Of each create, what is left to the apply; and what the bucket's own resources refer to (their bucket is its id).
STORAGE_UNKNOWN = {
    STORAGE_TABLE: frozenset({"/arn", "/global_secondary_index", "/global_table_witness", "/id", "/point_in_time_recovery", "/read_capacity",
                              "/server_side_encryption", "/stream_arn", "/stream_label", "/stream_view_type", "/warm_throughput", "/write_capacity"}),
    STORAGE_BUCKET: frozenset({"/acceleration_status", "/acl", "/arn", "/bucket_domain_name", "/bucket_namespace", "/bucket_prefix", "/bucket_region",
                               "/bucket_regional_domain_name", "/cors_rule", "/grant", "/hosted_zone_id", "/id", "/lifecycle_rule", "/logging",
                               "/object_lock_configuration", "/object_lock_enabled", "/policy", "/replication_configuration", "/request_payer",
                               "/server_side_encryption_configuration", "/versioning", "/website", "/website_domain", "/website_endpoint"}),
    "aws_s3_bucket_public_access_block.receipts": frozenset({"/bucket", "/id"}),
    "aws_s3_bucket_ownership_controls.receipts": frozenset({"/bucket", "/id"}),
    "aws_s3_bucket_server_side_encryption_configuration.receipts": frozenset({
        "/bucket", "/id", "/rule/0/apply_server_side_encryption_by_default/0/kms_master_key_id", "/rule/0/blocked_encryption_types"}),
    "aws_s3_bucket_lifecycle_configuration.receipts": frozenset({"/bucket", "/expected_bucket_owner", "/id"}),
    "aws_s3_bucket_policy.receipts": frozenset({"/bucket", "/id"}),
    STORAGE_ROLE: frozenset({"/arn", "/create_date", "/id", "/inline_policy", "/managed_policy_arns", "/name_prefix", "/unique_id"}),
    STORAGE_POLICY: frozenset({"/id", "/name_prefix", "/role"}),
}
STORAGE_REFERENCES = {address: {"bucket": [STORAGE_BUCKET + ".id"]} for address in STORAGE_UNKNOWN if address.startswith("aws_s3_bucket_")}
STORAGE_REFERENCES[STORAGE_POLICY] = {"role": [STORAGE_ROLE + ".id"]}
STORAGE_REFERENCES[STORAGE_TASK] = {"task_role_arn": [STORAGE_ROLE + ".arn"]}


def storage_arns(prior_managed):
    """The ARNs the documents name, in the partition and account of an existing parameter and role of the Demo."""
    sibling = prior_managed[STORAGE_SIBLING].get("values", {}).get("arn")
    match = re.fullmatch(r"arn:(aws[a-z-]*):ssm:" + STORAGE_REGION + r":([0-9]{12}):parameter" + STORAGE_SIBLING_NAME, sibling or "")
    check(match is not None, "STORAGE sibling parameter")
    partition, account = match[1], match[2]
    host = prior_managed[STORAGE_HOST_ROLE].get("values", {}).get("arn")
    check(re.fullmatch(r"arn:" + partition + ":iam::" + account + r":role/[A-Za-z0-9+=,.@_-]+", host or "") is not None, "STORAGE host role")
    regional = lambda service, resource: "arn:" + partition + ":" + service + ":" + STORAGE_REGION + ":" + account + ":" + resource
    return {"account": account, "host": host, "tasks": regional("ecs", "*"), "table": regional("dynamodb", "table/" + STORAGE_TABLE_NAME),
            "bucket": "arn:" + partition + ":s3:::" + STORAGE_BUCKET_NAME, "role": "arn:" + partition + ":iam::" + account + ":role/" + STORAGE_ROLE_NAME,
            "service": regional("ecs", "service/ec-portfolio-demo/ec-portfolio-demo-api")}


def storage_trust(arns):
    """Who may take the role: an ECS task of this account and Region, and the On-Demand host's role."""
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "SpotTask", "Effect": "Allow", "Principal": {"Service": "ecs-tasks.amazonaws.com"}, "Action": "sts:AssumeRole",
         "Condition": {"StringEquals": {"aws:SourceAccount": arns["account"]}, "ArnLike": {"aws:SourceArn": arns["tasks"]}}},
        {"Sid": "OnDemandHost", "Effect": "Allow", "Principal": {"AWS": arns["host"]}, "Action": "sts:AssumeRole"}]}


def storage_grants(arns):
    """What the API may call: the carts by member, the receipts below one prefix, and nothing else."""
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "ReadAndWriteCarts", "Effect": "Allow", "Action": ["dynamodb:Query", "dynamodb:PutItem", "dynamodb:DeleteItem"], "Resource": arns["table"]},
        {"Sid": "ReadAndStoreReceipts", "Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"], "Resource": arns["bucket"] + "/receipts/*"},
        {"Sid": "TellMissingReceiptsFromRefusedOnes", "Effect": "Allow", "Action": "s3:ListBucket", "Resource": arns["bucket"]}]}


def storage_transport(arns):
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": [arns["bucket"], arns["bucket"] + "/*"],
         "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}


def storage_planned(arns, root_tags):
    """Every value the plan of a create states, but the ones left unset; a policy as its document."""
    tagged = lambda name: {"tags": {"Name": name}, "tags_all": {**root_tags, "Name": name}, "region": STORAGE_REGION}
    return {
        STORAGE_TABLE: {"name": STORAGE_TABLE_NAME, "billing_mode": "PAY_PER_REQUEST", "hash_key": "userId", "range_key": "productId",
                        "deletion_protection_enabled": True, "attribute": [{"name": "productId", "type": "N"}, {"name": "userId", "type": "N"}],
                        "ttl": [{"attribute_name": "expiresAt", "enabled": True}], **tagged(STORAGE_TABLE_NAME)},
        STORAGE_BUCKET: {"bucket": STORAGE_BUCKET_NAME, "force_destroy": False, **tagged(STORAGE_BUCKET_NAME)},
        "aws_s3_bucket_public_access_block.receipts": {"block_public_acls": True, "ignore_public_acls": True, "block_public_policy": True,
                                                       "restrict_public_buckets": True, "region": STORAGE_REGION},
        "aws_s3_bucket_ownership_controls.receipts": {"rule": [{"object_ownership": "BucketOwnerEnforced"}], "region": STORAGE_REGION},
        "aws_s3_bucket_server_side_encryption_configuration.receipts": {
            "rule": [{"apply_server_side_encryption_by_default": [{"sse_algorithm": "AES256"}], "bucket_key_enabled": True}], "region": STORAGE_REGION},
        "aws_s3_bucket_lifecycle_configuration.receipts": {
            "rule": [{"id": "expire-receipts", "status": "Enabled", "prefix": "", "filter": [{"prefix": "receipts/"}],
                      "expiration": [{"days": 7, "expired_object_delete_marker": False}],
                      "abort_incomplete_multipart_upload": [{"days_after_initiation": 1}]}],
            "transition_default_minimum_object_size": "all_storage_classes_128K", "region": STORAGE_REGION},
        "aws_s3_bucket_policy.receipts": {"policy": storage_transport(arns), "region": STORAGE_REGION},
        STORAGE_ROLE: {"name": STORAGE_ROLE_NAME, "description": "Demo API: the cart table and the receipt bucket, on both hosts", "path": "/",
                       "max_session_duration": 3600, "force_detach_policies": False, "assume_role_policy": storage_trust(arns),
                       "tags": {"Name": STORAGE_ROLE_NAME}, "tags_all": {**root_tags, "Name": STORAGE_ROLE_NAME}},
        STORAGE_POLICY: {"name": "api-storage", "policy": storage_grants(arns)},
    }


def storage_stated(value):
    """A planned value without what the plan leaves unset: null and empty blocks, at any depth. Lists keep their order but
    for the table's attributes, a set."""
    if isinstance(value, dict):
        stated = {key: storage_stated(item) for key, item in value.items()}
        return {key: item for key, item in stated.items() if item not in (None, [], {})}
    return [storage_stated(item) for item in value] if isinstance(value, list) else value


def storage_references(configured, address, label):
    """A value left to the apply is what the reviewed source says it is made of."""
    expressions = configured.get(address, {}).get("expressions", {})
    for key, references in STORAGE_REFERENCES.get(address, {}).items():
        expression = expressions.get(key)
        check(isinstance(expression, dict) and set(expression) == {"references"} and exporter.canonical_refs(expression["references"]) == references,
              label + " reference " + address + "/" + key)


def api_variables(old, new, label):
    """{name: value} of the api container's environment, before and after: no name twice."""
    named = []
    for definitions in (old, new):
        items = [c for c in definitions if c["name"] == "api"][0].get("environment")
        check(isinstance(items, list) and all(isinstance(item, dict) and set(item) == {"name", "value"} for item in items), label + " environment shape")
        named.append({item["name"]: item["value"] for item in items})
        check(len(named[-1]) == len(items), label + " environment names")
    return named


def storage_environment(old, new, wanted, label):
    """The api container's environment: exactly these variables new or changed, each other one kept."""
    before, after = api_variables(old, new, label)
    check(set(before) <= set(after) and {name: value for name, value in after.items() if before.get(name) != value} == wanted, label + " environment")
    return before


def storage_order(configured, label):
    waits = set(configured.get(STORAGE_TASK, {}).get("depends_on", []))
    check(STORAGE_FIRST <= waits, label + " template order")


def storage_unchanged(managed, prior_managed, changed, label):
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), label + " existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing")
              and "deposed" not in managed[address], label + " existing unknown/moved")


def storage_grant_statements(document, address, arns):
    """(the policy before the api-storage apply, the policy after it) of one of the two policies that apply extends, from
    either of them. The host: two statements after ReadDeploymentState, the reads of the revision the API service runs, the
    source of the standby's settings. api-release: the API's own role beside the execution role in what it may pass."""
    after = payjp_statements(document, "APISTORAGE grant " + address)
    if address == STORAGE_HOST_POLICY:
        added = [{"Sid": "ReadApiServiceRevision", "Effect": "Allow", "Action": "ecs:DescribeServices", "Resource": arns["service"]},
                 {"Sid": "ReadApiSettings", "Effect": "Allow", "Action": "ecs:DescribeTaskDefinition", "Resource": "*"}]
        old = [statement for statement in after["Statement"] if statement not in added]
        index = [statement.get("Sid") for statement in old].index("ReadDeploymentState") + 1
        return {**after, "Statement": old}, {**after, "Statement": old[:index] + added + old[index:]}
    sids = ("PassTaskExecutionRole", "PassTaskRoles")
    named = [payjp_list(statement.get("Resource")) for statement in after["Statement"] if statement.get("Sid") in sids]
    check(len(named) == 1 and str(named[0][0]).endswith(":role/ec-portfolio-demo-ecs-task-execution"), "APISTORAGE grant roles")
    versions = ({"Sid": sids[0], "Resource": named[0][0]}, {"Sid": sids[1], "Resource": [named[0][0], arns["role"]]})
    return tuple({**after, "Statement": [{**statement, **version} if statement.get("Sid") in sids else statement for statement in after["Statement"]]}
                 for version in versions)


def storage_grant(managed, prior, address, arns):
    """One of the two policies extended: exactly from the one before to the one after."""
    before, after = p3a3_update(managed, prior, address, set())
    check(p3a2_changed_keys(before, after) == {"policy"}, "APISTORAGE grant fields " + address)
    old, new = [payjp_statements(values.get("policy"), "APISTORAGE grant " + address) for values in (before, after)]
    check((old, new) == storage_grant_statements(before["policy"], address, arns), "APISTORAGE grant document " + address)


def validate_api_storage(plan, rendered, grants, read_back, ignores=None):
    """10 add / 2 change / 1 destroy: the 9 creates, the task template replaced, and the grants of the host and of api-release.
    Nothing that runs changes: the service stays on its revision, and the first api-release after this one brings the role
    and the seven settings that say the carts stay in Valkey and there are no receipts. The measurement task and service stay
    as they are, without either. No drift beyond the allow-list but the image parameters and the revision a release left and
    the role copies of an earlier step."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "APISTORAGE")
    actions = {address: value.get("change", {}).get("actions") for address, value in managed.items()}
    expected = {**dict.fromkeys(STORAGE_UNKNOWN, ["create"]), **STORAGE_ACTIONS, STORAGE_HOST_POLICY: ["update"], STORAGE_RELEASE_POLICY: ["update"]}
    check({address: action for address, action in actions.items() if action != ["no-op"]} == expected, "APISTORAGE exact changes")
    check(set(managed) - set(STORAGE_UNKNOWN) == set(prior_managed), "APISTORAGE all prior resources represented")
    storage_unchanged(managed, prior_managed, expected, "APISTORAGE")
    p3c_state(prior_managed, rendered, ignores, "APISTORAGE")
    arns = storage_arns(prior_managed)
    sibling = prior_managed[STORAGE_SIBLING]["values"]
    check(isinstance(sibling.get("tags_all"), dict) and isinstance(sibling.get("tags"), dict), "APISTORAGE sibling tags")
    planned = storage_planned(arns, {key: value for key, value in sibling["tags_all"].items() if key not in sibling["tags"]})
    configured = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "APISTORAGE configuration")
    for address in sorted(STORAGE_UNKNOWN):
        change = managed[address]["change"]
        check(change.get("before") is None and not change.get("importing") and not managed[address].get("previous_address"), "APISTORAGE create " + address)
        check(unknown_leaves(change.get("after_unknown")) == STORAGE_UNKNOWN[address] and isinstance(change.get("after"), dict), "APISTORAGE unknown " + address)
        stated = storage_stated(change["after"])
        for key in ("policy", "assume_role_policy"):
            if key in stated:
                stated[key] = strict_json(stated[key])
        if address == STORAGE_TABLE:
            stated["attribute"] = sorted(stated.get("attribute", []), key=lambda item: item["name"])
        check(stated == planned[address], "APISTORAGE values " + address)
        storage_references(configured, address, "APISTORAGE")
    for address in (STORAGE_HOST_POLICY, STORAGE_RELEASE_POLICY):
        storage_grant(managed, prior, address, arns)
    _, old, new = api_task_settings(managed, prior_managed, STORAGE_TASK, "APISTORAGE task", attach=True)
    api_same_containers(old, new, "environment", "APISTORAGE task")
    check(not set(storage_environment(old, new, STORAGE_ENVIRONMENT, "APISTORAGE task")) & set(STORAGE_ENVIRONMENT), "APISTORAGE environment already there")
    storage_references(configured, STORAGE_TASK, "APISTORAGE")
    storage_order(configured, "APISTORAGE")
    cutover_tail(plan, managed, "APISTORAGE")
    settled = p3c1_desired(plan, prior_managed, read_back[0])
    rules, copies = role_policy_copies(settled, prior_managed, {STORAGE_HOST_POLICY})
    drift_check(settled, rules)
    return {"result": "PASS", "mode": "api-storage", **copies, "creates": 10, "changes": 2, "destroys": 1, "cart_store": "valkey", "receipt_storage": "none",
            "desired": read_back[0], "scope": "saved-plan gate only; apply still requires separate approval; api-storage-settle records what the apply leaves, then api-release"}


def storage_switch(argument):
    """(the switch, its new value) of `cart-store=dynamodb` and the like."""
    name, _, value = argument.partition("=") if isinstance(argument, str) else ("", "", "")
    check(value in (COGNITO_STAGES if name == "cognito" else STORAGE_SWITCHES.get(name, ("", ()))[1]), "APISWITCH argument")
    return name, value


def cognito_stages(prior_managed, label):
    """{stage: the APP_AUTH_ variables of the template at it}, with the values of the pool in the refreshed state."""
    check(set(COGNITO_CREATES) <= set(prior_managed), label + " user pool missing")
    values = lambda address: prior_managed.get(address, {}).get("values", {})
    pool, clients = values(COGNITO_POOL), {key: values(COGNITO_CLIENT + '["' + key + '"]') for key in COGNITO_CLIENTS}
    check(re.fullmatch(COGNITO_REGION + r"_[A-Za-z0-9]+", str(pool.get("id"))) is not None
          and pool.get("endpoint") == "cognito-idp." + COGNITO_REGION + ".amazonaws.com/" + pool["id"], label + " user pool")
    check(all(item.get("user_pool_id") == pool["id"] for item in (values(COGNITO_DOMAIN), *clients.values()))
          and values(COGNITO_DOMAIN).get("domain") == COGNITO_NAME, label + " user pool domain or client")
    check(all(re.fullmatch(r"[a-z0-9]+", str(client.get("id"))) for client in clients.values()) and clients["store"]["id"] != clients["admin"]["id"],
          label + " client IDs")
    added = ({}, {"APP_AUTH_COGNITO_ENABLED": "true", "APP_AUTH_COGNITO_ISSUER": "https://" + pool["endpoint"], "APP_AUTH_COGNITO_MANAGED_LOGIN_URL": COGNITO_LOGIN_URL,
                  "APP_AUTH_COGNITO_STORE_CLIENT_ID": clients["store"]["id"], "APP_AUTH_COGNITO_ADMIN_CLIENT_ID": clients["admin"]["id"]},
             {"APP_AUTH_LEGACY_ADMIN_ENABLED": "false"}, {"APP_AUTH_LEGACY_SIGNUP_ENABLED": "false"})
    stages, variables = {}, {}
    for stage, more in zip(COGNITO_STAGES, added):
        variables = {**variables, **more}
        stages[stage] = variables
    return stages


def cognito_switch(old, new, value, prior_managed, label):
    """The stage the template had. Its APP_AUTH_ variables were exactly those of another stage, they become exactly those of
    `value`, and no other variable changes."""
    stages, sides = cognito_stages(prior_managed, label), api_variables(old, new, label)
    before, after = [{name: item for name, item in side.items() if name.startswith("APP_AUTH_")} for side in sides]
    kept = [{name: item for name, item in side.items() if not name.startswith("APP_AUTH_")} for side in sides]
    check(kept[0] == kept[1], label + " other variables")
    check(after == stages[value], label + " stage after")
    previous = [stage for stage, variables in stages.items() if variables == before]
    check(len(previous) == 1 and previous[0] != value, label + " stage before")
    return previous[0]


def validate_api_switch(plan, rendered, grants, read_back, ignores=None):
    """1 add / 0 change / 1 destroy: one feature to the value the command names, in the one variable of the task template, or
    the Cognito sign-in to the stage it names, in its variables. The other features, the image, the role and everything else
    stay, the service on its revision too: the next api-release brings the value to both hosts at once, since the standby
    starts with the settings of the revision the service runs. Both directions: back is the same plan with the old value. No drift beyond the allow-list but the image parameters and the
    revision a release left and the role copies of a PAY.JP step."""
    name, value = storage_switch(read_back[1])
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "APISWITCH")
    actions = {address: item.get("change", {}).get("actions") for address, item in managed.items()}
    check({address: action for address, action in actions.items() if action != ["no-op"]} == STORAGE_ACTIONS, "APISWITCH exact changes")
    check(set(managed) == set(prior_managed), "APISWITCH all prior resources represented")
    check(set(STORAGE_UNKNOWN) <= set(prior_managed), "APISWITCH storage missing")
    storage_unchanged(managed, prior_managed, STORAGE_ACTIONS, "APISWITCH")
    p3c_state(prior_managed, rendered, ignores, "APISWITCH")
    _, old, new = api_task_settings(managed, prior_managed, STORAGE_TASK, "APISWITCH task")
    api_same_containers(old, new, "environment", "APISWITCH task")
    if name == "cognito":
        previous = cognito_switch(old, new, value, prior_managed, "APISWITCH cognito")
    else:
        variable, values = STORAGE_SWITCHES[name]
        previous = next(item for item in values if item != value)
        check(storage_environment(old, new, {variable: value}, "APISWITCH task").get(variable) == previous, "APISWITCH variable before")
    storage_order(indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "APISWITCH configuration"), "APISWITCH")
    cutover_tail(plan, managed, "APISWITCH")
    settled = p3c1_desired(plan, prior_managed, read_back[0])
    rules, copies = role_policy_copies(settled, prior_managed)
    drift_check(settled, rules)
    return {"result": "PASS", "mode": "api-switch", **copies, "creates": 1, "changes": 0, "destroys": 1, "switch": name, "value_before": previous, "value_after": value,
            "desired": read_back[0], "scope": "saved-plan gate only; apply still requires separate approval; api-release then brings it to both hosts"}


def storage_bucket_copies(plan, prior_managed, arns):
    """The plan without the bucket's own copies of three settings its separate resources made: each unset (the encryption:
    AWS's default) when the bucket was created, and now exactly the reviewed one."""
    drift, rest = api_take_drift(plan, STORAGE_BUCKET, "APISTORAGE settle bucket")
    if drift is None:
        return rest
    change, stored = drift.get("change", {}), prior_managed[STORAGE_BUCKET].get("values", {})
    before, after = change.get("before"), change.get("after")
    check(change.get("actions") == ["update"] and not drift.get("previous_address") and not change.get("importing") and not change.get("after_unknown")
          and isinstance(before, dict) and after == stored, "APISTORAGE settle bucket action")
    moved = p3a2_changed_keys(before, after)
    check(moved <= {"policy", "lifecycle_rule", "server_side_encryption_configuration"}, "APISTORAGE settle bucket fields")
    encryption = lambda key: [{"rule": [{"apply_server_side_encryption_by_default": [{"sse_algorithm": "AES256"}], "bucket_key_enabled": key}]}]
    if "policy" in moved:
        check(before.get("policy") in (None, "") and strict_json(after.get("policy") or "null") == storage_transport(arns), "APISTORAGE settle bucket policy")
    if "server_side_encryption_configuration" in moved:
        check([[storage_filled(rule) for rule in values.get("server_side_encryption_configuration") or []] for values in (before, after)]
              == [encryption(False), encryption(True)], "APISTORAGE settle bucket encryption")
    if "lifecycle_rule" in moved:
        rules = [storage_filled(rule) for rule in after.get("lifecycle_rule") or []]
        check(before.get("lifecycle_rule") == [] and rules == [{"id": "expire-receipts", "enabled": True, "prefix": "receipts/", "abort_incomplete_multipart_upload_days": 1,
                                                                "expiration": [{"days": 7, "expired_object_delete_marker": False}]}], "APISTORAGE settle bucket lifecycle")
    return rest


def storage_filled(value):
    """A stored value without its empty strings, empty blocks and nulls, at any depth."""
    if isinstance(value, dict):
        filled = {key: storage_filled(item) for key, item in value.items()}
        return {key: item for key, item in filled.items() if item not in (None, "", [], {})}
    return [storage_filled(item) for item in value] if isinstance(value, list) else value


def validate_api_storage_settle(plan, rendered, grants, read_back, ignores=None):
    """The refresh-only plan (api_refresh_view) after the api-storage apply. An apply stores each policy and each setting of
    the bucket, but not the copy the role or the bucket itself keeps of it, so the next plan of whatever change would show
    them as drift. Exactly those copies, each equal to its own resource in the refreshed state, and nothing else."""
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, "APISTORAGE settle")
    p3c_state(prior_managed, rendered, ignores, "APISTORAGE settle")
    check(set(STORAGE_UNKNOWN) <= set(prior_managed), "APISTORAGE settle storage missing")
    outputs = plan.get("output_changes")
    check(isinstance(outputs, dict) and all(isinstance(value, dict) and value.get("actions") == ["no-op"] and value.get("before") == value.get("after")
                                            and not value.get("after_unknown") for value in outputs.values()), "APISTORAGE settle output changed")
    arns = storage_arns(prior_managed)
    earlier = {}
    for address in (STORAGE_HOST_POLICY, STORAGE_RELEASE_POLICY):
        document = prior_managed[address].get("values", {}).get("policy")
        earlier[address], now = storage_grant_statements(document, address, arns)
        check(strict_json(document) == now, "APISTORAGE settle grant missing " + address)
    check(strict_json(prior_managed[STORAGE_POLICY].get("values", {}).get("policy") or "null") == storage_grants(arns), "APISTORAGE settle task grant")
    rules = {STORAGE_HOST_ROLE: {"fields": ["inline_policy"], "previous_inline_policies": [{STORAGE_HOST_POLICY: earlier[STORAGE_HOST_POLICY]}]},
             STORAGE_RELEASE_ROLE: {"fields": ["inline_policy"], "previous_inline_policies": [{STORAGE_RELEASE_POLICY: earlier[STORAGE_RELEASE_POLICY]}]},
             STORAGE_ROLE: {"fields": ["inline_policy"], "previous_inline_policies": [{STORAGE_POLICY: None}]}}
    settled = storage_bucket_copies(p3c1_desired(plan, prior_managed, read_back[0]), prior_managed, arns)
    moved = {drift.get("address") for drift in settled.get("resource_drift", [])}
    check(set(rules) <= moved, "APISTORAGE settle role copies missing")
    drift_check(settled, rules)
    return {"result": "PASS", "mode": "api-storage-settle", "roles": sorted(rules), "desired": read_back[0],
            "scope": "refresh-only saved-plan gate; its apply records the copies in the state and still requires separate approval"}


API_STORAGE_VALIDATORS = {"api-storage": validate_api_storage, "api-storage-settle": validate_api_storage_settle, "api-switch": validate_api_switch}
def regular_file(value, code):
    path = Path(value)
    check(path.is_file() and not path.is_symlink(), code)
    return path


def saved_plan_json(saved_plan):
    """`terraform show -json` of the saved plan, read in the initialized Demo directory.

    It only reads the plan file and the provider schemas; AWS variables are
    dropped so no credential is reachable from it.
    """
    environment = {key: value for key, value in os.environ.items() if not key.startswith("AWS_")}
    result = subprocess.run([exporter.TF_DEFAULT, "show", "-json", str(saved_plan)], cwd=exporter.DEMO, env=environment,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    check(result.returncode == 0, "PG0 terraform show of the saved plan failed")
    return strict_json(result.stdout.decode())


# One mode for every change of the state machines' definitions alone, from #252 on. The modes before it each name the states
# of one reviewed change; here the pull request is that review, and the gate holds the plan to the committed definitions and
# to nothing else moving. A change that also touches a policy, a rule or any other resource needs a mode of its own.
DEFINITION_MACHINES = (*P3C0_MACHINES, RELEASE_MACHINE)


def committed_definitions(rendered, release):
    sources = {**{address: rendered["resources"][address] for address in P3C0_MACHINES}, RELEASE_MACHINE: release["resources"][RELEASE_MACHINE]}
    return {address: strict_json(resource["definition"]) for address, resource in sources.items()}


def definition_states(old, new):
    """What to compare with the pull request: the states that come, go and change."""
    before, after = old["States"], new["States"]
    return {"added": sorted(set(after) - set(before)), "removed": sorted(set(before) - set(after)),
            "changed": sorted(name for name in set(before) & set(after) if before[name] != after[name])}


def machine_changes(plan, rendered, grants, release, read_back, ignores, label, documents=frozenset()):
    """What `definitions` and `documents` share: the machines that change, each to exactly the committed definition, on a state
    where everything else is the committed source and stays. `documents`: those the mode updates too, judged by the mode."""
    committed = committed_definitions(rendered, release)
    changed = {item["address"] for item in plan["resource_changes"] if item.get("mode") == "managed" and item["change"].get("actions") != ["no-op"]}
    updated = changed - set(documents)
    check(bool(updated) and set(documents) <= changed and updated <= set(DEFINITION_MACHINES), label + " exact updates")
    changes, managed, prior, prior_managed = cutover_common(plan, rendered, grants, label, updating=changed)
    check(set(managed) == set(prior_managed), label + " all prior resources represented")
    check(release_adopted(prior_managed), label + " api-release not adopted")
    check(not eip_writer(release["resources"][RELEASE_MACHINE]["definition"]), label + " EIP writer " + RELEASE_MACHINE)
    for address, resource in prior_managed.items():
        if address in changed:
            continue
        change = managed[address]["change"]
        check(change.get("before") == change.get("after") == resource.get("values"), label + " existing changed " + address)
        check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), label + " existing unknown/moved")
    check(RELEASE_MACHINE in changed or strict_json(prior_managed[RELEASE_MACHINE]["values"]["definition"]) == committed[RELEASE_MACHINE],
          label + " machine definition " + RELEASE_MACHINE)
    p3c_state(prior_managed, rendered, ignores, label)
    states = {}
    for address in sorted(updated):
        before, after = p3a3_update(managed, prior, address, set())
        check(p3a2_changed_keys(before, after) == {"definition"}, label + " machine changed fields " + address)
        old, new = strict_json(before["definition"]), strict_json(after["definition"])
        check(new == committed[address], label + " machine committed definition " + address)
        states[address] = definition_states(old, new)
    cutover_tail(plan, managed, label)
    settled = p3c1_desired(plan, prior_managed, read_back)
    rules, copies = role_policy_copies(settled, prior_managed)
    drift_check(settled, rules)
    return managed, prior, {**copies, "creates": 0, "changes": len(changed), "destroys": 0, "states": states, "desired": read_back,
                            "scope": "saved-plan gate only; apply still requires separate approval"}


def validate_definitions(plan, rendered, grants, release, read_back, ignores=None):
    """0 add / 1 to 6 change / 0 destroy on the state api-release and the API storage left: one or more state machines, the
    definition alone, each to exactly the committed one, and every other machine on the committed one already. The definition
    it replaces is the one the last apply left: a machine edited outside Terraform is a drift, and no machine may drift.
    Every other resource and output no-op, and no drift beyond the allow-list but the image parameters and the revision a
    release left and the role copies of a PAY.JP step. The same mode takes the way back."""
    _, _, result = machine_changes(plan, rendered, grants, release, read_back, ignores, "DEFINITIONS")
    return {"result": "PASS", "mode": "definitions", **result}


def validate_documents(plan, rendered, grants, release, read_back, ignores=None):
    """0 add / 3 to 8 change / 0 destroy: the two readiness documents, each to the committed content and one version up, and the
    machines, judged as in `definitions`. Every machine that sends a document changes with it, so no command names a version
    whose content is not the committed one, and Terraform updates the documents first. SSM keeps the version before."""
    managed, prior, result = machine_changes(plan, rendered, grants, release, read_back, ignores, "DOCUMENTS", set(P3A3_DOCUMENTS))
    pins = {address: p3a3_pins(definition) for address, definition in committed_definitions(rendered, release).items()}
    check({address for address, sent in pins.items() if sent} <= set(result["states"]), "DOCUMENTS a machine left on the old version")
    versions = {}
    for address, name in P3A3_DOCUMENTS.items():
        version = pinned_version(rendered, name, "DOCUMENTS")
        check({pin for sent in pins.values() for document, pin in sent if document == name} == {version}, "DOCUMENTS machine pins " + name)
        before, after = p3a3_update(managed, prior, address, P3A3_DOCUMENT_UNKNOWN)
        held = {before.get(kind + "_version") for kind in ("default", "document", "latest")}
        check(len(held) == 1 and str(before.get("latest_version")).isdigit() and int(before["latest_version"]) + 1 == int(version), "DOCUMENTS version " + address)
        check(p3a2_changed_keys(before, after) == {"content", "default_version", "document_version", "hash", "latest_version", "parameter"}, "DOCUMENTS changed fields " + address)
        check((before.get("name"), before.get("permissions") or {}) == (name, {}), "DOCUMENTS identity " + address)
        check(after.get("content") == rendered["resources"][address]["content"], "DOCUMENTS committed content " + address)
        versions[name] = [before["latest_version"], version]
    configuration = indexed(plan.get("configuration", {}).get("root_module", {}).get("resources", []), "DOCUMENTS configuration")
    runtime, released = (configuration.get(machine, {}).get("depends_on", []) for machine in ("aws_sfn_state_machine.runtime", RELEASE_MACHINE))
    check(set(P3A3_DOCUMENTS) <= set(runtime) and "aws_ssm_document.spot_smoke" in released, "DOCUMENTS ordering")
    return {"result": "PASS", "mode": "documents", "documents": versions, **result}


def source_commit():
    """The commit the plan was made from. The Demo root and the runtime directory it reads must have no uncommitted
    change: tracked, staged or untracked."""
    def git(*arguments):
        result = subprocess.run(["git", "-C", str(exporter.ROOT), *arguments], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        check(result.returncode == 0, "PG0 Git source state unreadable")
        return result.stdout.decode()
    commit = git("rev-parse", "HEAD").strip()
    check(re.fullmatch(r"[0-9a-f]{40}", commit), "PG0 source commit")
    check(git("status", "--porcelain=v1", "--untracked-files=all", "--", DEMO_PATH, RUNTIME_PATH) == "", "PG0 uncommitted Demo source")
    return commit


def runtime_posture(plan, posture):
    """The plan without the drift of the two capacities the runtime owns, once each is checked against the posture the
    plan was made in: at most one entry per address, an update with no unknown, import or move, bound to the refreshed
    state and to a no-op planned change, exactly that one field, from the other posture's value to this one's. A drift of
    either address that is anything else is refused here. Every other drift is left in the plan for the mode's own
    check, which still refuses these two addresses. Without a posture the plan is returned as it is."""
    if posture is None:
        return plan
    check(posture in RUNTIME_POSTURES, "POSTURE unknown")
    drifts = plan.get("resource_drift", [])
    check(isinstance(drifts, list), "POSTURE drift shape")
    owned = [drift for drift in drifts if isinstance(drift, dict) and drift.get("address") in RUNTIME_OWNED]
    prior = indexed(resources(plan.get("prior_state", {}).get("values", {}).get("root_module", {})), "POSTURE prior")
    changes = indexed(plan.get("resource_changes", []), "POSTURE changes")
    for address, field in RUNTIME_OWNED.items():
        entries = [drift for drift in owned if drift.get("address") == address]
        check(len(entries) <= 1, "POSTURE drift duplicate")
        for drift in entries:
            change = drift.get("change", {})
            check(change.get("actions") == ["update"] and not change.get("after_unknown") and not change.get("importing") and not drift.get("previous_address"),
                  "POSTURE drift action/unknown")
            before, after = change.get("before"), change.get("after")
            planned = changes.get(address, {}).get("change", {})
            check(isinstance(before, dict) and isinstance(after, dict) and prior.get(address, {}).get("values") == after and
                  planned.get("actions") == ["no-op"] and planned.get("before") == planned.get("after") == after, "POSTURE drift refreshed no-op binding")
            changed = {key for key in set(before) | set(after) if before.get(key) != after.get(key)}
            check(changed == {field} and (before.get(field), after.get(field)) == RUNTIME_POSTURES[posture], "POSTURE drift " + field)
    return {**plan, "resource_drift": [drift for drift in drifts if not any(drift is entry for entry in owned)]}


def gate(saved_value, plan_value, approved_account_sha, mode="p3a", read_back=None, posture=None):
    saved = regular_file(saved_value, "PG0 saved plan is not a regular file")
    path = regular_file(plan_value, "PG0 plan JSON is not a regular file")
    saved_sha, plan_sha = sha(saved), sha(path)
    commit = source_commit()
    shown = load(path)
    check(saved_plan_json(saved) == shown, "PG0 plan JSON is not the saved plan")
    context = context_from_plan(shown, approved_account_sha)
    # Every mode judges the plan with the posture drift taken out, and only that (api_posture_view: the backend release
    # modes read the plan as every other mode before that), and before it the revision a release set (released_service).
    plan = runtime_posture(api_posture_view(released_service(shown), mode, posture), posture)
    if mode == "p3a2":
        result = validate_p3a2(plan)
    elif mode == "p3a3":
        result = validate_p3a3(plan, exporter.export(context))
    elif mode == "p3a4":
        result = validate_p3a4(plan, exporter.export(context))
    elif mode == "p3a5":
        result = validate_p3a5(plan, exporter.export(context))
    elif mode == "p3a6":
        result = validate_p3a6(plan, exporter.export(context))
    elif mode == "p3c0":
        result = validate_p3c0(plan, exporter.export(context), exporter.export_grants(context))
    elif mode == "p3a7":
        result = validate_p3a7(plan, exporter.export(context), exporter.export_grants(context))
    elif mode == "p3a8":
        result = validate_p3a8(plan, exporter.export(context), exporter.export_grants(context))
    elif mode == "p3c":
        result = validate_p3c(plan, exporter.export(context), exporter.export_grants(context), exporter.export_cutover(context))
    elif mode == "p3r":
        result = validate_p3r(plan, exporter.export(context), exporter.export_grants(context), exporter.export_cutover(context, backstop=False))
    elif mode == "p3c1":
        result = validate_p3c1(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "p3c2":
        result = validate_p3c2(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "p3c3":
        result = validate_p3c3(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "spot-mixed":
        result = validate_spot_mixed(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "p3c4":
        result = validate_p3c4(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "p3c5":
        result = validate_p3c5(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "spot-bundle":
        result = validate_spot_bundle(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "p3c6":
        result = validate_p3c6(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "p3c7":
        result = validate_p3c7(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "p3c9":
        result = validate_p3c9(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "p3c8":
        result = validate_p3c8(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "spot-alerts":
        result = validate_spot_alerts(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "definitions":
        result = validate_definitions(plan, exporter.export(context), exporter.export_grants(context), exporter.export_release(context), read_back)
    elif mode == "documents":
        result = validate_documents(plan, exporter.export(context), exporter.export_grants(context), exporter.export_release(context), read_back)
    elif mode == "release-workflow":
        result = validate_release_workflow(plan, exporter.export(context), exporter.export_grants(context), exporter.export_release(context), read_back)
    elif mode == "origin-bundle":
        result = validate_origin_bundle(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "origin-bundle-rollback":
        result = validate_origin_bundle_rollback(plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode == "cognito":
        result = validate_cognito(plan, exporter.export(context), exporter.export_grants(context), read_back, cognito_contract.real_inputs())
    elif mode in API_STORAGE_VALIDATORS:
        result = API_STORAGE_VALIDATORS[mode](plan, exporter.export(context), exporter.export_grants(context), read_back)
    elif mode in API_ARGUMENTS:
        validator = {"api-release": validate_api_release, "api-rollback": validate_api_rollback, "api-converged": validate_api_converged,
                     "api-settle": validate_api_settle}[mode]
        result = validator(plan, exporter.export(context), exporter.export_grants(context), read_back,
                           api_source_pin((exporter.DEMO / "ecs_application.tf").read_text()))
    else:
        result = validate(plan, exporter.export(context))
    check(sha(saved) == saved_sha and sha(path) == plan_sha, "PG0 plan changed during the gate")
    check(source_commit() == commit, "PG0 source changed during the gate")
    result.update(saved_plan_sha256=saved_sha, plan_json_sha256=plan_sha, source_commit=commit,
                  approved_account_sha256=approved_account_sha, terraform_version=shown["terraform_version"],
                  next_step="before apply: cold-standby-plan-gate.sh verify <saved.tfplan> <saved_plan_sha256> <source_commit>")
    if posture is not None:
        result.update(runtime_posture=posture)
    return result


def verify(saved_value, saved_sha, commit):
    """Run right before apply: the file to apply is the reviewed one, from the reviewed commit."""
    saved = regular_file(saved_value, "PG0 saved plan is not a regular file")
    check(re.fullmatch(r"[0-9a-f]{64}", saved_sha or "") and sha(saved) == saved_sha, "PG0 saved plan changed since review")
    check(re.fullmatch(r"[0-9a-f]{40}", commit or "") and source_commit() == commit, "PG0 source commit changed since review")
    return {"result": "VERIFIED", "saved_plan_sha256": saved_sha, "source_commit": commit,
            "scope": "the saved plan may now be applied; Terraform itself refuses it if the state changed since the plan"}


def main(argv):
    # p3c1 to p3c9, spot-mixed, spot-bundle, spot-alerts, release-workflow, origin-bundle, its rollback, cognito, definitions and documents alone take a fifth argument: the desired image parameter read back right before the plan.
    # The backend release modes take the arguments API_ARGUMENTS names.
    read_back_modes = ("origin-bundle-rollback", "p3c1", "p3c2", "p3c3", "p3c4", "p3c5", "spot-mixed", "spot-bundle", "p3c6", "p3c7", "p3c9", "p3c8", "spot-alerts", "release-workflow", "origin-bundle", "cognito", "definitions", "documents")
    posture = None
    if len(argv) > 3 and argv[1] != "verify" and argv[2] == "--runtime-posture":
        posture, argv = argv[3], argv[:2] + argv[4:]
    if len(argv) < 2 or argv[1] not in ("origin-bundle-rollback", "p3a", "p3a2", "p3a3", "p3a4", "p3a5", "p3a6", "p3c0", "p3a7", "p3a8", "p3c", "p3r", "p3c1", "p3c2", "p3c3", "p3c4", "p3c5", "spot-mixed", "spot-bundle", "p3c6", "p3c7", "p3c9", "p3c8", "spot-alerts", "release-workflow", "origin-bundle", "cognito", "definitions", "documents", *API_ARGUMENTS, "verify") \
            or len(argv) != (6 if argv[1] in read_back_modes else 5 + len(API_ARGUMENTS.get(argv[1], ()))) or posture not in (None, *RUNTIME_POSTURES):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        if argv[1] == "verify":
            result = verify(*argv[2:])
        elif argv[1] in read_back_modes:
            result = gate(*argv[2:5], mode=argv[1], read_back=argv[5], posture=posture)
        elif argv[1] in API_ARGUMENTS:
            result = gate(*argv[2:5], mode=argv[1], read_back=tuple(argv[5:]), posture=posture)
        else:
            result = gate(*argv[2:], mode=argv[1], posture=posture)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (Rejected, ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        message = str(error) if isinstance(error, Rejected) else "NOT VERIFIED: missing/invalid plan or source evidence"
        print("[cold-standby-plan-gate] REJECT " + message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
