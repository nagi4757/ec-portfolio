#!/usr/bin/env python3
"""The saved plan of one PAY.JP stage step on the Demo (payjp.tf), judged before its apply.

    terraform show -json <saved plan> > plan.json
    aws ecs describe-services ... --query 'services[0].taskDefinition'      # the revision the API service runs
    aws ecs describe-task-definition --task-definition <that revision> > revision.json
    python3 -I -B payjp-plan-gate.py plan.json revision.json [<SHA>@<version>]

The last argument is the desired image parameter as read from AWS right before the plan, as for mode p3c1 of
cold-standby-plan-gate.py. It is needed only when the plan shows that one of the two image parameters moved.

Offline and pure: no AWS, no Terraform, no provider. PASS prints a JSON summary and exits 0; anything else
prints "REFUSED: <code>" and exits 1. A refusal is a stop, never a reason to edit the plan or this gate.

A step changes no API that runs. Terraform changes the task template; api-release registers a revision of it and puts
that one on the service, and the On-Demand standby starts with the settings of the revision the service runs. So
after an apply both hosts keep the payment provider they have, a failover included, until the release.

What a plan must be:
  - complete and not errored, with payjp_demo_stage among its variables;
  - one step of off -> parameters -> on, or back, or the same stage: the prior state must be exactly one
    stage (the two secrets, and the template's payment settings), and the plan may not jump from off to on or
    back in one apply;
  - made while the service runs the payment settings of the template, so the step before is released. The one exception
    undoes a step that is not released: the service still runs what the plan goes back to. So the secrets and
    their grants are never deleted while a task or a standby may still need them;
  - the two secrets created, kept or deleted exactly as the two stages say, each with its reviewed name, type
    and key, and write-only (no value in the plan);
  - or a new value of the secret key, the webhook token or both at the same stage: value_wo_version up by
    exactly 1, and no other change in the plan;
  - the two role policies changed only in the one statement each extends, by exactly the two ARNs, in order, after the
    ARNs they already name;
  - the API origin request policy changed only by the webhook token header;
  - the task template replaced only for the APP_PAYMENT_ environment and the two PAY.JP secrets, and configured to wait
    for the grants of both hosts, so an apply that stops half-way leaves no template a host cannot run. The service, the
    measurement task and its service stay as they are;
  - on entered only while the On-Demand host may read the revision of the service, where the standby's payment settings come from;
  - nothing else changed, moved or imported, and no drift but the two capacities the runtime owns (#161), between
    0 and 1, the revision a release put on the service (released_service), and what SHARED_DRIFT names, by the rules of
    cold-standby-plan-gate.py: the next occurrence of the Spot
    and the measurement backstop, the origin address's association, the standby's state and public address, the
    database's status and latest restorable time, the two image parameters a release moves, the ETag CloudFront gives the
    distribution when the origin request policy it uses changes (the step before does that), and
    the copy two roles keep of their policies, moved by the previous step (payjp_role_rules there);
  - no PAY.JP secret key anywhere in the plan.
The provider shapes are those of AWS provider 6.62 and Terraform 1.16 (README, "PAY.JP test mode"); the
fixtures of payjp-plan-gate.test.py are synthetic, so the first real plan of each step is checked here
offline before anything is applied.
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
# The gate of every other Demo plan. What may move between two plans is judged by its allow-list and its functions,
# so the two gates cannot disagree on it.
spec = importlib.util.spec_from_file_location("cold_standby_plan_gate", Path(__file__).resolve().parent / "cold-standby-plan-gate.py")
COLD = importlib.util.module_from_spec(spec)
spec.loader.exec_module(COLD)
Rejected, check = COLD.Rejected, COLD.check

# What each stage has, and what a step leaves in the two roles' copies of their policies: shared with the modes of that
# gate that may run right after a step.
STAGES, PARAMETERS = COLD.PAYJP_STAGES, COLD.PAYJP_PARAMETERS
POLICIES, ROLES = COLD.PAYJP_POLICIES, COLD.PAYJP_ROLES
as_list, statements, stage_of, stage_resources = COLD.payjp_list, COLD.payjp_statements, COLD.payjp_stage, COLD.payjp_resources
ORIGIN_POLICY = "aws_cloudfront_origin_request_policy.api"
WEBHOOK_HEADER = "X-Payjp-Webhook-Token"
TASK = COLD.RELEASE_TEMPLATE
SERVICE = COLD.RELEASE_SERVICE
HOST_STATE = "aws_iam_role_policy.ec2_deployment_state"
TASK_SETTINGS = ["family", "network_mode", "requires_compatibilities", "execution_role_arn", "task_role_arn", "cpu", "memory",
                 "volume", "placement_constraints", "tags", "pid_mode", "ipc_mode", "skip_destroy", "track_latest"]
PAYMENT_PREFIX = "APP_PAYMENT_"
SECRET_NAMES = {"APP_PAYMENT_PAYJP_SECRETKEY": "aws_ssm_parameter.payjp_secret_key[0]",
                "APP_PAYMENT_PAYJP_WEBHOOKTOKEN": "aws_ssm_parameter.payjp_webhook_token[0]"}
# The drifts judged by the cold standby gate's rules. Its allow-list names more addresses; those are refused here.
DATABASE = "aws_db_instance.demo"
SHARED_DRIFT = {"aws_cloudfront_distribution.api", "aws_autoscaling_schedule.ecs_spot_backstop", "aws_autoscaling_schedule.ecs_spot_measurement_backstop[0]",
                "aws_eip.ec2_origin", "aws_instance.demo", DATABASE, COLD.COGNITO_POOL, COLD.P3C1_DESIRED, COLD.P3C1_LAST_GOOD}
# The database's engine version stays refused here, also once the cold standby gate accepts a minor upgrade (#213).
DATABASE_DRIFT = {"latest_restorable_time", "status"}
TOUCHED = set(PARAMETERS) | set(POLICIES) | {ORIGIN_POLICY, TASK}
# A key, not its prefix alone: the plan repeats the descriptions of the configuration, which name the prefix.
SECRET_KEY = re.compile(r"sk_(test|live)_[A-Za-z0-9]")
PUBLIC_KEY = re.compile(r"^pk_test_[A-Za-z0-9]+$")


def expected_payment(variables, stage):
    if stage != "on":
        return {}
    return {
        "APP_PAYMENT_PROVIDER": "payjp",
        "APP_PAYMENT_PAYJP_MODE": "test",
        "APP_PAYMENT_PAYJP_DEMOTESTENABLED": "true",
        "APP_PAYMENT_PAYJP_PUBLICKEY": variables["public_key"],
        "APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED": variables["new_checkouts"],
    }


def judge_parameter(address, change, before_stage, after_stage):
    exists_before, exists_after = before_stage != "off", after_stage != "off"
    actions = change["actions"] if change else ["no-op"]
    if not exists_before and not exists_after:
        check(change is None, "PJ parameter outside its stage " + address)
        return "absent"
    check(change is not None, "PJ parameter missing " + address)
    if exists_before and not exists_after:
        check(actions == ["delete"], "PJ parameter delete " + address)
        return "delete"
    after, unknown = change.get("after") or {}, change.get("after_unknown") or {}
    check(after.get("name") == PARAMETERS[address] and after.get("type") == "SecureString" and after.get("tier") == "Standard", "PJ parameter shape " + address)
    check(after.get("value_wo") is None and not after.get("insecure_value"), "PJ parameter written value " + address)
    # Null while planned, "" once stored: the provider reads both that way for a write-only parameter.
    check(after.get("key_id") == "alias/aws/ssm" and not after.get("allowed_pattern"), "PJ secret settings " + address)
    version = after.get("value_wo_version")
    check(isinstance(version, int) and not isinstance(version, bool) and version >= 1, "PJ secret version " + address)
    check(not after.get("value"), "PJ secret value in the plan " + address)
    if not exists_before:
        check(actions == ["create"] and change.get("before") is None, "PJ parameter create " + address)
        return "create"
    before = change.get("before") or {}
    if before == after and not any(unknown.values()):
        check(actions == ["no-op"], "PJ parameter no-op " + address)
        return "no-op"
    # Kept across the step: only the value may change. The provider shows a new secret as its value_wo_version alone, with
    # has_value_wo left to the apply.
    check(actions == ["update"], "PJ parameter update " + address)
    unknown_keys = {key for key, value in unknown.items() if value}
    check(unknown_keys <= {"has_value_wo"}, "PJ parameter unknown " + address)
    changed = {key for key in set(before) | set(after) if before.get(key) != after.get(key)} - unknown_keys
    check(changed == {"value_wo_version"}, "PJ parameter fields " + address)
    check(version - 1 == before.get("value_wo_version"), "PJ secret version step " + address)
    return "update"


def judge_policy(address, change, prior, after_stage, arns):
    sid = POLICIES[address]
    check(change is not None and address in prior, "PJ policy missing " + address)
    before_values, after = prior[address], change.get("after") or {}
    check(not (change.get("after_unknown") or {}).get("policy"), "PJ policy unknown " + address)
    check({key: value for key, value in after.items() if key != "policy"} ==
          {key: value for key, value in before_values.items() if key != "policy" and key in after}, "PJ policy attributes " + address)
    before_document = statements(before_values.get("policy"), "PJ policy before " + address)
    after_document = statements(after.get("policy"), "PJ policy after " + address)
    check({key: value for key, value in before_document.items() if key != "Statement"} ==
          {key: value for key, value in after_document.items() if key != "Statement"}, "PJ policy document " + address)
    before_statements = {statement.get("Sid"): statement for statement in before_document["Statement"]}
    after_statements = {statement.get("Sid"): statement for statement in after_document["Statement"]}
    check(len(before_statements) == len(before_document["Statement"]) and len(after_statements) == len(after_document["Statement"]),
          "PJ policy duplicate Sid " + address)
    check(set(before_statements) == set(after_statements) and sid in after_statements, "PJ policy statements " + address)
    for other in set(after_statements) - {sid}:
        check(before_statements[other] == after_statements[other], "PJ policy other statement " + address)
    old, new = before_statements[sid], after_statements[sid]
    check({key: value for key, value in old.items() if key != "Resource"} == {key: value for key, value in new.items() if key != "Resource"},
          "PJ policy statement fields " + address)
    check(as_list(new.get("Resource")) == stage_resources(old, after_stage, arns), "PJ policy resources " + address)
    actions = change["actions"]
    check(actions == (["no-op"] if before_document == after_document else ["update"]), "PJ policy action " + address)
    return actions[0]


def headers(values, code):
    try:
        items = values["headers_config"][0]["headers"][0]["items"]
    except (KeyError, IndexError, TypeError):
        raise Rejected(code)
    check(isinstance(items, list) and len(items) == len(set(items)), code)
    return set(items)


def judge_origin_policy(change, prior, after_stage):
    check(change is not None and ORIGIN_POLICY in prior, "PJ origin policy missing")
    before, after = prior[ORIGIN_POLICY], change.get("after") or {}
    old, new = headers(before, "PJ origin headers before"), headers(after, "PJ origin headers after")
    wanted = (old - {WEBHOOK_HEADER}) | ({WEBHOOK_HEADER} if after_stage != "off" else set())
    check(new == wanted, "PJ origin headers")
    strip = lambda values: {key: value for key, value in values.items() if key != "headers_config"}
    check(strip(after) == {key: value for key, value in strip(before).items() if key in after}, "PJ origin policy attributes")
    check({key: value for key, value in after["headers_config"][0].items() if key != "headers"} ==
          {key: value for key, value in before["headers_config"][0].items() if key != "headers"}, "PJ origin header behavior")
    check(change["actions"] == (["no-op"] if old == new else ["update"]), "PJ origin policy action")
    return change["actions"][0]


def containers(document, code):
    try:
        parsed = json.loads(document)
    except (TypeError, ValueError):
        raise Rejected(code)
    check(isinstance(parsed, list) and all(isinstance(item, dict) and isinstance(item.get("name"), str) for item in parsed), code)
    named = {item["name"]: item for item in parsed}
    check(len(named) == len(parsed), code)
    return named


def pairs(items, key, code):
    check(isinstance(items, list) and all(isinstance(item, dict) and set(item) == {"name", key} for item in items), code)
    named = {item["name"]: item[key] for item in items}
    check(len(named) == len(items), code)
    return named


def as_planned(stored, planned):
    """A stored container without the empty lists AWS adds to it, where the planned one leaves them out."""
    return {key: value for key, value in stored.items() if not (key in COLD.API_AWS_DEFAULTS and value == [] and key not in planned)}


def api_settings(container, code):
    """The environment and the secrets of the api container, each by name."""
    return pairs(container.get("environment", []), "value", code + " environment"), pairs(container.get("secrets", []), "valueFrom", code + " secrets")


def judge_task(task_change, prior, after_stage, variables, arns):
    """The template before and after the step: its action, and the api settings on both sides."""
    check(task_change is not None and TASK in prior and SERVICE in prior, "PJ task missing")
    before, after = prior[TASK], task_change.get("after") or {}
    check(not (task_change.get("after_unknown") or {}).get("container_definitions"), "PJ task unknown")
    # AWS stores "" for a setting the configuration leaves out, and a replacement plans null for it: the same value, for
    # the settings that gate names and in a replacement only. A setting left to the apply is not in `after` at all.
    unset = COLD.API_TASK_EMPTY_TO_NULL if task_change["actions"] != ["no-op"] else frozenset()
    check(all(after.get(key) == before.get(key) or (key in unset and before.get(key) == "" and after.get(key, "") is None)
              for key in TASK_SETTINGS), "PJ task settings")
    old, new = containers(before.get("container_definitions"), "PJ task before"), containers(after.get("container_definitions"), "PJ task after")
    check(set(old) == set(new) and "api" in new, "PJ task containers")
    if task_change["actions"] != ["no-op"]:
        old = {name: as_planned(container, new[name]) for name, container in old.items()}
    for name in set(new) - {"api"}:
        check(old[name] == new[name], "PJ task other container")
    old_api, new_api = old["api"], new["api"]
    check({key: value for key, value in old_api.items() if key not in ("environment", "secrets")} ==
          {key: value for key, value in new_api.items() if key not in ("environment", "secrets")}, "PJ task api settings")
    old_settings, new_settings = api_settings(old_api, "PJ task before"), api_settings(new_api, "PJ task after")
    (old_environment, old_secrets), (new_environment, new_secrets) = old_settings, new_settings
    keep = lambda values: {name: value for name, value in values.items() if not name.startswith(PAYMENT_PREFIX)}
    check(keep(new_environment) == keep(old_environment), "PJ task environment kept")
    check({name: value for name, value in new_environment.items() if name.startswith(PAYMENT_PREFIX)} == expected_payment(variables, after_stage),
          "PJ task payment environment")
    check({name: value for name, value in new_secrets.items() if name not in SECRET_NAMES} ==
          {name: value for name, value in old_secrets.items() if name not in SECRET_NAMES}, "PJ task secrets kept")
    wanted = {name: arns[address] for name, address in SECRET_NAMES.items()} if after_stage == "on" else {}
    check({name: value for name, value in new_secrets.items() if name in SECRET_NAMES} == wanted, "PJ task payment secrets")
    if old_settings == new_settings:
        check(task_change["actions"] == ["no-op"], "PJ task no-op")
    else:
        check(task_change["actions"] in (["delete", "create"], ["create", "delete"]), "PJ task replace")
    return old_settings, new_settings


def judge_released(revision, prior, settings):
    """The revision the service runs, as AWS describes it right before the plan: the one of the refreshed state, with the
    payment and every other setting the template has before the step (it is released), or the ones it has after the step (it
    undoes one that is not)."""
    described = revision.get("taskDefinition") if isinstance(revision, dict) else None
    check(isinstance(described, dict) and isinstance(described.get("containerDefinitions"), list), "PJ revision shape")
    check(isinstance(described.get("taskDefinitionArn"), str) and described["taskDefinitionArn"] == prior[SERVICE].get("task_definition"), "PJ revision of the service")
    api = containers(json.dumps(described["containerDefinitions"]), "PJ revision containers").get("api")
    check(api is not None, "PJ revision containers")
    check(api_settings(api, "PJ revision") in settings, "PJ step before not released")


def judge_standby(prior):
    """On only when the On-Demand host may read the revision of the service, where its payment settings come from: the grant
    of the apply before (iam.tf). Without it the standby would stay on the mock. That its scripts are installed is not in
    a plan: the README has the order."""
    statements = COLD.payjp_statements((prior.get(HOST_STATE) or {}).get("policy"), "PJ standby policy")["Statement"]
    check(any(statement.get("Effect") == "Allow" and "ecs:DescribeTaskDefinition" in COLD.payjp_list(statement.get("Action"))
              for statement in statements), "PJ standby cannot read the settings of the service")


def judge_order(plan):
    configured = ((plan.get("configuration") or {}).get("root_module") or {}).get("resources", [])
    waits = {name for entry in configured if entry.get("address") == TASK for name in entry.get("depends_on", [])}
    check(set(POLICIES) <= waits, "PJ template order")


def judge_drift(plan, read_back, before_stage, arns):
    shared, roles = [], set()
    for drift in plan.get("resource_drift", []) or []:
        address, change = drift.get("address"), drift.get("change") or {}
        moved = COLD.p3a2_changed_keys(change.get("before") or {}, change.get("after") or {})
        if address in COLD.RUNTIME_OWNED:
            # Not runtime_posture(): it takes the posture the plan was made in, and a step is planned in either.
            check(change.get("actions") == ["update"], "PJ drift " + address)
            capacity = COLD.RUNTIME_OWNED[address]
            check(moved == {capacity}, "PJ drift fields " + address)
            values = [change[side].get(capacity) for side in ("before", "after")]
            check(all(type(value) is int for value in values) and set(values) == {0, 1}, "PJ drift capacity " + address)
            continue
        check(address in SHARED_DRIFT or address in ROLES, "PJ drift " + str(address))
        roles |= {address} & set(ROLES)
        check(address != DATABASE or moved <= DATABASE_DRIFT, "PJ drift fields " + address)
        shared.append(drift)
    rest = {**plan, "resource_drift": shared}
    prior = COLD.indexed(COLD.resources(plan["prior_state"]["values"]["root_module"]), "PJ prior")
    if read_back is not None or any(drift["address"] in (COLD.P3C1_DESIRED, COLD.P3C1_LAST_GOOD) for drift in shared):
        check({COLD.P3C1_DESIRED, COLD.P3C1_LAST_GOOD} <= set(prior), "PJ desired image state")
        rest = COLD.p3c1_desired(rest, prior, read_back)
    values = {address: entry.get("values") or {} for address, entry in prior.items()}
    COLD.drift_check(rest, COLD.payjp_role_rules(values, before_stage, arns, roles))


def gate(plan, revision, read_back=None):
    check(isinstance(plan, dict) and plan.get("format_version"), "PJ plan shape")
    check(plan.get("errored") is False and plan.get("complete", True) is True, "PJ plan errored")
    text = json.dumps(plan)
    check(not SECRET_KEY.search(text), "PJ secret key in the plan")
    raw = plan.get("variables") or {}
    stage = (raw.get("payjp_demo_stage") or {}).get("value")
    check(stage in STAGES, "PJ stage variable")
    for ephemeral in ("payjp_secret_key", "payjp_webhook_token"):
        # Terraform lists an ephemeral variable with the value null, never with what it was given.
        check(raw.get(ephemeral, {"value": None}) == {"value": None}, "PJ ephemeral variable in the plan " + ephemeral)
    switch = (raw.get("payjp_new_checkouts_enabled") or {}).get("value")
    public_key = (raw.get("payjp_public_key") or {}).get("value")
    check(isinstance(switch, bool), "PJ switch variable")
    if stage == "on":
        check(isinstance(public_key, str) and PUBLIC_KEY.match(public_key), "PJ public key variable")
    variables = {"public_key": public_key, "new_checkouts": "true" if switch else "false"}

    prior_resources = ((plan.get("prior_state") or {}).get("values") or {}).get("root_module", {}).get("resources", [])
    prior = {resource["address"]: resource.get("values") or {} for resource in prior_resources if resource.get("mode") == "managed"}
    # Before api_release.tf Terraform itself put a changed task definition on the service: another order, not judged here.
    check(COLD.release_adopted(prior), "PJ before the release workflow")
    before_stage = stage_of(prior)
    check(abs(STAGES.index(stage) - STAGES.index(before_stage)) <= 1, "PJ stage step")

    changes = {}
    for resource in plan.get("resource_changes", []) or []:
        if resource.get("mode") != "managed":
            continue
        address = resource["address"]
        check(address not in changes, "PJ duplicate change " + address)
        check(not resource.get("previous_address") and not (resource.get("change") or {}).get("importing"), "PJ moved or imported " + address)
        changes[address] = resource["change"]
    for address, change in changes.items():
        if address not in TOUCHED:
            check(change.get("actions") == ["no-op"], "PJ unexpected change " + address)
    judge_order(plan)
    if stage == "on" and before_stage != "on":
        judge_standby(prior)

    arns = COLD.payjp_arns(prior)
    judge_drift(COLD.released_service(plan), read_back, before_stage, arns)

    actions = {}
    for address in PARAMETERS:
        actions[address] = judge_parameter(address, changes.get(address), before_stage, stage)
    for address in POLICIES:
        actions[address] = judge_policy(address, changes.get(address), prior, stage, arns)
    actions[ORIGIN_POLICY] = judge_origin_policy(changes.get(ORIGIN_POLICY), prior, stage)
    judge_released(revision, prior, judge_task(changes.get(TASK), prior, stage, variables, arns))
    # The counts of Terraform's plan summary, to compare with it and with the reviewed step (README).
    planned = [change["actions"] for change in changes.values()]
    new_secrets = [address for address in PARAMETERS if actions[address] == "update"]
    check(not new_secrets or sum(action != ["no-op"] for action in planned) == len(new_secrets), "PJ secret change with another change")
    return {"result": "PASS", "from": before_stage, "to": stage, "new_checkouts": variables["new_checkouts"] if stage == "on" else None,
            "new_secrets": new_secrets,
            "add": sum("create" in action for action in planned), "change": sum(action == ["update"] for action in planned),
            "destroy": sum("delete" in action for action in planned)}


def main(argv):
    if len(argv) not in (3, 4):
        print("usage: payjp-plan-gate.py <terraform show -json of the saved plan> <describe-task-definition of the service's revision> "
              "[<desired image SHA>@<version>]", file=sys.stderr)
        return 2
    try:
        plan, revision = (json.loads(Path(path).read_text(encoding="utf-8")) for path in argv[1:3])
        print(json.dumps(gate(plan, revision, *argv[3:]), sort_keys=True))
        return 0
    except Rejected as error:
        print("REFUSED: %s" % error, file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print("REFUSED: PJ unreadable input (%s)" % type(error).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
