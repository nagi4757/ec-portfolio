#!/usr/bin/env python3
"""Reproducible ASL sources. Offline only: writes the six local JSON templates.
No AWS SDK, credentials, subprocess or network. JSONata uses the official evaluator in tests.
"""
import copy
import json
import re
from pathlib import Path
D = Path(__file__).resolve().parent.parent / 'state-machines'
E = lambda x: '{% ' + x + ' %}'
S = lambda x: {'S': x}
N = lambda x: {'N': E('$string(' + x + ')')}
TABLE = '${table_name}'
MODE_STATES = ['off','spot-active','failover-prep','od-active','failback','day-close','degraded']
# The modes in which a failover or a failback uses the On-Demand host.
FAILOVER_STATES = ['failover-prep','od-active','failback']
ARM = "$exists($mode.pk.S) and $mode.enabled.BOOL = true and $mode.scope.S in ['production','rehearsal'] and $type($mode.approvalRef.S) = 'string' and $length($trim($mode.approvalRef.S)) > 0 and $maintenance = false and (($mode.scope.S = 'production' and $request.trigger in ['scheduler','event','manual'] and $not($exists($mode.armedUntil))) or ($mode.scope.S = 'rehearsal' and $request.trigger = 'manual' and $type($mode.armedUntil.S) = 'string' and $contains($mode.armedUntil.S, /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\\.[0-9]{3}Z$/) and $toMillis($mode.armedUntil.S) > $millis() and $toMillis($mode.armedUntil.S) - $millis() <= ${rehearsal_arming_max_ms}))"
ARM_COND = 'attribute_exists(enabled) AND enabled = :yes AND #scope = :scope AND approvalRef = :approval AND (#scope = :production OR (#scope = :rehearsal AND armedUntil = :armedUntil AND armedUntil > :nowUtc)) AND #state IN ('
LEASE_COND = '#owner = :owner AND lockToken = :token AND expiresAt > :minExpiry AND writeUntil = :writeUntil AND writeUntil > :now AND redriveCount = :zero'
READ_RETRY = [{'ErrorEquals':['States.TaskFailed'],'IntervalSeconds':2,'MaxAttempts':2,'BackoffRate':2}]
# The holder an EIP read reports, '' while the address is associated with no instance. A child moves the address on its own
# schedule, so a read between two hosts is unassociated (REHEARSAL-20261122 at ReadPark; 2026-12-08 at ReadOdPromotion, where
# the unguarded read ended a real failover in States.QueryEvaluationError). Unassociated is not a failure: every reader polls
# again inside its own bound. A failed describeAddresses is still a Task failure (READ_RETRY, then its Catch).
ADDRESS_HOLDER = "$exists($states.result.Addresses[0].InstanceId) ? $states.result.Addresses[0].InstanceId : ''"
# A transaction DynamoDB cancels has applied nothing, so trying it again is the same as trying it a moment later: every
# condition is evaluated again and a refusal (ConditionalCheckFailed) is refused again, then takes the state's Catch. A
# TransactionConflict with another run's transaction on the same items ends the same way (2026-12-08: origin-guard's
# FencePrepare and od-standby's Bootstrap for the same Spot notice). Only the cancellation is retried, twice, about 3 s in
# all: a timeout or any other error may have committed and keeps its Catch at once, so no ClientRequestToken is needed.
# day-close keeps its definition in this change; a retry for its transactions is a separate decision.
TXN_RETRY = [{'ErrorEquals':['DynamoDb.TransactionCanceledException'],'IntervalSeconds':1,'MaxAttempts':2,'BackoffRate':2,'JitterStrategy':'FULL'}]
# A refresh of the Spot holder that fails this soon after its Spot interruption notice was recorded is explained by the notice:
# the host is going away (two minutes after the notice), and the holder-loss prepare replaces it.
HOLDER_LEAVING_MS = 600000
# #204: the Spot holder failed its refresh at least twice since its last passing smoke (instance#.healthFailures, counted
# by od-standby's RecordHealthFailure; 2 is where its HealthFailureChoice asks for a prepare, RequestHealthFailover). Such a
# guard-health prepare has no notice on the holder, and no Spot ready# is written while the mode is failover-prep (every
# Spot attestation runs under a lease its run took in spot-active, or in od-active for a failback), so a holder ready# that
# is still valid then predates the failures. Every Spot attestation sets the count back to 0: a passing refresh
# (ResetHealthFailures), and since #205 the day-open and failback ones, so a count does not outlast a recovery. Read on the
# holder record of the same run (the snapshot in Reconcile, ReadHolderRecord under the lease).
HOLDER_HEALTH_FAILED = "($exists($holderRecord.healthFailures.N) and $number($holderRecord.healthFailures.N)>=2)"
# A caught error's Error or Cause as a string, '' when the output has none: a classifier matches the text, never its absence.
ERROR_FIELD = lambda k: E(f"$type($states.errorOutput.{k})='string' ? $states.errorOutput.{k} : ''")
# 2026-12-10 12:05 (#152). A refresh of the Spot holder failed 17 s after its interruption notice, while origin-guard's
# holder-loss prepare had already moved the mode to failover-prep. RecordHealthFailure (spot-active only) was cancelled on
# the mode alone, three times (TXN_RETRY), and the run ended Failed and alerted. DynamoDB names one reason per item, in the
# order of the transaction: maintenance, mode, lease, instance record. The observed Cause:
#   Transaction cancelled, please refer cancellation reasons for specific reasons [None, ConditionalCheckFailed, None, None] (Service: DynamoDb, Status Code: 400, Request ID: <52 characters>) (SDK Attempt Count: 1)
# Only that Cause, the mode alone refused, goes on to the fresh reads of SupersededChoice. A refusal of the maintenance or
# the lease, a conflict and every other error fail as before.
mode_only_cancel = lambda items: r"/^Transaction cancelled, please refer cancellation reasons for specific reasons \[" + ', '.join(['None','ConditionalCheckFailed']+['None']*(items-2)) + r"\] \(Service: DynamoDb, Status Code: 400, Request ID: [A-Z0-9]{52}\)( \(SDK Attempt Count: [0-9]+\))?$/"
MODE_ONLY_CANCEL_CAUSE = mode_only_cancel(4)
# The same refusal at the fence of the refresh smoke, whose transaction has no instance record (P3-c9, F1).
FENCE_MODE_CANCEL_CAUSE = mode_only_cancel(3)
# Who may start a prepare (P3-c9, F2), judged before the lease. An event run is judged by PrepareGate, as before. The three
# child starts of the definitions are known by their reason and by the scheduledTime Build.child gives them
# (manual-<execution ARN>-<state>). Everything else that asks for a prepare is an operator's, and has exactly trigger, scheduledTime,
# action and expectedHolder: the instance the operator checked, or 'none' for an address no instance holds. It must name the
# holder this run reads (a string, so no other type equals it). A missing or mistyped field, an extra one (a reason included), another trigger and another holder
# end in BadInput with no write, so a prepare never runs as an automatic one because its input was wrong.
AUTOMATIC_PREPARES = (('guard-signal','Prepare'),('health-failed-twice','RequestHealthFailover'),('open-missed','OpenMissed'))
child_start = lambda action,starts: (f"$request.trigger='manual' and $request.action='{action}' and $not($exists($request.expectedHolder)) and ("
 + ' or '.join(f"($request.reason='{reason}' and $contains($request.scheduledTime, /^manual-arn:[^:]+:states:[^:]+:[^:]+:execution:[^:]+:[^:]+-{state}$/))" for reason,state in starts)+")")
AUTOMATIC_PREPARE = child_start('prepare',AUTOMATIC_PREPARES)
OPERATOR_PREPARE = ("$request.trigger='manual' and $request.action='prepare' and $count($keys($request))=4"
 " and $request.expectedHolder=($holder='' ? 'none' : $holder)")
# #220: who may start a stop, by the same rule. origin-guard's two children stop a stray host and, in degraded, one that holds
# the address, as before. An operator names the holder too, and never the On-Demand host: stopping it would stop the service.
AUTOMATIC_STOPS = (('guard-signal','StopStray'),('spot-recovered','StopPreparedOd'))
OPERATOR_STOP = ("$request.trigger='manual' and $request.action='stop' and $count($keys($request))=4"
 " and $request.expectedHolder=($holder='' ? 'none' : $holder) and $request.expectedHolder!='${od_instance_id}'")
STOP_INPUT = "("+child_start('stop',AUTOMATIC_STOPS)+") or ("+OPERATOR_STOP+")"
PREPARE_INPUT = "($request.trigger='event' and ($not($exists($request.action)) or $request.action='prepare')) or ("+AUTOMATIC_PREPARE+") or ("+OPERATOR_PREPARE+")"
# The exact document version each command runs, kept per document because they can diverge. Never $LATEST or $DEFAULT.
DOCUMENT_VERSIONS = {'${od_readiness_document_name}':'3','${spot_smoke_document_name}':'3'}
# What a start of the database reports before it is available. A read just after the request can still return stopped. On
# 2026-11-15 the start went from starting to configuring-enhanced-monitoring, where day-open ended REHEARSAL-20261115 (Enhanced
# Monitoring is off: the start passed through that status all the same), and the database was backing-up three minutes
# later. Only these are polled again, inside the same 40 polls and 20 minutes; only available goes on, and every other
# status fails at once.
# #213: upgrading is a minor version upgrade that begins after the start (a stopped database is not upgraded). maintenance,
# modifying and rebooting have not been observed there and still fail at once; NightGate still refuses a database found upgrading.
RDS_START_PENDING = "['starting','stopped','configuring-enhanced-monitoring','backing-up','upgrading']"
# The On-Demand boot race: the contract of ssm_runtime.py main() for a boot that is still converging.
NOT_READY_EXIT = 75
NOT_READY_OUTPUT = "['NOT_READY convergence-in-progress','NOT_READY convergence-start-queued']"
OD_BOOT_DEADLINE = '$odBootAt+1200000'
OD_READINESS_RECHECKS = 24
OD_READINESS_RECHECK_SECONDS = 30
OD_READINESS_LEASE_RETRIES = 6
OD_READINESS_LEASE_RETRY_SECONDS = 20
# Whose failure may move a mode to degraded: only the run that owns the transition. Anything else that fails while a prepare,
# a failback or a close is under way, such as a duplicate prepare or a signal, must leave it running.
# (FailureModeChoice condition, third mode the transaction accepts besides failover-prep and failback, if any.)
FAILURE_OWNERSHIP = {
 'day-close':("$ownsClose",None),
 'origin-guard':("($dispatch='associate' and $failedMode.state.S in ['failover-prep','failback']) or ($failedMode.state.S='day-close' and $request.intent='park-od')",E("$request.intent='park-od' ? 'day-close' : 'failback'")),
 'od-standby':("$ownsMode and $failedMode.state.S in ['failover-prep','failback']",None),
 'day-open':('false',None),
}
# A read failing after the lease goes through Failure to release it. These run while it may be held and ended in Failed instead.
LEASE_HELD_GATES = {'origin-guard':['StableSnapshotGate'],'od-standby':['A1SnapshotGate']}
# No write can come from a prepare this long after it recorded odStartedAt: od-standby's 2700 s window, the 1800 s window of
# the origin-guard child it may have started last, and a margin. Every fence refuses a write past its own run's window.
# An adoption (adopt_unheld_od) owns the On-Demand host from its adoptedAt in the same way, so the window starts at the later one.
ORPHAN_QUIESCE_MS = 4800000
# The weekday window in which od-standby may take the On-Demand host into failover-prep (PrepareGate and an adoption).
PREPARE_WINDOW = "($mode.scope.S='rehearsal' or ($number($fromMillis($millis(),'[F1]','+0900'))<=5 and $fromMillis($millis(),'[H01]:[m01]','+0900')>='07:00' and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:40'))"
# 2026-12-09 13:24. With JSONata, an AWS SDK integration reports every EC2 error as Ec2.Ec2Exception; the EC2 error code is in
# neither Error nor Cause. The Spot holder had been terminated, and the address still named its deleted network interface with
# no instance (StableSnapshot), so AssociateAddress (AllowReassociation) failed on that interface, with this exact Cause:
#   The networkInterface ID 'eni-…' does not exist (Service: Ec2, Status Code: 400, Request ID: <uuid>) (SDK Attempt Count: 1)
# Only that message, for the interface the address names in the latest snapshot, held by no instance or by a Spot host that
# is going away (shutting down or terminated; or, after a skipped WaitStable (#124), a Spot of the group whose interruption
# notice or terminate hook is recorded, which the snapshot may still show running), and for no interface of the target or the
# On-Demand host, goes back to the existing bounded retry
# (AssociateFailure: attempts < 8, StableSnapshot, AssociationNeeded, FenceAssociate). Every other Cause, an access error or an
# invalid request among them, fails as before. Retrying is not widened to any other EC2 error.
STALE_HOLDER_ENI_CAUSE = r"/^The networkInterface ID 'eni-[0-9a-f]{8,17}' does not exist \(Service: Ec2, Status Code: 400, Request ID: [0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\)( \(SDK Attempt Count: [0-9]+\))?$/"
STALE_HOLDER_ENI = ("($eni := $substringBefore($substringAfter($associateCause, \"The networkInterface ID '\"), \"'\");"
                    " $associateError = 'Ec2.Ec2Exception' and $contains($associateCause, " + STALE_HOLDER_ENI_CAUSE + ")"
                    " and $count($addresses) = 1 and $addresses[0].NetworkInterfaceId = $eni and $eni != '${od_eni_id}'"
                    " and $not($eni in $instances[InstanceId=$target].NetworkInterfaces.NetworkInterfaceId)"
                    " and $holder != $target and $holder != '${od_instance_id}'"
                    " and (($holder = '' or $instances[InstanceId=$holder][0].State.Name in ['shutting-down','terminated'])"
                    # #124: after a skipped WaitStable the snapshot may still show the doomed Spot running when it ends. The
                    # P3-c1 clause above is kept as it was reviewed; this one is added beside it.
                    " or ($stableSkip = 'confirmed' and $holder in $group.Instances.InstanceId and $instances[InstanceId=$holder][0].InstanceLifecycle = 'spot'"
                    " and ($exists($holderRecord.interruptionAt.N) or $exists($holderRecord.terminatingAt.N)))))")
# 2026-12-09 13:30. After that failure the mode was degraded, the address held by no instance, and the On-Demand host running
# with a proof of this start; Reconcile stopped it (BootstrapStop) and the next prepare spent another start. An adoption takes
# such a host back into failover-prep without starting it, at most once a day and only while the day has this much time left.
ADOPT_REASON = 'unheld-od-adopt'
ADOPTS_PER_DAY = 1
ADOPT_DEADLINE_MARGIN_MS = 1200000
# The lease hand-off with an origin-guard child (P3-a6). The parent releases its lease, the child takes it at Bootstrap and keeps
# it through WaitStable (60 s, unless STABLE_SKIP skips it) and, when it moves the address, WaitAddress (10 s); the parent sees
# the holder before the child releases. Each re-acquire below then waits for that child only: (re-acquire, the state that started the child).
LEASE_HANDOFF = {
 'day-open':[('ReacquireSmoke','PromoteSpot')],
 'od-standby':[('ReacquireEarly','EarlyParking'),('ReacquireE2e','PromoteOd'),('ReacquireFailback','RequestFailback'),('ReacquireRestore','RestoreRequest')],
 'day-close':[('ReacquireClose','ParkEip'),('ReacquireFinal','ParkEip')],
}
LEASE_HANDOFF_WAITS = 6
# #124: WaitStable is skipped only where it cannot change the outcome. Its one use is StablePromotionPolicy's recovered branch,
# which keeps a Spot holder that is healthy again, and that branch needs a holder record with neither interruptionAt nor
# terminatingAt; neither is ever removed. 2026-12-10 12:05: the API task drained at 12:05:36, the promote-od child waited
# 12:07:09-12:08:10 with interruptionAt already on the holder, the Spot ended inside the wait, and Associate first met its
# deleted interface (P0 retry, 12:08:29). Only a promote-od child of a prepare, on all of these, skips the 60 s:
#  - mode failover-prep, the target the On-Demand host, running, on its own interface, the one address of the allocation;
#  - the holder a running Spot of the group (lifecycle spot, the Spot profile), whose record has interruptionAt or
#    terminatingAt, at or before now and less than STABLE_SKIP_SIGNAL_MS ago (rebalanceAt alone is not enough);
#  - the API service desired, running and pending all 0: the On-Demand host is not in the cluster, so no API task runs
#    anywhere (a late count only keeps the wait);
#  - ready#OD for this image and task definition, unexpired, and recorded at or after today's odStartedAt.
# It is judged on the snapshot before the lease (StableSkipChoice) and again on the first one under it (StableSkipConfirm,
# once per run); if either fails, the run waits the 60 s as before. Everything after the wait is unchanged: the full re-read,
# StablePromotionPolicy, StableTarget, FenceAssociate (lease, mode, arming, maintenance, ready#), the P0 retry, WaitAddress.
STABLE_SKIP_SIGNAL_MS = 600000
STABLE_SKIP = ("$request.intent='promote-od' and $mode.state.S='failover-prep' and $target='${od_instance_id}'"
  " and $instances[InstanceId='${od_instance_id}'][0].State.Name='running' and $count($instances[InstanceId='${od_instance_id}'][0].NetworkInterfaces)=1"
  " and $instances[InstanceId='${od_instance_id}'][0].NetworkInterfaces[0].NetworkInterfaceId='${od_eni_id}'"
  " and $count($addresses)=1 and $addresses[0].AllocationId='${eip_allocation_id}'"
  " and $holder!='' and $holder!='${od_instance_id}' and $holder in $group.Instances.InstanceId"
  " and $instances[InstanceId=$holder][0].State.Name='running' and $instances[InstanceId=$holder][0].InstanceLifecycle='spot'"
  " and $instances[InstanceId=$holder][0].IamInstanceProfile.Arn='${spot_instance_profile_arn}'"
  " and ($signalAt:=$max([$exists($holderRecord.interruptionAt.N) ? $number($holderRecord.interruptionAt.N) : 0, $exists($holderRecord.terminatingAt.N) ? $number($holderRecord.terminatingAt.N) : 0]);"
  f" $signalAt>0 and $signalAt<=$millis() and $millis()-$signalAt<{STABLE_SKIP_SIGNAL_MS})"
  " and $service.DesiredCount=0 and $service.RunningCount=0 and $service.PendingCount=0"
  " and $ready.instanceId.S='${od_instance_id}' and $ready.sha.S=$liveSha and $ready.taskDefinition.S=$tdArn and $number($ready.validUntil.N)>$millis()"
  " and $exists($ready.readyAt.N) and $exists($tickDay.odStartedAt.N) and $number($ready.readyAt.N)>=$number($tickDay.odStartedAt.N)")
LEASE_HANDOFF_WAIT_SECONDS = 20
# A refused transaction. Every other error, an access error included, keeps the re-acquire's own failure path.
LEASE_HANDOFF_ERRORS = ['DynamoDb.TransactionCanceledException']
# The two events that mean the production holder is going away: its Spot interruption notice and its Auto Scaling
# terminate hook. od-standby prepares on these alone (PrepareGate).
HOLDER_LOSS_EVENT=("($event.source='aws.ec2' and $event.\"detail-type\"='EC2 Spot Instance Interruption Warning' and $event.detail.\"instance-id\"=$holder and $holder in $group.Instances.InstanceId)"
                   " or ($event.source='aws.autoscaling' and $event.\"detail-type\"='EC2 Instance-terminate Lifecycle Action' and $event.detail.AutoScalingGroupName='${asg_name}' and $event.detail.EC2InstanceId=$holder and $holder in $group.Instances.InstanceId)")
# Every event the signals rule (runtime_orchestration.tf) delivers, each as narrowly as the rule matches it.
DELIVERED_EVENT=("($event.source='aws.ec2' and $event.\"detail-type\" in ['EC2 Spot Instance Interruption Warning','EC2 Instance Rebalance Recommendation'])"
                 " or ($event.source='aws.autoscaling' and $event.\"detail-type\" in ['EC2 Instance-terminate Lifecycle Action','EC2 Instance Launch Successful','EC2 Instance Launch Unsuccessful'] and $event.detail.AutoScalingGroupName='${asg_name}')"
                 " or ($event.source='aws.ecs' and $event.\"detail-type\"='ECS Task State Change' and $event.detail.clusterArn='${ecs_cluster_arn}' and $event.detail.group='service:${ecs_service_name}' and $event.detail.lastStatus='STOPPED')"
                 " or ($event.source='aws.ec2' and $event.\"detail-type\"='EC2 Instance State-change Notification' and $event.detail.\"instance-id\"='${od_instance_id}')")
# Launch loop breaker (#154). The tally keeps the 60-minute window of launchWindowStart, launchCount and abandonCount
# unchanged and adds: launchFailureTimes, the times of the failures after the latest success (the newest 10, so
# launchFailures is exact up to 10); launchFailuresSince, the latest success or resume time; launchSuccesses in the window
# (churn); lastLaunchFailureAt and lastLaunchEventAt, the latest failure and event times. A missing attribute reads as 0.
LAUNCH_TALLY=("($d:=$launchDay; $now:=$millis(); $n:=function($a){$exists($a.N) ? $number($a.N) : 0};"
 " $t:=$min([$toMillis($request.scheduledTime), $now]);"
 " $current:=$exists($d.launchWindowStart.N) and $number($d.launchWindowStart.N)>$now-3600000;"
 " $failed:=$event.\"detail-type\"='EC2 Instance Launch Unsuccessful';"
 " $abandon:=$failed and $contains($lowercase(($exists($event.detail.StatusMessage) ? $string($event.detail.StatusMessage) : '') & ' ' & ($exists($event.detail.Cause) ? $string($event.detail.Cause) : '')),'abandon');"
 " $since:=$failed ? $n($d.launchFailuresSince) : $max([$n($d.launchFailuresSince), $t]);"
 " $kept:=$current ? $append([], $split($d.launchFailureTimes.S, ',')[$!=''].$number($)) : [];"
 " $times:=$sort($append([], $append($kept, $failed ? [$t] : [])[$>$since]));"
 " $newest:=$count($times)>10 ? $times[[$count($times)-10..$count($times)-1]] : $times;"
 " {'window':$current ? $number($d.launchWindowStart.N) : $now, 'count':($current ? $n($d.launchCount) : 0)+1,"
 " 'abandon':($current ? $n($d.abandonCount) : 0)+($abandon ? 1 : 0),"
 " 'failureTimes':$join($append([], $newest.$string($)), ','), 'failures':$count($newest), 'since':$since,"
 " 'successes':($current ? $n($d.launchSuccesses) : 0)+($failed ? 0 : 1),"
 " 'lastFailure':$failed ? $max([$n($d.lastLaunchFailureAt), $t]) : $n($d.lastLaunchFailureAt),"
 " 'lastEvent':$max([$n($d.lastLaunchEventAt), $t])})")
# Failback can still be chosen today: the daily caps, the failback ban and 21:00 (the SelectFailback conditions).
FAILBACK_OPEN=("($not($exists($day.starts.N)) or $number($day.starts.N)<3) and ($not($exists($day.failbacks.N)) or $number($day.failbacks.N)<2)"
 " and ($not($exists($day.failbackBanUntil.N)) or $number($day.failbackBanUntil.N)<=$millis())")
# A healthy production Spot inside its 50-minute readiness grace while a failback to it is still possible. The grace is
# not a delay: SelectFailback is evaluated as before, and the 15-minute settle of FailbackIdentity is unchanged. It runs
# from firstInServiceAt. A Spot no tick has observed yet (no record, or a record of signals only) is held from its
# LaunchTime, which is never later: the grace is not extended, and it ends even if no tick ever observes the Spot.
SPOT_GRACE_MS=3000000
SPOT_PROTECTED=("($c:=$group.Instances[LifecycleState='InService' and HealthStatus='Healthy']; $i:=$instances[InstanceId=$c[0].InstanceId][0];"
 " $since:=$exists($candidateRecord.firstInServiceAt.N) ? $number($candidateRecord.firstInServiceAt.N) : $toMillis($i.LaunchTime);"
 " $count($c)=1 and $i.State.Name='running' and $i.InstanceLifecycle='spot' and $i.IamInstanceProfile.Arn='${spot_instance_profile_arn}'"
 " and ($candidateRecord.pk.S='instance#'&$c[0].InstanceId or $not($exists($candidateRecord.pk)))"
 f" and $exists($since) and $millis()-$since<{SPOT_GRACE_MS}"
 " and $not($exists($candidateRecord.interruptionAt)) and $not($exists($candidateRecord.terminatingAt))"
 " and ($not($exists($candidateRecord.rebalanceAt.N)) or $millis()-$number($candidateRecord.rebalanceAt.N)>1800000)"
 " and $hold=false and "+FAILBACK_OPEN+" and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:00'"
 " and $exists($day.odDeadline.N) and $number($day.odDeadline.N)>$millis())")
LAUNCH_FAILED=("($exists($day.launchFailures.N) and $number($day.launchFailures.N)>=3) or ($exists($day.abandonCount.N) and $number($day.abandonCount.N)>=2)")
# A + B: the od-standby cooldown condition (Supervision, and CooldownRecheck again under the lease).
COOLDOWN_DUE=("$mode.state.S='od-active' and $exists($day.launchWindowStart.N) and $number($day.launchWindowStart.N)>$millis()-3600000 and ("+LAUNCH_FAILED+""
 " or ($exists($day.launchSuccesses.N) and $number($day.launchSuccesses.N)>=3)) and $not("+SPOT_PROTECTED+")")
# The record of the one healthy Spot, if any.
CANDIDATE_KEY="'instance#' & ($count($group.Instances[LifecycleState='InService' and HealthStatus='Healthy'])=1 ? $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'][0].InstanceId : 'none')"
# The same condition on the reads CooldownRecheck takes under the lease.
COOL_READS={'mode':'coolMode','day':'coolDay','hold':'coolHold','group':'coolGroup','instances':'coolInstances','candidateRecord':'coolRecord'}
cool=lambda x:re.sub(r'\$('+'|'.join(COOL_READS)+r')\b',lambda v:'$'+COOL_READS[v[1]],x)
# D3: the cooldown ends 60 minutes after the last real launch failure (the last launch event for churn); the tick after it resumes.
COOLDOWN_UNTIL=("($at:=("+LAUNCH_FAILED+") ? $day.lastLaunchFailureAt.N : $day.lastLaunchEventAt.N;"
 " ($exists($at) and $number($at)>0 ? $number($at) : $millis())+3600000)")

# #184: the milestones of a Spot shortage, as the output of an execution that did its work and released its lease. The rule
# spot_capacity_unavailable mails these outputs and nothing else of a shortage, so no state here can fail or delay a recovery.
# A failure is a milestone when it is the first one counted since the latest success or resume (or in a new 60-minute window),
# and always when its message is not one of the two capacity messages: a quota, a permission or a template needs a person.
LAUNCH_CAPACITY="$contains($lowercase($type($event.detail.StatusMessage)='string' ? $event.detail.StatusMessage : ''), /no spot capacity available|do not have sufficient .* capacity/)"
LAUNCH_NOTICE=("$event.\"detail-type\"='EC2 Instance Launch Unsuccessful' and ($not("+LAUNCH_CAPACITY+")"
 " or ($launchTally.failures=1 and $toMillis($request.scheduledTime)>$launchTally.since))")
# Whether a tick can still resume the launches today: the FAILBACK_OPEN conditions at the end of the cooldown, and the last
# tick that resumes is the one of 20:30.
JST_TIME=lambda x:"$fromMillis("+x+",'[H01]:[m01]','+0900')"
RESUME_EXPECTED=("($until:="+COOLDOWN_UNTIL+"; "+FAILBACK_OPEN.replace('<=$millis()','<=$until')+" and "+JST_TIME('$until')+"<'20:30')")

class Build:
 def __init__(self,name,legacy=True):
  self.name=name; self.s={}
  self.add('ReadMode',{'Type':'Task','Resource':'arn:aws:states:::dynamodb:getItem','Arguments':{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'Assign':{'request':E('$states.input'),'mode':E('$exists($states.result.Item) ? $states.result.Item : {}')},'Next':'ReadMaintenance'})
  self.add('ReadMaintenance',{'Type':'Task','Resource':'arn:aws:states:::dynamodb:getItem','Arguments':{'TableName':TABLE,'Key':{'pk':S('maintenance')},'ConsistentRead':True},'Assign':{'maintenance':E('$exists($states.result.Item.pk.S)')},'Next':'ArmGate'})
  self.choice('ArmGate',[(ARM,'Init')],'NotArmed')
  self.add('Init',{'Type':'Pass','Assign':{'token':E('$uuid()'),'runKey':E("$request.trigger='event' and $type($request.event.id)='string' ? $request.event.id : $request.scheduledTime"),'startedAt':E('$millis()'),'writeUntil':E('$toMillis($states.context.Execution.StartTime) + ${write_window_ms}'),'redrive':E('$exists($states.context.Execution.RedriveCount) ? $states.context.Execution.RedriveCount : 0'),'polls':0,'attempts':0,'rdsWaitUntil':0,'odBootAt':0,'outcome':'ok','failure':'Runtime.Failed','target':'','holder':'','liveSha':'','tdArn':'','commandId':'','event':E('$exists($request.event) ? $request.event : {}'),'nowJst':E("$fromMillis($millis(), '[Y0001]-[M01]-[D01]T[H01]:[m01]:[s01]', '+0900')"),'dayKey':E("'day#' & $fromMillis($millis(), '[Y0001]-[M01]-[D01]', '+0900')")},'Next':'ValidateInput'})
  valid = r"$request.trigger in ['scheduler','event','manual'] and $type($request.scheduledTime) = 'string' and $length($request.scheduledTime) > 0 and $length($request.scheduledTime) < 512 and $redrive = 0 and $millis() < $writeUntil and ($request.trigger = 'manual' or ($contains($request.scheduledTime, /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,9})?Z$/) and $toMillis($states.context.Execution.StartTime) - $toMillis($request.scheduledTime) >= -60000 and $toMillis($states.context.Execution.StartTime) - $toMillis($request.scheduledTime) <= 1200000))"
  valid += " and ($request.trigger!='event' or ($type($request.event.id)='string' and $length($request.event.id)>0 and $length($request.event.id)<=128))"
  self.choice('ValidateInput',[(valid,'ReadLegacyRdsStart' if legacy else 'Begin')],'BadInput')
  if legacy:self.legacy()
  self.fail('NotArmed','NotArmed','Arming, approval, expiry, trigger or maintenance check failed; no write occurred.')
  self.fail('BadInput','BadInput','Invalid, redriven or stale input; no write occurred.')
  if legacy:self.fail('InterlockFailed','Legacy.Interlock','Legacy schedule contract differs; no runtime write permitted.')
  self.fail('Failed','Runtime.Failed','A task, invariant, lease, readiness or timeout failed. Inspect execution history; independent backstops remain required.')
  self.add('Done',{'Type':'Succeed'})
  self.add('Failure',{'Type':'Pass','Assign':{'outcome':'failed'},'Next':'Release'})
  self.release('Release','EndChoice')
  self.choice('EndChoice',[("$outcome = 'ok'",'Done')],'Failed')
 def add(self,n,d):
  assert n not in self.s,n
  if d['Type']=='Task':
   d.setdefault('TimeoutSeconds',60)
   d.setdefault('Catch',[{'ErrorEquals':['States.ALL'],'Next':'Failed'}])
  self.s[n]=d
 def fail(self,n,error,cause):self.add(n,{'Type':'Fail','Error':error,'Cause':cause})
 def choice(self,n,choices,default):self.add(n,{'Type':'Choice','Choices':[{'Condition':E(c),'Next':v} for c,v in choices],'Default':default})
 def wait(self,n,seconds,nxt):self.add(n,{'Type':'Wait','Seconds':seconds,'Next':nxt})
 def read(self,n,service,op,args,nxt,assign=None):
  z={'Type':'Task','Resource':f'arn:aws:states:::aws-sdk:{service}:{op}','Arguments':args,'Next':nxt,'Retry':copy.deepcopy(READ_RETRY)}
  if service=='dynamodb' and op=='getItem':z['Resource']='arn:aws:states:::dynamodb:getItem'
  if assign:z['Assign']=assign
  self.add(n,z)
 def legacy(self):
  specs=[('RdsStart','rds-start','DISABLED','cron(50 9 ? * MON-FRI *)','ENABLED'),('Ec2Start','ec2-start','DISABLED','cron(0 10 ? * MON-FRI *)','ENABLED'),('Ec2Stop','ec2-stop','ENABLED','cron(15 0-6,22-23 * * ? *)','ENABLED'),('RdsStop','rds-stop','ENABLED','cron(30 22 ? * MON-FRI *)','ENABLED')]
  for i,(tag,suffix,state,cron,oldstate) in enumerate(specs):
   self.read('ReadLegacy'+tag,'scheduler','getSchedule',{'GroupName':'${scheduler_group_name}','Name':'${name_prefix}-'+suffix},'ReadLegacy'+specs[i+1][0] if i<3 else 'LegacyInterlock',{'legacy'+tag:E('$states.result')})
  cond=[]
  for tag,suffix,state,cron,oldstate in specs:
   old={'ec2-stop':'cron(0 17 ? * MON-FRI *)','rds-stop':'cron(10 17 ? * MON-FRI *)'}.get(suffix,cron)
   cond.append(f"($mode.scope.S = 'production' ? ($legacy{tag}.State = '{state}' and $legacy{tag}.ScheduleExpression = '{cron}') : ($legacy{tag}.State = '{oldstate}' and $legacy{tag}.ScheduleExpression = '{old}')) and $legacy{tag}.ScheduleExpressionTimezone = 'Asia/Tokyo' and $legacy{tag}.FlexibleTimeWindow.Mode = 'OFF'")
  self.choice('LegacyInterlock', [(' and '.join('('+x+')' for x in cond) + " and ($mode.scope.S='production' or ($request.trigger='manual' and $fromMillis($millis(),'[H01]:[m01]','+0900')>='17:40' and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:30'))",'Begin')],'InterlockFailed')
 def modecheck(self,modes):
  vals={':yes':{'BOOL':True},':scope':S(E('$mode.scope.S')),':approval':S(E('$mode.approvalRef.S')),':production':S('production'),':rehearsal':S('rehearsal'),':armedUntil':S(E("$exists($mode.armedUntil.S) ? $mode.armedUntil.S : ''")),':nowUtc':S(E('$fromMillis($millis())'))}
  vals.update({':currentRedrive':N('$exists($states.context.Execution.RedriveCount) ? $states.context.Execution.RedriveCount : 0'),':zero':{'N':'0'},':writeUntil':N('$writeUntil'),':nowMs':N('$millis()')})
  for i,m in enumerate(modes):vals[':s'+str(i)]=S(m)
  return {'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S('mode')},'ConditionExpression':ARM_COND+', '.join(':s'+str(i) for i in range(len(modes)))+') AND :currentRedrive = :zero AND :writeUntil > :nowMs','ExpressionAttributeNames':{'#scope':'scope','#state':'state'},'ExpressionAttributeValues':vals}}
 def fence(self,label,modes=MODE_STATES,hold=False):
  tx=[{'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S('maintenance')},'ConditionExpression':'attribute_not_exists(pk)'}},self.modecheck(modes),{'Update':{'TableName':TABLE,'Key':{'pk':S('lock#runtime')},'UpdateExpression':'SET lastWrite = :label, lastWriteAt = :now','ConditionExpression':LEASE_COND,'ExpressionAttributeNames':{'#owner':'owner'},'ExpressionAttributeValues':{':owner':S(E('$states.context.Execution.Id')),':token':S(E('$token')),':minExpiry':N('$millis() + ${write_margin_ms}'),':writeUntil':N('$writeUntil'),':now':N('$millis()'),':zero':{'N':'0'},':label':S(label)}}}]
  if hold:tx.append({'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S('standby-hold')},'ConditionExpression':'attribute_not_exists(pk)'}})
  return tx
 def txn(self,n,tx,nxt,catch='Failure'):
  z={'Type':'Task','Comment':'Atomic arming/mode/maintenance and lease fence; TTL is never authorization.','Resource':'arn:aws:states:::aws-sdk:dynamodb:transactWriteItems','Arguments':{'TransactItems':tx},'Catch':[{'ErrorEquals':['States.ALL'],'Next':catch}],'Next':nxt}
  if self.name!='day-close':z['Retry']=copy.deepcopy(TXN_RETRY)
  self.add(n,z)
 def control(self,n,operation,nxt,modes=MODE_STATES,hold=False):
  tx=self.fence(n,modes,hold)
  if operation and 'Update' in operation and operation['Update']['Key']['pk']==S('mode'):
   check=tx[1]['ConditionCheck']; up=operation['Update']; up['ConditionExpression']=check['ConditionExpression'];up['ExpressionAttributeNames']={**check['ExpressionAttributeNames'],**up.get('ExpressionAttributeNames',{})};up['ExpressionAttributeValues']={**check['ExpressionAttributeValues'],**up.get('ExpressionAttributeValues',{})};tx[1]=operation
  elif operation:tx.append(operation)
  self.txn(n,tx,nxt)
  self.s[n]['Arguments']['TransactItems'][2]['Update']['ConditionExpression'] += ' AND :currentRedrive = :zero'
  self.s[n]['Arguments']['TransactItems'][2]['Update']['ExpressionAttributeValues'][':currentRedrive'] = N('$exists($states.context.Execution.RedriveCount) ? $states.context.Execution.RedriveCount : 0')
 def modewrite(self,n,state,nxt,modes=MODE_STATES):
  self.control(n,{'Update':{'TableName':TABLE,'Key':{'pk':S('mode')},'UpdateExpression':'SET #state = :newState, updatedAt = :updated','ExpressionAttributeValues':{':newState':S(state),':updated':N('$millis()')}}},nxt,modes)
 def bootstrap(self,nxt,modes=MODE_STATES):
  now=N('$millis()')
  tx=[{'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S('maintenance')},'ConditionExpression':'attribute_not_exists(pk)'}},self.modecheck(modes),{'Put':{'TableName':TABLE,'Item':{'pk':S(E("'run#"+self.name+"#' & $runKey")),'owner':S(E('$states.context.Execution.Id')),'startedAt':N('$startedAt'),'writeUntil':N('$writeUntil'),'redriveCount':{'N':'0'},'ttl':N('$floor($millis()/1000)+3024000')},'ConditionExpression':'attribute_not_exists(pk)'}},self.lockput()]
  self.choice('BootstrapGate',[("($exists($states.context.Execution.RedriveCount) ? $states.context.Execution.RedriveCount : 0) = 0 and $redrive = 0 and $millis() < $writeUntil",'Bootstrap')],'Failed')
  self.txn('Bootstrap',tx,nxt,'BootstrapBusy')
  self.choice('BootstrapBusy',[("$millis() < $startedAt + "+('2700000' if self.name=='day-close' else '120000'), 'WaitLease')],'Failed')
  self.wait('WaitLease',20,'BootstrapGate')
 def lockput(self):
  return {'Put':{'TableName':TABLE,'Item':{'pk':S('lock#runtime'),'owner':S(E('$states.context.Execution.Id')),'lockToken':S(E('$token')),'expiresAt':N('$millis()+${lease_ms}'),'writeUntil':N('$writeUntil'),'redriveCount':{'N':'0'},'ttl':N('$floor(($millis()+${lease_ms})/1000)+604800')},'ConditionExpression':'attribute_not_exists(pk) OR expiresAt < :now','ExpressionAttributeValues':{':now':N('$millis()')}}}
 def reacquire(self,n,nxt,modes=MODE_STATES):
  self.txn(n,[{'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S('maintenance')},'ConditionExpression':'attribute_not_exists(pk)'}},self.modecheck(modes),self.lockput()],nxt,'Failed')
 def release(self,n,nxt):
  tx=self.fence('Release')
  # A transaction cannot update and delete the same item: replace lease update with conditional delete.
  lock=tx[2]['Update'];lock['ConditionExpression']=LEASE_COND;lock.pop('UpdateExpression');lock['ExpressionAttributeValues'].pop(':label');tx[2]={'Delete':lock}
  tx[2]['Delete']['ConditionExpression'] += ' AND :currentRedrive = :zero'
  tx[2]['Delete']['ExpressionAttributeValues'][':currentRedrive'] = N('$exists($states.context.Execution.RedriveCount) ? $states.context.Execution.RedriveCount : 0')
  self.txn(n,tx,nxt,'Failed')
 def write(self,n,service,op,args,nxt,modes=MODE_STATES,hold=False,assign=None,catch='Failure'):
  self.control('Fence'+n,None,n,modes,hold)
  z={'Type':'Task','Resource':f'arn:aws:states:::aws-sdk:{service}:{op}','Arguments':args,'Next':nxt,'Catch':[{'ErrorEquals':['States.ALL'],'Next':catch}]}
  if assign:z['Assign']=assign
  self.add(n,z)
 def snapshot(self,start,nxt,prefix=''):
  a=lambda x:prefix+x
  self.read(start,'autoscaling','describeAutoScalingGroups',{'AutoScalingGroupNames':['${asg_name}']},a('ReadInstances'),{'group':E('$states.result.AutoScalingGroups[0]')})
  self.read(a('ReadInstances'),'ec2','describeInstances',{'InstanceIds':E("$append(['${od_instance_id}'], $exists($group.Instances) ? $group.Instances.InstanceId : [])")},a('ReadAddress'),{'instances':E('$append([], $states.result.Reservations.Instances)')})
  self.read(a('ReadAddress'),'ec2','describeAddresses',{'AllocationIds':['${eip_allocation_id}']},a('ReadAssociationInstance'),{'addresses':E('$states.result.Addresses'),'holder':E(ADDRESS_HOLDER)})
  self.read(a('ReadAssociationInstance'),'ec2','describeInstances',{'InstanceIds':E("$distinct($append($append(['${od_instance_id}'], $exists($group.Instances) ? $group.Instances.InstanceId : []), $holder!='' ? [$holder] : []))")},a('ReadAssociationRecord'),{'instances':E('$append([], $states.result.Reservations.Instances)')})
  self.read(a('ReadAssociationRecord'),'dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $holder"))},'ConsistentRead':True},a('ReadOdAttribute'),{'holderRecord':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  self.read(a('ReadOdAttribute'),'ec2','describeNetworkInterfaceAttribute',{'NetworkInterfaceId':'${od_eni_id}','Attribute':'associatePublicIpAddress'},a('ReadRds'),{'odPublic':E('$states.result.AssociatePublicIpAddress')})
  self.read(a('ReadRds'),'rds','describeDBInstances',{'DbInstanceIdentifier':'${db_instance_identifier}'},a('ReadService'),{'db':E('$states.result.DbInstances[0]')})
  self.read(a('ReadService'),'ecs','describeServices',{'Cluster':'${ecs_cluster_arn}','Services':['${ecs_service_name}']},a('ReadTaskDefinition'),{'service':E('$states.result.Services[0]'),'tdArn':E('$states.result.Services[0].TaskDefinition')})
  self.read(a('ReadTaskDefinition'),'ecs','describeTaskDefinition',{'TaskDefinition':E('$tdArn')},a('SnapshotGate'),{'liveSha':E("($images := $states.result.TaskDefinition.ContainerDefinitions[Name='api'].Image; $count($images)=1 and $substringBefore($images[0], ':') = '${expected_image_repository}' ? $substringAfter($images[0], ':') : '')")})
  valid="$group.AutoScalingGroupName = '${asg_name}' and $group.MinSize = 0 and $group.MaxSize = 2 and $group.CapacityRebalance = false and $count($group.Instances) <= 2 and $count($addresses) = 1 and $addresses[0].AllocationId = '${eip_allocation_id}' and ($holder = '' or $holder = '${od_instance_id}' or $holder in $group.Instances.InstanceId or ($holderRecord.asg.S='${asg_name}' and $instances[InstanceId=$holder][0].IamInstanceProfile.Arn='${spot_instance_profile_arn}' and $instances[InstanceId=$holder][0].InstanceLifecycle='spot' and $instances[InstanceId=$holder][0].State.Name in ['terminated','shutting-down','stopped'])) and $count($instances[InstanceId='${od_instance_id}' and IamInstanceProfile.Arn='${od_instance_profile_arn}'])=1 and $db.DbInstanceIdentifier = '${db_instance_identifier}' and $service.ServiceName = '${ecs_service_name}' and $contains($liveSha, /^[a-f0-9]{40}$/)"
  self.choice(a('SnapshotGate'),[(valid,nxt)],'Failed')
 def local_smoke(self,n,target,doc,nxt,mode='local',modes=MODE_STATES):
  self.write(n,'ssm','sendCommand',{'DocumentName':doc,'DocumentVersion':DOCUMENT_VERSIONS[doc],'InstanceIds':[E(target)],'TimeoutSeconds':300,'Parameters':{'expectedImageSha':[E('$liveSha')],'expectedImageRepository':['${expected_image_repository}'],'expectedTaskDefinitionArn':[E('$tdArn')],'checkMode':[mode],'cloudFrontDomain':['${cloudfront_domain}']}},n+'Wait',modes,assign={'commandId':E('$states.result.Command.CommandId'),'polls':0})
  self.wait(n+'Wait',10,n+'Read')
  self.read(n+'Read','ssm','getCommandInvocation',{'CommandId':E('$commandId'),'InstanceId':E(target)},n+'Choice',{'commandStatus':E('$states.result.Status'),'commandCode':E('$states.result.ResponseCode'),'polls':E('$polls+1')})
  self.choice(n+'Choice',[("$commandStatus = 'Success' and $commandCode = 0",nxt),("$commandStatus in ['Pending','InProgress','Delayed'] and $polls < 36",n+'Wait')],'Failure')
 def attest(self,n,nxt,modes=MODE_STATES,spot=False):
  self.control(n,{'Put':{'TableName':TABLE,'Item':{'pk':S(E("'ready#' & $target")),'instanceId':S(E('$target')),'sha':S(E('$liveSha')),'taskDefinition':S(E('$tdArn')),'readyAt':N('$millis()'),'validUntil':N('$millis()+600000'),'ttl':N('$floor($millis()/1000)+86400')}}},nxt,modes)
  # #205: a Spot that just passed its smoke has no failure left to count. In the same transaction as its ready#, so the two
  # cannot disagree. Not for the On-Demand host, whose refresh counts nothing.
  if spot:self.s[n]['Arguments']['TransactItems'].append({'Update':{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'UpdateExpression':'SET healthFailures=:none','ExpressionAttributeValues':{':none':{'N':'0'}}}})
 def child(self,n,arn,payload,nxt,modes=MODE_STATES):
  inp={'trigger':'manual','scheduledTime':E("'manual-' & $states.context.Execution.Id & '-"+n+"'"),**payload}
  self.write(n,'sfn','startExecution',{'StateMachineArn':arn,'Input':E('$string('+json.dumps(inp,separators=(',',':'))+')') if False else inp},nxt,modes)
  # SDK StartExecution.Input is a JSON string, not an object. Build JSONata string with safely serialized literal/variable entries.
  pairs=[]
  for k,v in inp.items():pairs.append(json.dumps(k)+':'+(v[3:-3] if isinstance(v,str) and v.startswith('{% ') else json.dumps(v)))
  self.s[n]['Arguments']['Input']=E('$string({'+','.join(pairs)+'})')
 def finish(self):
  # Compile public write-state edges through their dedicated fence, then verify the resulting graph in tests.
  if self.name!='api-release':harden(self)
  for n,state in self.s.items():
   for edge in ['Next','Default']:
    if state.get(edge) in self.s and ('Fence'+state[edge]) in self.s and n != 'Fence'+state[edge]:state[edge]='Fence'+state[edge]
   for edge in state.get('Choices',[])+state.get('Catch',[]):
    if ('Fence'+edge['Next']) in self.s and n!='Fence'+edge['Next']:edge['Next']='Fence'+edge['Next']
  # A Redrive resumes a failed Task itself, so the Task's Arguments also assert redrive/window before any external SDK request.
  def literal(x):
   if isinstance(x,str) and x.startswith('{% '):return x[3:-3]
   if isinstance(x,list):return '['+','.join(literal(v) for v in x)+']'
   if isinstance(x,dict):return '{'+','.join(json.dumps(k)+':'+literal(v) for k,v in x.items())+'}'
   return json.dumps(x)
  for state in self.s.values():
   resource=state.get('Resource','');op=resource.split(':')[-1]
   if resource.startswith('arn:aws:states:::aws-sdk:') and not op.startswith(('get','describe','list','batchGet')) and op!='transactWriteItems':
    guard=lambda original:E("($assert(($exists($states.context.Execution.RedriveCount) ? $states.context.Execution.RedriveCount : 0)=0 and $millis()<$writeUntil,'Redriven or expired write Task'); "+literal(original)+')')
    if isinstance(state['Arguments'],str):state['Arguments']=guard(state['Arguments']);continue
    key=next(iter(state['Arguments']));state['Arguments'][key]=guard(state['Arguments'][key])
  # AWS SDK integrations use PascalCase AttributeValue Bool; optimized DDB reads retain BOOL.
  def sdk_values(x):
   if isinstance(x,list):return [sdk_values(v) for v in x]
   if isinstance(x,dict):return {('Bool' if k=='BOOL' else k):sdk_values(v) for k,v in x.items()}
   return x
  for state in self.s.values():
   if state.get('Resource','').startswith('arn:aws:states:::aws-sdk:dynamodb:'):state['Arguments']=sdk_values(state['Arguments'])
  comment='P3-a real disabled-runtime definition; control table is empty until a separate approved arming session. Failures never broaden targets or authorization.'
  if self.name=='api-release':comment='Release one API image to the serving Spot host, check it and put the previous one back when it is not healthy. Started by the approved CI job only.'
  return {'Comment':comment,'QueryLanguage':'JSONata','TimeoutSeconds':'__timeout_seconds__','StartAt':'ReadMode','States':self.s}

def harden(b):
 s=b.s
 if b.name=='day-open':
  s['SpotIdentity']['Choices'][0]['Next']='RecordSpotInService'
  b.control('RecordSpotInService',{'Update':{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'UpdateExpression':'SET firstInServiceAt = if_not_exists(firstInServiceAt, :now), asg = :asg','ExpressionAttributeValues':{':now':N('$millis()'),':asg':S('${asg_name}')}}},'SpotSmoke',['spot-active'])
  # Ready TTL remains exactly 10 minutes. Re-prove at 07:55; never hold a lease while waiting.
  s['SpotEndToEndChoice']['Choices'][0]['Next']='ReleaseRefreshWait'
  b.release('ReleaseRefreshWait','RefreshTimeChoice')
  b.choice('RefreshTimeChoice',[("$mode.scope.S='production' and $fromMillis($millis(),'[H01]:[m01]','+0900')<'07:55'",'WaitReadyRefresh')],'Done')
  b.add('WaitReadyRefresh',{'Type':'Wait','Timestamp':E("$fromMillis($toMillis($fromMillis($millis(),'[Y0001]-[M01]-[D01]','+0900') & 'T07:55:00+09:00'))"),'Next':'RefreshSnapshot'})
  b.snapshot('RefreshSnapshot','RefreshHolderGate','Refresh')
  b.choice('RefreshHolderGate',[("$holder=$target and $mode.state.S='off'",'ReacquireRefresh'),("$holder=$target",'ReacquireRefresh')],'Failed')
  # The mode condition is read fresh in ReacquireRefresh, not the initial mode variable.
  b.reacquire('ReacquireRefresh','RefreshReadySmoke',['spot-active'])
  b.local_smoke('RefreshReadySmoke','$target','${spot_smoke_document_name}','RefreshReadyAttest')
  b.attest('RefreshReadyAttest','Release',spot=True)
  # Every successful smoke still has to fit the original 07:50 opening deadline.
  s['SpotSmokeChoice']['Choices'][0]['Next']='OpeningDeadline'
  b.choice('OpeningDeadline',[("$mode.scope.S='rehearsal' or $fromMillis($millis(),'[H01]:[m01]','+0900')<'07:50'",'AttestSpot')],'OpenMissed')
  # #263: a Spot in service whose check failed, timed out or had not ended when its polls were spent (delivery and execution may
  # take 300 s each) opens the day on the On-Demand host, as a missing or a late Spot does: it holds no address yet, and the
  # fence and od-standby judge the lease, the mode, the maintenance and the starts as before. A cancelled check, a status not
  # named here and a request that could not be sent or read say nothing about the host: they end in Failure and alert.
  s['SpotSmokeChoice']['Choices'].append({'Condition':E("$not($commandStatus in ['Success','Failed','TimedOut','Pending','InProgress','Delayed'])"),'Next':'Failure'})
  s['SpotSmokeChoice']['Default']='OpenMissed'
 if b.name=='origin-guard':
  # Signals for measurement/foreign hosts and rebalance do not start OD.
  s['SnapshotGate']['Choices'][0]['Next']='SignalChoice'
  sig="$request.trigger='event' and (($event.source='aws.ec2' and $event.\"detail-type\" in ['EC2 Spot Instance Interruption Warning','EC2 Instance Rebalance Recommendation'] and $event.detail.\"instance-id\" in $group.Instances.InstanceId) or ($event.source='aws.autoscaling' and $event.\"detail-type\"='EC2 Instance-terminate Lifecycle Action' and $event.detail.AutoScalingGroupName='${asg_name}' and $event.detail.EC2InstanceId in $group.Instances.InstanceId))"
  b.choice('SignalChoice',[(sig,'SetSignal'),("$request.trigger='event' and $event.source in ['aws.ec2','aws.autoscaling'] and $not($event.source='aws.ec2' and $event.\"detail-type\"='EC2 Instance State-change Notification' and $event.detail.\"instance-id\"='${od_instance_id}')",'Done')],'IntentChoice')
  b.add('SetSignal',{'Type':'Pass','Assign':{'dispatch':'signal','signalTarget':E("$event.source='aws.ec2' ? $event.detail.\"instance-id\" : $event.detail.EC2InstanceId"),'signalField':E("$event.\"detail-type\"='EC2 Instance Rebalance Recommendation' ? 'rebalanceAt' : ($event.source='aws.ec2' ? 'interruptionAt' : 'terminatingAt')")},'Next':'BootstrapGate'})
  s['Dispatch']['Choices'].insert(0,{'Condition':E("$dispatch='signal'"),'Next':'RecordSignal'})
  b.control('RecordSignal',{'Update':{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $signalTarget"))},'UpdateExpression':'SET #signal = :now','ExpressionAttributeNames':{'#signal':E('$signalField')},'ExpressionAttributeValues':{':now':N('$millis()')}}},'SignalDispatch')
  # #252: a Spot host that ends without a warning loses the address before its terminate hook is delivered, about two minutes
  # later. With the address held by no instance in spot-active the hook asks for the prepare too, instead of the next tick, and
  # only where od-standby can start one, so that a day with its starts spent or a late evening ends here without a failed run.
  unheld=("$signalField='terminatingAt' and $holder='' and $mode.state.S='spot-active' and $instances[InstanceId='${od_instance_id}'][0].State.Name='stopped'"
          " and ($not($exists($tickDay.starts.N)) or $number($tickDay.starts.N)<3) and "+PREPARE_WINDOW)
  b.choice('SignalDispatch',[("$signalTarget=$holder and $signalField in ['interruptionAt','terminatingAt'] and $mode.state.S in ['spot-active','degraded']",'Prepare'),(unheld,'Prepare')],'Release')
  # Reconciliation delegates a fresh real host smoke, allowing subsequent ready-check and health decisions.
  old=s['Reconcile']['Choices'][2];old['Next']='BootstrapRefresh'
  b.add('BootstrapRefresh',{'Type':'Pass','Assign':{'dispatch':'refresh'},'Next':'BootstrapGate'})
  s['Dispatch']['Choices'].insert(0,{'Condition':E("$dispatch='refresh'"),'Next':'RefreshHolder'})
  b.child('RefreshHolder','${od_standby_arn}',{'action':'supervise','reason':'guard-health'},'Release')
  # Refresh all policy inputs after taking the lease, then again after the stability wait.
  s['Dispatch']['Default']='WaitStable';s['WaitStable']['Seconds']=60
  s['ReReadTarget']['Next']='StableSnapshot'
  b.snapshot('StableSnapshot','ReadStableRecord','Stable')
  b.read('ReadStableRecord','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'ConsistentRead':True},'ReadStablePromotion',{'instanceRecord':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read('ReadStablePromotion','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('promotion')},'ConsistentRead':True},'ReadHolderReady',{'promotion':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read('ReadHolderReady','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'ready#' & $holder"))},'ConsistentRead':True},'ReadHolderRecord',{'holderReady':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read('ReadHolderRecord','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $holder"))},'ConsistentRead':True},'StablePromotionPolicy',{'holderRecord':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  recovered="$request.intent='promote-od' and $holder in $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId and $instances[InstanceId=$holder][0].State.Name='running' and $holderReady.instanceId.S=$holder and $holderReady.sha.S=$liveSha and $holderReady.taskDefinition.S=$tdArn and $number($holderReady.validUntil.N)>$millis() and $instances[InstanceId=$holder][0].InstanceLifecycle='spot' and $instances[InstanceId=$holder][0].IamInstanceProfile.Arn='${spot_instance_profile_arn}' and $exists($holderRecord.firstInServiceAt.N) and $millis()-$number($holderRecord.firstInServiceAt.N)>=60000 and $not($exists($holderRecord.interruptionAt)) and $not($exists($holderRecord.terminatingAt)) and ($not($exists($holderRecord.rebalanceAt.N)) or $number($holderRecord.rebalanceAt.N)<$millis()-1800000)"
  # #204: a holder that failed its refresh twice is not healthy again on a ready# from before the failures. Without this the
  # child of a guard-health prepare kept the failing Spot (AbortOdMode) and the next failures prepared again, each prepare one
  # of the day's three On-Demand starts.
  recovered+=" and $not("+HOLDER_HEALTH_FAILED+")"
  b.choice('StablePromotionPolicy',[(recovered,'AbortOdMode'),(s['PromotionPolicy']['Choices'][0]['Condition'][3:-3],'StableTarget')],'Failure')
  # #124 (STABLE_SKIP): skip the wait on the snapshot before the lease, then confirm on the first snapshot under it.
  s['Dispatch']['Default']='StableSkipChoice'
  b.choice('StableSkipChoice',[(STABLE_SKIP,'SkipStable')],'WaitStable')
  b.add('SkipStable',{'Type':'Pass','Assign':{'stableSkip':'pending'},'Next':'ReReadTarget'})
  s['ReadHolderRecord']['Next']='StableSkipConfirm'
  b.choice('StableSkipConfirm',[("$stableSkip!='pending'",'StablePromotionPolicy'),(STABLE_SKIP,'StableSkipConfirmed')],'StableSkipRevoked')
  b.add('StableSkipConfirmed',{'Type':'Pass','Assign':{'stableSkip':'confirmed'},'Next':'StablePromotionPolicy'})
  b.add('StableSkipRevoked',{'Type':'Pass','Assign':{'stableSkip':'revoked'},'Next':'WaitStable'})
  b.modewrite('AbortOdMode','spot-active','StopPreparedOd',['failover-prep'])
  b.child('StopPreparedOd','${od_standby_arn}',{'action':'stop','reason':'spot-recovered'},'Release',['spot-active'])
  # Promotion counts cannot be overwritten from a stale read or a failed prior writer.
  tx=s['FenceAssociate']['Arguments']['TransactItems']
  tx.append({'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S('promotion')},'ConditionExpression':'(attribute_not_exists(pk) AND :expected = :absent) OR #at = :expectedAt','ExpressionAttributeNames':{'#at':'at'},'ExpressionAttributeValues':{':expected':{'BOOL':E('$exists($promotion.pk)')},':absent':{'BOOL':False},':expectedAt':N('$exists($promotion.at.N) ? $number($promotion.at.N) : -1')}}})
  tx.append({'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'ConditionExpression':'(attribute_not_exists(interruptionAt) AND attribute_not_exists(terminatingAt) AND (attribute_not_exists(rebalanceAt) OR rebalanceAt < :rebalanceBefore)) OR :target = :od','ExpressionAttributeValues':{':target':S(E('$target')),':od':S('${od_instance_id}'),':rebalanceBefore':N('$millis()-1800000')}}})
  s['SpotActive']['Next']='CleanupOdChoice'
  # A failback child leaves the OD to its parent, which stops it only after the Spot end-to-end smoke and otherwise restores to
  # it (RestoreRequest); a parent that ends early leaves a running OD in spot-active, which Reconcile stops (BootstrapStop)
  # once the parent's window has passed (FailbackOwnsOd).
  # Every other move to Spot, a recovered failback (promote-spot) included, still stops a running OD here.
  b.choice('CleanupOdChoice',[("$instances[InstanceId='${od_instance_id}'][0].State.Name='running' and $not($request.intent='failback')",'StopPreparedOd')],'Release')
  # A1 early-target is stopped OD, with a proved nonserving previous holder and a dedicated current-mode fence.
 if b.name=='od-standby':
  # Direct service events can prepare only the current production holder, never rebalance or arbitrary hosts.
  before=s['PrepareGate']['Choices'][0]['Condition'][3:-3]
  event="($request.trigger!='event' or "+HOLDER_LOSS_EVENT+")"
  s['PrepareGate']['Choices'][0]['Condition']=E('('+before+') and '+event)
  s['Supervision']['Choices'].insert(0,{'Condition':E("$mode.state.S='spot-active' and $holder in $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId and $instances[InstanceId=$holder][0].InstanceLifecycle='spot' and $instances[InstanceId=$holder][0].IamInstanceProfile.Arn='${spot_instance_profile_arn}' and $instances[InstanceId=$holder][0].State.Name='running'"),'Next':'RefreshSpotPath'})
  b.add('RefreshSpotPath',{'Type':'Pass','Assign':{'path':'refresh','target':E('$holder')},'Next':'BootstrapGate'})
  s['PathChoice']['Choices'].insert(0,{'Condition':E("$path='refresh'"),'Next':'RefreshSpotSmoke'})
  # P3-c9 (F1): RefreshSpotPath is chosen in spot-active, but the lease may come after another run's prepare moved the mode. A
  # Spot ready# written then lets origin-guard move that prepare back (AbortOdMode, or RecoverObserved in its boot wait). So
  # the smoke and the proof are fenced on spot-active, like the counts below.
  b.local_smoke('RefreshSpotSmoke','$target','${spot_smoke_document_name}','RefreshSpotAttest',modes=['spot-active'])
  b.attest('RefreshSpotAttest','ResetHealthFailures',['spot-active'])
  b.control('ResetHealthFailures',{'Update':{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'UpdateExpression':'SET healthFailures=:zero','ExpressionAttributeValues':{':zero':{'N':'0'}}}},'Release',['spot-active'])
  s['RefreshSpotSmokeChoice']['Default']='RecordHealthFailure'
  b.control('RecordHealthFailure',{'Update':{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'UpdateExpression':'ADD healthFailures :one','ExpressionAttributeValues':{':one':{'N':'1'}}}},'ReadHealthFailures',['spot-active'])
  b.read('ReadHealthFailures','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'ConsistentRead':True},'HealthFailureChoice',{'healthRecord':E('$states.result.Item')})
  b.choice('HealthFailureChoice',[("$number($healthRecord.healthFailures.N)>=2",'RequestHealthFailover')],'Failure')
  # The holder's Spot notice (instance#.interruptionAt, recorded by origin-guard's RecordSignal) explains a first failing
  # refresh, and the holder-loss prepare replaces the host (2026-12-08: healthFailures=1 nine seconds after the notice). Such a
  # run keeps the recorded failure, releases its lease and ends SUCCEEDED. A second failure still asks for a prepare, so a
  # holder-loss prepare that failed keeps this way back; a duplicate of one that moved the mode ends prepare-owned-by-peer.
  # Without a notice under HOLDER_LEAVING_MS old a first failure fails, as before.
  s['HealthFailureChoice']['Choices'].insert(1,{'Condition':E(f"$exists($healthRecord.interruptionAt.N) and $millis()-$number($healthRecord.interruptionAt.N)<{HOLDER_LEAVING_MS}"),'Next':'ReleaseHolderLeaving'})
  b.release('ReleaseHolderLeaving','HolderLeaving')
  b.add('HolderLeaving',{'Type':'Succeed','Comment':'The Spot holder failed its refresh after its interruption notice; the holder-loss prepare replaces it. Failure recorded, lease released.','Output':{'outcome':'holder-leaving'}})
  # The same refresh failure when the holder-loss failover has already moved the mode (#152, MODE_ONLY_CANCEL_CAUSE): the
  # failure is not recorded, because healthFailures only asks for a prepare from spot-active. The retry and the fail-closed
  # catch-all stay. Only the mode-alone refusal is read again, each item consistently: the mode with this run's arming and
  # approval and moved to failover-prep or od-active (never degraded), no maintenance, the target's interruption notice or
  # terminate hook recorded no later than now and under HOLDER_LEAVING_MS old, the address with the target or the On-Demand
  # host, this run's lease unredriven inside writeUntil. Then the fenced release of its own lease, and no other write.
  # Anything else, an unassociated address included, fails as before.
  s['RecordHealthFailure']['Catch']=[{'ErrorEquals':['DynamoDb.TransactionCanceledException'],'Assign':{'refreshError':ERROR_FIELD('Error'),'refreshCause':ERROR_FIELD('Cause')},'Next':'ClassifyRefreshConflict'},{'ErrorEquals':['States.ALL'],'Next':'Failure'}]
  b.choice('ClassifyRefreshConflict',[(f"$refreshError = 'DynamoDb.TransactionCanceledException' and $contains($refreshCause, {MODE_ONLY_CANCEL_CAUSE})",'ReadSupersedeMode')],'Failure')
  # P3-c9 (F1): that move is now met at the fence of the smoke, before anything ran on the host. Under a holder-loss failover
  # the same fresh reads end the run refresh-superseded, as before; any other refusal fails.
  s['FenceRefreshSpotSmoke']['Catch']=copy.deepcopy(s['RecordHealthFailure']['Catch'])
  s['FenceRefreshSpotSmoke']['Catch'][0]['Next']='ClassifyRefreshFence'
  b.choice('ClassifyRefreshFence',[(f"$refreshError = 'DynamoDb.TransactionCanceledException' and $contains($refreshCause, {FENCE_MODE_CANCEL_CAUSE})",'ReadSupersedeMode')],'Failure')
  b.read('ReadSupersedeMode','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'ReadSupersedeMaintenance',{'supersedeMode':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read('ReadSupersedeMaintenance','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('maintenance')},'ConsistentRead':True},'ReadSupersedeRecord',{'supersedeMaintenance':E('$exists($states.result.Item.pk.S)')})
  b.read('ReadSupersedeRecord','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'ConsistentRead':True},'ReadSupersedeAddress',{'supersedeRecord':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read('ReadSupersedeAddress','ec2','describeAddresses',{'AllocationIds':['${eip_allocation_id}']},'ReadSupersedeLease',{'supersedeAddresses':E('$states.result.Addresses'),'supersedeHolder':E(ADDRESS_HOLDER)})
  b.read('ReadSupersedeLease','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('lock#runtime')},'ConsistentRead':True},'SupersededChoice',{'supersedeLease':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  for n in ['ReadSupersedeMode','ReadSupersedeMaintenance','ReadSupersedeRecord','ReadSupersedeAddress','ReadSupersedeLease']:s[n]['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Failure'}]
  signal=lambda f:f"($exists($supersedeRecord.{f}.N) and $number($supersedeRecord.{f}.N)<=$millis() and $millis()-$number($supersedeRecord.{f}.N)<{HOLDER_LEAVING_MS})"
  superseded=[
   "$supersedeMode.enabled.BOOL=true and $supersedeMode.scope.S=$mode.scope.S and $supersedeMode.approvalRef.S=$mode.approvalRef.S and ($mode.scope.S='production' or ($supersedeMode.armedUntil.S=$mode.armedUntil.S and $toMillis($supersedeMode.armedUntil.S)>$millis()))",
   "$supersedeMode.state.S in ['failover-prep','od-active']",
   "$supersedeMaintenance=false",
   "$supersedeRecord.pk.S='instance#'&$target and $supersedeRecord.asg.S='${asg_name}' and ("+signal('interruptionAt')+" or "+signal('terminatingAt')+")",
   "$count($supersedeAddresses)=1 and $supersedeAddresses[0].AllocationId='${eip_allocation_id}' and $supersedeHolder in [$target,'${od_instance_id}']",
   "($exists($states.context.Execution.RedriveCount) ? $states.context.Execution.RedriveCount : 0)=0 and $redrive=0 and $millis()<$writeUntil",
   "$supersedeLease.owner.S=$states.context.Execution.Id and $supersedeLease.lockToken.S=$token and $number($supersedeLease.expiresAt.N)>$millis()+${write_margin_ms} and $number($supersedeLease.writeUntil.N)=$writeUntil and $number($supersedeLease.redriveCount.N)=0"]
  b.choice('SupersededChoice',[(' and '.join('('+x+')' for x in superseded),'ReleaseRefreshSuperseded')],'Failure')
  b.release('ReleaseRefreshSuperseded','RefreshSuperseded')
  b.add('RefreshSuperseded',{'Type':'Succeed','Comment':'The Spot holder failed its refresh after its interruption notice or terminate hook, and the holder-loss failover had already moved the mode. Failure not recorded, lease released.','Output':{'outcome':'refresh-superseded'}})
  b.child('RequestHealthFailover','${od_standby_arn}',{'action':'prepare','reason':'health-failed-twice'},'Failure',['spot-active'])
  # Initial plan/liveTD remains exact and host commands require a sufficiently new Agent for ENV_VAR interpolation.
  s['ReadSsmOnline']['Assign']['ssmOnline']=E("$count($states.result.InstanceInformationList[InstanceId='${od_instance_id}' and PingStatus='Online' and ($number($split(AgentVersion,'.')[0])>3 or ($number($split(AgentVersion,'.')[0])=3 and ($number($split(AgentVersion,'.')[1])>3 or ($number($split(AgentVersion,'.')[1])=3 and $number($split(AgentVersion,'.')[2])>=2746))))])=1")
  # Failback requires first-observed InService settle, not instance launch time.
  s['FailbackIdentityRead']['Next']='ReadFailbackRecord'
  b.read('ReadFailbackRecord','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'ConsistentRead':True},'FailbackIdentity',{'failbackRecord':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  s['FailbackIdentity']['Choices'][0]['Condition']=E(s['FailbackIdentity']['Choices'][0]['Condition'][3:-3]+" and $exists($failbackRecord.firstInServiceAt.N) and $millis()-$number($failbackRecord.firstInServiceAt.N)>=900000 and $not($exists($failbackRecord.interruptionAt)) and $not($exists($failbackRecord.terminatingAt)) and ($not($exists($failbackRecord.rebalanceAt.N)) or $millis()-$number($failbackRecord.rebalanceAt.N)>1800000)")
  s['StopOd']['Assign']={'polls':0}
 if b.name=='day-close':s['StopOd']['Assign']={'polls':0}
 # Caught read errors after acquiring a lease take the conditional release path;
 # before the lease exists, its conditional delete fails without changing anything.
 if b.name!='ready-check':
  for n,state in s.items():
   if state['Type']=='Task' and state['Resource'].split(':')[-1].startswith(('describe','get')) and n not in ['ReadMode','ReadMaintenance']:
    for catch in state.get('Catch',[]):
     if catch['Next']=='Failed':catch['Next']='Failure'

 # Recovery after AssociateAddress success with a lost response: same physical holder, no second association.
 if b.name=='origin-guard':
  recovery="($holder='${od_instance_id}' and $mode.state.S in ['failover-prep','failback','degraded']) or ($holder in $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId and $mode.state.S in ['failback','failover-prep','degraded'])"
  s['Reconcile']['Choices'].insert(0,{'Condition':E(recovery),'Next':'RecoverObserved'})
  b.add('RecoverObserved',{'Type':'Pass','Assign':{'request':E("$merge([$request, {'intent':$holder='${od_instance_id}' ? 'promote-od' : 'promote-spot','target':$holder}])"),'dispatch':'associate','target':E('$holder')},'Next':'ReadTargetReady'})
  s['Dispatch']['Choices']=[x for x in s['Dispatch']['Choices'] if x['Condition']!=E('$target=$holder')]
  s['StableTarget']['Choices'][0]['Next']='AssociationNeeded'
  b.choice('AssociationNeeded',[("$holder=$target",'RecordPromotion')],'Associate')
  # Only exact production ASG launch events contribute to the loop breaker.
  launch="$request.trigger='event' and $event.source='aws.autoscaling' and $event.\"detail-type\" in ['EC2 Instance Launch Successful','EC2 Instance Launch Unsuccessful'] and $event.detail.AutoScalingGroupName='${asg_name}'"
  s['SignalChoice']['Choices'].insert(0,{'Condition':E(launch),'Next':'LaunchSignal'})
  b.add('LaunchSignal',{'Type':'Pass','Assign':{'dispatch':'launch'},'Next':'BootstrapGate'})
  s['Dispatch']['Choices'].insert(0,{'Condition':E("$dispatch='launch'"),'Next':'ReadLaunchDay'})
  b.read('ReadLaunchDay','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'ConsistentRead':True},'LaunchTally',{'launchDay':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  # Real launch failures are told apart from launches that succeeded (#154). A failure counts only when it happened after
  # the latest success (or the resume), so a success resets the count and an older event that arrives late changes
  # nothing. Event times come from the validated scheduledTime (the event's time), capped at now. A redelivered event
  # never gets here: the run# item of its id refuses the second Bootstrap.
  b.add('LaunchTally',{'Type':'Pass','Assign':{'launchTally':E(LAUNCH_TALLY)},'Next':'RecordLaunchDay'})
  b.control('RecordLaunchDay',{'Update':{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'UpdateExpression':'SET launchWindowStart=:window, launchCount=:count, abandonCount=:abandon, launchFailures=:failures, launchFailureTimes=:failureTimes, launchFailuresSince=:since, launchSuccesses=:successes, lastLaunchFailureAt=:lastFailure, lastLaunchEventAt=:lastEvent, #ttl=:ttl','ExpressionAttributeNames':{'#ttl':'ttl'},'ExpressionAttributeValues':{':window':N('$launchTally.window'),':count':N('$launchTally.count'),':abandon':N('$launchTally.abandon'),':failures':N('$launchTally.failures'),':failureTimes':S(E('$launchTally.failureTimes')),':since':N('$launchTally.since'),':successes':N('$launchTally.successes'),':lastFailure':N('$launchTally.lastFailure'),':lastEvent':N('$launchTally.lastEvent'),':ttl':N('$floor($millis()/1000)+172800')}}},'ReleaseLaunchTally')
  b.release('ReleaseLaunchTally','LaunchNoticeChoice')
  b.choice('LaunchNoticeChoice',[(LAUNCH_NOTICE,'SpotLaunchFailing')],'Done')
  b.add('SpotLaunchFailing',{'Type':'Succeed','Comment':'A Spot launch failure that is mailed (#184). Recorded, lease released.','Output':{'outcome':'spot-launch-failing','cause':E(LAUNCH_CAPACITY+" ? 'capacity' : 'other'"),
   'notice':E(LAUNCH_CAPACITY+" ? 'A Spot launch failed for lack of capacity. Auto Scaling retries by itself, and the next capacity failures of this shortage send no mail. While the On-Demand host serves, a tick after the third failure pauses the launches and sends one.' : 'A Spot launch failed for a reason other than capacity. Check the activity history of the Auto Scaling group.'")}})
 if b.name=='od-standby':
  # The 60-minute cooldown is persisted and resumed by a later tick, never a 60-minute Wait inside a 45-minute execution.
  idx=next(i for i,c in enumerate(s['Supervision']['Choices']) if c['Next']=='SelectFailback')
  s['Supervision']['Choices'][idx]['Condition']=E(s['Supervision']['Choices'][idx]['Condition'][3:-3]+" and ($not($exists($day.starts.N)) or $number($day.starts.N)<3) and ($not($exists($day.cooldownUntil.N)) or $number($day.cooldownUntil.N)=0)")
  s['Supervision']['Choices'][idx:idx]=[
   # C: resume only while a failback is still possible; otherwise the cooldown stays until day-close.
   {'Condition':E("$mode.state.S='od-active' and $exists($day.cooldownUntil.N) and $number($day.cooldownUntil.N)>0 and $number($day.cooldownUntil.N)<=$millis() and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:00' and "+FAILBACK_OPEN),'Next':'ResumePath'},
   {'Condition':E("$mode.state.S='od-active' and $exists($day.cooldownUntil.N) and $number($day.cooldownUntil.N)>0"),'Next':'Done'},
   # A + B: real launch failures, abandons or churn in the window, and no Spot inside its readiness grace.
   {'Condition':E(COOLDOWN_DUE),'Next':'CooldownPath'}]
  for n,p in [('ResumePath','resume'),('CooldownPath','cooldown')]:b.add(n,{'Type':'Pass','Assign':{'path':p},'Next':'BootstrapGate'})
  s['PathChoice']['Choices'].insert(0,{'Condition':E("$path='cooldown'"),'Next':'RecordCooldown'})
  s['PathChoice']['Choices'].insert(0,{'Condition':E("$path='resume'"),'Next':'ResumeSpot'})
  b.control('RecordCooldown',{'Update':{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'UpdateExpression':'SET cooldownUntil=:until','ExpressionAttributeValues':{':until':N(cool(COOLDOWN_UNTIL))}}},'CoolSpot',['od-active'])
  b.write('CoolSpot','autoscaling','setDesiredCapacity',{'AutoScalingGroupName':'${asg_name}','DesiredCapacity':0,'HonorCooldown':False},'ReleaseCooldown',['od-active'])
  b.release('ReleaseCooldown','SpotCooldownStarted')
  b.add('SpotCooldownStarted',{'Type':'Succeed','Comment':'The Spot launches are paused (#184). Recorded, lease released.','Output':{'outcome':'spot-cooldown-started','until':E(JST_TIME(cool(COOLDOWN_UNTIL))),
   'notice':E("'Spot launches are paused until ' & "+JST_TIME(cool(COOLDOWN_UNTIL))+" & ' JST after repeated launch failures or losses. The On-Demand host serves. ' & ("+cool(RESUME_EXPECTED)+" ? 'The first tick after that resumes them and sends a mail, if a failback is still possible then.' : 'No tick is expected to resume them today: the On-Demand host serves until day-close.')")}})
  b.write('ResumeSpot','autoscaling','setDesiredCapacity',{'AutoScalingGroupName':'${asg_name}','DesiredCapacity':1,'HonorCooldown':False},'ResetCooldown',['od-active'])
  b.control('ResetCooldown',{'Update':{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'UpdateExpression':'SET cooldownUntil=:zero, launchCount=:zero, abandonCount=:zero, launchWindowStart=:now, launchFailures=:zero, launchFailureTimes=:none, launchFailuresSince=:now, launchSuccesses=:zero','ExpressionAttributeValues':{':zero':{'N':'0'},':none':S(''),':now':N('$millis()')}}},'ReleaseResume',['od-active'])
  b.release('ReleaseResume','SpotResumed')
  b.add('SpotResumed',{'Type':'Succeed','Comment':'The cooldown is over (#184). Recorded, lease released.','Output':{'outcome':'spot-resumed','notice':'The cooldown is over and Spot launches are resumed. A new failure sends a new mail; a failback follows once a Spot host is ready.'}})
  # Capacity errors are retried only through a new fence. Other errors fail closed.
  s['StartOd']['Catch']=[{'ErrorEquals':['Ec2.InsufficientInstanceCapacityException'],'Next':'StartRetry'},{'ErrorEquals':['States.ALL'],'Next':'Failure'}]
  b.add('StartRetry',{'Type':'Pass','Assign':{'attempts':E('$attempts+1')},'Next':'StartRetryChoice'})
  b.choice('StartRetryChoice',[("$attempts<3",'WaitStartRetry')],'Failure');b.wait('WaitStartRetry',60,'StartOd')
  # No public IPv4 after a bounded wait may use A1 only after a fresh proof that the holder no longer serves.
  s['BootChoice']['Choices'].append({'Condition':E("$od.State.Name='running' and $polls>=20"),'Next':'ReacquireA1'})
  b.reacquire('ReacquireA1','A1Snapshot',['failover-prep']);b.snapshot('A1Snapshot','A1Check','A1')

 if b.name=='origin-guard':
  # Persist first InService observation of a replacement Spot before asking OD to consider failback.
  for c in s['Dispatch']['Choices']:
   if c['Next']=='Supervise':c['Next']='ObserveCandidateChoice'
  b.choice('ObserveCandidateChoice',[("$count($group.Instances[LifecycleState='InService' and HealthStatus='Healthy'])=1",'ObserveCandidate')],'Supervise')
  b.control('ObserveCandidate',{'Update':{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'][0].InstanceId"))},'UpdateExpression':'SET firstInServiceAt=if_not_exists(firstInServiceAt, :now), asg=:asg','ExpressionAttributeValues':{':now':N('$millis()'),':asg':S('${asg_name}')}}},'Supervise')
 if b.name=='od-standby':
  cond=s['FailbackIdentity']['Choices'][0]['Condition'][3:-3]
  s['FailbackIdentity']['Choices'][0]['Condition']=E(cond+" and $exists($candidate.PublicIpAddress) and $candidate.PublicIpAddress!=$addresses[0].PublicIp")
  for c in s['Supervision']['Choices']:
   if c['Next']=='SelectFailback':c['Condition']=E(c['Condition'][3:-3]+" and ($not($exists($day.failbackBanUntil.N)) or $number($day.failbackBanUntil.N)<=$millis())")
  # Failed end-to-end failback restores OD once, verifies holder and host, then reports failure (never promoted to success).
  s['RestoreRequest']['Next']='ReleaseRestore';b.release('ReleaseRestore','WaitRestore')
  b.wait('WaitRestore',15,'ReadRestoreAddress');b.read('ReadRestoreAddress','ec2','describeAddresses',{'AllocationIds':['${eip_allocation_id}']},'RestoredChoice',{'restoreHolder':E(ADDRESS_HOLDER),'attempts':E('$attempts+1')})
  b.choice('RestoredChoice',[("$restoreHolder='${od_instance_id}'",'ReacquireRestore'),("$attempts<8",'WaitRestore')],'Failed')
  b.reacquire('ReacquireRestore','RestoreOdEndToEnd',['od-active'])
  b.local_smoke('RestoreOdEndToEnd',"'${od_instance_id}'",'${od_readiness_document_name}','RestoreCooldown',mode='endToEnd')
  b.control('RestoreCooldown',{'Update':{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'UpdateExpression':'SET failbackBanUntil=:until','ExpressionAttributeValues':{':until':N('$millis()+3600000')}}},'Failure',['od-active'])
 # A caught failure during preparation/failback marks degraded while preserving approval, never restarts a host.
 if b.name!='ready-check':
  s['Failure']['Next']='ReadFailureMode'
  b.read('ReadFailureMode','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'FailureModeChoice',{'failedMode':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  s['ReadFailureMode']['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Failed'}]
  b.choice('FailureModeChoice',[("$failedMode.state.S in ['failover-prep','failback']",'MarkDegraded')],'Release')
  b.modewrite('MarkDegraded','degraded','Release',['failover-prep','failback'])

 # Failure cleanup must be acyclic even if approval/lease is lost.
 if b.name!='ready-check':s['MarkDegraded']['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Release'}]
 if b.name=='day-close':
  # CloseMode deliberately precedes the lease, but a completed duplicate must not close tomorrow's mode again.
  s['CloseMode']['Arguments']['TransactItems'].append({'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S(E("'run#day-close#' & $runKey"))},'ConditionExpression':'attribute_not_exists(pk)'}})
 if b.name=='day-open':
  # An interruption between initial opening and 07:55 may legitimately make OD the current origin.
  s['RefreshHolderGate']['Choices']=[{'Condition':E("$holder='${od_instance_id}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='running'"),'Next':'SelectMorningOd'},{'Condition':E("$holder=$target and $holder in $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId"),'Next':'ReacquireRefresh'}]
  b.add('SelectMorningOd',{'Type':'Pass','Assign':{'target':'${od_instance_id}'},'Next':'ReacquireMorningOd'})
  b.reacquire('ReacquireMorningOd','MorningOdReadiness',['od-active'])
  b.local_smoke('MorningOdReadiness',"'${od_instance_id}'",'${od_readiness_document_name}','MorningOdAttestation')
  b.attest('MorningOdAttestation','Release')
  # A missed opening still reports failure. Its child can prepare OD, whose genuine 07:55 proof may make 08:00 ready-check pass.
  s['OpenMissed']['Assign']={'outcome':'failed'};s['OpenMissed']['Next']='ReleaseOpenMissed'
  b.release('ReleaseOpenMissed','MissedRefreshTimeChoice')
  b.choice('MissedRefreshTimeChoice',[("$mode.scope.S='production'",'WaitReadyRefresh')],'Failed')
 if b.name=='origin-guard':
  # A valid 07:55 proof makes the 08:00 tick read-only, avoiding a needless lease collision with ready-check.
  s['SnapshotGate']['Choices'][0]['Next']='ReadTickReady'
  b.read('ReadTickReady','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'ready#' & $holder"))},'ConsistentRead':True},'ReadTickDay',{'tickReady':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read('ReadTickDay','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'ConsistentRead':True},'SignalChoice',{'tickDay':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  fresh="$request.trigger='scheduler' and $tickReady.instanceId.S=$holder and $tickReady.sha.S=$liveSha and $tickReady.taskDefinition.S=$tdArn and $number($tickReady.validUntil.N)>$millis() and (($mode.state.S='spot-active' and $holder in $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId and $instances[InstanceId=$holder][0].InstanceLifecycle='spot' and $instances[InstanceId=$holder][0].IamInstanceProfile.Arn='${spot_instance_profile_arn}' and $instances[InstanceId=$holder][0].State.Name='running' and $instances[InstanceId='${od_instance_id}'][0].State.Name='stopped') or ($mode.state.S='od-active' and $holder='${od_instance_id}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='running' and $exists($tickDay.odDeadline.N) and $number($tickDay.odDeadline.N)>$millis()))"
  s['Reconcile']['Choices'].insert(0,{'Condition':E(fresh),'Next':'Done'})
 if b.name=='od-standby':
  # Without a pending eligible failback/cooldown, supervise refreshes the OD proof instead of letting it expire indefinitely.
  s['Supervision']['Choices'].append({'Condition':E("$mode.state.S='od-active' and $holder='${od_instance_id}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='running'"),'Next':'FallbackOdRefresh'})
  s['FailbackIdentity']['Default']='FallbackOdRefresh'
  b.add('FallbackOdRefresh',{'Type':'Pass','Assign':{'path':'od-refresh','target':'${od_instance_id}'},'Next':'BootstrapGate'})
  s['PathChoice']['Choices'].insert(0,{'Condition':E("$path='od-refresh'"),'Next':'SuperviseOdReadiness'})
  b.local_smoke('SuperviseOdReadiness',"'${od_instance_id}'",'${od_readiness_document_name}','SuperviseOdAttestation')
  b.attest('SuperviseOdAttestation','Release')
  # Do not scale in an EIP-losing Spot before its replacement public IPv4 is present.
  for c in s['PathChoice']['Choices']:
   if c['Next']=='RecordCooldown':c['Next']='ReadCooldownDay'
  # R1/R2 (#154): Supervision decided on reads taken before the lease (BootstrapBusy waits up to 120 s), and a launch can
  # complete in between. Every writer of the day, mode, hold and instance records holds the lease, so CooldownRecheck
  # evaluates the same condition again on reads taken under it, and the cooldown end uses them too. When it no longer
  # holds, nothing is written and the lease is released. A read error fails closed as before; it is never read as a
  # missing record. The group can still change after these reads (Auto Scaling has no conditional desired capacity), so
  # it is read last; CooldownReIpGate checks these instances against the address, whose public IP is fixed.
  b.read('ReadCooldownDay','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'ConsistentRead':True},'ReadCooldownHold',{'coolDay':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read('ReadCooldownHold','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('standby-hold')},'ConsistentRead':True},'ReadCooldownMode',{'coolHold':E('$exists($states.result.Item.pk)')})
  b.read('ReadCooldownMode','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'ReadCooldownGroup',{'coolMode':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read('ReadCooldownGroup','autoscaling','describeAutoScalingGroups',{'AutoScalingGroupNames':['${asg_name}']},'ReadCooldownInstances',{'coolGroup':E('$states.result.AutoScalingGroups[0]')})
  b.read('ReadCooldownInstances','ec2','describeInstances',{'Filters':[{'Name':'tag:aws:autoscaling:groupName','Values':['${asg_name}']}]},'ReadCooldownRecord',{'coolInstances':E('$append([], $states.result.Reservations.Instances)')})
  b.read('ReadCooldownRecord','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E(cool(CANDIDATE_KEY)))},'ConsistentRead':True},'CooldownRecheck',{'coolRecord':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.choice('CooldownRecheck',[(cool(COOLDOWN_DUE),'CooldownReIpGate')],'ReleaseCooldownSuperseded')
  b.release('ReleaseCooldownSuperseded','CooldownSuperseded')
  b.add('CooldownSuperseded',{'Type':'Succeed','Comment':'The cooldown condition no longer holds on the reads taken under the lease. Nothing written, lease released.','Output':{'outcome':'cooldown-superseded'}})
  b.choice('CooldownReIpGate',[("$coolGroup.AutoScalingGroupName='${asg_name}' and $count($coolGroup.Instances)<=2 and $count($coolGroup.Instances)=$count($coolInstances[InstanceId in $coolGroup.Instances.InstanceId and State.Name='running' and InstanceLifecycle='spot' and IamInstanceProfile.Arn='${spot_instance_profile_arn}' and $exists(PublicIpAddress) and PublicIpAddress!=$addresses[0].PublicIp])",'RecordCooldown')],'Failure')

 if b.name=='origin-guard':
  # A manually submitted event-shaped input is not trusted simply because the infrastructure Rule is filtered.
  accepted="($event.source='aws.ec2' and $event.\"detail-type\"='EC2 Instance State-change Notification' and $event.detail.\"instance-id\"='${od_instance_id}') or ($event.source='aws.ecs' and $event.\"detail-type\"='ECS Task State Change' and $event.detail.clusterArn='${ecs_cluster_arn}' and $event.detail.group='service:${ecs_service_name}' and $event.detail.lastStatus='STOPPED')"
  s['SignalChoice']['Choices'].append({'Condition':E("$request.trigger='event' and $not("+accepted+")"),'Next':'Done'})

 # Poll counts are an additional bound, never a substitute for elapsed-time deadlines.
 if b.name=='day-open':
  s['StartRds']['Assign']={'rdsWaitUntil':E('$millis()+1200000')}
  s['RdsAvailable']['Choices'][0]['Condition']=E("$dbStatus='available' and $millis()<=$rdsWaitUntil")
  s['RdsAvailable']['Choices'][1]['Condition']=E("$dbStatus in "+RDS_START_PENDING+" and $polls<40 and $millis()<$rdsWaitUntil")
 if b.name=='od-standby':
  s['StartOd']['Assign']={'odBootAt':E('$odBootAt=0 ? $millis() : $odBootAt'),'polls':0,'attempts':0,'odReadinessRechecks':0,'odReadinessLeaseRetries':0}
  s['SsmOnlineChoice']['Choices'][1]['Condition']=E('$attempts<40 and $millis()<'+OD_BOOT_DEADLINE)
  s['OdReadinessChoice']['Choices'][0]['Condition']=E("$commandStatus='Success' and $commandCode=0 and $millis()<="+OD_BOOT_DEADLINE)
  s['OdReadinessChoice']['Choices'][1]['Condition']=E("$commandStatus in ['Pending','InProgress','Delayed'] and $polls<36 and $millis()<"+OD_BOOT_DEADLINE)
  # SSM can be Online while boot convergence is still running. Only this first proof of a cold boot may wait for it,
  # and only on the document's exact contract; every other failure, and every other readiness state, fails at once.
  # The lease stays held: a re-acquire losing to a guard tick ends the run with no cleanup. Each re-send passes its fence.
  s['OdReadinessRead']['Assign']['commandOutput']=E("$exists($states.result.StandardOutputContent) ? $trim($states.result.StandardOutputContent) : ''")
  s['OdReadinessChoice']['Choices'].append({'Condition':E(f"$commandStatus='Failed' and $commandCode={NOT_READY_EXIT} and $commandOutput in {NOT_READY_OUTPUT} and $odReadinessRechecks<{OD_READINESS_RECHECKS} and $millis()<{OD_BOOT_DEADLINE}"),'Next':'OdReadinessRecheck'})
  b.add('OdReadinessRecheck',{'Type':'Pass','Assign':{'odReadinessRechecks':E('$odReadinessRechecks+1')},'Next':'OdReadinessRecheckWait'})
  b.wait('OdReadinessRecheckWait',OD_READINESS_RECHECK_SECONDS,'OdReadinessRecheckGate')
  b.choice('OdReadinessRecheckGate',[('$millis()<'+OD_BOOT_DEADLINE,'OdReadiness')],'Failure')
  # A guard signal can hold the lease for seconds as the host comes Online. Losing that race must not end the run with no
  # cleanup: wait like BootstrapBusy, then take the Failure path. Each attempt re-checks arming, maintenance and mode.
  s['ReacquireReadiness']['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'OdReadinessLeaseRetry'}]
  b.add('OdReadinessLeaseRetry',{'Type':'Pass','Assign':{'odReadinessLeaseRetries':E('$odReadinessLeaseRetries+1')},'Next':'OdReadinessLeaseRetryChoice'})
  b.choice('OdReadinessLeaseRetryChoice',[(f'$odReadinessLeaseRetries<{OD_READINESS_LEASE_RETRIES} and $millis()<{OD_BOOT_DEADLINE}','OdReadinessLeaseWait')],'Failure')
  b.wait('OdReadinessLeaseWait',OD_READINESS_LEASE_RETRY_SECONDS,'ReacquireReadiness')
 if b.name=='day-close':
  deadline="$toMillis($fromMillis($toMillis($states.context.Execution.StartTime),'[Y0001]-[M01]-[D01]','+0900') & 'T22:45:00+09:00')"
  s['NightRdsChoice']['Choices'][0]['Condition']=E("$dbStatus in ['stopping','stopped'] and ($mode.scope.S='rehearsal' or $millis()<="+deadline+")")
  s['NightRdsChoice']['Choices'][1]['Condition']=E("$polls<180 and ($mode.scope.S='rehearsal' or $millis()<"+deadline+")")
  for n in ['NightRdsChoice','FinalInvariant']:
   s[n]['Default']='Failure'
 if b.name!='ready-check':
  # Only day-close itself, and the child parking the address for it, may end a close as degraded, or the waiting close can
  # never take its lease. The transaction repeats this for a change after the read.
  condition,closing=FAILURE_OWNERSHIP[b.name]
  s['FailureModeChoice']['Choices'][0]['Condition']=E(condition)
  if closing:
   tx=s['MarkDegraded']['Arguments']['TransactItems'];up=next(x['Update'] for x in tx if x.get('Update',{}).get('Key',{}).get('pk')==S('mode'))
   up['ConditionExpression']=up['ConditionExpression'].replace('#state IN (:s0, :s1)','#state IN (:s0, :s1, :s2)');up['ExpressionAttributeValues'][':s2']=S(closing)
 if b.name=='origin-guard':
  # Each transient retry re-observes physical membership/health before taking a new address-write fence.
  s['WaitRetryAssociate']['Next']='StableSnapshot'
  st=s['StableTarget']['Choices'][0];st['Condition']=st['Condition'].replace('$freshTarget','$instances[InstanceId=$target][0]')

 if b.name!='ready-check':
  # Failures may be observed after a lease-free wait. Reacquire only an absent/expired lease; never adopt another execution's lock.
  s['FailureModeChoice']['Choices'][0]['Next']='ReadFailureLease'
  b.read('ReadFailureLease','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('lock#runtime')},'ConsistentRead':True},'FailureLeaseChoice',{'failureLease':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  s['ReadFailureLease']['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Failed'}]
  b.choice('FailureLeaseChoice',[("$failureLease.owner.S=$states.context.Execution.Id and $failureLease.lockToken.S=$token",'MarkDegraded'),("$not($exists($failureLease.pk)) or $number($failureLease.expiresAt.N)<$millis()",'ReacquireFailure')],'Release')
  closing=FAILURE_OWNERSHIP[b.name][1]
  b.reacquire('ReacquireFailure','MarkDegraded',['failover-prep','failback']+([closing] if closing else []))

 if b.name=='origin-guard':
  # A lost response may not be noticed until the next 30-minute tick, after a 10-minute attestation expired.
  # Obtain a new host proof through the orchestrator rather than treating the observed holder as ready.
  need="$holder='${od_instance_id}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='running' and $mode.state.S in ['failover-prep','failback'] and ($not($exists($tickReady.validUntil.N)) or $number($tickReady.validUntil.N)<=$millis() or $tickReady.sha.S!=$liveSha or $tickReady.taskDefinition.S!=$tdArn)"
  s['Reconcile']['Choices'].insert(0,{'Condition':E(need),'Next':'RecoverNeedsProof'})
  b.add('RecoverNeedsProof',{'Type':'Pass','Assign':{'dispatch':'recover-proof'},'Next':'BootstrapGate'})
  s['Dispatch']['Choices'].insert(0,{'Condition':E("$dispatch='recover-proof'"),'Next':'RequestRecoveryProof'})
  b.child('RequestRecoveryProof','${od_standby_arn}',{'action':'supervise','reason':'observed-holder-proof-expired'},'Release',['failover-prep','failback'])
 if b.name=='od-standby':
  # The orchestrator's fresh proof immediately requests a new guard run; waiting until another tick would expire it again.
  for c in s['Supervision']['Choices']:
   if c['Next']=='FallbackOdRefresh':c['Condition']=E("$mode.state.S in ['od-active','failover-prep','failback'] and $holder='${od_instance_id}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='running'")
  s['SuperviseOdAttestation']['Next']='RecoveryProofChoice'
  b.choice('RecoveryProofChoice',[("$mode.state.S in ['failover-prep','failback']",'CommitRecoveredHolder')],'Release')
  b.child('CommitRecoveredHolder','${origin_guard_arn}',{'intent':'promote-od'},'Release',['failover-prep','failback'])

 # Reviewed response-loss recovery: Failure may already have recorded degraded before a later tick observes the real OD holder.
 # This exception proves an existing holder; it can never start OD or change its ENI, and remains bounded by the original day deadline.
 if b.name=='origin-guard':
  bounded="$holder='${od_instance_id}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='running' and $exists($tickDay.odDeadline.N) and $number($tickDay.odDeadline.N)>$millis() and $db.DbInstanceStatus='available'"
  need=bounded+" and $mode.state.S in ['failover-prep','failback','degraded'] and ($not($exists($tickReady.validUntil.N)) or $number($tickReady.validUntil.N)<=$millis() or $tickReady.sha.S!=$liveSha or $tickReady.taskDefinition.S!=$tdArn or ($mode.state.S='degraded' and ($not($exists($tickReady.proofKind.S)) or $tickReady.proofKind.S!='recovery-endToEnd')))"
  next(c for c in s['Reconcile']['Choices'] if c['Next']=='RecoverNeedsProof')['Condition']=E(need)
  # Preserve stray-stop priority for unknown/expired deadline or unavailable RDS; never broadly exempt degraded.
  s['Reconcile']['Choices'].insert(1,{'Condition':E("$mode.state.S='degraded' and $holder='${od_instance_id}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='running' and $not("+bounded+")"),'Next':'BootstrapStop'})
  op=next(x['ConditionCheck'] for x in s['FenceRequestRecoveryProof']['Arguments']['TransactItems'] if x.get('ConditionCheck',{}).get('Key',{}).get('pk')==S('mode'))
  op['ConditionExpression']=op['ConditionExpression'].replace('#state IN (:s0, :s1)','#state IN (:s0, :s1, :s2)');op['ExpressionAttributeValues'][':s2']=S('degraded')
  proof="($mode.state.S!='degraded' or $holder!='${od_instance_id}' or $target!='${od_instance_id}' or $ready.proofKind.S='recovery-endToEnd')"
  s['PromotionPolicy']['Choices'][0]['Condition']=E('('+s['PromotionPolicy']['Choices'][0]['Condition'][3:-3]+') and '+proof)
  stable=next(c for c in s['StablePromotionPolicy']['Choices'] if c['Next']=='StableTarget');stable['Condition']=E('('+stable['Condition'][3:-3]+') and '+proof)
 if b.name=='od-standby':
  bounded="$mode.state.S='degraded' and $request.reason='observed-holder-proof-expired' and $holder='${od_instance_id}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='running' and $exists($day.odDeadline.N) and $number($day.odDeadline.N)>$millis() and $db.DbInstanceStatus='available'"
  stop=next(c for c in s['Supervision']['Choices'] if c['Next']=='BootstrapStop')
  stop['Condition']=E(stop['Condition'][3:-3].replace("$not($mode.state.S in ['failover-prep','od-active','failback'])", "($not($mode.state.S in ['failover-prep','od-active','failback']) and $not("+bounded+"))"))
  refresh=next(c for c in s['Supervision']['Choices'] if c['Next']=='FallbackOdRefresh')
  refresh['Condition']=E('('+refresh['Condition'][3:-3]+') or ('+bounded+')')
  # A caught/lost association response never reached the original parent's end-to-end smoke.
  recovery="$request.reason='observed-holder-proof-expired' and $mode.state.S in ['failover-prep','failback','degraded']"
  s['SuperviseOdReadiness']['Arguments']['Parameters']['checkMode']=[E(recovery+" ? 'endToEnd' : 'local'")]
  item=next(x['Put']['Item'] for x in s['SuperviseOdAttestation']['Arguments']['TransactItems'] if x.get('Put',{}).get('Item',{}).get('pk',{}).get('S','').startswith('{%'))
  item['proofKind']=S(E(recovery+" ? 'recovery-endToEnd' : 'local'"))
  s['RecoveryProofChoice']['Choices'][0]['Condition']=E("($mode.state.S in ['failover-prep','failback'] or ("+bounded+")) and $exists($day.odDeadline.N) and $number($day.odDeadline.N)>$millis()")
  op=next(x['ConditionCheck'] for x in s['FenceCommitRecoveredHolder']['Arguments']['TransactItems'] if x.get('ConditionCheck',{}).get('Key',{}).get('pk')==S('mode'))
  op['ConditionExpression']=op['ConditionExpression'].replace('#state IN (:s0, :s1)','#state IN (:s0, :s1, :s2)');op['ExpressionAttributeValues'][':s2']=S('degraded')
 if b.name=='origin-guard':
  # A prepare releases the lease while its OD boots (ReleaseBoot to ReacquireReadiness). The OD is running by then and, when the
  # address was parked on it, already the holder, so a tick would ask the booting host for a recovery proof (12-07: SSM
  # InvalidInstanceId) or, past that choice, recover it on an older proof (RecoverObserved). In failover-prep the OD holder is
  # recovered only once a proof of this start exists (readyAt at or after odStartedAt) or no write can come from the prepare or
  # its children any more (the orphan window); until then the tick ends with no lease and no write.
  od="'${od_instance_id}'"
  attested=f"$exists($tickReady.readyAt.N) and $tickReady.instanceId.S={od} and $number($tickReady.readyAt.N)>=$number($tickDay.odStartedAt.N)"
  hold=f"$mode.state.S='failover-prep' and $holder={od} and $exists($tickDay.odStartedAt.N) and $millis()<$number($tickDay.odStartedAt.N)+{ORPHAN_QUIESCE_MS} and $not({attested})"
  # With no start recorded today nothing ties a proof to a prepare, so the OD holder is not recovered either: the same manual
  # recovery as the other holders (orphan_cleanup), with no write.
  i=next(i for i,c in enumerate(s['Reconcile']['Choices']) if c['Next']=='RecoverNeedsProof')
  s['Reconcile']['Choices'][i:i]=[{'Condition':E(f"$mode.state.S='failover-prep' and $holder={od} and $not($exists($tickDay.odStartedAt.N))"),'Next':'ManualRecoveryRequired'},{'Condition':E(hold),'Next':'PrepareOwnsOd'}]
  b.add('PrepareOwnsOd',{'Type':'Succeed','Comment':'A prepare that has not proved the On-Demand host it started may still write. No lease, no write.','Output':{'outcome':'prepare-owns-od'}})
  # Before the address moves, the holder is the Spot host the prepare is replacing. A tick or an event in that time (12-08:
  # the On-Demand host's pending and running notices) reached RecoverObserved, which offers that holder back as promote-spot
  # and PromotionPolicy refuses it (interruptionAt). While the holder is a Spot of the group marked by its interruption notice
  # or terminate hook, and a start recorded today is inside the orphan window, the run ends with no lease and no write.
  # #204: the same for a holder that failed its refresh twice (HOLDER_HEALTH_FAILED), which a guard-health prepare replaces
  # with no notice: RecoverObserved moved it back to spot-active on the ready# from before the failures, and each such revert
  # counted as a promotion, so a third prepare met the 30-minute limit and stayed in failover-prep with the address on the
  # failing Spot. A prepare with neither (manual) still reaches RecoverObserved.
  leaving=f"$mode.state.S='failover-prep' and $holder!='' and $holder!={od} and $holder in $group.Instances.InstanceId and ($exists($holderRecord.interruptionAt.N) or $exists($holderRecord.terminatingAt.N) or {HOLDER_HEALTH_FAILED}) and $exists($tickDay.odStartedAt.N) and $millis()<$number($tickDay.odStartedAt.N)+{ORPHAN_QUIESCE_MS}"
  i=next(i for i,c in enumerate(s['Reconcile']['Choices']) if c['Next']=='RecoverObserved')
  s['Reconcile']['Choices'].insert(i,{'Condition':E(leaving),'Next':'PrepareOwnsFailover'})
  b.add('PrepareOwnsFailover',{'Type':'Succeed','Comment':'A prepare is replacing a Spot holder that is going away or failed its refresh twice; nothing is recovered to it. No lease, no write.','Output':{'outcome':'prepare-owns-failover'}})
  # #204: Reconcile reads the mode and the day before the lease. A run that read the mode after a prepare's FailoverMode and
  # the day before its RecordStart saw no start, reached RecoverObserved, waited for the prepare's lease (BootstrapBusy) and
  # then moved the mode back to spot-active and stopped the host the prepare had just started; one that read degraded just
  # before the prepare, or the holder before its notice, did the same or marked the prepare degraded. Under the lease the
  # mode and the day are read again and the branch above is taken on them (the holder and its record are the snapshot under
  # the lease): no write, the lease released. Only a promote-spot reads them; the intent is decided first, so every other
  # intent (a prepare's own promote-od child, its #124 SkipStable path) goes on to ReadHolderRecord with no read added. The
  # bound and every other branch stay as they were.
  fresh=leaving.replace("$mode.state.S","$stableMode.state.S").replace("$tickDay.","$stableDay.")
  b.read('ReadStableMode','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'ReadStableDay',{'stableMode':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read('ReadStableDay','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'ConsistentRead':True},'StablePrepareChoice',{'stableDay':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  s['ReadHolderReady']['Next']='StableIntentChoice'
  b.choice('StableIntentChoice',[("$request.intent='promote-spot'",'ReadStableMode')],'ReadHolderRecord')
  b.choice('StablePrepareChoice',[(fresh,'StablePrepareOwns')],'ReadHolderRecord')
  b.add('StablePrepareOwns',{'Type':'Pass','Comment':'A prepare that started after this run read the day is replacing the Spot holder, which is going away or failed its refresh twice; nothing is recovered to it. No write; the lease is released.','Next':'Release'})
 # A failback parent owns the OD from RecordFailback, which stores the parent's writeUntil as failbackUntil: its child moves the
 # address and sets spot-active, then the parent runs the Spot end-to-end smoke and stops the OD (StopOd) or restores to it
 # (RestoreRequest). Until then spot-active with a running OD is not a stray host, and the lease is free between the child's
 # release and the parent's re-acquire. A tick or a supervise in that state ends with no lease and no write; past failbackUntil
 # no write can come from the parent, and the OD is stopped as before.
 owned=lambda day:f"$mode.state.S='spot-active' and $instances[InstanceId='${{od_instance_id}}'][0].State.Name='running' and $exists({day}.failbackUntil.N) and $millis()<$number({day}.failbackUntil.N)"
 if b.name=='origin-guard':
  i=next(i for i,c in enumerate(s['Reconcile']['Choices']) if c['Next']=='BootstrapStop' and "$not($mode.state.S in ['failover-prep','od-active','failback'])" in c['Condition'])
  s['Reconcile']['Choices'].insert(i,{'Condition':E(owned('$tickDay')),'Next':'FailbackOwnsOd'})
 if b.name=='od-standby':
  s['Supervision']['Choices'].insert(0,{'Condition':E(owned('$day')),'Next':'FailbackOwnsOd'})
 if b.name in ['origin-guard','od-standby']:
  b.add('FailbackOwnsOd',{'Type':'Succeed','Comment':'A failback parent may still stop the On-Demand host or restore to it. No lease, no write.','Output':{'outcome':'failback-owns-od'}})
 if b.name=='origin-guard':orphan_cleanup(b)
 if b.name in ['origin-guard','od-standby']:adopt_unheld_od(b)
 if b.name=='origin-guard':promote_unheld_spot(b)
 if b.name=='day-close':close_ownership(b)
 # Failure ownership. The variables exist from Init, so every failure path can read them.
 if b.name=='origin-guard':s['Init']['Assign']['dispatch']='';s['Init']['Assign']['stableSkip']=''
 if b.name=='od-standby':
  s['Init']['Assign']['ownsMode']=False
  for n in ['FailoverMode','PlannedFailoverMode','FailbackMode','AdoptMode']:s[n].setdefault('Assign',{})['ownsMode']=True
 if b.name!='ready-check':
  for n,state in s.items():
   if state['Type']=='Task' and state['Resource'].split(':')[-1].startswith(('describe','get')) and not n.startswith('Orphan') and n not in ['ReadMode','ReadMaintenance','ReadFailureMode','ReadFailureLease'] and b.name!='day-close':
    for catch in state.get('Catch',[]):
     if catch['Next']=='Failed':catch['Next']='Failure'
  for n in LEASE_HELD_GATES.get(b.name,[]):s[n]['Default']='Failure'
 # Events the signals rule delivers that no run acts on end SUCCEEDED with no write, so the failed-execution alert is
 # left to real failures. A holder-loss event in a mode that can prepare, an event the rule cannot deliver, and every
 # other failure keep their path to Failed.
 if b.name=='od-standby':
  # Every delivered event that is not a holder loss (OD state changes, launches, task stops, rebalance, another host's
  # notice), and a holder loss during day-close, whose scale-in terminates the holder by design. Only these reach
  # EventIgnored; the prepare conditions above are unchanged.
  ignored="$request.trigger='event' and ("+DELIVERED_EVENT+") and ($not("+HOLDER_LOSS_EVENT+") or $mode.state.S='day-close')"
  s['PrepareGate']['Choices'].append({'Condition':E(ignored),'Next':'EventIgnored'})
  b.add('EventIgnored',{'Type':'Succeed','Comment':'A delivered event od-standby does not act on. No lease, no write.','Output':{'outcome':'event-ignored'}})
  # A holder-loss notice starts two prepares: this machine's own event run, and origin-guard's child (guard-signal). Only the
  # first moves the mode to failover-prep; the other is refused at PrepareGate, or after its Bootstrap at FailoverMode
  # (2026-12-08). The second ends SUCCEEDED with no write only while the first can still write: failover-prep under the
  # same arming, with a start recorded today inside the orphan window, for a prepare request (an event only for the holder's
  # loss). Past the window, origin-guard's orphan cleanup takes over. Anything else keeps its path to Failed.
  prepare_request=f"($not($exists($request.action)) or $request.action='prepare') and ($request.trigger!='event' or {HOLDER_LOSS_EVENT})"
  recent_start=lambda d:f"$exists({d}.odStartedAt.N) and $millis()<$number({d}.odStartedAt.N)+{ORPHAN_QUIESCE_MS}"
  peer=lambda m,d:(f"{prepare_request} and {m}.state.S='failover-prep' and {recent_start(d)}"
                   +('' if m=='$mode' else f" and {m}.enabled.BOOL=true and {m}.scope.S=$mode.scope.S and {m}.approvalRef.S=$mode.approvalRef.S and ($mode.scope.S='production' or {m}.armedUntil.S=$mode.armedUntil.S)"))
  s['PrepareGate']['Choices'].append({'Condition':E(peer('$mode','$day')),'Next':'PrepareOwnedByPeer'})
  # 2026-12-22 16:05 (#214): the mode is the run's first read and the day one of its last. The duplicate read spot-active, the
  # other prepare moved the mode and recorded the third start of the day, and the duplicate then read starts=3: no choice
  # above fits, and it ended Failed. A start recorded inside the orphan window with a mode read before a prepare is the one
  # refusal that reads the mode again, to tell that order from a spent day. No lease, no write, and no prepare starts from
  # it: it ends PrepareOwnedByPeer on the same terms, or Failed as before.
  s['PrepareGate']['Choices'].append({'Condition':E(prepare_request+" and $mode.state.S in ['spot-active','degraded'] and "+recent_start('$day')),'Next':'ReadGateMode'})
  b.read('ReadGateMode','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'GatePeerChoice',{'gateMode':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  s['ReadGateMode']['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Failure'}]
  b.choice('GatePeerChoice',[(peer('$gateMode','$day'),'PrepareOwnedByPeer')],'Failed')
  # After its Bootstrap the run holds the lease: it reads the mode and the day again, and releases before it ends.
  for n in ['FailoverMode','PlannedFailoverMode']:s[n]['Catch']=[{'ErrorEquals':['DynamoDb.TransactionCanceledException'],'Next':'ReadPeerMode'},{'ErrorEquals':['States.ALL'],'Next':'Failure'}]
  b.read('ReadPeerMode','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'ReadPeerDay',{'peerMode':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read('ReadPeerDay','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'ConsistentRead':True},'PeerPrepareChoice',{'peerDay':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  for n in ['ReadPeerMode','ReadPeerDay']:s[n]['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Failure'}]
  b.choice('PeerPrepareChoice',[(peer('$peerMode','$peerDay'),'ReleasePeerPrepare')],'Failure')
  b.release('ReleasePeerPrepare','PrepareOwnedByPeer')
  b.add('PrepareOwnedByPeer',{'Type':'Succeed','Comment':'Another prepare owns this failover and can still write. No write; a lease taken is released.','Output':{'outcome':'prepare-owned-by-peer'}})
  # 2026-12-21 (N1): this run moved the mode to failover-prep on the holder's interruption notice it received itself,
  # while origin-guard's run for the same notice waited for the lease (WaitLease) before RecordSignal. For 21 s an
  # origin-guard tick or event saw failover-prep with no notice on the holder, missed PrepareOwnsFailover and offered the
  # leaving holder back at RecoverObserved; with its ready still valid and no rebalanceAt (refused only by those on
  # 12-21) that run moves the mode to spot-active and stops the prepared OD. On its own holder-loss event this run
  # records the notice first, then moves the mode, so failover-prep is never read without it. A notice already recorded
  # is kept (if_not_exists). A manual prepare is unchanged: guard-signal records its notice before its request,
  # guard-health has none by design. Rebalance never prepares (EventIgnored). Refused like FailoverMode (peer check).
  loss="$path='prepare' and $request.trigger='event' and ("+HOLDER_LOSS_EVENT+")"
  s['PathChoice']['Choices'].append({'Condition':E(loss),'Next':'RecordHolderLoss'})
  b.control('RecordHolderLoss',{'Update':{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $holder"))},'UpdateExpression':'SET #signal = if_not_exists(#signal, :now)','ExpressionAttributeNames':{'#signal':E("$event.source='aws.ec2' ? 'interruptionAt' : 'terminatingAt'")},'ExpressionAttributeValues':{':now':N('$millis()')}}},'FailoverMode',['spot-active','degraded'])
  s['RecordHolderLoss']['Catch']=copy.deepcopy(s['FailoverMode']['Catch'])
 if b.name=='origin-guard':
  # day-close holds the lease from its scale-in to the address parking, so a Spot notice for the hosts it is terminating
  # could only wait at BootstrapBusy and fail. The close owns those hosts; nothing reads their records again. Not in off:
  # a notice during day-open's launch is still recorded for PromotionPolicy.
  signal=next(c for c in s['SignalChoice']['Choices'] if c['Next']=='SetSignal')
  s['SignalChoice']['Choices'].insert(s['SignalChoice']['Choices'].index(signal),{'Condition':E("$mode.state.S='day-close' and ("+signal['Condition'][3:-3]+")"),'Next':'Done'})
  # A release (api-release) stops the API task, whose STOPPED event starts this run, and holds the lease for longer than
  # BootstrapBusy waits. Only a refresh ends quietly: the release checks the same host itself, and the next tick refreshes it
  # again. A Spot notice, a launch or a promotion that could not get the lease still fails and is reported.
  s['BootstrapBusy']['Choices'].append({'Condition':E("$dispatch='refresh'"),'Next':'ReadBusyLease'})
  b.read('ReadBusyLease','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('lock#runtime')},'ConsistentRead':True},'BusyLeaseChoice',{'busyLease':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.choice('BusyLeaseChoice',[("$contains($busyLease.owner.S, ':execution:${name_prefix}-api-release:')",'ReleaseInProgress')],'Failed')
  b.add('ReleaseInProgress',{'Type':'Succeed','Comment':'A release holds the lease and checks this host itself. No lease, no write.','Output':{'outcome':'api-release-in-progress'}})
 # Last, so that no rewrite above changes where these new states fail to.
 lease_handoff(b)

def mode_states(item):
 values=(item.get('ConditionCheck') or item.get('Update'))['ExpressionAttributeValues']
 return [values[k]['S'] for k in sorted(values) if k[:2]==':s' and k[2:].isdigit()]

def lease_handoff(b):
 # A refused re-acquire is tried again only while nothing but the expected hand-off can explain it, read fresh before every
 # wait: the lease is free or held, unexpired, by the child this run started; the approval, scope, arming and mode are still
 # this run's, maintenance is off, and the wait and a write margin fit inside writeUntil. Anything else takes the
 # re-acquire's own failure path at once. Each attempt is the same transaction, so a live lease is never taken from anyone.
 s=b.s
 for reacquire,child in LEASE_HANDOFF.get(b.name,[]):
  failure=s[reacquire]['Catch'][0]['Next']
  assert s[reacquire]['Catch']==[{'ErrorEquals':['States.ALL'],'Next':failure}],reacquire
  assert s[child].get('Assign',{'childArn':E('$states.result.ExecutionArn')})=={'childArn':E('$states.result.ExecutionArn')},child
  s[child]['Assign']={'childArn':E('$states.result.ExecutionArn')}
  s['Init']['Assign']['childArn']=''
  modes=mode_states(s['Fence'+child]['Arguments']['TransactItems'][1])+mode_states(s[reacquire]['Arguments']['TransactItems'][1])
  modes=list(dict.fromkeys(modes))
  waits=reacquire[0].lower()+reacquire[1:]+'LeaseWaits'
  s['Init']['Assign'][waits]=0
  s[reacquire]['Catch']=[{'ErrorEquals':LEASE_HANDOFF_ERRORS,'Next':reacquire+'LeaseRead'},{'ErrorEquals':['States.ALL'],'Next':failure}]
  b.read(reacquire+'LeaseRead','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('lock#runtime')},'ConsistentRead':True},reacquire+'ModeRead',{'leaseNow':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read(reacquire+'ModeRead','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},reacquire+'MaintenanceRead',{'modeNow':E('$exists($states.result.Item) ? $states.result.Item : {}')})
  b.read(reacquire+'MaintenanceRead','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('maintenance')},'ConsistentRead':True},reacquire+'LeaseWaitChoice',{'maintenanceNow':E('$exists($states.result.Item.pk.S)')})
  for n in ['LeaseRead','ModeRead','MaintenanceRead']:s[reacquire+n]['Catch']=[{'ErrorEquals':['States.ALL'],'Next':failure}]
  wait_ms=LEASE_HANDOFF_WAIT_SECONDS*1000
  lease=f"($not($exists($leaseNow.pk.S)) or ($childArn!='' and $leaseNow.owner.S=$childArn and $number($leaseNow.expiresAt.N)>$millis()))"
  mode=(f"$modeNow.enabled.BOOL=true and $modeNow.scope.S=$mode.scope.S and $modeNow.approvalRef.S=$mode.approvalRef.S and $modeNow.state.S in {json.dumps(modes,separators=(',',':'))}"
        f" and ($mode.scope.S='production' or ($modeNow.armedUntil.S=$mode.armedUntil.S and $toMillis($modeNow.armedUntil.S)>$millis()+{wait_ms}))")
  if b.name=='day-close':mode+=" and $modeNow.closeOwner.S=$states.context.Execution.Id"
  bound=f"${waits}<{LEASE_HANDOFF_WAITS} and $redrive=0 and $millis()+{wait_ms}+${{write_margin_ms}}<$writeUntil"
  b.choice(reacquire+'LeaseWaitChoice',[(f"{bound} and $maintenanceNow=false and {lease} and {mode}",reacquire+'LeaseWaitCount')],failure)
  b.add(reacquire+'LeaseWaitCount',{'Type':'Pass','Assign':{waits:E(f'${waits}+1')},'Next':reacquire+'LeaseWait'})
  b.wait(reacquire+'LeaseWait',LEASE_HANDOFF_WAIT_SECONDS,reacquire)

def close_ownership(b):
 # A close owns the mode from the moment its CloseMode commits, and only then: it holds no lease and no transition before that.
 s=b.s
 s['Init']['Assign']['ownsClose']=False
 s['CloseMode']['Assign']={'ownsClose':True}
 s['CloseMode']['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'ReadCloseOutcome'}]
 b.read('ReadCloseOutcome','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'CloseOutcome',{'closeRead':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.choice('CloseOutcome',[("$closeRead.state.S='day-close' and $closeRead.closeOwner.S=$states.context.Execution.Id",'CloseConfirmed')],'Failed')
 b.add('CloseConfirmed',{'Type':'Pass','Assign':{'ownsClose':True},'Next':'BootstrapGate'})
 # Both the choice and the transactions accept only day-close: a close never moves a prepare or a failback.
 s['FailureModeChoice']['Default']='Failed'
 s['FailureModeChoice']['Choices'][0]['Next']='ReadFailureLease'
 del s['MarkDegraded'],s['ReacquireFailure']
 b.modewrite('MarkDegraded','degraded','Release',['day-close'])
 s['MarkDegraded']['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Release'}]
 b.reacquire('ReacquireFailure','MarkDegraded',['day-close'])
 mine="$failureLease.owner.S=$states.context.Execution.Id and $failureLease.lockToken.S=$token"
 s['FailureLeaseChoice']['Choices']=[{'Condition':E(c),'Next':n} for c,n in [(mine+" and $failedMode.state.S='day-close'",'MarkDegraded'),(mine,'Release'),("($not($exists($failureLease.pk)) or $number($failureLease.expiresAt.N)<$millis()) and $failedMode.state.S='day-close'",'ReacquireFailure')]]
 s['FailureLeaseChoice']['Default']='Failed'
 # Every way a close can stop after it owns the mode goes through that path.
 for n in ['BootstrapBusy','ParkChoice','FinalSnapshotGate']:s[n]['Default']='Failure'
 for n in ['ReacquireClose','ReacquireFinal']:s[n]['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Failure'}]
 # A failed release is reported as such. It may be the fence working: the lease then stays until it expires.
 for n in ['Release','ReleasePark','ReleaseNightWait']:s[n]['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'ReleaseFailed'}]
 b.fail('ReleaseFailed','Runtime.ReleaseFailed','The lease of this close could not be released, for example under maintenance, without arming or past its window. It stays until it expires. See the README.')

def owned_since(day):
 # The later of the day's recorded start and its adoption: either run may write until ORPHAN_QUIESCE_MS after it.
 return f"$max([$number({day}.odStartedAt.N), $exists({day}.adoptedAt.N) ? $number({day}.adoptedAt.N) : 0])"

def adopt_unheld_od(b):
 # See ADOPT_REASON. The On-Demand host qualifies only while the mode is degraded, the address is held by no instance, the
 # host runs with a proof of this boot (readyAt at or after both odStartedAt and its LaunchTime, for the live image and task
 # definition), the database is available, the day has ADOPT_DEADLINE_MARGIN_MS before odDeadline, the prepare window is open
 # and the day has no adoption yet. origin-guard checks this before its stop and asks od-standby; od-standby checks it again
 # from its own snapshot (and standby-hold) and, holding the lease, moves the mode to failover-prep in one transaction that
 # also counts the adoption (adopts < ADOPTS_PER_DAY), binds the observed odStartedAt and the proof, and keeps the deadline
 # margin. It then runs the prepare's own tail: a new OdReadiness, AttestOd, PromoteOd, the end-to-end check. No StartOd,
 # RecordStart or SetDesiredSha: starts, odStartedAt, odDeadline and the desired image are left as they are. Anything short
 # of this keeps the earlier path (origin-guard: the stop; od-standby: no lease and no write).
 s=b.s;od="'${od_instance_id}'"
 eligible=lambda day:(f"$mode.state.S='degraded' and $holder='' and $instances[InstanceId={od}][0].State.Name='running' and $db.DbInstanceStatus='available'"
                      f" and $exists({day}.odStartedAt.N) and $exists({day}.odDeadline.N) and $number({day}.odDeadline.N)-$millis()>={ADOPT_DEADLINE_MARGIN_MS}"
                      f" and ($not($exists({day}.adopts.N)) or $number({day}.adopts.N)<{ADOPTS_PER_DAY}) and "+PREPARE_WINDOW)
 proved=lambda day:(f"$adoptReady.instanceId.S={od} and $exists($adoptReady.readyAt.N) and $number($adoptReady.readyAt.N)>=$number({day}.odStartedAt.N)"
                    f" and $number($adoptReady.readyAt.N)>=$toMillis($instances[InstanceId={od}][0].LaunchTime) and $adoptReady.sha.S=$liveSha and $adoptReady.taskDefinition.S=$tdArn")
 read=lambda nxt:b.read('ReadAdoptReady','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('ready#${od_instance_id}')},'ConsistentRead':True},nxt,{'adoptReady':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 if b.name=='origin-guard':
  # Just before the stop it replaces, so every earlier choice keeps its priority and anything else still reaches that stop.
  i=next(i for i,c in enumerate(s['Reconcile']['Choices']) if c['Next']=='BootstrapStop' and "$not($mode.state.S in ['failover-prep','od-active','failback'])" in c['Condition'])
  s['Reconcile']['Choices'].insert(i,{'Condition':E(eligible('$tickDay')),'Next':'ReadAdoptReady'})
  read('AdoptChoice')
  b.choice('AdoptChoice',[(proved('$tickDay'),'BootstrapAdopt')],'BootstrapStop')
  b.add('BootstrapAdopt',{'Type':'Pass','Assign':{'dispatch':'adopt'},'Next':'BootstrapGate'})
  s['Dispatch']['Choices'].insert(0,{'Condition':E("$dispatch='adopt'"),'Next':'RequestAdopt'})
  b.child('RequestAdopt','${od_standby_arn}',{'action':'supervise','reason':ADOPT_REASON},'Release',['degraded'])
 if b.name=='od-standby':
  # An adoption request goes nowhere else: it can never reach a stop, a failback or a refresh of this supervise.
  s['Supervision']['Choices'].insert(0,{'Condition':E(f"$request.reason='{ADOPT_REASON}'"),'Next':'AdoptGate'})
  b.choice('AdoptGate',[(eligible('$day')+' and $hold=false','ReadAdoptReady')],'AdoptDeclined')
  read('AdoptChoice')
  b.choice('AdoptChoice',[(proved('$day'),'AdoptPath')],'AdoptDeclined')
  b.add('AdoptDeclined',{'Type':'Succeed','Comment':'The On-Demand host no longer qualifies for an adoption; the next tick decides. No lease, no write.','Output':{'outcome':'adopt-declined'}})
  b.add('AdoptPath',{'Type':'Pass','Assign':{'path':'adopt','target':'${od_instance_id}'},'Next':'BootstrapGate'})
  s['PathChoice']['Choices'].insert(0,{'Condition':E("$path='adopt'"),'Next':'AdoptMode'})
  b.control('AdoptMode',{'Update':{'TableName':TABLE,'Key':{'pk':S('mode')},'UpdateExpression':'SET #state = :newState, updatedAt = :updated','ExpressionAttributeValues':{':newState':S('failover-prep'),':updated':N('$millis()')}}},'OdReadiness',['degraded'],True)
  tx=s['AdoptMode']['Arguments']['TransactItems']
  tx.append({'Update':{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'UpdateExpression':'SET adoptedAt = :now ADD adopts :one','ConditionExpression':'(attribute_not_exists(adopts) OR adopts < :max) AND odStartedAt = :observed AND odDeadline >= :minDeadline','ExpressionAttributeValues':{':now':N('$millis()'),':one':{'N':'1'},':max':{'N':str(ADOPTS_PER_DAY)},':observed':N('$number($day.odStartedAt.N)'),':minDeadline':N(f'$millis()+{ADOPT_DEADLINE_MARGIN_MS}')}}})
  tx.append({'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S('ready#${od_instance_id}')},'ConditionExpression':'#id = :od AND readyAt >= :observed AND sha = :sha AND taskDefinition = :td','ExpressionAttributeNames':{'#id':'instanceId'},'ExpressionAttributeValues':{':od':S('${od_instance_id}'),':observed':N('$number($day.odStartedAt.N)'),':sha':S(E('$liveSha')),':td':S(E('$tdArn'))}}})
  # OD_BOOT_DEADLINE bounds the new proof from the adoption, as StartOd does from the start.
  s['AdoptMode']['Assign']={'odBootAt':E('$millis()'),'polls':0,'attempts':0,'odReadinessRechecks':0,'odReadinessLeaseRetries':0}

def promote_unheld_spot(b):
 # #141. With the address held by no instance, Reconcile asked for a prepare even when the group had a healthy Spot that
 # could serve: its own promotion (ec-portfolio-spot-eip-promotion.service) runs once after InService and is never retried,
 # so when it failed the address stayed unheld until a prepare, a manual promotion or day-close, and with the day's starts
 # spent (PrepareGate) until day-close. Now, just before that prepare, in the prepare window, the one InService and Healthy
 # Spot of the group, running with the Spot profile, is promoted instead when PromotionPolicy accepts it: its attestation
 # for the live image and task definition, no interruption, terminating or recent rebalance record, a launch at least 60 s
 # ago, and the promotion limits (2 in 30 minutes, 6 a day). The policy is evaluated on the same reads before the lease, so
 # a Spot it refuses keeps the prepare; the promotion then takes the existing path (PromotionPolicy, Bootstrap, the stable
 # snapshot, StablePromotionPolicy, FenceAssociate with the attestation, the instance record and the promotion count).
 # Starts are not used. Holding the lease, if the address has meanwhile been taken by another instance (anything but this
 # Spot), the run releases with no move: the Spot host's own promotion only ever takes it for itself, and then no second
 # association is made (AssociationNeeded).
 s=b.s
 # An interruption notice for a Spot of the group never reaches Reconcile: SignalChoice records it (interruptionAt), which
 # the policy refuses.
 healthy="$group.Instances[LifecycleState='InService' and HealthStatus='Healthy']"
 first=healthy+"[0].InstanceId"
 spot=f"$instances[InstanceId={first}][0]"
 eligible=(f"$mode.state.S in ['spot-active','degraded'] and $holder='' and $count({healthy})=1 and {spot}.State.Name='running'"
           f" and {spot}.InstanceLifecycle='spot' and {spot}.IamInstanceProfile.Arn='${{spot_instance_profile_arn}}' and "+PREPARE_WINDOW)
 i=next(i for i,c in enumerate(s['Reconcile']['Choices']) if c['Next']=='BootstrapPrepare')
 s['Reconcile']['Choices'].insert(i,{'Condition':E(eligible),'Next':'UnheldSpot'})
 b.add('UnheldSpot',{'Type':'Pass','Assign':{'target':E(first)},'Next':'ReadUnheldReady'})
 b.read('ReadUnheldReady','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'ready#' & $target"))},'ConsistentRead':True},'ReadUnheldRecord',{'ready':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.read('ReadUnheldRecord','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'ConsistentRead':True},'ReadUnheldPromotion',{'instanceRecord':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.read('ReadUnheldPromotion','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('promotion')},'ConsistentRead':True},'UnheldSpotPolicy',{'promotion':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 # The request has no promotion intent yet, so only the Spot terms of the policy can hold; the test keeps the two equal.
 b.choice('UnheldSpotPolicy',[(s['PromotionPolicy']['Choices'][0]['Condition'][3:-3],'RecoverUnheld')],'BootstrapPrepare')
 b.add('RecoverUnheld',{'Type':'Pass','Assign':{'request':E("$merge([$request, {'intent':'promote-spot','target':$target,'recovery':'unheld-spot'}])"),'dispatch':'associate'},'Next':'PromotionPolicy'})
 # After the promote-od recovery (AbortOdMode), which needs another intent, and before the policy.
 s['StablePromotionPolicy']['Choices'].insert(1,{'Condition':E("$request.recovery='unheld-spot' and $not($holder in ['', $target])"),'Next':'Release'})

def orphan_cleanup(b):
 # A prepare that ended without Failure leaves failover-prep, and Reconcile has no branch for it. See "Orphaned failover-prep"
 # in the README. Evidence is what the run can no longer do, because no runtime role can read an execution's status.
 s=b.s;od="'${od_instance_id}'"
 passed=lambda day:f"$holder!={od} and $exists({day}.odStartedAt.N) and $millis()>="+owned_since(day)+f"+{ORPHAN_QUIESCE_MS}"
 s['Reconcile']['Choices'].insert(0,{'Condition':E("$mode.state.S='failover-prep' and "+passed('$tickDay')),'Next':'BootstrapOrphan'})
 s['Reconcile']['Choices'].append({'Condition':E(f"$mode.state.S='failover-prep' and $holder!={od} and $not($exists($tickDay.odStartedAt.N))"),'Next':'ManualRecoveryRequired'})
 b.fail('ManualRecoveryRequired','Runtime.ManualRecovery','failover-prep with no recorded start today. Nothing proves the prepare has ended, or that a proof of the On-Demand host is from this prepare, so no write was made. See the README.')
 b.add('BootstrapOrphan',{'Type':'Pass','Assign':{'dispatch':'orphan'},'Next':'BootstrapGate'})
 s['Dispatch']['Choices'].insert(0,{'Condition':E("$dispatch='orphan'"),'Next':'OrphanSnapshot'})
 # With the lease held, read again what the decision used. Anything unexpected releases with no write.
 b.snapshot('OrphanSnapshot','OrphanReadDay','Orphan')
 b.read('OrphanReadDay','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'ConsistentRead':True},'OrphanRecheck',{'orphanDay':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.choice('OrphanRecheck',[(passed('$orphanDay'),'OrphanDegraded')],'Release')
 b.modewrite('OrphanDegraded','degraded','Release',['failover-prep'])
 s['OrphanDegraded']['Arguments']['TransactItems'].append({'Update':{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'UpdateExpression':'SET orphanClearedAt=:now','ConditionExpression':'odStartedAt = :observed','ExpressionAttributeValues':{':now':N('$millis()'),':observed':N('$number($orphanDay.odStartedAt.N)')}}})
 for n,state in s.items():
  if n.startswith('Orphan') and state['Type']=='Task':state['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Release'}]
 s['OrphanSnapshotGate']['Default']='Release'

def day_open():
 b=Build('day-open');b.snapshot('Begin','NightGate')
 b.choice('NightGate',[("$instances[InstanceId='${od_instance_id}'][0].State.Name = 'stopped' and $odPublic = false and $count($group.Instances)=0 and $group.DesiredCapacity=0 and $holder in ['', '${od_instance_id}'] and $db.DbInstanceStatus in ['available','stopped']",'BootstrapGate')],'Failed')
 b.bootstrap('RdsChoice',['off','degraded'])
 b.choice('RdsChoice',[("$db.DbInstanceStatus='available'",'OpenMode'),("$db.DbInstanceStatus='stopped'",'StartRds')],'Failure')
 b.write('StartRds','rds','startDBInstance',{'DbInstanceIdentifier':'${db_instance_identifier}'},'WaitRds',['off','degraded'])
 b.wait('WaitRds',30,'PollRds');b.read('PollRds','rds','describeDBInstances',{'DbInstanceIdentifier':'${db_instance_identifier}'},'RdsAvailable',{'dbStatus':E('$states.result.DbInstances[0].DbInstanceStatus'),'polls':E('$polls+1')})
 b.choice('RdsAvailable',[("$dbStatus='available'",'OpenMode'),("$dbStatus in "+RDS_START_PENDING+" and $polls<40",'WaitRds')],'Failure')
 b.modewrite('OpenMode','spot-active','SetDesired',['off','degraded'])
 b.write('SetDesired','autoscaling','setDesiredCapacity',{'AutoScalingGroupName':'${asg_name}','DesiredCapacity':1,'HonorCooldown':False},'WaitSpot',['spot-active'])
 b.wait('WaitSpot',20,'ReadSpot');b.read('ReadSpot','autoscaling','describeAutoScalingGroups',{'AutoScalingGroupNames':['${asg_name}']},'SpotChoice',{'group':E('$states.result.AutoScalingGroups[0]'),'polls':E('$polls+1')})
 b.choice('SpotChoice',[("$count($group.Instances[LifecycleState='InService' and HealthStatus='Healthy'])=1",'PickSpot'),("$polls<90 and ($mode.scope.S='rehearsal' or $substring($fromMillis($millis(), '[H01]:[m01]', '+0900'),0,5) < '07:50')",'WaitSpot')],'OpenMissed')
 b.add('PickSpot',{'Type':'Pass','Assign':{'target':E("$group.Instances[LifecycleState='InService' and HealthStatus='Healthy'][0].InstanceId")},'Next':'ReadSpotInstance'})
 b.read('ReadSpotInstance','ec2','describeInstances',{'InstanceIds':[E('$target')]},'SpotIdentity',{'spot':E('$states.result.Reservations[0].Instances[0]')})
 b.choice('SpotIdentity',[("$spot.InstanceId=$target and $spot.State.Name='running' and $spot.InstanceLifecycle='spot' and $spot.IamInstanceProfile.Arn='${spot_instance_profile_arn}'",'SpotSmoke')],'Failure')
 b.local_smoke('SpotSmoke','$target','${spot_smoke_document_name}','AttestSpot');b.attest('AttestSpot','PromoteSpot',spot=True)
 b.child('PromoteSpot','${origin_guard_arn}',{'intent':'promote-spot','target':E('$target')},'ReleasePromotion',['spot-active']);b.release('ReleasePromotion','WaitPromotion')
 b.wait('WaitPromotion',15,'PollPromotion');b.read('PollPromotion','ec2','describeAddresses',{'AllocationIds':['${eip_allocation_id}']},'Promoted',{'newHolder':E(ADDRESS_HOLDER),'attempts':E('$attempts+1')})
 b.choice('Promoted',[("$newHolder=$target",'ReacquireSmoke'),("$attempts<8",'WaitPromotion')],'Failed');b.reacquire('ReacquireSmoke','SpotEndToEnd',['spot-active'])
 b.local_smoke('SpotEndToEnd','$target','${spot_smoke_document_name}','Release',mode='endToEnd')
 b.child('OpenMissed','${od_standby_arn}',{'action':'prepare','reason':'open-missed'},'Failure',['spot-active'])
 return b.finish()

def ready_check():
 b=Build('ready-check');b.snapshot('Begin','ReadReady')
 b.read('ReadReady','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'ready#' & $holder"))},'ConsistentRead':True},'ReadLease',{'ready':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.read('ReadLease','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('lock#runtime')},'ConsistentRead':True},'ReadyChoice',{'lock':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.choice('ReadyChoice',[("$mode.state.S in ['spot-active','od-active'] and $db.DbInstanceStatus='available' and $service.RunningCount=1 and $ready.instanceId.S=$holder and $ready.sha.S=$liveSha and $ready.taskDefinition.S=$tdArn and $number($ready.validUntil.N)>$millis() and ($not($exists($lock.pk)) or $number($lock.expiresAt.N)<$millis()) and (($mode.state.S='spot-active' and $holder in $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId and $instances[InstanceId=$holder][0].State.Name='running' and $instances[InstanceId=$holder][0].InstanceLifecycle='spot' and $instances[InstanceId=$holder][0].IamInstanceProfile.Arn='${spot_instance_profile_arn}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='stopped' and $odPublic=false) or ($mode.state.S='od-active' and $holder='${od_instance_id}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='running'))",'Done')],'Failed')
 # This machine is strictly read-only, including error paths.
 for n in ['Failure','Release','EndChoice']:b.s.pop(n)
 return b.finish()

def origin_guard():
 b=Build('origin-guard');b.snapshot('Begin','IntentChoice')
 b.choice('IntentChoice',[("$not($exists($request.intent)) or $request.intent='reconcile'",'Reconcile'),("$request.intent in ['promote-spot','promote-od','promote-od-early','failback','restore-od','park-od']",'SelectTarget')],'Failed')
 b.choice('Reconcile',[("$holder='${od_instance_id}' and $mode.state.S='od-active'",'BootstrapSupervise'),("$instances[InstanceId='${od_instance_id}'][0].State.Name='running' and $not($mode.state.S in ['failover-prep','od-active','failback'])",'BootstrapStop'),("$holder in $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId and $not($event.\"detail-type\"='EC2 Spot Instance Interruption Warning' and $event.detail.\"instance-id\"=$holder)",'Done'),("$mode.state.S in ['spot-active','degraded'] and ($holder='' or $event.\"detail-type\"='EC2 Spot Instance Interruption Warning' and $event.detail.\"instance-id\"=$holder)",'BootstrapPrepare')],'Done')
 # All child requests also require a lease. Dispatch after a common atomic bootstrap.
 for n,action in [('BootstrapSupervise','supervise'),('BootstrapStop','stop'),('BootstrapPrepare','prepare')]:b.add(n,{'Type':'Pass','Assign':{'dispatch':action},'Next':'BootstrapGate'})
 b.add('SelectTarget',{'Type':'Pass','Assign':{'dispatch':'associate','target':E("$request.intent in ['promote-od','promote-od-early','restore-od','park-od'] ? '${od_instance_id}' : $request.target")},'Next':'TargetPrecheck'})
 b.choice('TargetPrecheck',[("$target='${od_instance_id}' or ($type($target)='string' and $target in $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId and $instances[InstanceId=$target][0].InstanceLifecycle='spot' and $instances[InstanceId=$target][0].IamInstanceProfile.Arn='${spot_instance_profile_arn}' and $instances[InstanceId=$target][0].State.Name='running')",'ReadTargetReady')],'Failed')
 b.read('ReadTargetReady','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'ready#' & $target"))},'ConsistentRead':True},'ReadInstanceRecord',{'ready':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.read('ReadInstanceRecord','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E("'instance#' & $target"))},'ConsistentRead':True},'ReadPromotion',{'instanceRecord':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.read('ReadPromotion','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('promotion')},'ConsistentRead':True},'PromotionPolicy',{'promotion':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 ready="$ready.instanceId.S=$target and $ready.sha.S=$liveSha and $ready.taskDefinition.S=$tdArn and $number($ready.validUntil.N)>$millis()"
 spot="($target!='${od_instance_id}' and $not($exists($instanceRecord.interruptionAt)) and $not($exists($instanceRecord.terminatingAt)) and ($not($exists($instanceRecord.rebalanceAt.N)) or $number($instanceRecord.rebalanceAt.N)<$millis()-1800000) and $millis()-$toMillis($instances[InstanceId=$target][0].LaunchTime)>=60000)"
 early="($request.intent='promote-od-early' and $mode.state.S='failover-prep' and ($holder='' or $instances[InstanceId=$holder][0].State.Name in ['terminated','shutting-down','stopped']) and $target='${od_instance_id}')"
 park="($request.intent='park-od' and $mode.state.S='day-close' and $count($group.Instances)=0 and $group.DesiredCapacity=0 and $instances[InstanceId='${od_instance_id}'][0].State.Name='stopped' and $odPublic=false)"
 limits="($not($exists($promotion.dayMoves.N)) or $promotion.day.S!=$fromMillis($millis(),'[Y0001]-[M01]-[D01]','+0900') or $number($promotion.dayMoves.N)<6) and $count($promotion.times.L[$number(N)>$millis()-1800000])<2"
 b.choice('PromotionPolicy',[(f"({park}) or (({limits}) and (({early}) or (({ready}) and (({spot}) or ($target='${{od_instance_id}}' and $instances[InstanceId=$target][0].State.Name='running' and $mode.state.S in ['failover-prep','failback','degraded','od-active','spot-active'])))))",'BootstrapGate')],'Failed')
 b.bootstrap('Dispatch')
 b.choice('Dispatch',[("$dispatch='supervise'",'Supervise'),("$dispatch='stop'",'StopStray'),("$dispatch='prepare'",'Prepare'),("$target=$holder",'Release')],'WaitStable')
 for n,a in [('Supervise','supervise'),('StopStray','stop'),('Prepare','prepare')]:b.child(n,'${od_standby_arn}',{'action':a,'reason':'guard-signal'},'Release')
 b.wait('WaitStable',15,'ReReadTarget')
 b.read('ReReadTarget','ec2','describeInstances',{'InstanceIds':[E('$target')]},'StableTarget',{'freshTarget':E('$states.result.Reservations[0].Instances[0]')})
 b.choice('StableTarget',[("$freshTarget.InstanceId=$target and (($request.intent in ['park-od','promote-od-early'] and $target='${od_instance_id}' and $freshTarget.State.Name='stopped') or ($freshTarget.State.Name='running' and ($target='${od_instance_id}' or ($freshTarget.InstanceLifecycle='spot' and $freshTarget.IamInstanceProfile.Arn='${spot_instance_profile_arn}'))))",'Associate')],'Failure')
 b.write('Associate','ec2','associateAddress',{'AllocationId':'${eip_allocation_id}','InstanceId':E('$target'),'AllowReassociation':True},'WaitAddress',assign={'attempts':0},catch='AssociateFailure')
 # The first three names are kept as they were: no EC2 error has been observed under them (see STALE_HOLDER_ENI_CAUSE).
 # Ec2.Ec2Exception keeps its Error and Cause, then only the observed stale-interface failure is retried; anything else fails.
 b.s['Associate']['Catch']=[{'ErrorEquals':['Ec2.InvalidNetworkInterfaceID.NotFoundException','Ec2.RequestLimitExceededException','Ec2.ThrottlingException'],'Next':'AssociateFailure'},{'ErrorEquals':['Ec2.Ec2Exception'],'Assign':{'associateError':ERROR_FIELD('Error'),'associateCause':ERROR_FIELD('Cause')},'Next':'ClassifyAssociateError'},{'ErrorEquals':['States.ALL'],'Next':'Failure'}]
 b.choice('ClassifyAssociateError',[(STALE_HOLDER_ENI,'AssociateFailure')],'Failure')
 b.add('AssociateFailure',{'Type':'Pass','Assign':{'attempts':E('$attempts+1')},'Next':'RetryAssociate'})
 b.choice('RetryAssociate',[("$attempts<8",'WaitRetryAssociate')],'Failure');b.wait('WaitRetryAssociate',15,'FenceAssociate')
 m=b.s['FenceAssociate']['Arguments']['TransactItems'][1]['ConditionCheck']
 m['ConditionExpression'] += ' AND ((#state = :close AND :intent = :park) OR (#state = :prep AND :intent = :early) OR (#state = :failback AND :intent = :failbackIntent) OR (#state IN (:active, :prep, :failback, :degraded, :od) AND :intent IN (:spotIntent, :odIntent, :restoreIntent)))'
 m['ExpressionAttributeValues'].update({':close':S('day-close'),':intent':S(E('$request.intent')),':park':S('park-od'),':early':S('promote-od-early'),':failbackIntent':S('failback'),':spotIntent':S('promote-spot'),':odIntent':S('promote-od'),':restoreIntent':S('restore-od'),':active':S('spot-active'),':prep':S('failover-prep'),':failback':S('failback'),':degraded':S('degraded'),':od':S('od-active')})
 # The attestation is checked in the same transaction as the lease, except explicit stopped-OD parking/A1 recovery.
 b.s['FenceAssociate']['Arguments']['TransactItems'].append({'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S(E("'ready#' & $target"))},'ConditionExpression':'(#id = :target AND sha = :sha AND taskDefinition = :td AND validUntil > :now) OR :intent IN (:park, :early)','ExpressionAttributeNames':{'#id':'instanceId'},'ExpressionAttributeValues':{':target':S(E('$target')),':sha':S(E('$liveSha')),':td':S(E('$tdArn')),':now':N('$millis()'),':intent':S(E('$request.intent')),':park':S('park-od'),':early':S('promote-od-early')}}})
 b.wait('WaitAddress',10,'VerifyAddress');b.read('VerifyAddress','ec2','describeAddresses',{'AllocationIds':['${eip_allocation_id}']},'AddressVerified',{'actualHolder':E(ADDRESS_HOLDER),'polls':E('$polls+1')})
 b.choice('AddressVerified',[("$actualHolder=$target",'RecordPromotion'),("$polls<6",'WaitAddress')],'Failure')
 item={'pk':S('promotion'),'holder':S(E('$target')),'target':S(E('$target')),'at':N('$millis()'),'day':S(E("$fromMillis($millis(),'[Y0001]-[M01]-[D01]','+0900')")),'dayMoves':N("($promotion.day.S=$fromMillis($millis(),'[Y0001]-[M01]-[D01]','+0900') and $exists($promotion.dayMoves.N) ? $number($promotion.dayMoves.N) : 0)+1"),'times':{'L':E("$append($exists($promotion.times.L) ? $promotion.times.L[$number(N)>$millis()-1800000] : [], [{'N':$string($millis())}])")},'ttl':N('$floor($millis()/1000)+172800')}
 b.add('RecordPromotion',{'Type':'Pass','Next':'ModeAfterPromotion'})
 b.choice('ModeAfterPromotion',[("$request.intent in ['park-od','promote-od-early']",'RecordParking'),("$target='${od_instance_id}'",'OdActive')],'SpotActive')
 b.control('RecordParking',{'Put':{'TableName':TABLE,'Item':item}},'Release')
 b.modewrite('OdActive','od-active','Release',['failover-prep','failback','degraded','od-active','spot-active']);b.modewrite('SpotActive','spot-active','Release',['spot-active','failback','failover-prep','degraded'])
 for n in ['OdActive','SpotActive']:b.s[n]['Arguments']['TransactItems'].append({'Put':{'TableName':TABLE,'Item':item}})
 return b.finish()

def od_standby():
 b=Build('od-standby');b.snapshot('Begin','ReadDay')
 b.read('ReadDay','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'ConsistentRead':True},'ReadHold',{'day':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.read('ReadHold','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('standby-hold')},'ConsistentRead':True},'ReadCandidateRecord',{'hold':E('$exists($states.result.Item.pk)')})
 # The record of the one healthy Spot, if any, for its readiness grace (#154).
 b.read('ReadCandidateRecord','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S(E(CANDIDATE_KEY))},'ConsistentRead':True},'ActionChoice',{'candidateRecord':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.choice('ActionChoice',[(STOP_INPUT,'BootstrapStop'),("$request.action='supervise'",'Supervision'),(PREPARE_INPUT,'PrepareGate')],'BadInput')
 b.add('BootstrapStop',{'Type':'Pass','Assign':{'path':'stop'},'Next':'BootstrapGate'})
 b.choice('Supervision',[("$instances[InstanceId='${od_instance_id}'][0].State.Name='running' and ($not($mode.state.S in ['failover-prep','od-active','failback']) or $not($exists($day.odDeadline.N)) or $number($day.odDeadline.N)<=$millis())",'BootstrapStop'),("$mode.state.S='od-active' and $holder='${od_instance_id}' and $exists($day.odStartedAt.N) and $millis()-$number($day.odStartedAt.N)>=3600000 and ($not($exists($day.failbacks.N)) or $number($day.failbacks.N)<2) and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:00' and $count($group.Instances[LifecycleState='InService' and HealthStatus='Healthy'])=1 and $hold=false",'SelectFailback')],'Done')
 b.add('SelectFailback',{'Type':'Pass','Assign':{'target':E("$group.Instances[LifecycleState='InService' and HealthStatus='Healthy'][0].InstanceId"),'path':'failback'},'Next':'FailbackIdentityRead'})
 b.read('FailbackIdentityRead','ec2','describeInstances',{'InstanceIds':[E('$target')]},'FailbackIdentity',{'candidate':E('$states.result.Reservations[0].Instances[0]')})
 b.choice('FailbackIdentity',[("$candidate.InstanceId=$target and $candidate.State.Name='running' and $candidate.InstanceLifecycle='spot' and $candidate.IamInstanceProfile.Arn='${spot_instance_profile_arn}' and $millis()-$toMillis($candidate.LaunchTime)>=900000",'BootstrapGate')],'Failed')
 b.choice('PrepareGate',[("$hold=false and $db.DbInstanceStatus='available' and $mode.state.S in ['spot-active','degraded'] and $instances[InstanceId='${od_instance_id}'][0].State.Name='stopped' and ($not($exists($day.starts.N)) or $number($day.starts.N)<3) and "+PREPARE_WINDOW,'PreparePath')],'Failed')
 b.add('PreparePath',{'Type':'Pass','Assign':{'path':'prepare','target':'${od_instance_id}'},'Next':'BootstrapGate'})
 b.bootstrap('PathChoice')
 b.choice('PathChoice',[("$path='stop' and $request.action='supervise'",'StopOd'),("$path='failback'",'FailbackSmoke'),("$path='stop'",'ReadStopMode'),("$path='prepare' and $exists($request.expectedHolder) and $not($request.expectedHolder in ['none','${od_instance_id}'])",'ReadPlannedHolder')],'FailoverMode')
 # #222: a requested stop was decided on a mode read before it, by an origin-guard whose later reads may have taken seconds. The
 # On-Demand host it saw running can be the one a prepare started since. Read the mode again under the lease (every writer of
 # the mode needs it): while a failover or a failback uses the host, an automatic stop ends with no write and an operator's
 # is refused. The supervision's own stop keeps its path: past the deadline it stops the host in od-active on purpose.
 b.read('ReadStopMode','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'StopModeChoice',{'stopMode':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 stoppable='$stopMode.state.S in '+repr([m for m in MODE_STATES if m not in FAILOVER_STATES]).replace(' ','')
 b.choice('StopModeChoice',[(stoppable+' and $not($exists($request.expectedHolder))','StopOd'),(stoppable,'ReadPlannedHolder'),('$stopMode.state.S in '+repr(FAILOVER_STATES).replace(' ','')+' and $not($exists($request.expectedHolder))','Release')],'Failure')
 b.modewrite('FailoverMode','failover-prep','RecordStart',['spot-active','degraded'])
 # P3-c9 (F2): an operator's prepare on a Spot holder. While that Spot has a valid ready#, origin-guard moves the prepare back
 # after it spent a start of the day. The address is read again under the lease (only a run with the lease moves it), then
 # the mode moves in one transaction with the Spot's own ready# present and lapsed; an absent record, another instance's, a
 # validUntil that is missing or no number, and one not yet past all refuse it. Refused: no mode, day, parameter or host
 # write, and the lease is released. After it, F1 keeps a refresh from writing a new one; day-open's proofs still accept every
 # mode, so an operator's prepare is not started while a day-open runs.
 b.read('ReadPlannedHolder','ec2','describeAddresses',{'AllocationIds':['${eip_allocation_id}']},'PlannedHolderChoice',{'plannedHolder':E(ADDRESS_HOLDER)})
 # #220: an operator's stop takes the same second read. The address moved to the On-Demand host, or anywhere else, since the
 # input was checked: refused, no host write and the lease is released.
 b.choice('PlannedHolderChoice',[("$path='prepare' and $plannedHolder=$request.expectedHolder",'PlannedFailoverMode'),("$path='stop' and ($plannedHolder='' ? 'none' : $plannedHolder)=$request.expectedHolder",'StopOd')],'Failure')
 b.modewrite('PlannedFailoverMode','failover-prep','RecordStart',['spot-active','degraded'])
 b.s['PlannedFailoverMode']['Arguments']['TransactItems'].append({'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S(E("'ready#' & $request.expectedHolder"))},'ConditionExpression':'instanceId = :expected AND validUntil < :now','ExpressionAttributeValues':{':expected':S(E('$request.expectedHolder')),':now':N('$millis()')}}})
 b.control('RecordStart',{'Update':{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'UpdateExpression':'SET odStartedAt=:started, odDeadline=:deadline, #ttl=:ttl ADD starts :one','ConditionExpression':'attribute_not_exists(starts) OR starts < :max','ExpressionAttributeNames':{'#ttl':'ttl'},'ExpressionAttributeValues':{':started':N('$millis()'),':deadline':N("$min([$millis()+54000000,$toMillis($fromMillis($millis(),'[Y0001]-[M01]-[D01]','+0900') & 'T22:00:00+09:00')])"),':ttl':N('$floor($millis()/1000)+172800'),':one':{'N':'1'},':max':{'N':'3'}}}},'SetDesiredSha',['failover-prep'],True)
 b.write('SetDesiredSha','ssm','putParameter',{'Name':'${desired_image_parameter}','Value':E('$liveSha'),'Type':'String','Overwrite':True},'EnableOdPublic',['failover-prep'],True)
 b.write('EnableOdPublic','ec2','modifyNetworkInterfaceAttribute',{'NetworkInterfaceId':'${od_eni_id}','AssociatePublicIpAddress':True},'StartOd',['failover-prep'],True,catch='A1Check')
 b.choice('A1Check',[("$holder='' or $instances[InstanceId=$holder][0].State.Name in ['terminated','shutting-down','stopped']",'EarlyParking')],'Failure')
 b.child('EarlyParking','${origin_guard_arn}',{'intent':'promote-od-early'},'ReleaseEarly',['failover-prep'])
 b.release('ReleaseEarly','WaitEarly');b.wait('WaitEarly',15,'ReadEarly');b.read('ReadEarly','ec2','describeAddresses',{'AllocationIds':['${eip_allocation_id}']},'EarlyMoved',{'holder':E(ADDRESS_HOLDER),'attempts':E('$attempts+1')})
 b.choice('EarlyMoved',[("$holder='${od_instance_id}'",'ReacquireEarly'),("$attempts<8",'WaitEarly')],'Failed');b.reacquire('ReacquireEarly','StartOd',['failover-prep'])
 b.write('StartOd','ec2','startInstances',{'InstanceIds':['${od_instance_id}']},'ReleaseBoot',['failover-prep'],True)
 b.release('ReleaseBoot','WaitBoot');b.wait('WaitBoot',15,'PollBoot')
 b.read('PollBoot','ec2','describeInstances',{'InstanceIds':['${od_instance_id}']},'BootChoice',{'od':E('$states.result.Reservations[0].Instances[0]'),'polls':E('$polls+1')})
 b.choice('BootChoice',[("$od.InstanceId='${od_instance_id}' and $od.State.Name='running' and ($exists($od.PublicIpAddress) or $holder='${od_instance_id}')",'ReadSsmOnline'),("$polls<20",'WaitBoot')],'Failure')
 b.read('ReadSsmOnline','ssm','describeInstanceInformation',{'Filters':[{'Key':'InstanceIds','Values':['${od_instance_id}']}]},'SsmOnlineChoice',{'ssmOnline':E("$count($states.result.InstanceInformationList[InstanceId='${od_instance_id}' and PingStatus='Online'])=1"),'attempts':E('$attempts+1')})
 b.choice('SsmOnlineChoice',[("$ssmOnline",'ReacquireReadiness'),("$attempts<40",'WaitSsm')],'Failure');b.wait('WaitSsm',15,'ReadSsmOnline');b.reacquire('ReacquireReadiness','OdReadiness',['failover-prep'])
 b.local_smoke('OdReadiness',"'${od_instance_id}'",'${od_readiness_document_name}','AttestOd',modes=['failover-prep']);b.attest('AttestOd','PromoteOd')
 b.child('PromoteOd','${origin_guard_arn}',{'intent':'promote-od'},'ReleasePromoteOd',['failover-prep']);b.release('ReleasePromoteOd','WaitOdPromotion')
 b.s['ReleasePromoteOd']['Assign']={'promoteAt':E('$millis()')}
 b.wait('WaitOdPromotion',15,'ReadOdPromotion');b.read('ReadOdPromotion','ec2','describeAddresses',{'AllocationIds':['${eip_allocation_id}']},'OdPromoted',{'newHolder':E(ADDRESS_HOLDER),'polls':E('$polls+1')})
 b.choice('OdPromoted',[("$newHolder='${od_instance_id}'",'ReacquireE2e')],'ReadRecoveryMode');b.reacquire('ReacquireE2e','OdEndToEnd',['od-active'])
 # The promote-od child may abort by design: origin-guard's StablePromotionPolicy keeps a Spot holder that is healthy again
 # (AbortOdMode: failover-prep -> spot-active, then StopPreparedOd). The parent cannot describe its child (StartExecution
 # only), so it ends SUCCEEDED only when the durable state shows that abort finished: the mode moved to spot-active after
 # PromoteOd under the same arming, the EIP is on a healthy production Spot that the promotion item names, OD is stopped
 # with its public IPv4 off, no lease is held, and the mode reads the same again. Anything else waits inside the same 28
 # polls and then fails as before.
 b.read('ReadRecoveryMode','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'RecoveryModeChoice',{'recoveryMode':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 aborted=("$recoveryMode.state.S='spot-active' and $recoveryMode.enabled.BOOL=true and $recoveryMode.scope.S=$mode.scope.S and $recoveryMode.approvalRef.S=$mode.approvalRef.S"
          " and ($mode.scope.S='production' or $recoveryMode.armedUntil.S=$mode.armedUntil.S) and $exists($recoveryMode.updatedAt.N) and $number($recoveryMode.updatedAt.N)>=$promoteAt")
 b.choice('RecoveryModeChoice',[(aborted,'RecoverySnapshot'),("$polls<28",'WaitOdPromotion')],'Failed')
 b.snapshot('RecoverySnapshot','ReadRecoveryLease','Recovery')
 b.read('ReadRecoveryLease','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('lock#runtime')},'ConsistentRead':True},'ReadRecoveryPromotion',{'recoveryLease':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.read('ReadRecoveryPromotion','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('promotion')},'ConsistentRead':True},'ReadRecoveryModeAgain',{'recoveryPromotion':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 b.read('ReadRecoveryModeAgain','dynamodb','getItem',{'TableName':TABLE,'Key':{'pk':S('mode')},'ConsistentRead':True},'SpotRecoveredChoice',{'recoveryModeNow':E('$exists($states.result.Item) ? $states.result.Item : {}')})
 recovered=("$recoveryModeNow.state.S='spot-active' and $recoveryModeNow.approvalRef.S=$recoveryMode.approvalRef.S and $recoveryModeNow.updatedAt.N=$recoveryMode.updatedAt.N"
  " and $holder!='' and $holder!='${od_instance_id}' and $holder in $group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId"
  " and $instances[InstanceId=$holder][0].State.Name='running' and $instances[InstanceId=$holder][0].InstanceLifecycle='spot' and $instances[InstanceId=$holder][0].IamInstanceProfile.Arn='${spot_instance_profile_arn}'"
  " and $instances[InstanceId='${od_instance_id}'][0].State.Name='stopped' and $odPublic=false"
  " and $recoveryPromotion.holder.S=$holder and $recoveryPromotion.target.S=$holder"
  " and ($not($exists($recoveryLease.pk.S)) or $number($recoveryLease.expiresAt.N)<=$millis())")
 b.choice('SpotRecoveredChoice',[(recovered,'SpotRecovered'),("$polls<28",'WaitOdPromotion')],'Failed')
 b.add('SpotRecovered',{'Type':'Succeed','Comment':'The promote-od child kept the healthy Spot holder (spot-recovered) and the prepared OD is stopped again. No failover took place.','Output':{'outcome':'spot-recovered','holder':E('$holder')}})
 b.local_smoke('OdEndToEnd',"'${od_instance_id}'",'${od_readiness_document_name}','Release',mode='endToEnd')
 b.local_smoke('RefreshOdReadiness',"'${od_instance_id}'",'${od_readiness_document_name}','RefreshOdTarget');b.add('RefreshOdTarget',{'Type':'Pass','Assign':{'failbackTarget':E('$target'),'target':'${od_instance_id}'},'Next':'RefreshOdAttestation'});b.attest('RefreshOdAttestation','RestoreFailbackTarget');b.add('RestoreFailbackTarget',{'Type':'Pass','Assign':{'target':E('$failbackTarget')},'Next':'FailbackSmoke'});b.s['PathChoice']['Choices'][1]['Next']='RefreshOdReadiness'
 b.local_smoke('FailbackSmoke','$target','${spot_smoke_document_name}','AttestFailback');b.attest('AttestFailback','FailbackMode',spot=True)
 b.modewrite('FailbackMode','failback','RecordFailback',['od-active'])
 b.control('RecordFailback',{'Update':{'TableName':TABLE,'Key':{'pk':S(E('$dayKey'))},'UpdateExpression':'SET failbackUntil = :until ADD failbacks :one','ConditionExpression':'attribute_not_exists(failbacks) OR failbacks < :max','ExpressionAttributeValues':{':one':{'N':'1'},':max':{'N':'2'},':until':N('$writeUntil')}}},'DisableOdPublic',['failback'])
 b.write('DisableOdPublic','ec2','modifyNetworkInterfaceAttribute',{'NetworkInterfaceId':'${od_eni_id}','AssociatePublicIpAddress':False},'RequestFailback',['failback'],True)
 b.child('RequestFailback','${origin_guard_arn}',{'intent':'failback','target':E('$target')},'ReleaseFailback',['failback']);b.release('ReleaseFailback','WaitFailback')
 b.wait('WaitFailback',15,'ReadFailbackAddress');b.read('ReadFailbackAddress','ec2','describeAddresses',{'AllocationIds':['${eip_allocation_id}']},'FailbackMoved',{'newHolder':E(ADDRESS_HOLDER),'polls':E('$polls+1')})
 b.choice('FailbackMoved',[("$newHolder=$target",'ReacquireFailback'),("$polls<8",'WaitFailback')],'Failed');b.reacquire('ReacquireFailback','FailbackE2e',['spot-active'])
 b.local_smoke('FailbackE2e','$target','${spot_smoke_document_name}','StopOd',mode='endToEnd');b.s['FailbackE2eChoice']['Default']='RestoreRequest'
 b.child('RestoreRequest','${origin_guard_arn}',{'intent':'restore-od'},'Failure',['spot-active','failback'])
 b.write('StopOd','ec2','stopInstances',{'InstanceIds':['${od_instance_id}'],'Force':False},'WaitStopped')
 b.wait('WaitStopped',15,'ReadStopped');b.read('ReadStopped','ec2','describeInstances',{'InstanceIds':['${od_instance_id}']},'StoppedChoice',{'odState':E('$states.result.Reservations[0].Instances[0].State.Name'),'polls':E('$polls+1')})
 b.choice('StoppedChoice',[("$odState='stopped'",'EnsurePublicOff'),("$polls<40",'WaitStopped')],'Failure')
 b.write('EnsurePublicOff','ec2','modifyNetworkInterfaceAttribute',{'NetworkInterfaceId':'${od_eni_id}','AssociatePublicIpAddress':False},'Release',hold=True)
 return b.finish()

def day_close():
 b=Build('day-close');b.snapshot('Begin','CloseInput')
 b.choice('CloseInput',[("($request.rdsStop='schedule' or ($mode.scope.S='rehearsal' and $request.rdsStop='self')) and $request.parkEip='od'",'CloseMode')],'Failed')
 # Close mode deliberately precedes lease acquisition, fencing out promotions already waiting for the lease.
 check=b.modecheck(MODE_STATES)['ConditionCheck'];up={k:v for k,v in check.items() if k!='ConditionExpression'};up['ConditionExpression']=check['ConditionExpression'];up['UpdateExpression']='SET #state = :close, closeOwner = :me, closeUntil = :writeUntil';up['ExpressionAttributeValues'].update({':close':S('day-close'),':me':S(E('$states.context.Execution.Id'))})
 # The owner is written atomically with the mode, so a lost response can be told from a refused write. A close still inside its window is never taken over.
 up['ConditionExpression'] += ' AND (#state <> :close OR attribute_not_exists(closeUntil) OR closeUntil < :nowMs)'
 b.txn('CloseMode',[{'ConditionCheck':{'TableName':TABLE,'Key':{'pk':S('maintenance')},'ConditionExpression':'attribute_not_exists(pk)'}},{'Update':up}],'BootstrapGate','Failed')
 b.bootstrap('ScaleZero',['day-close'])
 b.write('ScaleZero','autoscaling','setDesiredCapacity',{'AutoScalingGroupName':'${asg_name}','DesiredCapacity':0,'HonorCooldown':False},'StopOd',['day-close'])
 b.write('StopOd','ec2','stopInstances',{'InstanceIds':['${od_instance_id}'],'Force':False},'WaitDrain',['day-close'])
 b.wait('WaitDrain',30,'ReadDrain');b.read('ReadDrain','autoscaling','describeAutoScalingGroups',{'AutoScalingGroupNames':['${asg_name}']},'ReadOdStopped',{'group':E('$states.result.AutoScalingGroups[0]'),'polls':E('$polls+1')})
 b.read('ReadOdStopped','ec2','describeInstances',{'InstanceIds':['${od_instance_id}']},'DrainChoice',{'od':E('$states.result.Reservations[0].Instances[0]')})
 b.choice('DrainChoice',[("$count($group.Instances)=0 and $group.DesiredCapacity=0 and $od.State.Name='stopped'",'PublicOff'),("$polls<150",'WaitDrain')],'Failure')
 b.write('PublicOff','ec2','modifyNetworkInterfaceAttribute',{'NetworkInterfaceId':'${od_eni_id}','AssociatePublicIpAddress':False},'ParkEip',['day-close'],True)
 b.child('ParkEip','${origin_guard_arn}',{'intent':'park-od'},'ReleasePark',['day-close']);b.release('ReleasePark','WaitPark')
 # The park child moves the EIP on its own schedule: between the Spot host and the On-Demand host it can read unassociated.
 # An unassociated read is holder '' and is polled again inside the same 8 attempts; only the On-Demand holder goes on.
 # (REHEARSAL-20261122: a read 15 s after ReleasePark had no InstanceId, the Assign failed and the close went to Failure
 # while the park child succeeded about a minute later.)
 b.wait('WaitPark',15,'ReadPark');b.read('ReadPark','ec2','describeAddresses',{'AllocationIds':['${eip_allocation_id}']},'ParkChoice',{'actualHolder':E(ADDRESS_HOLDER),'attempts':E('$attempts+1')})
 b.choice('ParkChoice',[("$actualHolder='${od_instance_id}'",'ReacquireClose'),("$attempts<8",'WaitPark')],'Failed');b.reacquire('ReacquireClose','RdsStopChoice',['day-close'])
 b.choice('RdsStopChoice',[("$request.rdsStop='self'",'ReadRdsBeforeStop')],'ReleaseNightWait')
 b.read('ReadRdsBeforeStop','rds','describeDBInstances',{'DbInstanceIdentifier':'${db_instance_identifier}'},'RdsNeedsStop',{'dbStatus':E('$states.result.DbInstances[0].DbInstanceStatus')})
 b.choice('RdsNeedsStop',[("$dbStatus='available'",'StopRds'),("$dbStatus in ['stopping','stopped']",'ReleaseNightWait')],'Failure')
 b.write('StopRds','rds','stopDBInstance',{'DbInstanceIdentifier':'${db_instance_identifier}'},'ReleaseNightWait',['day-close'])
 b.release('ReleaseNightWait','NightWait')
 b.add('NightWait',{'Type':'Wait','Seconds':30,'Next':'ReadNightRds'})
 b.read('ReadNightRds','rds','describeDBInstances',{'DbInstanceIdentifier':'${db_instance_identifier}'},'NightRdsChoice',{'dbStatus':E('$states.result.DbInstances[0].DbInstanceStatus'),'polls':E('$polls+1')})
 b.choice('NightRdsChoice',[("$dbStatus in ['stopping','stopped']",'ReacquireFinal'),("$polls<180 and ($mode.scope.S='rehearsal' or $fromMillis($millis(),'[H01]:[m01]','+0900')<'22:45')",'NightWait')],'Failed')
 b.reacquire('ReacquireFinal','FinalRead',['day-close']);b.snapshot('FinalRead','FinalInvariant','Final')
 b.choice('FinalInvariant',[("$count($group.Instances)=0 and $group.DesiredCapacity=0 and $holder='${od_instance_id}' and $instances[InstanceId='${od_instance_id}'][0].State.Name='stopped' and $odPublic=false and $db.DbInstanceStatus in ['stopping','stopped']",'OffMode')],'Failure')
 b.modewrite('OffMode','off','Release',['day-close'])
 return b.finish()

# --- api-release: one API image, from the approved CI job to the serving Spot host -------------------------------------------
# Weekdays, long after day-open and ready-check, and early enough to end before day-close (22:00).
RELEASE_FROM,RELEASE_UNTIL='08:05','21:30'
RELEASE_POLL_SECONDS=10
# From UpdateService. The slowest start measured is about 136 s (a new image pulled, t3a.medium).
RELEASE_HEALTH_MS=240000
RELEASE_SMOKE_SECONDS,RELEASE_SMOKE_POLLS=5,10
RELEASE_FAILED_TASKS=2
# A migration is applied only while the database can be restored to a moment this recent.
RELEASE_BACKUP_AGE_MS=900000
# What describeTaskDefinition adds to a registered task definition. Everything else is a setting: it is carried over as it is,
# so a new one in the template can never be lost here (an invalid one is refused by RegisterTaskDefinition, before any change).
TASK_DEFINITION_READ_ONLY=['TaskDefinitionArn','Family','Revision','Status','RequiresAttributes','Compatibilities','RegisteredAt','DeregisteredAt','RegisteredBy','DeleteRequestedAt']
TEMPLATE_SETTINGS="$sift($t, function($v,$k){$not($k in "+json.dumps(TASK_DEFINITION_READ_ONLY,separators=(',',':'))+")})"
# The settings of a task definition in one comparable string: everything but the image of the API, which is what a release
# sets by itself. The order of the variables does not matter.
SETTINGS_OF=lambda x:("($t:="+x+"; $string($merge(["+TEMPLATE_SETTINGS+", {'ContainerDefinitions':[$t.ContainerDefinitions.$merge([$, {'Image':Name='api' ? '' : Image,'Environment':[Environment^(Name)],'Secrets':[Secrets^(Name)]}])]}])))")

def api_release():
 b=Build('api-release',legacy=False);s=b.s
 spot=['spot-active']
 # The result is one name for the CI job: the output of a run that SUCCEEDED, the error of one that FAILED (and is mailed).
 # Nothing was changed by a run that ends NOT_NOW, BASE_CHANGED, SETTINGS_PENDING, NO_BACKUP or NO_IMAGE.
 def result(n,name,reason,nxt='Release'):b.add(n,{'Type':'Pass','Assign':{'outcome':'ok','result':name,'reason':reason},'Next':nxt})
 s['NotArmed']={'Type':'Succeed','Comment':'Not armed, or under maintenance; no write occurred.','Output':{'result':'NOT_NOW','reason':'not-armed'}}
 s['Init']['Assign'].update({'result':'','reason':'','previousSha':'','previousTd':'','deadline':0,'restorableAt':''})
 s['ValidateInput']['Choices'][0]['Condition']=E(s['ValidateInput']['Choices'][0]['Condition'][3:-3]+" and $request.trigger='manual' and $count($keys($request))=5"
  " and $type($request.imageSha)='string' and $contains($request.imageSha, /^[0-9a-f]{40}$/) and $type($request.expectedCurrentSha)='string' and $contains($request.expectedCurrentSha, /^[0-9a-f]{40}$/) and $type($request.migration)='boolean'")
 jst="$fromMillis($millis(),'[H01]:[m01]','+0900')"
 b.choice('Begin',[(f"$mode.scope.S='production' and $mode.state.S='spot-active' and $number($fromMillis($millis(),'[F1]','+0900'))<=5 and {jst}>='{RELEASE_FROM}' and {jst}<'{RELEASE_UNTIL}'",'BootstrapGate')],'NotServing')
 result('NotServing','NOT_NOW','not-serving','Done')
 b.bootstrap('ReleaseSnapshot',spot)
 # A refused transaction is a busy lease (or a mode that just moved): waited for, then NOT_NOW. Any other error is a failure.
 s['Bootstrap']['Catch']=[{'ErrorEquals':['DynamoDb.TransactionCanceledException'],'Next':'BootstrapBusy'},{'ErrorEquals':['States.ALL'],'Next':'Failed'}]
 s['BootstrapBusy']['Default']='LeaseBusy'
 result('LeaseBusy','NOT_NOW','lease-busy','Done')
 # Everything is read under the lease, so no other workflow can move it.
 b.snapshot('ReleaseSnapshot','ServingGate')
 s['ReadTaskDefinition']['Assign']['live']=E('$states.result.TaskDefinition')
 healthy="$group.Instances[LifecycleState='InService' and HealthStatus='Healthy'].InstanceId"
 b.choice('ServingGate',[("$count($group.Instances)=1 and $holder in "+healthy+" and $instances[InstanceId=$holder][0].State.Name='running' and $instances[InstanceId=$holder][0].IamInstanceProfile.Arn='${spot_instance_profile_arn}'"
  " and $not($exists($holderRecord.interruptionAt)) and $not($exists($holderRecord.terminatingAt)) and $instances[InstanceId='${od_instance_id}'][0].State.Name='stopped' and $db.DbInstanceStatus='available'"
  " and $service.DesiredCount=1 and $service.RunningCount=1 and $service.PendingCount=0 and $count($service.Deployments)=1",'ReadTemplate')],'NotServingNow')
 result('NotServingNow','NOT_NOW','not-serving')
 # The release is the Terraform template with the image alone set. The template's own image does not exist.
 b.read('ReadTemplate','ecs','describeTaskDefinition',{'TaskDefinition':'${template_family}'},'TemplateGate',{'template':E('$states.result.TaskDefinition')})
 b.choice('TemplateGate',[("$template.Family='${template_family}' and $template.Status='ACTIVE' and $template.ContainerDefinitions[Name='api'][0].Image='${expected_image_repository}:${template_image_tag}'",'BuildRelease')],'Failure')
 b.add('BuildRelease',{'Type':'Pass','Assign':{'target':E('$holder'),'previousSha':E('$liveSha'),'previousTd':E('$tdArn'),'sameSettings':E(SETTINGS_OF('$template')+'='+SETTINGS_OF('$live')),
  'release':E("($t:=$template; $image:='${expected_image_repository}:' & $request.imageSha; $merge(["+TEMPLATE_SETTINGS+", {'Family':'${service_family}','ContainerDefinitions':[$t.ContainerDefinitions.($.Name='api' ? $merge([$, {'Image':$image}]) : $)]}]))")},'Next':'ReleaseChoice'})
 # One release changes the image or the settings, never both: settings that Terraform changed and nobody released yet would
 # otherwise go live with the next image. They are released first, with the image in service.
 b.choice('ReleaseChoice',[('$sameSettings and $request.imageSha=$liveSha','AlreadyLive'),('$liveSha!=$request.expectedCurrentSha','BaseChanged'),
  ('$sameSettings or $request.imageSha=$liveSha','ReadImages')],'SettingsPending')
 result('BaseChanged','BASE_CHANGED','base-changed')
 result('SettingsPending','SETTINGS_PENDING','settings-not-released')
 # Both images: the one to run, and the one to go back to (the repository keeps a limited number).
 b.read('ReadImages','ecr','describeImages',{'RepositoryName':'${image_repository_name}','ImageIds':E("[$distinct([$request.imageSha, $liveSha]).{'ImageTag':$}]")},'BackupGate')
 s['ReadImages']['Retry'].insert(0,{'ErrorEquals':['Ecr.ImageNotFoundException'],'IntervalSeconds':1,'MaxAttempts':0})
 s['ReadImages']['Catch']=[{'ErrorEquals':['Ecr.ImageNotFoundException'],'Next':'NoImage'},{'ErrorEquals':['States.ALL'],'Next':'Failure'}]
 result('NoImage','NO_IMAGE','image-missing')
 b.choice('BackupGate',[('$request.migration=false','Register'),(f"$db.BackupRetentionPeriod>=1 and $millis()-$toMillis($db.LatestRestorableTime)<={RELEASE_BACKUP_AGE_MS}",'RecordBackup')],'NoBackup')
 b.add('RecordBackup',{'Type':'Pass','Assign':{'restorableAt':E('$db.LatestRestorableTime')},'Next':'Register'})
 result('NoBackup','NO_BACKUP','no-recent-restore-point')
 # A revision that is registered and never used changes nothing.
 b.write('Register','ecs','registerTaskDefinition',E('$release'),'Deploy',spot,assign={'tdArn':E('$states.result.TaskDefinition.TaskDefinitionArn'),'liveSha':E('$request.imageSha')})
 update=lambda td:{'Cluster':'${ecs_cluster_arn}','Service':'${ecs_service_name}','TaskDefinition':E(td)}
 deadline={'deadline':E(f'$millis()+{RELEASE_HEALTH_MS}')}
 b.write('Deploy','ecs','updateService',update('$tdArn'),'ReleaseWait',spot,assign=deadline,catch='Rollback')
 # The service at one task definition, until the host passes the end-to-end smoke. The previous task always stops first, so
 # the site answers with errors from here to that smoke. A Spot host that is going away ends the watch at once: the lease is
 # what the waiting od-standby needs for the failover.
 def watch(prefix,passed,failed,lost):
  b.wait(prefix+'Wait',RELEASE_POLL_SECONDS,prefix+'ReadGroup')
  b.read(prefix+'ReadGroup','autoscaling','describeAutoScalingGroups',{'AutoScalingGroupNames':['${asg_name}']},prefix+'ReadService',{'group':E('$states.result.AutoScalingGroups[0]')})
  b.read(prefix+'ReadService','ecs','describeServices',{'Cluster':'${ecs_cluster_arn}','Services':['${ecs_service_name}']},prefix+'State',{'service':E('$states.result.Services[0]')})
  primary="$service.Deployments[Status='PRIMARY'][0]"
  b.choice(prefix+'State',[("$service.DesiredCount=0 or $not($target in "+healthy+")",lost),
   (f"$millis()>=$deadline or ({primary}.TaskDefinition=$tdArn and {primary}.FailedTasks>={RELEASE_FAILED_TASKS})",failed),
   (primary+'.RunningCount=1',prefix+'Smoke')],prefix+'Wait')
  b.local_smoke(prefix+'Smoke','$target','${spot_smoke_document_name}',passed,'endToEnd',spot)
  s[prefix+'SmokeWait']['Seconds']=RELEASE_SMOKE_SECONDS
  s[prefix+'SmokeChoice']['Choices'][1]['Condition']=E(f"$commandStatus in ['Pending','InProgress','Delayed'] and $polls<{RELEASE_SMOKE_POLLS}")
  s[prefix+'SmokeChoice']['Default']=prefix+'Wait'
  for n in ['ReadGroup','ReadService','Smoke','SmokeRead']:s[prefix+n]['Catch']=[{'ErrorEquals':['States.ALL'],'Next':failed}]
  s['Fence'+prefix+'Smoke']['Catch']=[{'ErrorEquals':['States.ALL'],'Next':failed}]
 watch('Release','Released','Rollback','LeaveForFailover')
 result('Released','RELEASED','','AttestRelease')
 b.attest('AttestRelease','ReadDesired',spot,spot=True)
 # The previous revision again, never the previous settings with another image. The database is not rolled back.
 b.write('Rollback','ecs','updateService',update('$previousTd'),'RollbackWait',spot,assign={**deadline,'tdArn':E('$previousTd'),'liveSha':E('$previousSha')},catch='RollbackFailed')
 watch('Rollback','RolledBack','RollbackFailed','RolledBackSpotLost')
 result('RolledBack','ROLLED_BACK','not-healthy','AttestRollback')
 b.attest('AttestRollback','Release',spot,spot=True)
 s['AttestRollback']['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Release'}]
 b.write('LeaveForFailover','ecs','updateService',update('$previousTd'),'RolledBackSpotLost',spot,catch='RollbackFailed')
 result('RolledBackSpotLost','ROLLED_BACK','spot-lost')
 result('RollbackFailed','ROLLBACK_FAILED','previous-not-healthy')
 # Going back is the one write that is tried again: it sets the same revision, so a repeat changes nothing more.
 for n in ['Rollback','LeaveForFailover']:
  s[n]['Retry']=copy.deepcopy(READ_RETRY);s['Fence'+n]['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'RollbackFailed'}]
 # The same image and settings already serve: a run that ended between the update and its record, or a repeat. Checked, then recorded.
 result('AlreadyLive','ALREADY_LIVE','','LiveSmoke')
 b.local_smoke('LiveSmoke','$target','${spot_smoke_document_name}','AttestRelease','endToEnd',spot)
 b.read('ReadDesired','ssm','getParameter',{'Name':'${desired_image_parameter}'},'DesiredChoice',{'desired':E('$states.result.Parameter.Value')})
 b.choice('DesiredChoice',[('$desired=$liveSha','Release')],'SetDesired')
 b.write('SetDesired','ssm','putParameter',{'Name':'${desired_image_parameter}','Value':E('$liveSha'),'Type':'String','Overwrite':True},'Release',spot)
 for state in s.values():
  if state['Type']=='Task' and state['Resource'].split(':')[-1].startswith(('describe','get')):
   for catch in state['Catch']:
    if catch['Next']=='Failed':catch['Next']='Failure'
 for n in ['ReadMode','ReadMaintenance']:s[n]['Catch']=[{'ErrorEquals':['States.ALL'],'Next':'Failed'}]
 s['SnapshotGate']['Default']='Failure'
 s['Failure']['Assign']={'outcome':'failed','result':'','reason':'failed'}
 b.s['EndChoice']['Choices']=[{'Condition':E(c),'Next':n} for c,n in [("$result='ROLLED_BACK'",'RolledBackEnd'),("$result='ROLLBACK_FAILED'",'RollbackFailedEnd'),("$outcome='ok' and $result!=''",'Done')]]
 s['Done']['Output']={k:E('$'+k) for k in ['result','reason','previousSha','restorableAt']}
 s['Done']['Output']['imageSha']=E('$request.imageSha')
 b.add('RolledBackEnd',{'Type':'Fail','Error':'ROLLED_BACK','Cause':E("'The new image was taken back and the service has the previous revision again. Reason: ' & $reason")})
 b.add('RollbackFailedEnd',{'Type':'Fail','Error':'ROLLBACK_FAILED','Cause':'The previous revision did not pass its check, or could not be set. origin-guard decides about the On-Demand host from its next runs.'})
 return b.finish()

if __name__=='__main__':
 for name,fn in [('day-open',day_open),('ready-check',ready_check),('day-close',day_close),('origin-guard',origin_guard),('od-standby',od_standby),('api-release',api_release)]:
  d=fn();text=json.dumps(d,indent=2,ensure_ascii=False).replace('"__timeout_seconds__"','${timeout_seconds}')+'\n';(D/(name+'.asl.json')).write_text(text)
  print(name,len(d['States']),'states')
