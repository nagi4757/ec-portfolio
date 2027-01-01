#!/usr/bin/env python3
"""payjp-plan-gate.py against synthetic saved plans of each PAY.JP stage step, and one violation at a time.

    python3 -I -B payjp-plan-gate.test.py              # the tests
    python3 -I -B payjp-plan-gate.test.py --mutation   # also: every check() and shared rule disabled in turn must fail a test

The plans follow the JSON of `terraform show -json` (Terraform 1.16, AWS provider 6.62): the SecureString
shapes, planned and stored, were taken from a provider-local plan of the same arguments (no AWS call) and
from what the Demo's plans hold for its other write-only parameters; the rest is written by hand. Every
value is a MOCK: account 000000000000 and keys shaped like PAY.JP test keys.
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
GATE_PATH = Path(os.environ.get("PAYJP_GATE", HERE / "payjp-plan-gate.py"))
spec = importlib.util.spec_from_file_location("payjp_plan_gate", GATE_PATH)
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)

PREFIX = "arn:aws:ssm:ap-northeast-1:000000000000:parameter"
PUBLIC_KEY = "pk_test_MOCK0000000000000000"
SECRET_ARNS = [PREFIX + "/ec-portfolio/demo/payjp/secret-key", PREFIX + "/ec-portfolio/demo/payjp/webhook-token"]
DB = PREFIX + "/ec-portfolio/demo/db/master-password"
JWT = PREFIX + "/ec-portfolio/demo/app/auth-jwt-secret"
DEPLOYMENT_STATE = [PREFIX + "/ec-portfolio/demo/runtime/" + name for name in ("db-host", "db-port", "db-name", "db-username", "cors-allowed-origins")] + \
                   [PREFIX + "/ec-portfolio/demo/deploy/desired-image-sha", PREFIX + "/ec-portfolio/demo/deploy/last-known-good-image-sha"]
HEADERS = ["Accept", "Access-Control-Request-Headers", "Access-Control-Request-Method", "Authorization", "Content-Type",
           "Idempotency-Key", "Origin", "X-Correlation-ID"]
ENVIRONMENT = {"APP_CORS_ALLOWED_ORIGINS": "https://demo.yoonec.dev", "APP_OPENAPI_ENABLED": "false", "DB_HOST": "MOCK-db", "DB_NAME": "ecportfolio",
               "DB_PORT": "3306", "DB_USERNAME": "ecadmin", "REDIS_HOST": "127.0.0.1", "REDIS_PORT": "6379", "SPRING_PROFILES_ACTIVE": "demo"}
ECS = "arn:aws:ecs:ap-northeast-1:000000000000:"
# The revision the service runs, which api-release registered, and the template of Terraform in its own family.
REVISION_ARN, TEMPLATE_ARN = ECS + "task-definition/ec-portfolio-demo-api:7", ECS + "task-definition/ec-portfolio-demo-api-template:3"
MEASUREMENT_TASK, MEASUREMENT_SERVICE = "aws_ecs_task_definition.measurement[0]", "aws_ecs_service.measurement[0]"
# "" in the state and null in a planned replacement, as the real plan of 2026-12-07 had them.
UNSET = ("cpu", "ipc_mode", "memory", "pid_mode", "task_role_arn")
STAGES = ["off", "parameters", "on"]
GRANTS_FIRST = ["aws_iam_role_policy.ecs_task_execution_runtime_secrets", "aws_iam_role_policy.ec2_runtime_deployment"]
SECRET_KEY, WEBHOOK_TOKEN = "aws_ssm_parameter.payjp_secret_key[0]", "aws_ssm_parameter.payjp_webhook_token[0]"
# What the provider reads back for a write-only parameter: no value, and "" where the plan of its create had null.
STORED_SECRET = {"value": "", "insecure_value": None, "allowed_pattern": "", "has_value_wo": True, "data_type": "text"}
EXECUTION_ROLE, HOST_ROLE = "aws_iam_role.ecs_task_execution", "aws_iam_role.ec2"
SPOT_GROUP = "aws_autoscaling_group.ecs_spot"
DATABASE = "aws_db_instance.demo"
DISTRIBUTION = "aws_cloudfront_distribution.api"
BACKSTOP = "aws_autoscaling_schedule.ecs_spot_backstop"
MEASUREMENT_BACKSTOP = "aws_autoscaling_schedule.ecs_spot_measurement_backstop[0]"
ORIGIN = "aws_eip.ec2_origin"
HOST = "aws_instance.demo"
DESIRED = "aws_ssm_parameter.deploy_desired_image_sha"
LAST_GOOD = "aws_ssm_parameter.deploy_last_known_good_image_sha"
POOL = "aws_cognito_user_pool.demo"
SHA = "a" * 40
READ_BACK = SHA + "@9"
# How the shared rule of the two parameters a release moves names a refusal.
IMAGE = "RELEASED "
# The plan is made at 23:30 Asia/Tokyo. The Spot backstop runs at a quarter past every hour from 22 to 6, the measurement
# one at half past every hour but 12 to 15.
PLANNED_AT = "2026-12-22T14:30:00Z"
# What the state held before the refresh, where it differs from what untouched() says AWS reports.
MOVED = {
    DISTRIBUTION: {"etag": "MOCK-ETAG-OLD"},
    BACKSTOP: {"start_time": "2026-12-22T14:15:00Z"},
    MEASUREMENT_BACKSTOP: {"start_time": "2026-12-22T12:30:00Z"},
    DATABASE: {"status": "available", "latest_restorable_time": "2026-12-21T22:20:00Z"},
    ORIGIN: {"association_id": "eipassoc-OLD", "instance": "i-OLD", "network_interface": "eni-OLD", "private_ip": "10.0.0.9",
             "private_dns": "ip-10-0-0-9.MOCK", "public_dns": "ec2-OLD.MOCK"},
    HOST: {"instance_state": "running", "public_ip": "192.0.2.10", "public_dns": "ec2-MOCK", "associate_public_ip_address": True},
    DESIRED: {"version": 8},
    LAST_GOOD: {"value": "b" * 40, "version": 3},
    POOL: {"domain": "", "estimated_number_of_users": 0, "last_modified_date": "2026-12-31T02:00:00Z"},
}


def policy(statements):
    return json.dumps({"Version": "2012-10-17", "Statement": statements})


def execution_policy(stage):
    return policy([
        {"Sid": "GetEcrAuthorizationToken", "Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
        {"Sid": "ReadApiRuntimeSecrets", "Effect": "Allow", "Action": "ssm:GetParameters",
         "Resource": [DB, JWT] + (SECRET_ARNS if stage != "off" else [])},
        {"Sid": "WriteApiTaskLogs", "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": "MOCK-log-group"},
    ])


def host_secrets_policy(stage):
    return policy([
        {"Sid": "GetEcrAuthorizationToken", "Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
        {"Sid": "ReadDemoApplicationSecrets", "Effect": "Allow", "Action": "ssm:GetParameter",
         "Resource": [DB, JWT] + (SECRET_ARNS if stage != "off" else [])},
    ])


def host_state_policy():
    return policy([
        {"Sid": "ReadDeploymentState", "Effect": "Allow", "Action": "ssm:GetParameter", "Resource": DEPLOYMENT_STATE},
        {"Sid": "ReadApiSettings", "Effect": "Allow", "Action": "ecs:DescribeTaskDefinition", "Resource": "*"},
        {"Sid": "RecordLastKnownGoodImage", "Effect": "Allow", "Action": "ssm:PutParameter", "Resource": DEPLOYMENT_STATE[-1]},
    ])


def role_policies(stage):
    """Every separate policy of the two roles the steps grant more to; the first of each name is what a step may change."""
    other = lambda sid, action: policy([{"Sid": sid, "Effect": "Allow", "Action": action, "Resource": "MOCK"}])
    entry = lambda role, name, document: {"id": role + ":" + name, "name": name, "role": role, "policy": document}
    return {
        "aws_iam_role_policy.ecs_task_execution_runtime_secrets": entry("MOCK-execution", "exec", execution_policy(stage)),
        "aws_iam_role_policy.ecs_task_execution_ecr_pull": entry("MOCK-execution", "pull", other("PullApiImage", "ecr:BatchGetImage")),
        "aws_iam_role_policy.ecs_task_execution_logs": entry("MOCK-execution", "logs", other("WriteApiTaskLogs", "logs:PutLogEvents")),
        "aws_iam_role_policy.ec2_runtime_deployment": entry("MOCK-ec2", "runtime", host_secrets_policy(stage)),
        "aws_iam_role_policy.ec2_deployment_state": entry("MOCK-ec2", "state", host_state_policy()),
        "aws_iam_role_policy.ec2_origin_tls_backup": entry("MOCK-ec2", "tls", other("BackUpOriginTls", "s3:PutObject")),
        "aws_iam_role_policy.ec2_origin_runtime_bundle": entry("MOCK-ec2", "bundle", other("ReadApprovedRuntimeBundle", "ssm:GetParameter")),
    }


def inline(role, stage):
    """What AWS lists as the inline policies of a role at `stage`."""
    return [{"name": entry["name"], "policy": entry["policy"]} for entry in role_policies(stage).values() if entry["role"] == role]


def iam_role(name, stage):
    return {"id": name, "name": name, "arn": "arn:aws:iam::000000000000:role/" + name, "assume_role_policy": policy([]), "max_session_duration": 3600,
            "managed_policy_arns": [], "tags": {"Name": name}, "inline_policy": inline(name, stage)}


def origin_policy(stage):
    items = HEADERS + (["X-Payjp-Webhook-Token"] if stage != "off" else [])
    return {"id": "MOCK-origin-policy", "etag": "MOCK", "name": "ec-portfolio-demo-api", "comment": "MOCK",
            "cookies_config": [{"cookie_behavior": "none", "cookies": []}],
            "headers_config": [{"header_behavior": "whitelist", "headers": [{"items": sorted(items)}]}],
            "query_strings_config": [{"query_string_behavior": "all", "query_strings": []}]}


def containers(stage, public_key=PUBLIC_KEY, new_checkouts="true", stored=True, tag="set-by-api-release"):
    """As AWS returns them, with the empty lists it adds; or as the configuration states them."""
    environment = dict(ENVIRONMENT)
    secrets = {"APP_AUTH_JWT_SECRET": JWT, "DB_PASSWORD": DB}
    if stage == "on":
        environment.update({"APP_PAYMENT_PROVIDER": "payjp", "APP_PAYMENT_PAYJP_MODE": "test", "APP_PAYMENT_PAYJP_DEMOTESTENABLED": "true",
                            "APP_PAYMENT_PAYJP_PUBLICKEY": public_key, "APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED": new_checkouts})
        secrets.update({"APP_PAYMENT_PAYJP_SECRETKEY": SECRET_ARNS[0], "APP_PAYMENT_PAYJP_WEBHOOKTOKEN": SECRET_ARNS[1]})
    added = {"mountPoints": [], "systemControls": [], "volumesFrom": []} if stored else {}
    return json.dumps([
        {"name": "valkey", "image": "valkey/valkey@sha256:MOCK", "essential": True, "user": "999:1000", **added, **({"environment": []} if stored else {})},
        {"name": "api", **added, "image": "MOCK.dkr.ecr.ap-northeast-1.amazonaws.com/ec-portfolio-demo-api:" + tag, "essential": True,
         "environment": [{"name": name, "value": value} for name, value in sorted(environment.items())],
         "secrets": [{"name": name, "valueFrom": value} for name, value in sorted(secrets.items())],
         "stopTimeout": 30, "user": "10001:10001"},
    ])


def task(stage, **settings):
    return {"family": "ec-portfolio-demo-api-template", "network_mode": "host", "requires_compatibilities": ["EC2"],
            "execution_role_arn": "arn:aws:iam::000000000000:role/MOCK-execution", "task_role_arn": "", "cpu": "", "memory": "",
            "volume": [], "placement_constraints": [], "tags": {"Name": "ec-portfolio-demo-api-template"}, "pid_mode": "", "ipc_mode": "",
            "skip_destroy": False, "track_latest": False, "arn": TEMPLATE_ARN, "revision": 3, "container_definitions": containers(stage, **settings)}


def released(stage, arn=REVISION_ARN, **settings):
    """What `aws ecs describe-task-definition` says of the revision a release registered from the template of a stage."""
    return {"taskDefinition": {"taskDefinitionArn": arn, "family": "ec-portfolio-demo-api", "revision": 7,
                               "containerDefinitions": json.loads(containers(stage, tag=SHA, **settings))}, "tags": []}


def service():
    return {"id": "MOCK-service", "name": "ec-portfolio-demo-api", "cluster": ECS + "cluster/ec-portfolio-demo", "desired_count": 1, "task_definition": REVISION_ARN}


def parameter(address):
    return {"name": G.PARAMETERS[address], "type": "SecureString", "tier": "Standard", "key_id": "alias/aws/ssm", "allowed_pattern": None, "description": DESCRIPTIONS[address],
            "region": "ap-northeast-1", "value_wo": None, "value_wo_version": 1, "overwrite": None,
            "tags": {"Name": "MOCK"}, "tags_all": {"Name": "MOCK"}}


def stored(values):
    """Values as the state holds them: what AWS assigned is known."""
    values = dict(values)
    if "name" in values and values.get("type"):
        values.update(arn=PREFIX + values["name"], version=1)
        if values["type"] == "SecureString":
            values.update(STORED_SECRET)
    return values


def resource(address, values):
    base = address.split("[")[0]
    kind, name = base.split(".")
    entry = {"address": address, "mode": "managed", "type": kind, "name": name, "values": values}
    if "[" in address:
        entry["index"] = 0
    return entry


def untouched():
    """What no step touches and the runtime, the backups or AWS itself move, as the refresh found it."""
    release = {"type": "String", "tier": "Standard", "value": SHA, "tags": {"Name": "MOCK"}}
    return {
        DATABASE: {"id": "db-MOCK", "identifier": "MOCK-mariadb", "engine": "mariadb", "engine_version": "10.11", "engine_version_actual": "10.11.18",
                   "instance_class": "db.t4g.micro", "allocated_storage": 20, "backup_retention_period": 1, "deletion_protection": True,
                   "publicly_accessible": False, "vpc_security_group_ids": ["sg-MOCK"], "status": "stopped", "latest_restorable_time": "2026-12-22T13:25:00Z"},
        HOST: {"id": "i-MOCK", "ami": "ami-MOCK", "instance_type": "t3a.medium", "iam_instance_profile": "MOCK", "vpc_security_group_ids": ["sg-MOCK"],
               "private_ip": "10.0.0.5", "instance_state": "stopped", "public_ip": "", "public_dns": "", "associate_public_ip_address": False},
        ORIGIN: {"id": "eipalloc-MOCK", "allocation_id": "eipalloc-MOCK", "domain": "vpc", "public_ip": "192.0.2.10", "tags": {"Name": "MOCK"},
                 "association_id": "", "instance": "", "network_interface": "", "private_ip": "", "private_dns": None, "public_dns": "ec2-MOCK"},
        DISTRIBUTION: {"id": "MOCK-distribution", "etag": "MOCK-ETAG", "status": "Deployed", "enabled": True, "web_acl_id": "", "aliases": ["MOCK.example.invalid"],
                       "default_cache_behavior": [{"origin_request_policy_id": "MOCK-api-policy"}]},
        BACKSTOP: {"id": "MOCK-backstop", "scheduled_action_name": "MOCK-backstop", "autoscaling_group_name": "MOCK-spot",
                   "recurrence": "15 0-6,22-23 * * *", "time_zone": "Asia/Tokyo", "min_size": 0, "max_size": 2, "desired_capacity": 0,
                   "start_time": "2026-12-22T15:15:00Z", "end_time": None},
        MEASUREMENT_BACKSTOP: {"id": "MOCK-measurement-backstop", "scheduled_action_name": "MOCK-measurement-backstop", "autoscaling_group_name": "MOCK-measurement",
                               "recurrence": "30 0-11,16-23 * * *", "time_zone": "Asia/Tokyo", "min_size": 0, "max_size": 1, "desired_capacity": 0,
                               "start_time": "2026-12-22T15:30:00Z", "end_time": None},
        DESIRED: {**stored({"name": "/ec-portfolio/demo/deploy/desired-image-sha", **release}), "version": 9},
        LAST_GOOD: {**stored({"name": "/ec-portfolio/demo/deploy/last-known-good-image-sha", **release}), "version": 4},
        POOL: {"id": "MOCK-pool", "name": "MOCK", "domain": "ec-portfolio-demo", "estimated_number_of_users": 2, "last_modified_date": "2026-12-31T03:00:00Z",
               "mfa_configuration": "ON", "deletion_protection": "ACTIVE", "admin_create_user_config": [{"allow_admin_create_user_only": True}]},
    }


def world(stage, **settings):
    """The managed resources the prior state holds at a stage: the touched ones and some others."""
    resources = {
        "aws_ssm_parameter.auth_jwt_secret": stored({"name": "/ec-portfolio/demo/app/auth-jwt-secret", "type": "SecureString", "tier": "Standard"}),
        "aws_autoscaling_group.ecs_spot": {"name": "MOCK-spot", "desired_capacity": 1, "min_size": 0, "max_size": 2},
        **untouched(),
        **role_policies(stage),
        EXECUTION_ROLE: iam_role("MOCK-execution", stage),
        HOST_ROLE: iam_role("MOCK-ec2", stage),
        G.ORIGIN_POLICY: origin_policy(stage),
        G.TASK: task(stage, **settings),
        G.SERVICE: service(),
        # The same at every stage: the measurement stays on the mock provider (ecs_measurement.tf, tests/payjp.tftest.hcl).
        **{address: {"id": "MOCK"} for address in G.COLD.RELEASE_CREATES - {G.TASK}},
        MEASUREMENT_TASK: {**task("off"), "family": "ec-portfolio-demo-api-measure", "arn": "MOCK-measurement-task"},
        MEASUREMENT_SERVICE: {**service(), "name": "ec-portfolio-demo-api-measure", "task_definition": "MOCK-measurement-task"},
    }
    if stage != "off":
        resources.update({address: stored(parameter(address)) for address in G.PARAMETERS})
    return resources


def described(name, kind, pattern=r'description\s*=\s*"([^"]*)"'):
    """The description the configuration gives: the plan repeats it, so the gate has to read past what it says."""
    text = (HERE.parent / name).read_text(encoding="utf-8")
    return re.search(pattern, text[text.index(kind + " {"):]).group(1)


# What the real plan of 2026-12-25 held beside the change itself: the descriptions, and each ephemeral variable as null.
DESCRIPTIONS = {address: described("payjp.tf", 'resource "aws_ssm_parameter" "%s"' % address.split(".")[1].split("[")[0]) for address in (SECRET_KEY, WEBHOOK_TOKEN)}
EPHEMERAL = {name: described("variables.tf", 'variable "%s"' % name) for name in ("payjp_secret_key", "payjp_webhook_token")}


def build(before, after, public_key=PUBLIC_KEY, new_checkouts=True, before_settings=None):
    """The saved plan of the step before -> after, as the provider would plan it."""
    switch = "true" if new_checkouts else "false"
    prior = world(before, **(before_settings or {}))
    wanted = world(after, public_key=public_key, new_checkouts=switch)
    # The roles' copies are not configured, so no plan changes them: AWS moves them once the policies are applied.
    wanted.update({role: prior[role] for role in (EXECUTION_ROLE, HOST_ROLE)})
    changes = []
    for address in sorted(set(prior) | set(wanted)):
        old, new = prior.get(address), wanted.get(address)
        unknown = {}
        if old is None:
            actions, new = ["create"], {key: value for key, value in new.items() if key not in ("arn", "version")}
            unknown = {"arn": True, "version": True, "id": True, **{key: True for key in STORED_SECRET if key != "allowed_pattern"}}
            new = {**{key: value for key, value in new.items() if key not in STORED_SECRET}, "allowed_pattern": None}
        elif new is None:
            actions = ["delete"]
        elif address == G.TASK and json.loads(old["container_definitions"]) != json.loads(new["container_definitions"]):
            actions = ["delete", "create"]
            new = {key: None if key in UNSET and value == "" else value for key, value in new.items() if key not in ("arn", "revision")}
            new["container_definitions"] = containers(after, public_key, switch, stored=False)
            unknown = {"arn": True, "revision": True}
        elif old == new:
            actions = ["no-op"]
        else:
            actions = ["update"]
        changes.append({"address": address, "mode": "managed", "type": address.split(".")[0], "name": address.split(".")[1].split("[")[0],
                        "change": {"actions": actions, "before": copy.deepcopy(old), "after": copy.deepcopy(new), "after_unknown": unknown,
                                   "before_sensitive": {}, "after_sensitive": {"value": True, "value_wo": True}}})
    plan = {"format_version": "1.2", "terraform_version": "1.16.0", "errored": False, "complete": True, "timestamp": PLANNED_AT,
            "variables": {"payjp_demo_stage": {"value": after}, "payjp_public_key": {"value": public_key if after == "on" else ""},
                          "payjp_new_checkouts_enabled": {"value": new_checkouts}, "owner": {"value": "MOCK"},
                          **{name: {"value": None} for name in EPHEMERAL}},
            "prior_state": {"format_version": "1.0", "values": {"root_module": {"resources": [resource(a, v) for a, v in sorted(prior.items())]}}},
            "configuration": {"root_module": {"variables": {name: {"description": text, "sensitive": True} for name, text in EPHEMERAL.items()}, "resources": [
                {"address": G.TASK, "mode": "managed", "depends_on": ["aws_iam_role_policy.ec2_deployment_state", *GRANTS_FIRST]},
                {"address": BACKSTOP, "mode": "managed", "expressions": {
                    "recurrence": {"constant_value": "15 0-6,22-23 * * *"}, "time_zone": {"constant_value": "Asia/Tokyo"}}},
                {"address": MEASUREMENT_BACKSTOP.split("[")[0], "mode": "managed", "expressions": {
                    "recurrence": {"constant_value": "30 0-11,16-23 * * *"}, "time_zone": {"constant_value": "Asia/Tokyo"}}}]}},
            "resource_changes": changes, "resource_drift": []}
    return plan


def change_of(plan, address):
    return next(r["change"] for r in plan["resource_changes"] if r["address"] == address)


def new_secret(plan, *addresses, by=1):
    """New values of secrets the plan otherwise keeps, as the provider plans them: the raised version alone."""
    for address in addresses:
        change = change_of(plan, address)
        change.update(actions=["update"], after_unknown={"has_value_wo": True, "tags": {}, "tags_all": {}})
        del change["after"]["has_value_wo"]
        change["after"]["value_wo_version"] += by
    return plan


def configuration_of(plan, address):
    return next(r for r in plan["configuration"]["root_module"]["resources"] if r["address"] == address)


def stored_entry(plan, address):
    return next(r for r in plan["prior_state"]["values"]["root_module"]["resources"] if r["address"] == address)


def refreshed(plan, address, **values):
    """Another value reported by AWS for a resource the plan leaves as it is."""
    entry = stored_entry(plan, address)
    entry["values"] = {**entry["values"], **values}
    change_of(plan, address).update(before=copy.deepcopy(entry["values"]), after=copy.deepcopy(entry["values"]))


def drift(plan, address, actions=("update",), **before):
    """The drift entry of a resource: the values the state held where they differ, and the ones AWS reports now."""
    after = copy.deepcopy(stored_entry(plan, address)["values"])
    plan["resource_drift"].append({"address": address, "change": {"actions": list(actions), "before": {**after, **before}, "after": after, "after_unknown": {}}})
    return plan


def left_by(plan, stage, *roles):
    """The drift of the roles in the plan after a step from `stage`: the state still held their policies of that stage."""
    for role in roles:
        drift(plan, role, inline_policy=inline(stored_entry(plan, role)["values"]["name"], stage))
    return plan


def statement(document, sid):
    return next(s for s in json.loads(document)["Statement"] if s["Sid"] == sid)


class GateCase(unittest.TestCase):
    """A plan is judged beside the revision the service runs: by default one with the settings of the template before the step."""

    @staticmethod
    def judged(plan, *read_back, revision=None):
        if revision is None:
            template = next((r["values"] for r in ((plan.get("prior_state") or {}).get("values") or {}).get("root_module", {}).get("resources", [])
                             if r["address"] == G.TASK), {"container_definitions": "[]"})
            revision = {"taskDefinition": {"taskDefinitionArn": REVISION_ARN, "containerDefinitions": json.loads(template["container_definitions"])}}
        return G.gate(plan, revision, *read_back)

    def passes(self, plan, *read_back, revision=None):
        try:
            return self.judged(plan, *read_back, revision=revision)
        except G.Rejected as error:
            self.fail("valid plan refused: %s" % error)

    def refuses(self, plan, prefix, *read_back, revision=None):
        with self.assertRaises(G.Rejected) as raised:
            self.judged(plan, *read_back, revision=revision)
        self.assertTrue(str(raised.exception).startswith(prefix), "refused with %r, not %r" % (str(raised.exception), prefix))


class StepTests(GateCase):
    """Each step, both ways, and the reviewed values it moves to."""

    def test_off_to_parameters(self):
        plan = build("off", "parameters")
        self.assertEqual(self.passes(plan), {"result": "PASS", "from": "off", "to": "parameters", "new_checkouts": None, "new_secrets": [],
                                             "add": 2, "change": 3, "destroy": 0})
        self.assertEqual(change_of(plan, G.TASK)["actions"], ["no-op"])
        # The standby may read the secrets before any revision names them, and still may on the way back.
        self.assertEqual(statement(change_of(plan, "aws_iam_role_policy.ec2_runtime_deployment")["after"]["policy"], "ReadDemoApplicationSecrets")["Resource"],
                         [DB, JWT] + SECRET_ARNS)
        after = change_of(plan, "aws_iam_role_policy.ecs_task_execution_runtime_secrets")["after"]["policy"]
        self.assertEqual(statement(after, "ReadApiRuntimeSecrets")["Resource"], [DB, JWT] + SECRET_ARNS)
        self.assertIn("X-Payjp-Webhook-Token", change_of(plan, G.ORIGIN_POLICY)["after"]["headers_config"][0]["headers"][0]["items"])

    def test_parameters_to_on(self):
        plan = build("parameters", "on")
        self.assertEqual(self.passes(plan), {"result": "PASS", "from": "parameters", "to": "on", "new_checkouts": "true", "new_secrets": [],
                                             "add": 1, "change": 0, "destroy": 1})
        task_change = change_of(plan, G.TASK)
        self.assertEqual([(task_change["before"][key], task_change["after"][key]) for key in UNSET], [("", None)] * len(UNSET))
        self.assertEqual([change_of(plan, address)["actions"] for address in (G.SERVICE, MEASUREMENT_TASK, MEASUREMENT_SERVICE)], [["no-op"]] * 3)
        api = next(c for c in json.loads(task_change["after"]["container_definitions"]) if c["name"] == "api")
        environment = {item["name"]: item["value"] for item in api["environment"]}
        self.assertEqual({k: v for k, v in environment.items() if k.startswith("APP_PAYMENT_")},
                         {"APP_PAYMENT_PROVIDER": "payjp", "APP_PAYMENT_PAYJP_MODE": "test", "APP_PAYMENT_PAYJP_DEMOTESTENABLED": "true",
                          "APP_PAYMENT_PAYJP_PUBLICKEY": PUBLIC_KEY, "APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED": "true"})

    def test_on_back_to_parameters(self):
        plan = build("on", "parameters")
        self.assertEqual(self.passes(plan), {"result": "PASS", "from": "on", "to": "parameters", "new_checkouts": None, "new_secrets": [],
                                             "add": 1, "change": 0, "destroy": 1})
        # Nothing is deleted: the service may run PAY.JP until the release.
        self.assertEqual([r["address"] for r in plan["resource_changes"] if r["change"]["actions"] == ["delete"]], [])

    def test_parameters_back_to_off(self):
        self.assertEqual(self.passes(build("parameters", "off")), {"result": "PASS", "from": "parameters", "to": "off", "new_checkouts": None,
                                                                   "new_secrets": [], "add": 0, "change": 3, "destroy": 2})

    def test_drain_and_back(self):
        drain = build("on", "on", new_checkouts=False)
        self.assertEqual(self.passes(drain), {"result": "PASS", "from": "on", "to": "on", "new_checkouts": "false", "new_secrets": [],
                                              "add": 1, "change": 0, "destroy": 1})
        self.passes(build("on", "on", new_checkouts=True, before_settings={"new_checkouts": "false"}))

    def test_a_new_secret_value(self):
        for stage, switch in (("parameters", None), ("on", "true")):
            for addresses in ([SECRET_KEY], [WEBHOOK_TOKEN], [SECRET_KEY, WEBHOOK_TOKEN]):
                with self.subTest(stage=stage, addresses=addresses):
                    self.assertEqual(self.passes(new_secret(build(stage, stage), *addresses)),
                                     {"result": "PASS", "from": stage, "to": stage, "new_checkouts": switch, "new_secrets": addresses,
                                      "add": 0, "change": len(addresses), "destroy": 0})
        # The second new value, and the drift every plan may find.
        plan = build("on", "on")
        for address in (SECRET_KEY, WEBHOOK_TOKEN):
            for side in ("before", "after"):
                change_of(plan, address)[side]["value_wo_version"] = 2
        self.passes(drift(new_secret(plan, SECRET_KEY), DATABASE, status="available"))

    def test_same_stage_without_change(self):
        for stage in STAGES:
            result = self.passes(build(stage, stage))
            self.assertEqual((result["add"], result["change"], result["destroy"]), (0, 0, 0), stage)

    def test_what_moves_between_two_plans_is_left(self):
        for before, after in (("off", "parameters"), ("parameters", "on"), ("on", "parameters"), ("parameters", "off"), ("on", "on")):
            expected = self.passes(build(before, after))
            everything = build(before, after)
            for address, old in MOVED.items():
                with self.subTest(step=(before, after), address=address):
                    self.assertEqual(self.passes(drift(build(before, after), address, **old), READ_BACK), expected)
                drift(everything, address, **old)
            drift(everything, SPOT_GROUP, desired_capacity=0)
            drift(everything, G.SERVICE, desired_count=0, task_definition=REVISION_ARN[:-1] + "6")
            if before != "on":
                left_by(everything, "off" if before == "parameters" else "parameters", HOST_ROLE)
            self.assertEqual(self.passes(everything, READ_BACK), expected)

    def test_the_two_capacities_up_and_down(self):
        for address, field in ((G.SERVICE, "desired_count"), (SPOT_GROUP, "desired_capacity")):
            for old, new in ((0, 1), (1, 0)):
                with self.subTest(address=address, old=old, new=new):
                    plan = build("parameters", "parameters")
                    refreshed(plan, address, **{field: new})
                    self.passes(drift(plan, address, **{field: old}))

    def test_the_roles_after_the_step_before(self):
        """Each step but the first follows one that changed policies, and so finds their roles moved."""
        for previous, before, after, roles in (
                ("off", "parameters", "on", (EXECUTION_ROLE, HOST_ROLE)), ("off", "parameters", "off", (EXECUTION_ROLE, HOST_ROLE)),
                ("off", "parameters", "parameters", (EXECUTION_ROLE, HOST_ROLE)),
                ("parameters", "off", "parameters", (EXECUTION_ROLE, HOST_ROLE)), ("parameters", "off", "off", (EXECUTION_ROLE, HOST_ROLE))):
            expected = self.passes(build(before, after))
            with self.subTest(step=(previous, before, after)):
                self.assertEqual(self.passes(left_by(build(before, after), previous, *roles)), expected)
            for role in roles:
                # One role alone: an apply that stopped half-way, and the one that finished it, stored the other already.
                with self.subTest(step=(previous, before, after), role=role):
                    self.assertEqual(self.passes(left_by(build(before, after), previous, role)), expected)

    def test_the_role_after_the_origin_bundle_apply(self):
        """That apply created one policy of the host's role (#187): the copy lacks it, and nothing else."""
        without = lambda stage: [item for item in inline("MOCK-ec2", stage) if item["name"] != "bundle"]
        for before, after in (("off", "parameters"), ("parameters", "on"), ("parameters", "off"), ("on", "parameters")):
            with self.subTest(step=(before, after)):
                self.assertEqual(self.passes(drift(build(before, after), HOST_ROLE, inline_policy=without(before))), self.passes(build(before, after)))
        # No single apply created that policy and changed another, or moved the execution role as well.
        self.refuses(drift(build("parameters", "on"), HOST_ROLE, inline_policy=without("off")), "PG4 role policies previous value")
        self.refuses(left_by(drift(build("parameters", "on"), HOST_ROLE, inline_policy=without("parameters")), "off", EXECUTION_ROLE), "PG4 role policies previous value")

    def test_the_roles_policies_in_another_order_and_spacing(self):
        plan = left_by(build("parameters", "on"), "off", EXECUTION_ROLE, HOST_ROLE)
        for entry in plan["resource_drift"]:
            before = entry["change"]["before"]
            before["inline_policy"] = [{**item, "policy": json.dumps(json.loads(item["policy"]), indent=2)} for item in reversed(before["inline_policy"])]
        self.passes(plan)

    def test_the_step_that_finishes_a_stopped_one(self):
        """Of the two policies the stopped step from off changed one: that role was moved by it alone."""
        plan = build("parameters", "parameters")
        address = "aws_iam_role_policy.ec2_runtime_deployment"
        values = {**stored_entry(plan, address)["values"], "policy": host_secrets_policy("off")}
        stored_entry(plan, address)["values"] = values
        change_of(plan, address).update(actions=["update"], before=copy.deepcopy(values))
        refreshed(plan, HOST_ROLE, inline_policy=inline("MOCK-ec2", "off"))
        self.passes(left_by(plan, "off", EXECUTION_ROLE))

    def test_the_step_that_undoes_one_that_is_not_released(self):
        """Stage on was applied and never released, or its release was taken back: the service runs the mock."""
        self.passes(build("on", "parameters"), revision=released("parameters"))
        self.passes(build("on", "on", new_checkouts=True, before_settings={"new_checkouts": "false"}), revision=released("on"))
        # A release between the last apply and this plan: the revision is in the drift of the service.
        for before, after in (("parameters", "on"), ("on", "parameters")):
            plan = drift(build(before, after), G.SERVICE, task_definition=REVISION_ARN[:-1] + "6")
            self.assertEqual(self.passes(plan), self.passes(build(before, after)))

    def test_one_field_of_it_alone(self):
        for address, old in MOVED.items():
            for field, value in old.items():
                if (address, field) != (LAST_GOOD, "value"):  # A new value is a new version too.
                    with self.subTest(address=address, field=field):
                        self.passes(drift(build("off", "parameters"), address, **{field: value}), READ_BACK)

    def test_the_read_back_is_needed_for_the_two_image_parameters_alone(self):
        plan = build("off", "parameters")
        for address in sorted(set(MOVED) - {DESIRED, LAST_GOOD}):
            drift(plan, address, **MOVED[address])
        self.passes(plan)
        self.passes(build("off", "parameters"), READ_BACK)


class RefusalTests(GateCase):
    """One violation at a time, each refused with its own code."""

    def test_plan_shape_and_status(self):
        self.refuses({}, "PJ plan shape")
        plan = build("off", "parameters")
        plan["errored"] = True
        self.refuses(plan, "PJ plan errored")
        plan = build("off", "parameters")
        plan["complete"] = False
        self.refuses(plan, "PJ plan errored")

    def test_a_secret_key_anywhere(self):
        for key in ("sk_test_MOCK00000000", "sk_live_MOCK00000000"):
            plan = build("off", "parameters")
            plan["variables"]["note"] = {"value": "x " + key}
            self.refuses(plan, "PJ secret key in the plan")

    def test_the_prefix_in_a_description_is_no_key(self):
        """The first real plan was refused for it (2026-12-25): the words are there, and only a key after the prefix counts."""
        self.assertIn("sk_test_", DESCRIPTIONS[SECRET_KEY])
        self.assertIn("sk_test_", EPHEMERAL["payjp_secret_key"])
        for before, after in (("off", "parameters"), ("parameters", "on")):
            self.assertGreaterEqual(json.dumps(build(before, after)).count("sk_test_"), 2)
            self.passes(build(before, after))
        for key in ("sk_test_0", "sk_live_z"):
            plan = build("off", "parameters")
            plan["configuration"]["root_module"]["variables"]["payjp_secret_key"]["description"] += key
            self.refuses(plan, "PJ secret key in the plan")

    def test_an_ephemeral_variable_is_there_without_its_value(self):
        for name in EPHEMERAL:
            plan = build("off", "parameters")
            del plan["variables"][name]
            self.passes(plan)
            for held in ({"value": "MOCK"}, {"value": ""}, {"value": None, "note": "MOCK"}, {}, None, "MOCK"):
                plan["variables"][name] = held
                self.refuses(plan, "PJ ephemeral variable in the plan " + name)

    def test_variables(self):
        plan = build("off", "parameters")
        plan["variables"]["payjp_demo_stage"]["value"] = "live"
        self.refuses(plan, "PJ stage variable")
        plan = build("off", "parameters")
        del plan["variables"]["payjp_demo_stage"]
        self.refuses(plan, "PJ stage variable")
        plan = build("off", "parameters")
        plan["variables"]["payjp_new_checkouts_enabled"]["value"] = "true"
        self.refuses(plan, "PJ switch variable")
        plan = build("parameters", "on")
        plan["variables"]["payjp_public_key"]["value"] = "pk_live_MOCK0000"
        self.refuses(plan, "PJ public key variable")

    def test_prior_state_of_no_stage(self):
        plan = build("parameters", "parameters")
        resources = plan["prior_state"]["values"]["root_module"]["resources"]
        resources[:] = [r for r in resources if r["address"] != "aws_ssm_parameter.payjp_webhook_token[0]"]
        self.refuses(plan, "PJ prior state")

    def test_two_steps_at_once(self):
        self.refuses(build("off", "on"), "PJ stage step")
        self.refuses(build("on", "off"), "PJ stage step")

    def test_another_resource_changed_moved_or_imported(self):
        plan = build("off", "parameters")
        change_of(plan, "aws_ssm_parameter.auth_jwt_secret")["actions"] = ["update"]
        self.refuses(plan, "PJ unexpected change aws_ssm_parameter.auth_jwt_secret")
        plan = build("off", "parameters")
        next(r for r in plan["resource_changes"] if r["address"] == G.ORIGIN_POLICY)["previous_address"] = "aws_cloudfront_origin_request_policy.old"
        self.refuses(plan, "PJ moved or imported")
        plan = build("off", "parameters")
        change_of(plan, "aws_ssm_parameter.payjp_secret_key[0]")["importing"] = {"id": "MOCK"}
        self.refuses(plan, "PJ moved or imported")
        plan = build("off", "parameters")
        plan["resource_changes"].append(copy.deepcopy(plan["resource_changes"][0]))
        self.refuses(plan, "PJ duplicate change")

    def test_drift(self):
        plan = build("off", "parameters")
        plan["resource_drift"] = [{"address": "aws_ssm_parameter.auth_jwt_secret", "change": {"actions": ["update"], "before": {}, "after": {"x": 1}}}]
        self.refuses(plan, "PJ drift aws_ssm_parameter.auth_jwt_secret")
        plan = build("off", "parameters")
        self.refuses(drift(plan, G.SERVICE, desired_count=0, name="other"), "PJ drift fields")
        plan = build("off", "parameters")
        self.refuses(drift(plan, G.SERVICE, actions=["delete"], desired_count=0), "PJ drift aws_ecs_service.api")
        # A revision of another family, or of the template itself: no release puts one there.
        for other in (TEMPLATE_ARN, REVISION_ARN.replace("ap-northeast-1", "us-east-1")):
            self.refuses(drift(build("off", "parameters"), G.SERVICE, task_definition=other), "RELEASED service revision")

    def test_drift_of_another_resource(self):
        """Also of the ones the cold standby gate accepts, or accepted in one mode, and a PAY.JP step cannot show. Of the
        roles, only the two a step grants more to may move."""
        measurement = {"aws_autoscaling_group.ecs_spot_measurement[0]", "aws_launch_template.ecs_spot_measurement[0]",
                       "aws_iam_role.ecs_spot_measurement[0]", "aws_iam_role.ecs_task_execution_measurement[0]"}
        self.assertEqual(set(G.COLD.DRIFT) - set(MOVED), measurement, "a new address of the shared allow-list: decide on it here too")
        others = measurement | set(G.COLD.P3A2_DRIFT_RULES) | set(G.COLD.P3A3_DRIFT_RULES) | set(G.COLD.P3A7_DRIFT_RULES) | {"aws_ssm_parameter.deploy_pending_migration_image_sha", "aws_db_instance.other"}
        for address in sorted(others):
            with self.subTest(address=address):
                plan = build("off", "parameters")
                plan["resource_drift"] = [{"address": address, "change": {"actions": ["update"], "before": {"start_time": "a"}, "after": {"start_time": "b"}}}]
                self.refuses(plan, "PJ drift " + address, READ_BACK)

    def test_another_capacity(self):
        for address, field in ((G.SERVICE, "desired_count"), (SPOT_GROUP, "desired_capacity")):
            for old, new in ((0, 2), (2, 0), (1, 2), (2, 1), (-1, 0), (None, 1), (1, None), (False, 1), (0, True), ("0", 1), (0, 1.0)):
                with self.subTest(address=address, old=old, new=new):
                    plan = build("parameters", "parameters")
                    refreshed(plan, address, **{field: new})
                    self.refuses(drift(plan, address, **{field: old}), "PJ drift capacity " + address)
            for other in ({"name": "other"}, {"min_size": 1}):
                with self.subTest(address=address, other=other):
                    self.refuses(drift(build("parameters", "parameters"), address, **{field: 0}, **other), "PJ drift fields " + address)
                    self.refuses(drift(build("parameters", "parameters"), address, **other), "PJ drift fields " + address)

    def test_a_role_moved_by_anything_else(self):
        def moved(role, edit, before="parameters", after="on", previous="off"):
            plan = left_by(build(before, after), previous, role)
            edit(plan["resource_drift"][0]["change"]["before"])
            return plan

        def item(values, name):
            return next(entry for entry in values["inline_policy"] if entry["name"] == name)

        def edited(name, edit):
            def mutate(values):
                document = json.loads(item(values, name)["policy"])
                edit(document["Statement"])
                item(values, name)["policy"] = json.dumps(document)
            return mutate

        for role, changed, other in ((EXECUTION_ROLE, "exec", "logs"), (HOST_ROLE, "runtime", "tls")):
            cases = {
                "one more grant": edited(changed, lambda s: s.append({"Sid": "Other", "Effect": "Allow", "Action": "s3:*", "Resource": "*"})),
                "one grant less": edited(changed, lambda s: s.pop()),
                "a wider action": edited(changed, lambda s: s[-1].update(Action="*")),
                "another resource": edited(changed, lambda s: s[0].update(Resource="MOCK-other")),
                "a policy no step changes": edited(other, lambda s: s[0].update(Resource="*")),
                "one more policy": lambda v: v["inline_policy"].append({"name": "added", "policy": policy([])}),
                "one policy less": lambda v: v["inline_policy"].remove(item(v, other)),
                "a renamed policy": lambda v: item(v, other).update(name="renamed"),
                "no policy": lambda v: v.update(inline_policy=[]),
            }
            for name, edit in cases.items():
                with self.subTest(name, role=role):
                    self.refuses(moved(role, edit), "PG4 role policies previous value")
            for field, value in {"assume_role_policy": "MOCK-other", "max_session_duration": 7200, "managed_policy_arns": ["MOCK"], "tags": {"Name": "other"}}.items():
                with self.subTest(field, role=role):
                    self.refuses(moved(role, lambda v: v.update({field: value})), "PG4 unexpected drift fields")

    def test_a_role_that_is_not_its_policies_now(self):
        """Someone granted the role more, or less, since the step before."""
        for role, name, other in ((EXECUTION_ROLE, "MOCK-execution", "logs"), (HOST_ROLE, "MOCK-ec2", "tls")):
            now = inline(name, "parameters")
            for case, values in {"one more policy": now + [{"name": "added", "policy": policy([])}], "one policy less": [i for i in now if i["name"] != other],
                                 "another document": [i if i["name"] != other else {**i, "policy": policy([])} for i in now]}.items():
                with self.subTest(case, role=role):
                    plan = build("parameters", "on")
                    refreshed(plan, role, inline_policy=values)
                    self.refuses(left_by(plan, "off", role), "PG4 role policies refreshed value")

    def test_a_role_moved_by_a_step_that_did_not_come_before(self):
        # Two steps back, or no step at all; and the step to or from on, which changes neither role.
        for role in (EXECUTION_ROLE, HOST_ROLE):
            self.refuses(left_by(build("on", "on"), "off", role), "PG4 role policies previous value")
            self.refuses(left_by(build("on", "parameters"), "off", role), "PG4 role policies previous value")

    def test_a_role_changed_by_the_plan(self):
        for role in (EXECUTION_ROLE, HOST_ROLE):
            plan = left_by(build("parameters", "on"), "off", role)
            change_of(plan, role)["actions"] = ["update"]
            self.refuses(plan, "PJ unexpected change " + role)
            plan = left_by(build("parameters", "on"), "off", role)
            plan["configuration"]["root_module"]["resources"].append({"address": role, "mode": "managed", "expressions": {"inline_policy": [{}]}})
            self.refuses(plan, "PG4 configured role policies")

    def test_another_field(self):
        """Alone, and next to the fields that may move."""
        others = {
            BACKSTOP: {"end_time": "2026-12-31T15:15:00Z", "autoscaling_group_name": "MOCK-other"},
            MEASUREMENT_BACKSTOP: {"end_time": "2026-12-31T15:30:00Z", "autoscaling_group_name": "MOCK-other"},
            DISTRIBUTION: {"status": "InProgress", "enabled": False, "web_acl_id": "OTHER", "aliases": [], "default_cache_behavior": [{"origin_request_policy_id": "OTHER"}]},
            DATABASE: {"engine_version_actual": "10.11.17", "engine_version": "10.6", "instance_class": "db.t4g.small", "allocated_storage": 30,
                       "backup_retention_period": 0, "deletion_protection": False, "publicly_accessible": True, "vpc_security_group_ids": ["sg-OTHER"]},
            ORIGIN: {"allocation_id": "eipalloc-OTHER", "public_ip": "192.0.2.20", "domain": "standard", "tags": {"Name": "other"}},
            HOST: {"ami": "ami-OTHER", "instance_type": "t3.medium", "iam_instance_profile": "other", "vpc_security_group_ids": ["sg-OTHER"], "private_ip": "10.0.0.6"},
            DESIRED: {"type": "SecureString", "tier": "Advanced", "tags": {"Name": "other"}},
            LAST_GOOD: {"type": "SecureString", "tier": "Advanced", "tags": {"Name": "other"}},
            POOL: {"mfa_configuration": "OFF", "deletion_protection": "INACTIVE", "admin_create_user_config": []},
        }
        codes = {DATABASE: "PJ drift fields " + DATABASE, DESIRED: IMAGE + DESIRED, LAST_GOOD: IMAGE + LAST_GOOD}
        self.assertEqual(set(others), set(MOVED))
        for address, fields in others.items():
            for field, value in fields.items():
                for moved in ({}, MOVED[address]):
                    with self.subTest(address=address, field=field, moved=sorted(moved)):
                        self.refuses(drift(build("off", "parameters"), address, **{**moved, field: value}), codes.get(address, "PG4 unexpected drift fields"), READ_BACK)
        # A field only one side has, and a refresh that changed nothing.
        self.refuses(drift(build("off", "parameters"), DATABASE, status="available", replica_mode="mounted"), "PJ drift fields " + DATABASE)
        self.refuses(drift(build("off", "parameters"), HOST, instance_state="running", other="x"), "PG4 drift object keys")
        for address in MOVED:
            self.refuses(drift(build("off", "parameters"), address), IMAGE + address if address in (DESIRED, LAST_GOOD) else "PG4 empty drift", READ_BACK)

    def test_the_database_version_also_after_the_cold_standby_gate_accepts_one(self):
        with mock.patch.dict(G.COLD.DRIFT, {DATABASE: [*G.COLD.DRIFT[DATABASE], "engine_version_actual"]}):
            self.passes(drift(build("off", "parameters"), DATABASE, **MOVED[DATABASE]))
            self.refuses(drift(build("off", "parameters"), DATABASE, engine_version_actual="10.11.17"), "PJ drift fields " + DATABASE)

    def test_gone_replaced_or_changed_by_the_plan(self):
        for address, old in MOVED.items():
            for actions in (["delete"], ["create"], ["delete", "create"], ["create", "delete"]):
                with self.subTest(address=address, actions=actions):
                    self.refuses(drift(build("off", "parameters"), address, actions=actions, **old),
                                 IMAGE + address if address in (DESIRED, LAST_GOOD) else "PG4 drift action/unknown", READ_BACK)
                    plan = build("off", "parameters")
                    change_of(plan, address)["actions"] = actions
                    self.refuses(plan, "PJ unexpected change " + address)
            # Not even in the fields that may move.
            plan = build("off", "parameters")
            change = change_of(plan, address)
            change["actions"], change["after"] = ["update"], {**change["after"], **old}
            self.refuses(plan, "PJ unexpected change " + address)

    def test_a_drift_that_does_not_end_at_the_refreshed_state(self):
        for address, old in MOVED.items():
            with self.subTest(address=address):
                plan = drift(build("off", "parameters"), address, **old)
                entry = plan["resource_drift"][0]["change"]
                entry["before"], entry["after"] = entry["after"], entry["before"]
                self.refuses(plan, IMAGE + address if address in (DESIRED, LAST_GOOD) else "PG4 drift refreshed no-op binding", READ_BACK)

    def test_the_backstop_times(self):
        for address, minute in ((BACKSTOP, "15"), (MEASUREMENT_BACKSTOP, "30")):
            def plan(old=MOVED[address]["start_time"], **now):
                result = build("off", "parameters")
                refreshed(result, address, **now)
                return drift(result, address, start_time=old)

            self.passes(plan())
            self.passes(plan(start_time="2026-12-22T15:%s:00Z" % minute))
            times = {"an hour later": "2026-12-22T16:%s:00Z", "before the plan": "2026-12-22T13:%s:00Z", "another minute": "2026-12-22T15:20:00Z",
                     "outside its hours": "2026-12-23T03:%s:00Z", "the next night": "2026-12-23T13:%s:00Z"}
            for name, value in times.items():
                with self.subTest(name, address=address):
                    self.refuses(plan(start_time=value.replace("%s", minute)), "PG4 backstop next occurrence")
            for name, value in {"not an occurrence": "2026-12-22T14:20:00Z", "outside its hours": "2026-12-22T03:%s:00Z", "after the plan": "2026-12-22T16:%s:00Z"}.items():
                with self.subTest("from " + name, address=address):
                    self.refuses(plan(old=value.replace("%s", minute)), "PG4 backstop next occurrence")
            for field, value in {"recurrence": minute + " * * * *", "time_zone": "Etc/UTC", "min_size": 1, "max_size": 3, "desired_capacity": 1,
                                 "end_time": "2026-12-31T15:15:00Z"}.items():
                with self.subTest("AWS holds another " + field, address=address):
                    self.refuses(plan(**{field: value}), "PG4 backstop schedule contract")
            configured = plan()
            configuration_of(configured, address.split("[")[0])["expressions"]["start_time"] = {"constant_value": "2026-12-22T15:15:00Z"}
            self.refuses(configured, "PG4 backstop unconfigured time")

    def test_the_two_image_parameters(self):
        moved = lambda address=DESIRED, **old: drift(build("off", "parameters"), address, **old)
        for address, version in ((DESIRED, 8), (LAST_GOOD, 3)):
            self.passes(moved(address, version=version), READ_BACK)
            self.passes(moved(address, value="b" * 40, version=version), READ_BACK)
            for name, old in {"another SHA at the same version": {"value": "b" * 40}, "a version that went down": {"version": 10},
                              "a version that is not a number": {"version": "8"}, "no SHA": {"value": "latest", "version": version}}.items():
                with self.subTest(name, address=address):
                    self.refuses(moved(address, **old), "RELEASED ", READ_BACK)
            self.refuses(drift(moved(address, version=version), address, version=version), "RELEASED " + address + " drift duplicate", READ_BACK)
            # What AWS holds right before the plan: needed for this drift, and judged whenever it is given.
            self.refuses(moved(address, version=version), "P3C1 desired read-back format")
        for plan in (moved(version=8), build("off", "parameters")):
            for value in ("", SHA, SHA + "@", SHA + "@09", "latest@9"):
                self.refuses(plan, "P3C1 desired read-back format", value)
            for value in ("b" * 40 + "@9", SHA + "@8", SHA + "@10"):
                self.refuses(plan, "P3C1 desired read-back", value)
        for address in (DESIRED, LAST_GOOD):
            plan = moved(DESIRED if address == LAST_GOOD else LAST_GOOD, version=2)
            resources = plan["prior_state"]["values"]["root_module"]["resources"]
            resources[:] = [r for r in resources if r["address"] != address]
            self.refuses(plan, "PJ desired image state", READ_BACK)

    def test_parameter_shapes(self):
        secret = "aws_ssm_parameter.payjp_secret_key[0]"
        cases = [
            (lambda c: c["after"].update(name="/ec-portfolio/demo/payjp/other"), "PJ parameter shape"),
            (lambda c: c["after"].update(type="String"), "PJ parameter shape"),
            (lambda c: c["after"].update(tier="Advanced"), "PJ parameter shape"),
            (lambda c: c["after"].update(insecure_value="MOCK"), "PJ parameter written value"),
            (lambda c: c["after"].update(key_id="alias/MOCK"), "PJ secret settings"),
            (lambda c: c["after"].update(allowed_pattern=".*"), "PJ secret settings"),
            (lambda c: c["after"].update(value_wo_version=0), "PJ secret version"),
            (lambda c: c["after"].update(value_wo_version=True), "PJ secret version"),
            (lambda c: c["after"].update(value="MOCK-token-in-the-plan"), "PJ secret value in the plan"),
            (lambda c: c.update(actions=["update"]), "PJ parameter create"),
        ]
        for mutate, prefix in cases:
            plan = build("off", "parameters")
            mutate(change_of(plan, secret))
            self.refuses(plan, prefix)

    def test_parameter_lifecycle(self):
        plan = build("parameters", "off")
        change_of(plan, "aws_ssm_parameter.payjp_secret_key[0]")["actions"] = ["no-op"]
        self.refuses(plan, "PJ parameter delete")
        plan = build("off", "off")
        plan["resource_changes"].append({"address": "aws_ssm_parameter.payjp_secret_key[0]", "mode": "managed",
                                         "change": {"actions": ["create"], "before": None, "after": {}}})
        self.refuses(plan, "PJ parameter outside its stage")
        plan = build("parameters", "parameters")
        plan["resource_changes"] = [r for r in plan["resource_changes"] if r["address"] != "aws_ssm_parameter.payjp_secret_key[0]"]
        self.refuses(plan, "PJ parameter missing")

    def test_a_kept_parameter_without_a_change(self):
        plan = build("on", "on")
        change_of(plan, SECRET_KEY)["actions"] = ["update"]
        self.refuses(plan, "PJ parameter no-op")

    def test_new_secret_values_that_are_refused(self):
        for stage in ("parameters", "on"):
            for address in (SECRET_KEY, WEBHOOK_TOKEN):
                for by, code in ((2, "PJ secret version step"), (-1, "PJ secret version"), (0, "PJ parameter fields")):
                    with self.subTest(stage=stage, address=address, by=by):
                        self.refuses(new_secret(build(stage, stage), address, by=by), code)
                for mutate, code in (
                        (lambda c: c.update(actions=["delete", "create"]), "PJ parameter update"),
                        (lambda c: c.update(actions=["no-op"]), "PJ parameter update"),
                        (lambda c: c["after_unknown"].update(value_wo_version=True), "PJ parameter unknown"),
                        (lambda c: c["after_unknown"].update(version=True), "PJ parameter unknown"),
                        (lambda c: c["after"].update(description="other"), "PJ parameter fields"),
                        (lambda c: c["after"].update(tags={"Name": "other"}), "PJ parameter fields"),
                        (lambda c: c["after"].update(key_id="alias/MOCK"), "PJ secret settings"),
                        (lambda c: c["before"].update(value_wo_version=None), "PJ secret version step"),
                        (lambda c: c["after"].pop("value_wo_version"), "PJ secret version")):
                    plan = new_secret(build(stage, stage), address)
                    mutate(change_of(plan, address))
                    with self.subTest(stage=stage, address=address, code=code):
                        self.refuses(plan, code)
        # From 2 to 1: the plan was made without the version the last one raised.
        plan = build("on", "on")
        change_of(plan, SECRET_KEY)["before"]["value_wo_version"] = change_of(plan, SECRET_KEY)["after"]["value_wo_version"] = 2
        self.refuses(new_secret(plan, SECRET_KEY, by=-1), "PJ secret version step")

    def test_a_new_secret_value_comes_alone(self):
        alone = "PJ secret change with another change"
        self.refuses(new_secret(build("parameters", "on"), SECRET_KEY), alone)
        self.refuses(new_secret(build("on", "parameters"), WEBHOOK_TOKEN), alone)
        self.refuses(new_secret(build("on", "on", new_checkouts=False), SECRET_KEY), alone)
        self.refuses(new_secret(build("on", "on", public_key="pk_test_OTHER", before_settings={"public_key": PUBLIC_KEY}), SECRET_KEY), alone)
        plan = new_secret(build("on", "on"), SECRET_KEY)
        change_of(plan, "aws_ssm_parameter.auth_jwt_secret")["actions"] = ["update"]
        self.refuses(plan, "PJ unexpected change")

    def test_a_secret_value_is_never_repeated(self):
        """A plan that does hold a value is refused, and the refusal names the parameter only."""
        value = "MOCK-value-of-a-secret-000"
        for address in (SECRET_KEY, WEBHOOK_TOKEN):
            for mutate, code in ((lambda c: c["after"].update(value=value), "PJ secret value in the plan " + address),
                                 (lambda c: c["after"].update(value_wo=value), "PJ parameter written value " + address),
                                 (lambda c: c["after"].update(insecure_value=value), "PJ parameter written value " + address),
                                 (lambda c: c["before"].update(value=value), "PJ parameter fields " + address),
                                 (lambda c: c["before"].update(value_wo="sk_test_" + value), "PJ secret key in the plan")):
                plan = new_secret(build("on", "on"), address)
                mutate(change_of(plan, address))
                with self.subTest(address=address, code=code), tempfile.TemporaryDirectory() as directory:
                    saved = Path(directory, "plan.json")
                    saved.write_text(json.dumps(plan))
                    revision = Path(directory, "revision.json")
                    revision.write_text(json.dumps(released("on")))
                    out, err = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        self.assertEqual(G.main(["payjp-plan-gate.py", str(saved), str(revision)]), 1)
                    self.assertEqual((out.getvalue(), err.getvalue()), ("", "REFUSED: %s\n" % code))

    def test_policies(self):
        address = "aws_iam_role_policy.ecs_task_execution_runtime_secrets"

        def edit_statement(sid, edit):
            def mutate(change):
                document = json.loads(change["after"]["policy"])
                edit(next(s for s in document["Statement"] if s["Sid"] == sid))
                change["after"]["policy"] = json.dumps(document)
            return mutate

        cases = [
            (edit_statement("ReadApiRuntimeSecrets", lambda s: s.update(Resource=[DB, JWT, SECRET_ARNS[0]])), "PJ policy resources"),
            (edit_statement("ReadApiRuntimeSecrets", lambda s: s.update(Resource=[DB, JWT] + SECRET_ARNS[::-1])), "PJ policy resources"),
            (edit_statement("ReadApiRuntimeSecrets", lambda s: s.update(Resource=[DB, JWT] + SECRET_ARNS + DEPLOYMENT_STATE[:1])), "PJ policy resources"),
            (edit_statement("ReadApiRuntimeSecrets", lambda s: s.update(Resource=[JWT] + SECRET_ARNS)), "PJ policy resources"),
            (edit_statement("ReadApiRuntimeSecrets", lambda s: s.update(Action=["ssm:GetParameters", "ssm:GetParameter"])), "PJ policy statement fields"),
            (edit_statement("WriteApiTaskLogs", lambda s: s.update(Resource="*")), "PJ policy other statement"),
            (lambda c: c["after"].update(policy=json.dumps({"Version": "2012-10-17", "Statement": json.loads(c["after"]["policy"])["Statement"][:2]})),
             "PJ policy statements"),
            (lambda c: c["after"].update(policy=json.dumps({"Version": "2008-10-17", "Statement": json.loads(c["after"]["policy"])["Statement"]})),
             "PJ policy document"),
            (lambda c: c["after"].update(role="MOCK-other"), "PJ policy attributes"),
            (lambda c: c["after_unknown"].update(policy=True), "PJ policy unknown"),
            (lambda c: c["after"].update(policy="not json"), "PJ policy after"),
            (lambda c: c.update(actions=["no-op"]), "PJ policy action"),
        ]
        for mutate, prefix in cases:
            plan = build("off", "parameters")
            mutate(change_of(plan, address))
            self.refuses(plan, prefix)
        # The host's role too, from the same stage on: without the grant the standby could not follow a release of stage on.
        host = "aws_iam_role_policy.ec2_runtime_deployment"
        for before, after, wrong in (("off", "parameters", "off"), ("parameters", "on", "off"), ("on", "parameters", "off"), ("parameters", "off", "parameters")):
            plan = build(before, after)
            change = change_of(plan, host)
            change["after"]["policy"] = host_secrets_policy(wrong)
            change["actions"] = ["update"]
            self.refuses(plan, "PJ policy resources " + host)
        plan = build("parameters", "on")
        change = change_of(plan, host)
        document = json.loads(change["after"]["policy"])
        document["Statement"].append(copy.deepcopy(document["Statement"][0]))
        change["after"]["policy"] = json.dumps(document)
        self.refuses(plan, "PJ policy duplicate Sid")
        plan = build("parameters", "on")
        plan["resource_changes"] = [r for r in plan["resource_changes"] if r["address"] != host]
        self.refuses(plan, "PJ policy missing")
        # The policy with the standby's read of the revision is not a step's to change.
        plan = build("parameters", "on")
        change_of(plan, "aws_iam_role_policy.ec2_deployment_state")["actions"] = ["update"]
        self.refuses(plan, "PJ unexpected change")

    def test_malformed_documents(self):
        plan = build("off", "parameters")
        change_of(plan, "aws_iam_role_policy.ecs_task_execution_runtime_secrets")["after"]["policy"] = json.dumps({"Version": "2012-10-17"})
        self.refuses(plan, "PJ policy after aws_iam_role_policy.ecs_task_execution_runtime_secrets shape")
        plan = build("off", "parameters")
        change_of(plan, "aws_iam_role_policy.ecs_task_execution_runtime_secrets")["after"]["policy"] = json.dumps([])
        self.refuses(plan, "PJ policy after aws_iam_role_policy.ecs_task_execution_runtime_secrets shape")

        def definitions(edit):
            plan = build("parameters", "on")
            change = change_of(plan, G.TASK)
            change["after"]["container_definitions"] = json.dumps(edit(json.loads(change["after"]["container_definitions"])))
            return plan
        self.refuses(definitions(lambda items: items[1]), "PJ task after")
        self.refuses(definitions(lambda items: items + [{"image": "x"}]), "PJ task after")
        self.refuses(definitions(lambda items: items + [copy.deepcopy(items[1])]), "PJ task after")

        def duplicate_environment(items):
            items[1]["environment"].append(copy.deepcopy(items[1]["environment"][0]))
            return items
        self.refuses(definitions(duplicate_environment), "PJ task after environment")

    def test_the_arn_prefix(self):
        plan = build("off", "parameters")
        for entry in plan["prior_state"]["values"]["root_module"]["resources"]:
            if entry["address"] == "aws_iam_role_policy.ec2_runtime_deployment":
                entry["values"]["policy"] = entry["values"]["policy"].replace("000000000000", "111111111111", 1)
        self.refuses(plan, "PJ parameter ARN prefix")
        plan = build("off", "parameters")
        for entry in plan["prior_state"]["values"]["root_module"]["resources"]:
            if entry["address"] in G.POLICIES:
                entry["values"]["policy"] = entry["values"]["policy"].replace(":parameter/ec-portfolio/demo/", ":parameter/other/")
        self.refuses(plan, "PJ parameter ARN prefix")

    def test_origin_policy(self):
        def edit_items(edit):
            return lambda c: edit(c["after"]["headers_config"][0]["headers"][0]["items"])
        cases = [
            (edit_items(lambda items: items.remove("X-Payjp-Webhook-Token")), "PJ origin headers"),
            (edit_items(lambda items: items.append("Cookie")), "PJ origin headers"),
            (edit_items(lambda items: items.remove("Authorization")), "PJ origin headers"),
            (edit_items(lambda items: items.append("Accept")), "PJ origin headers after"),
            (lambda c: c["after"]["headers_config"][0].update(header_behavior="allViewer"), "PJ origin header behavior"),
            (lambda c: c["after"].update(cookies_config=[{"cookie_behavior": "all", "cookies": []}]), "PJ origin policy attributes"),
            (lambda c: c["after"].update(headers_config=[]), "PJ origin headers after"),
            (lambda c: c.update(actions=["no-op"]), "PJ origin policy action"),
        ]
        for mutate, prefix in cases:
            plan = build("off", "parameters")
            mutate(change_of(plan, G.ORIGIN_POLICY))
            self.refuses(plan, prefix)
        plan = build("on", "on")
        change = change_of(plan, G.ORIGIN_POLICY)
        change["after"]["headers_config"][0]["headers"][0]["items"].remove("X-Payjp-Webhook-Token")
        change["actions"] = ["update"]
        self.refuses(plan, "PJ origin headers")
        plan = build("off", "parameters")
        plan["resource_changes"] = [r for r in plan["resource_changes"] if r["address"] != G.ORIGIN_POLICY]
        self.refuses(plan, "PJ origin policy missing")

    def test_task_definition(self):
        def edit_api(edit):
            def mutate(change):
                definitions = json.loads(change["after"]["container_definitions"])
                edit(next(c for c in definitions if c["name"] == "api"), definitions)
                change["after"]["container_definitions"] = json.dumps(definitions)
            return mutate

        def set_environment(name, value):
            def edit(api, _):
                api["environment"] = [item for item in api["environment"] if item["name"] != name] + ([{"name": name, "value": value}] if value is not None else [])
            return edit

        cases = [
            (edit_api(set_environment("APP_PAYMENT_PAYJP_MODE", "live")), "PJ task payment environment"),
            (edit_api(set_environment("APP_PAYMENT_PAYJP_DEMOTESTENABLED", None)), "PJ task payment environment"),
            (edit_api(set_environment("APP_PAYMENT_PAYJP_LOCALTESTENABLED", "true")), "PJ task payment environment"),
            (edit_api(set_environment("APP_PAYMENT_PAYJP_PUBLICKEY", "pk_test_OTHER")), "PJ task payment environment"),
            (edit_api(set_environment("SPRING_PROFILES_ACTIVE", "local")), "PJ task environment kept"),
            (edit_api(set_environment("APP_PAYMENT_PAYJP_SECRETKEY", "MOCK-inline")), "PJ task payment environment"),
            (edit_api(lambda api, _: api.update(image=api["image"][:-1] + "b")), "PJ task api settings"),
            (edit_api(lambda api, _: api.update(secrets=[s for s in api["secrets"] if s["name"] != "APP_PAYMENT_PAYJP_WEBHOOKTOKEN"])), "PJ task payment secrets"),
            (edit_api(lambda api, _: api.update(secrets=[s if s["name"] != "APP_PAYMENT_PAYJP_SECRETKEY" else {**s, "valueFrom": DB}
                                                          for s in api["secrets"]])), "PJ task payment secrets"),
            (edit_api(lambda api, _: api.update(secrets=[s for s in api["secrets"] if s["name"] != "DB_PASSWORD"])), "PJ task secrets kept"),
            (edit_api(lambda api, _: api["environment"].append({"name": "X", "value": "1", "extra": True})), "PJ task after environment"),
            (edit_api(lambda api, definitions: definitions[0].update(user="0:0")), "PJ task other container"),
            (edit_api(lambda api, definitions: definitions.append({"name": "sidecar"})), "PJ task containers"),
            (lambda c: c["after"].update(execution_role_arn="arn:aws:iam::000000000000:role/other"), "PJ task settings"),
            (lambda c: c["after_unknown"].update(container_definitions=True), "PJ task unknown"),
            (lambda c: c["after"].update(container_definitions="[{]"), "PJ task after"),
            (lambda c: c.update(actions=["update"]), "PJ task replace"),
        ]
        for mutate, prefix in cases:
            plan = build("parameters", "on")
            mutate(change_of(plan, G.TASK))
            self.refuses(plan, prefix)

    def test_task_settings_that_are_not_configured(self):
        def settings(before, after, key, step=("parameters", "on")):
            plan = build(*step)
            change = change_of(plan, G.TASK)
            for values in (stored_entry(plan, G.TASK)["values"], change["before"]):
                values[key] = before
            change["after"].pop(key)
            if after != "left to the apply":
                change["after"][key] = after
            else:
                change["after_unknown"][key] = True
            return plan

        for key in UNSET:
            for before, after in (("512", None), ("", "512"), (None, ""), ("", "left to the apply"), ("512", "256")):
                with self.subTest(key, before=before, after=after):
                    self.refuses(settings(before, after, key), "PJ task settings")
            self.passes(settings("512", "512", key))
            # A task the plan does not replace has nothing to plan again.
            self.refuses(settings("", None, key, step=("on", "on")), "PJ task settings")
        # No other setting may turn from "" to null.
        for key in sorted(set(G.TASK_SETTINGS) - set(UNSET)):
            with self.subTest(key):
                self.refuses(settings("", None, key), "PJ task settings")

    def test_the_empty_lists_aws_adds_to_a_stored_container(self):
        def lists(name, key, before, after=None, step=("parameters", "on")):
            plan = build(*step)
            for values, value in ((stored_entry(plan, G.TASK)["values"], before), (change_of(plan, G.TASK)["before"], before), (change_of(plan, G.TASK)["after"], after)):
                definitions = json.loads(values["container_definitions"])
                container = next(c for c in definitions if c["name"] == name)
                container.pop(key, None)
                container.update({key: value} if value is not None else {})
                values["container_definitions"] = json.dumps(definitions)
            return plan

        for name, code in (("valkey", "PJ task other container"), ("api", "PJ task api settings")):
            for key in ("mountPoints", "systemControls", "volumesFrom"):
                with self.subTest(name, key=key):
                    self.passes(lists(name, key, []))
                    self.passes(lists(name, key, [], []))
                    # Something in it that the plan drops, or that the plan adds.
                    self.refuses(lists(name, key, [{"MOCK": "x"}]), code)
                    self.refuses(lists(name, key, [], [{"MOCK": "x"}]), code)
                    self.refuses(lists(name, key, None, []), code)
                    # A task the plan does not replace has nothing to plan again.
                    self.refuses(lists(name, key, [], step=("on", "on")), code)
            # No other list, and no other empty value.
            for key, value in (("portMappings", []), ("dependsOn", []), ("command", []), ("mountPoints", ""), ("mountPoints", {})):
                with self.subTest(name, key=key, value=value):
                    self.refuses(lists(name, key, value), code)

    def test_the_measurement_task_never_changes(self):
        for step in (("parameters", "on"), ("on", "parameters")):
            for address, actions in ((MEASUREMENT_TASK, ["delete", "create"]), (MEASUREMENT_TASK, ["create", "delete"]), (MEASUREMENT_SERVICE, ["update"])):
                plan = build(*step)
                change_of(plan, address)["actions"] = actions
                with self.subTest(address, step=step, actions=actions):
                    self.refuses(plan, "PJ unexpected change " + address)

    def test_on_needs_a_standby_that_can_follow(self):
        """The grant to read the service's revision comes with another apply; before it, on would leave the standby on the mock."""
        def without(plan, edit):
            for values in [r["values"] for r in plan["prior_state"]["values"]["root_module"]["resources"] if r["address"] == G.HOST_STATE] + \
                          [change_of(plan, G.HOST_STATE)[side] for side in ("before", "after")]:
                document = json.loads(values["policy"])
                document["Statement"] = [statement for statement in map(edit, document["Statement"]) if statement]
                values["policy"] = json.dumps(document)
            return plan

        gone = lambda statement: None if statement["Sid"] == "ReadApiSettings" else statement
        denied = lambda statement: {**statement, "Effect": "Deny"} if statement["Sid"] == "ReadApiSettings" else statement
        for change in (gone, denied):
            self.refuses(without(build("parameters", "on"), change), "PJ standby cannot read the settings of the service")
        # The other steps do not need it: the drain and the way back stay open.
        for step in (("off", "parameters"), ("on", "on"), ("on", "parameters"), ("parameters", "off")):
            self.passes(without(build(*step), gone))

    def test_the_service_never_changes(self):
        """A step moves the template; the service gets it with a release."""
        for step in (("off", "parameters"), ("parameters", "on"), ("on", "parameters"), ("on", "on")):
            plan = build(*step)
            change_of(plan, G.SERVICE)["actions"] = ["update"]
            self.refuses(plan, "PJ unexpected change " + G.SERVICE)
        for address in (G.SERVICE, G.TASK):
            plan = build("parameters", "on")
            plan["resource_changes"] = [r for r in plan["resource_changes"] if r["address"] != address]
            if address == G.TASK:
                self.refuses(plan, "PJ task missing")
            resources = plan["prior_state"]["values"]["root_module"]["resources"]
            resources[:] = [r for r in resources if r["address"] != address]
            self.refuses(plan, "PJ task missing" if address == G.SERVICE else "PJ before the release workflow")
        plan = build("parameters", "parameters")
        change_of(plan, G.TASK)["actions"] = ["delete", "create"]
        self.refuses(plan, "PJ task no-op")
        # The state Terraform had while it put its own task definition on the service.
        plan = build("parameters", "on")
        plan["prior_state"]["values"]["root_module"]["resources"].append(resource("aws_ecs_task_definition.api", task("parameters")))
        self.refuses(plan, "PJ before the release workflow")

    def test_a_step_waits_for_the_release_of_the_one_before(self):
        late = "PJ step before not released"
        # Back from on, applied and not released: the service still runs PAY.JP, so its secrets and grants stay.
        self.refuses(build("parameters", "off"), late, revision=released("on"))
        self.refuses(build("parameters", "parameters"), late, revision=released("on"))
        # Stage on not released: no drain on top of it, and no new secret.
        self.refuses(build("on", "on", new_checkouts=False), late, revision=released("parameters"))
        self.refuses(new_secret(build("on", "on"), SECRET_KEY), late, revision=released("parameters"))
        # Not a payment setting: another change of the template waits for its release.
        for edit in (lambda api: api["environment"].append({"name": "OTHER", "value": "x"}), lambda api: api["secrets"].pop(),
                     lambda api: api["environment"].pop(), lambda api: api["secrets"][0].update(valueFrom=SECRET_ARNS[0])):
            revision = released("parameters")
            edit(revision["taskDefinition"]["containerDefinitions"][1])
            self.refuses(build("parameters", "on"), late, revision=revision)

    def test_the_revision_is_the_one_of_the_service(self):
        plan = lambda: build("parameters", "on")
        for arn in (REVISION_ARN[:-1] + "6", TEMPLATE_ARN, None):
            self.refuses(plan(), "PJ revision of the service", revision=released("parameters", arn=arn))
        for revision in ([], {}, {"taskDefinition": None}, {"taskDefinition": {"taskDefinitionArn": REVISION_ARN}}):
            self.refuses(plan(), "PJ revision shape", revision=revision)
        for definitions in ([], released("parameters")["taskDefinition"]["containerDefinitions"][:1], [{"image": "x"}]):
            self.refuses(plan(), "PJ revision containers", revision={"taskDefinition": {"taskDefinitionArn": REVISION_ARN, "containerDefinitions": definitions}})
        missing = plan()
        for values in [r["values"] for r in missing["prior_state"]["values"]["root_module"]["resources"] if r["address"] == G.SERVICE]:
            del values["task_definition"]
        self.refuses(missing, "PJ revision of the service", revision=released("parameters", arn=None))

    def test_the_template_waits_for_the_grants(self):
        for name in GRANTS_FIRST:
            plan = build("parameters", "on")
            configuration_of(plan, G.TASK)["depends_on"].remove(name)
            self.refuses(plan, "PJ template order")
        plan = build("parameters", "on")
        del plan["configuration"]
        self.refuses(plan, "PJ template order")

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as directory:
            def written(name, value):
                path = Path(directory, name + ".json")
                path.write_text(json.dumps(value))
                return str(path)
            run = lambda *args: subprocess.run([sys.executable, "-I", "-B", str(GATE_PATH), *args], capture_output=True, text=True)
            off, mock_running = written("off", released("off")), written("parameters", released("parameters"))
            passed = run(written("good", build("off", "parameters")), off)
            self.assertEqual((passed.returncode, json.loads(passed.stdout)["result"]), (0, "PASS"))
            refused = run(written("bad", build("off", "on")), off)
            self.assertEqual((refused.returncode, refused.stderr.strip()), (1, "REFUSED: PJ stage step"))
            refused = run(written("late", build("on", "on", new_checkouts=False)), mock_running)
            self.assertEqual((refused.returncode, refused.stderr.strip()), (1, "REFUSED: PJ step before not released"))
            moved = written("moved", drift(build("off", "parameters"), DESIRED, version=8))
            self.assertEqual(run(moved, off, READ_BACK).returncode, 0)
            self.assertEqual((run(moved, off).returncode, run(moved, off, SHA + "@8").returncode), (1, 1))
            self.assertEqual((run().returncode, run(moved).returncode, run(moved, off, READ_BACK, "x").returncode), (2, 2, 2))
            missing = str(Path(directory, "missing.json"))
            self.assertEqual((run(missing, off).returncode, run(moved, missing, READ_BACK).returncode), (1, 1))


class SourceTests(unittest.TestCase):
    def test_the_two_roles_policies_are_the_ones_of_the_source(self):
        """Every aws_iam_role_policy of the two roles in the Demo root, by address and name: the list the release and the
        cognito modes of the cold standby gate hold a moved role to."""
        found, attached = {role: {} for role in G.ROLES}, 0
        for path in sorted(HERE.parent.glob("*.tf")):
            text = path.read_text()
            attached += len(re.findall(r"^ +role += aws_iam_role\.(?:ec2|ecs_task_execution)\.", text, re.M))
            for address, name, role in re.findall(
                    r'^resource "aws_iam_role_policy" "([^"]+)" \{\n  name += "([^"]+)"\n  role += (aws_iam_role\.(?:ec2|ecs_task_execution))\.id\n', text, re.M):
                found[role]["aws_iam_role_policy." + address] = name
        self.assertEqual(found, G.ROLES)
        # Whatever else names one of the two roles, written another way or of another kind: the host's instance profile alone.
        self.assertEqual(attached, sum(map(len, found.values())) + 1)


def mutation():
    """Every check() made always true, each rule of the cold standby gate left out, and the parts of the two rules with
    more than one condition, one at a time: the tests must fail on each. The mutants of the shared rules themselves, the
    stage before and what it leaves in the two roles included, are in cold-standby-plan-test.py."""
    source = GATE_PATH.read_text()
    sites = [match.start() for match in re.finditer(r"\bcheck\(", source) if not source[:match.start()].endswith("def ")]
    mutants = [(start, start + len("check("), "check(True or ") for start in sites]
    for call, instead in (("    COLD.drift_check(rest, COLD.payjp_role_rules(values, before_stage, arns, roles))", "    pass"), ("COLD.p3c1_desired(rest, prior, read_back)",
                          '{**rest, "resource_drift": [drift for drift in shared if drift["address"] not in (COLD.P3C1_DESIRED, COLD.P3C1_LAST_GOOD)]}'),
                          # A release since the last apply, and the settings the service may run: those before alone, those after alone.
                          ("COLD.released_service(plan)", "plan"), ("    return old_settings, new_settings", "    return old_settings, old_settings"),
                          ("    return old_settings, new_settings", "    return new_settings, new_settings"),
                          # The settings the configuration leaves out: any setting, any value before, any empty one after, any plan.
                          ("key in unset and ", ""), ('before.get(key) == "" and ', ""), ('after.get(key, "") is None', "not after.get(key)"),
                          (' if task_change["actions"] != ["no-op"] else frozenset()', ""),
                          # The lists AWS adds: any key, any content, one the plan has too, any plan.
                          ("key in COLD.API_AWS_DEFAULTS and ", ""), ("value == [] and ", ""), (" and key not in planned", ""),
                          ('if task_change["actions"] != ["no-op"]:', "if True:"),
                          # The standby's grant: a denied one, and asked for in every step.
                          ('statement.get("Effect") == "Allow" and ', ""), ('    if stage == "on" and before_stage != "on":\n        judge_standby(prior)', "    judge_standby(prior)"),
                          # A key: the prefix alone, one of the two kinds. An ephemeral variable: any name listed, any value.
                          ('sk_(test|live)_[A-Za-z0-9]"', 'sk_(test|live)_"'), ("(test|live)", "(test)"), ("(test|live)", "(live)"),
                          ('raw.get(ephemeral, {"value": None}) == {"value": None}', "ephemeral not in raw"),
                          ('raw.get(ephemeral, {"value": None}) == {"value": None}', "not (raw.get(ephemeral) or {}).get('value')"),
                          # The two capacities: any number, any type.
                          ("set(values) == {0, 1}", "True"), ("all(type(value) is int for value in values) and ", "")):
        assert source.count(call) == 1, call
        mutants.append((source.index(call), source.index(call) + len(call), instead))
    survivors = []
    with tempfile.TemporaryDirectory() as directory:
        mutant = Path(directory, "payjp-plan-gate.py")
        # The gate loads its neighbour; through the link, that one finds its own files.
        Path(directory, "cold-standby-plan-gate.py").symlink_to(HERE / "cold-standby-plan-gate.py")
        for start, end, instead in mutants:
            mutant.write_text(source[:start] + instead + source[end:])
            result = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve())],
                                    env={**os.environ, "PAYJP_GATE": str(mutant)}, capture_output=True, text=True)
            if result.returncode == 0:
                line = source.count("\n", 0, start) + 1
                survivors.append("line %d: %s" % (line, source.splitlines()[line - 1].strip()))
    print("PJ mutants: %d/%d killed" % (len(mutants) - len(survivors), len(mutants)))
    for survivor in survivors:
        print("  survived " + survivor)
    return not survivors


if __name__ == "__main__":
    mutate = "--mutation" in sys.argv[1:]
    result = unittest.main(argv=[sys.argv[0]], exit=False, verbosity=1).result
    if not result.wasSuccessful():
        sys.exit(1)
    if mutate and not mutation():
        sys.exit(1)
