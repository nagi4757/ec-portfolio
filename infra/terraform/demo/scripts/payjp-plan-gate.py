#!/usr/bin/env python3
"""The saved plan of one PAY.JP stage step on the Demo (payjp.tf), judged before its apply.

    terraform show -json <saved plan> > plan.json
    python3 -I -B payjp-plan-gate.py plan.json [<SHA>@<version>]

The second argument is the desired image parameter as read from AWS right before the plan, as for mode p3c1 of
cold-standby-plan-gate.py. It is needed only when the plan shows that parameter's version moved.

Offline and pure: no AWS, no Terraform, no provider. PASS prints a JSON summary and exits 0; anything else
prints "REFUSED: <code>" and exits 1. A refusal is a stop, never a reason to edit the plan or this gate.

What a plan must be:
  - complete and not errored, with payjp_demo_stage among its variables;
  - one step of off -> parameters -> on, or back, or the same stage: the prior state must hold exactly the
    parameters of one stage, and the plan may not jump from off to on or back in one apply;
  - the PAY.JP parameters created, kept or deleted exactly as the two stages say, each with its reviewed
    name, type and key; the secrets write-only (no value in the plan), the standby's provider mock before on
    and payjp at on, its other settings equal to the variables;
  - the three role policies changed only in the one statement each extends, by exactly the PAY.JP ARNs of
    the stage, in order, after the ARNs they already name;
  - the API origin request policy changed only by the webhook token header;
  - the API task definition replaced only for the APP_PAYMENT_ environment and the two PAY.JP secrets, the
    API service updated only for the new task definition, and configured to wait for the standby's settings
    and grants, so an apply that stops half-way does not turn PAY.JP on for the Spot task alone;
  - nothing else changed, moved or imported, and no drift but the two capacities the runtime owns (#161) and
    what SHARED_DRIFT names, by the rules of cold-standby-plan-gate.py: the next occurrence of the Spot and the
    measurement backstop, the origin address's association, the standby's state and public address, the
    database's status and latest restorable time, and the desired image parameter written again with the same SHA;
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

STAGES = ["off", "parameters", "on"]
PARAMETERS = {
    # address: (name, type, the first stage it exists in)
    "aws_ssm_parameter.payjp_secret_key[0]": ("/ec-portfolio/demo/payjp/secret-key", "SecureString", "parameters"),
    "aws_ssm_parameter.payjp_webhook_token[0]": ("/ec-portfolio/demo/payjp/webhook-token", "SecureString", "parameters"),
    "aws_ssm_parameter.runtime_payment_provider[0]": ("/ec-portfolio/demo/runtime/payment-provider", "String", "parameters"),
    "aws_ssm_parameter.runtime_payjp_public_key[0]": ("/ec-portfolio/demo/runtime/payjp-public-key", "String", "on"),
    "aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0]": ("/ec-portfolio/demo/runtime/payjp-new-checkouts-enabled", "String", "on"),
}
SECRETS = [address for address, (_, kind, _) in PARAMETERS.items() if kind == "SecureString"]
RUNTIME = [address for address, (_, kind, _) in PARAMETERS.items() if kind == "String"]
ALLOWED_PATTERNS = {
    "aws_ssm_parameter.runtime_payment_provider[0]": "^(mock|payjp)$",
    "aws_ssm_parameter.runtime_payjp_public_key[0]": "^pk_test_[A-Za-z0-9]+$",
    "aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0]": "^(true|false)$",
}
# address: (Sid of the statement it extends, the PAY.JP parameters that statement names, the first stage it names
# them in; a parameter that exists only from a later stage on is named from that stage on)
POLICIES = {
    "aws_iam_role_policy.ecs_task_execution_runtime_secrets": ("ReadApiRuntimeSecrets", SECRETS, "parameters"),
    "aws_iam_role_policy.ec2_runtime_deployment": ("ReadDemoApplicationSecrets", SECRETS, "on"),
    "aws_iam_role_policy.ec2_deployment_state": ("ReadDeploymentState", RUNTIME, "parameters"),
}
ORIGIN_POLICY = "aws_cloudfront_origin_request_policy.api"
WEBHOOK_HEADER = "X-Payjp-Webhook-Token"
TASK = "aws_ecs_task_definition.api"
SERVICE = "aws_ecs_service.api"
# What the service waits for in every apply: the standby's grants and settings.
STANDBY_FIRST = {"aws_iam_role_policy.ec2_runtime_deployment", "aws_iam_role_policy.ec2_deployment_state"} | {
    address.split("[")[0] for address in RUNTIME}
TASK_SETTINGS = ["family", "network_mode", "requires_compatibilities", "execution_role_arn", "task_role_arn", "cpu", "memory",
                 "volume", "placement_constraints", "tags", "pid_mode", "ipc_mode", "skip_destroy", "track_latest"]
PAYMENT_PREFIX = "APP_PAYMENT_"
SECRET_NAMES = {"APP_PAYMENT_PAYJP_SECRETKEY": "aws_ssm_parameter.payjp_secret_key[0]",
                "APP_PAYMENT_PAYJP_WEBHOOKTOKEN": "aws_ssm_parameter.payjp_webhook_token[0]"}
# The drifts judged by the cold standby gate's rules. Its allow-list names more addresses; those are refused here.
DATABASE = "aws_db_instance.demo"
SHARED_DRIFT = {"aws_autoscaling_schedule.ecs_spot_backstop", "aws_autoscaling_schedule.ecs_spot_measurement_backstop[0]",
                "aws_eip.ec2_origin", "aws_instance.demo", DATABASE, COLD.P3C1_DESIRED}
# The database's engine version stays refused here, also once the cold standby gate accepts a minor upgrade (#213).
DATABASE_DRIFT = {"latest_restorable_time", "status"}
TOUCHED = set(PARAMETERS) | set(POLICIES) | {ORIGIN_POLICY, TASK, SERVICE}
SECRET_KEY = re.compile(r"sk_(test|live)_")
PUBLIC_KEY = re.compile(r"^pk_test_[A-Za-z0-9]+$")


def at(stage, first):
    """Whether something that exists from the stage `first` on exists at `stage`."""
    return STAGES.index(stage) >= STAGES.index(first)


def as_list(value):
    return value if isinstance(value, list) else [value]


def statements(document, code):
    try:
        parsed = json.loads(document)
    except (TypeError, ValueError):
        raise Rejected(code + " not JSON")
    check(isinstance(parsed, dict) and isinstance(parsed.get("Statement"), list), code + " shape")
    return parsed


def stage_of(prior):
    present = {address for address in PARAMETERS if address in prior}
    for stage in STAGES:
        if present == {address for address, (_, _, first) in PARAMETERS.items() if at(stage, first)}:
            return stage
    raise Rejected("PJ prior state")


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


def judge_parameter(address, change, before_stage, after_stage, variables):
    name, kind, first = PARAMETERS[address]
    exists_before, exists_after = at(before_stage, first), at(after_stage, first)
    actions = change["actions"] if change else ["no-op"]
    if not exists_before and not exists_after:
        check(change is None, "PJ parameter outside its stage " + address)
        return "absent"
    check(change is not None, "PJ parameter missing " + address)
    if exists_before and not exists_after:
        check(actions == ["delete"], "PJ parameter delete " + address)
        return "delete"
    after, unknown = change.get("after") or {}, change.get("after_unknown") or {}
    check(after.get("name") == name and after.get("type") == kind and after.get("tier") == "Standard", "PJ parameter shape " + address)
    check(after.get("value_wo") is None and not after.get("insecure_value"), "PJ parameter written value " + address)
    if kind == "SecureString":
        check(after.get("key_id") == "alias/aws/ssm" and after.get("allowed_pattern") is None, "PJ secret settings " + address)
        version = after.get("value_wo_version")
        check(isinstance(version, int) and not isinstance(version, bool) and version >= 1, "PJ secret version " + address)
        check(after.get("value") is None, "PJ secret value in the plan " + address)
    else:
        wanted = {"aws_ssm_parameter.runtime_payment_provider[0]": "payjp" if after_stage == "on" else "mock",
                  "aws_ssm_parameter.runtime_payjp_public_key[0]": variables["public_key"],
                  "aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0]": variables["new_checkouts"]}[address]
        check(after.get("value") == wanted and not unknown.get("value"), "PJ runtime value " + address)
        check(after.get("allowed_pattern") == ALLOWED_PATTERNS[address], "PJ runtime pattern " + address)
    if not exists_before:
        check(actions == ["create"] and change.get("before") is None, "PJ parameter create " + address)
        return "create"
    before = change.get("before") or {}
    if before == after and not any(unknown.values()):
        check(actions == ["no-op"], "PJ parameter no-op " + address)
        return "no-op"
    # Kept across the step: only a standby setting may change, and only its value. With a new value the provider
    # leaves the version unknown until the apply (ComputedIf in its ssm/parameter.go).
    check(kind == "String" and actions == ["update"], "PJ parameter update " + address)
    unknown_keys = {key for key, value in unknown.items() if value}
    check(unknown_keys <= {"version"}, "PJ parameter unknown " + address)
    changed = {key for key in set(before) | set(after) if before.get(key) != after.get(key)} - unknown_keys
    check(changed == {"value"}, "PJ parameter fields " + address)
    return "update"


def judge_policy(address, change, prior, after_stage, arns):
    sid, members, first = POLICIES[address]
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
    payjp = set(arns.values())
    base = [arn for arn in as_list(old.get("Resource")) if arn not in payjp]
    wanted = base + [arns[member] for member in members if at(after_stage, first) and at(after_stage, PARAMETERS[member][2])]
    check(as_list(new.get("Resource")) == wanted, "PJ policy resources " + address)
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
    wanted = (old - {WEBHOOK_HEADER}) | ({WEBHOOK_HEADER} if at(after_stage, "parameters") else set())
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


def judge_task(task_change, service_change, prior, after_stage, variables, arns):
    check(task_change is not None and TASK in prior and service_change is not None and SERVICE in prior, "PJ task missing")
    before, after = prior[TASK], task_change.get("after") or {}
    check(not (task_change.get("after_unknown") or {}).get("container_definitions"), "PJ task unknown")
    check(all(after.get(key) == before.get(key) for key in TASK_SETTINGS), "PJ task settings")
    old, new = containers(before.get("container_definitions"), "PJ task before"), containers(after.get("container_definitions"), "PJ task after")
    check(set(old) == set(new) and "api" in new, "PJ task containers")
    for name in set(new) - {"api"}:
        check(old[name] == new[name], "PJ task other container")
    old_api, new_api = old["api"], new["api"]
    check({key: value for key, value in old_api.items() if key not in ("environment", "secrets")} ==
          {key: value for key, value in new_api.items() if key not in ("environment", "secrets")}, "PJ task api settings")
    old_environment = pairs(old_api.get("environment", []), "value", "PJ task environment before")
    new_environment = pairs(new_api.get("environment", []), "value", "PJ task environment after")
    keep = lambda values: {name: value for name, value in values.items() if not name.startswith(PAYMENT_PREFIX)}
    check(keep(new_environment) == keep(old_environment), "PJ task environment kept")
    check({name: value for name, value in new_environment.items() if name.startswith(PAYMENT_PREFIX)} == expected_payment(variables, after_stage),
          "PJ task payment environment")
    old_secrets = pairs(old_api.get("secrets", []), "valueFrom", "PJ task secrets before")
    new_secrets = pairs(new_api.get("secrets", []), "valueFrom", "PJ task secrets after")
    check({name: value for name, value in new_secrets.items() if name not in SECRET_NAMES} ==
          {name: value for name, value in old_secrets.items() if name not in SECRET_NAMES}, "PJ task secrets kept")
    wanted = {name: arns[address] for name, address in SECRET_NAMES.items()} if after_stage == "on" else {}
    check({name: value for name, value in new_secrets.items() if name in SECRET_NAMES} == wanted, "PJ task payment secrets")
    changed = old_environment != new_environment or old_secrets != new_secrets
    service = service_change.get("after") or {}
    service_unknown = service_change.get("after_unknown") or {}
    if not changed:
        check(task_change["actions"] == ["no-op"] and service_change["actions"] == ["no-op"], "PJ task no-op")
        return "no-op"
    check(task_change["actions"] in (["delete", "create"], ["create", "delete"]), "PJ task replace")
    check(service_change["actions"] == ["update"] and service_unknown.get("task_definition") is True, "PJ service update")
    service_before = prior[SERVICE]
    check({key: value for key, value in service.items() if key != "task_definition"} ==
          {key: value for key, value in service_before.items() if key != "task_definition" and key in service}, "PJ service fields")
    check(not {key for key, value in service_unknown.items() if value} - {"task_definition"}, "PJ service unknown")
    return "replace"


def judge_order(plan):
    configured = ((plan.get("configuration") or {}).get("root_module") or {}).get("resources", [])
    waits = {name for entry in configured if entry.get("address") == SERVICE for name in entry.get("depends_on", [])}
    check(STANDBY_FIRST <= waits, "PJ service order")


def judge_drift(plan, read_back):
    shared = []
    for drift in plan.get("resource_drift", []) or []:
        address, change = drift.get("address"), drift.get("change") or {}
        moved = COLD.p3a2_changed_keys(change.get("before") or {}, change.get("after") or {})
        if address in COLD.RUNTIME_OWNED:
            # Not runtime_posture(): it wants the service unchanged by the plan, and the step to or from on changes it.
            check(change.get("actions") == ["update"], "PJ drift " + address)
            check(moved == {COLD.RUNTIME_OWNED[address]}, "PJ drift fields " + address)
            continue
        check(address in SHARED_DRIFT, "PJ drift " + str(address))
        check(address != DATABASE or moved <= DATABASE_DRIFT, "PJ drift fields " + address)
        shared.append(drift)
    rest = {**plan, "resource_drift": shared}
    if read_back is not None or any(drift["address"] == COLD.P3C1_DESIRED for drift in shared):
        prior = COLD.indexed(COLD.resources(plan["prior_state"]["values"]["root_module"]), "PJ prior")
        check({COLD.P3C1_DESIRED, COLD.P3C1_LAST_GOOD, TASK} <= set(prior), "PJ desired image state")
        rest = COLD.p3c1_desired(rest, prior, read_back)
    COLD.drift_check(rest)


def gate(plan, read_back=None):
    check(isinstance(plan, dict) and plan.get("format_version"), "PJ plan shape")
    check(plan.get("errored") is False and plan.get("complete", True) is True, "PJ plan errored")
    text = json.dumps(plan)
    check(not SECRET_KEY.search(text), "PJ secret key in the plan")
    raw = plan.get("variables") or {}
    stage = (raw.get("payjp_demo_stage") or {}).get("value")
    check(stage in STAGES, "PJ stage variable")
    for ephemeral in ("payjp_secret_key", "payjp_webhook_token"):
        check(ephemeral not in raw, "PJ ephemeral variable in the plan " + ephemeral)
    switch = (raw.get("payjp_new_checkouts_enabled") or {}).get("value")
    public_key = (raw.get("payjp_public_key") or {}).get("value")
    check(isinstance(switch, bool), "PJ switch variable")
    if stage == "on":
        check(isinstance(public_key, str) and PUBLIC_KEY.match(public_key), "PJ public key variable")
    variables = {"public_key": public_key, "new_checkouts": "true" if switch else "false"}

    prior_resources = ((plan.get("prior_state") or {}).get("values") or {}).get("root_module", {}).get("resources", [])
    prior = {resource["address"]: resource.get("values") or {} for resource in prior_resources if resource.get("mode") == "managed"}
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
    judge_drift(plan, read_back)
    judge_order(plan)

    prefix = None
    for address in POLICIES:
        for statement in statements((prior.get(address) or {}).get("policy"), "PJ policy before " + address)["Statement"]:
            for arn in as_list(statement.get("Resource")):
                match = re.match(r"^(arn:[a-z-]+:ssm:[a-z0-9-]+:[0-9]{12}:parameter)/ec-portfolio/demo/", str(arn))
                if match:
                    check(prefix in (None, match.group(1)), "PJ parameter ARN prefix")
                    prefix = match.group(1)
    check(prefix is not None, "PJ parameter ARN prefix")
    arns = {address: prefix + name for address, (name, _, _) in PARAMETERS.items()}

    actions = {}
    for address in PARAMETERS:
        actions[address] = judge_parameter(address, changes.get(address), before_stage, stage, variables)
    for address in POLICIES:
        actions[address] = judge_policy(address, changes.get(address), prior, stage, arns)
    actions[ORIGIN_POLICY] = judge_origin_policy(changes.get(ORIGIN_POLICY), prior, stage)
    actions[TASK] = judge_task(changes.get(TASK), changes.get(SERVICE), prior, stage, variables, arns)
    # The counts of Terraform's plan summary, to compare with it and with the reviewed step (README).
    planned = [change["actions"] for change in changes.values()]
    return {"result": "PASS", "from": before_stage, "to": stage, "new_checkouts": variables["new_checkouts"] if stage == "on" else None,
            "add": sum("create" in action for action in planned), "change": sum(action == ["update"] for action in planned),
            "destroy": sum("delete" in action for action in planned)}


def main(argv):
    if len(argv) not in (2, 3):
        print("usage: payjp-plan-gate.py <terraform show -json of the saved plan> [<desired image SHA>@<version>]", file=sys.stderr)
        return 2
    try:
        with open(argv[1], encoding="utf-8") as stream:
            plan = json.load(stream)
        print(json.dumps(gate(plan, *argv[2:]), sort_keys=True))
        return 0
    except Rejected as error:
        print("REFUSED: %s" % error, file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print("REFUSED: PJ unreadable plan (%s)" % type(error).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
