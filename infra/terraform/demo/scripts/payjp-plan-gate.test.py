#!/usr/bin/env python3
"""payjp-plan-gate.py against synthetic saved plans of each PAY.JP stage step, and one violation at a time.

    python3 -I -B payjp-plan-gate.test.py              # the tests
    python3 -I -B payjp-plan-gate.test.py --mutation   # also: every check() and shared rule disabled in turn must fail a test

The plans follow the JSON of `terraform show -json` (Terraform 1.16, AWS provider 6.62): the SecureString
shapes were taken from a provider-local plan of the same arguments (no AWS call), the rest is written by
hand. Every value is a MOCK: account 000000000000 and keys shaped like PAY.JP test keys.
"""
import copy
import importlib.util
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
RUNTIME_ARNS = [PREFIX + "/ec-portfolio/demo/runtime/payment-provider", PREFIX + "/ec-portfolio/demo/runtime/payjp-public-key",
                PREFIX + "/ec-portfolio/demo/runtime/payjp-new-checkouts-enabled"]
DB = PREFIX + "/ec-portfolio/demo/db/master-password"
JWT = PREFIX + "/ec-portfolio/demo/app/auth-jwt-secret"
DEPLOYMENT_STATE = [PREFIX + "/ec-portfolio/demo/runtime/" + name for name in ("db-host", "db-port", "db-name", "db-username", "cors-allowed-origins")] + \
                   [PREFIX + "/ec-portfolio/demo/deploy/desired-image-sha", PREFIX + "/ec-portfolio/demo/deploy/last-known-good-image-sha"]
HEADERS = ["Accept", "Access-Control-Request-Headers", "Access-Control-Request-Method", "Authorization", "Content-Type",
           "Idempotency-Key", "Origin", "X-Correlation-ID"]
ENVIRONMENT = {"APP_CORS_ALLOWED_ORIGINS": "https://demo.yoonec.dev", "APP_OPENAPI_ENABLED": "false", "DB_HOST": "MOCK-db", "DB_NAME": "ecportfolio",
               "DB_PORT": "3306", "DB_USERNAME": "ecadmin", "REDIS_HOST": "127.0.0.1", "REDIS_PORT": "6379", "SPRING_PROFILES_ACTIVE": "demo"}
TASK_ARN = "arn:aws:ecs:ap-northeast-1:000000000000:task-definition/ec-portfolio-demo-api:7"
STAGES = ["off", "parameters", "on"]
STANDBY_FIRST = ["aws_iam_role_policy.ec2_runtime_deployment", "aws_iam_role_policy.ec2_deployment_state",
                 "aws_ssm_parameter.runtime_payment_provider", "aws_ssm_parameter.runtime_payjp_public_key",
                 "aws_ssm_parameter.runtime_payjp_new_checkouts_enabled"]
PROVIDER = "aws_ssm_parameter.runtime_payment_provider[0]"
DATABASE = "aws_db_instance.demo"
BACKSTOP = "aws_autoscaling_schedule.ecs_spot_backstop"
MEASUREMENT_BACKSTOP = "aws_autoscaling_schedule.ecs_spot_measurement_backstop[0]"
ORIGIN = "aws_eip.ec2_origin"
HOST = "aws_instance.demo"
DESIRED = "aws_ssm_parameter.deploy_desired_image_sha"
LAST_GOOD = "aws_ssm_parameter.deploy_last_known_good_image_sha"
SHA = "a" * 40
READ_BACK = SHA + "@9"
# The plan is made at 23:30 Asia/Tokyo. The Spot backstop runs at a quarter past every hour from 22 to 6, the measurement
# one at half past every hour but 12 to 15.
PLANNED_AT = "2026-12-22T14:30:00Z"
# What the state held before the refresh, where it differs from what untouched() says AWS reports.
MOVED = {
    BACKSTOP: {"start_time": "2026-12-22T14:15:00Z"},
    MEASUREMENT_BACKSTOP: {"start_time": "2026-12-22T12:30:00Z"},
    DATABASE: {"status": "available", "latest_restorable_time": "2026-12-21T22:20:00Z"},
    ORIGIN: {"association_id": "eipassoc-OLD", "instance": "i-OLD", "network_interface": "eni-OLD", "private_ip": "10.0.0.9",
             "private_dns": "ip-10-0-0-9.MOCK", "public_dns": "ec2-OLD.MOCK"},
    HOST: {"instance_state": "running", "public_ip": "192.0.2.10", "public_dns": "ec2-MOCK", "associate_public_ip_address": True},
    DESIRED: {"version": 8},
}


def at(stage, first):
    return STAGES.index(stage) >= STAGES.index(first)


def policy(statements):
    return json.dumps({"Version": "2012-10-17", "Statement": statements})


def execution_policy(stage):
    return policy([
        {"Sid": "GetEcrAuthorizationToken", "Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
        {"Sid": "ReadApiRuntimeSecrets", "Effect": "Allow", "Action": "ssm:GetParameters",
         "Resource": [DB, JWT] + (SECRET_ARNS if at(stage, "parameters") else [])},
        {"Sid": "WriteApiTaskLogs", "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": "MOCK-log-group"},
    ])


def host_secrets_policy(stage):
    return policy([
        {"Sid": "GetEcrAuthorizationToken", "Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
        {"Sid": "ReadDemoApplicationSecrets", "Effect": "Allow", "Action": "ssm:GetParameter",
         "Resource": [DB, JWT] + (SECRET_ARNS if stage == "on" else [])},
    ])


def host_state_policy(stage):
    return policy([
        {"Sid": "ReadDeploymentState", "Effect": "Allow", "Action": "ssm:GetParameter",
         "Resource": DEPLOYMENT_STATE + (RUNTIME_ARNS[:1] if at(stage, "parameters") else []) + (RUNTIME_ARNS[1:] if stage == "on" else [])},
        {"Sid": "RecordLastKnownGoodImage", "Effect": "Allow", "Action": "ssm:PutParameter", "Resource": DEPLOYMENT_STATE[-1]},
    ])


def origin_policy(stage):
    items = HEADERS + (["X-Payjp-Webhook-Token"] if at(stage, "parameters") else [])
    return {"id": "MOCK-origin-policy", "etag": "MOCK", "name": "ec-portfolio-demo-api", "comment": "MOCK",
            "cookies_config": [{"cookie_behavior": "none", "cookies": []}],
            "headers_config": [{"header_behavior": "whitelist", "headers": [{"items": sorted(items)}]}],
            "query_strings_config": [{"query_string_behavior": "all", "query_strings": []}]}


def containers(stage, public_key=PUBLIC_KEY, new_checkouts="true"):
    environment = dict(ENVIRONMENT)
    secrets = {"APP_AUTH_JWT_SECRET": JWT, "DB_PASSWORD": DB}
    if stage == "on":
        environment.update({"APP_PAYMENT_PROVIDER": "payjp", "APP_PAYMENT_PAYJP_MODE": "test", "APP_PAYMENT_PAYJP_DEMOTESTENABLED": "true",
                            "APP_PAYMENT_PAYJP_PUBLICKEY": public_key, "APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED": new_checkouts})
        secrets.update({"APP_PAYMENT_PAYJP_SECRETKEY": SECRET_ARNS[0], "APP_PAYMENT_PAYJP_WEBHOOKTOKEN": SECRET_ARNS[1]})
    return json.dumps([
        {"name": "valkey", "image": "valkey/valkey@sha256:MOCK", "essential": True, "user": "999:1000"},
        {"name": "api", "image": "MOCK.dkr.ecr.ap-northeast-1.amazonaws.com/ec-portfolio-demo-api:" + SHA, "essential": True,
         "environment": [{"name": name, "value": value} for name, value in sorted(environment.items())],
         "secrets": [{"name": name, "valueFrom": value} for name, value in sorted(secrets.items())],
         "stopTimeout": 30, "user": "10001:10001"},
    ])


def task(stage, **settings):
    return {"family": "ec-portfolio-demo-api", "network_mode": "host", "requires_compatibilities": ["EC2"],
            "execution_role_arn": "arn:aws:iam::000000000000:role/MOCK-execution", "task_role_arn": "", "cpu": "", "memory": "",
            "volume": [], "placement_constraints": [], "tags": {"Name": "ec-portfolio-demo-api"}, "pid_mode": "", "ipc_mode": "",
            "skip_destroy": False, "track_latest": False, "arn": TASK_ARN, "revision": 7, "container_definitions": containers(stage, **settings)}


def service():
    return {"id": "MOCK-service", "name": "ec-portfolio-demo-api", "cluster": "MOCK-cluster", "desired_count": 1, "task_definition": TASK_ARN}


def parameter(address, stage, public_key=PUBLIC_KEY, new_checkouts="true"):
    name, kind, _ = G.PARAMETERS[address]
    if kind == "SecureString":
        return {"name": name, "type": kind, "tier": "Standard", "key_id": "alias/aws/ssm", "allowed_pattern": None, "description": "MOCK",
                "region": "ap-northeast-1", "value_wo": None, "value_wo_version": 1, "overwrite": None,
                "tags": {"Name": "MOCK"}, "tags_all": {"Name": "MOCK"}}
    value = {"aws_ssm_parameter.runtime_payment_provider[0]": "payjp" if stage == "on" else "mock",
             "aws_ssm_parameter.runtime_payjp_public_key[0]": public_key,
             "aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0]": new_checkouts}[address]
    return {"name": name, "type": kind, "tier": "Standard", "allowed_pattern": G.ALLOWED_PATTERNS[address], "description": "MOCK",
            "region": "ap-northeast-1", "value": value, "value_wo": None, "value_wo_version": None, "overwrite": None, "insecure_value": None,
            "tags": {"Name": "MOCK"}, "tags_all": {"Name": "MOCK"}}


def stored(values):
    """Values as the state holds them: what AWS assigned is known."""
    values = dict(values)
    if "name" in values and values.get("type"):
        values.update(arn=PREFIX + values["name"], version=1)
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
        BACKSTOP: {"id": "MOCK-backstop", "scheduled_action_name": "MOCK-backstop", "autoscaling_group_name": "MOCK-spot",
                   "recurrence": "15 0-6,22-23 * * *", "time_zone": "Asia/Tokyo", "min_size": 0, "max_size": 2, "desired_capacity": 0,
                   "start_time": "2026-12-22T15:15:00Z", "end_time": None},
        MEASUREMENT_BACKSTOP: {"id": "MOCK-measurement-backstop", "scheduled_action_name": "MOCK-measurement-backstop", "autoscaling_group_name": "MOCK-measurement",
                               "recurrence": "30 0-11,16-23 * * *", "time_zone": "Asia/Tokyo", "min_size": 0, "max_size": 1, "desired_capacity": 0,
                               "start_time": "2026-12-22T15:30:00Z", "end_time": None},
        DESIRED: {**stored({"name": "/ec-portfolio/demo/deploy/desired-image-sha", **release}), "version": 9},
        LAST_GOOD: {**stored({"name": "/ec-portfolio/demo/deploy/last-known-good-image-sha", **release}), "version": 4},
    }


def world(stage, **settings):
    """The managed resources the prior state holds at a stage: the touched ones and some others."""
    resources = {
        "aws_ssm_parameter.auth_jwt_secret": stored({"name": "/ec-portfolio/demo/app/auth-jwt-secret", "type": "SecureString", "tier": "Standard"}),
        "aws_autoscaling_group.ecs_spot": {"name": "MOCK-spot", "desired_capacity": 1, "min_size": 0, "max_size": 2},
        **untouched(),
        "aws_iam_role_policy.ecs_task_execution_runtime_secrets": {"id": "MOCK:exec", "name": "exec", "role": "MOCK-execution", "policy": execution_policy(stage)},
        "aws_iam_role_policy.ec2_runtime_deployment": {"id": "MOCK:runtime", "name": "runtime", "role": "MOCK-ec2", "policy": host_secrets_policy(stage)},
        "aws_iam_role_policy.ec2_deployment_state": {"id": "MOCK:state", "name": "state", "role": "MOCK-ec2", "policy": host_state_policy(stage)},
        G.ORIGIN_POLICY: origin_policy(stage),
        G.TASK: task(stage, **settings),
        G.SERVICE: service(),
    }
    for address, (_, _, first) in G.PARAMETERS.items():
        if at(stage, first):
            resources[address] = stored(parameter(address, stage, **settings))
    return resources


def build(before, after, public_key=PUBLIC_KEY, new_checkouts=True, before_settings=None):
    """The saved plan of the step before -> after, as the provider would plan it."""
    switch = "true" if new_checkouts else "false"
    prior = world(before, **(before_settings or {}))
    wanted = world(after, public_key=public_key, new_checkouts=switch)
    changes = []
    for address in sorted(set(prior) | set(wanted)):
        old, new = prior.get(address), wanted.get(address)
        unknown = {}
        if old is None:
            actions, new = ["create"], {key: value for key, value in new.items() if key not in ("arn", "version")}
            unknown = {"arn": True, "version": True, "id": True}
            if new["type"] == "SecureString":
                unknown["value"] = True
        elif new is None:
            actions = ["delete"]
        elif address == G.TASK and json.loads(old["container_definitions"]) != json.loads(new["container_definitions"]):
            actions = ["delete", "create"]
            new = {key: value for key, value in new.items() if key not in ("arn", "revision")}
            unknown = {"arn": True, "revision": True}
        elif old == new:
            actions = ["no-op"]
        else:
            actions = ["update"]
            if address in G.PARAMETERS:
                # A new value leaves the version to the apply (ComputedIf in the provider's ssm/parameter.go).
                new, unknown = {key: value for key, value in new.items() if key != "version"}, {"version": True}
        changes.append({"address": address, "mode": "managed", "type": address.split(".")[0], "name": address.split(".")[1].split("[")[0],
                        "change": {"actions": actions, "before": copy.deepcopy(old), "after": copy.deepcopy(new), "after_unknown": unknown,
                                   "before_sensitive": {}, "after_sensitive": {"value": True, "value_wo": True}}})
    plan = {"format_version": "1.2", "terraform_version": "1.16.0", "errored": False, "complete": True, "timestamp": PLANNED_AT,
            "variables": {"payjp_demo_stage": {"value": after}, "payjp_public_key": {"value": public_key if after == "on" else ""},
                          "payjp_new_checkouts_enabled": {"value": new_checkouts}, "owner": {"value": "MOCK"}},
            "prior_state": {"format_version": "1.0", "values": {"root_module": {"resources": [resource(a, v) for a, v in sorted(prior.items())]}}},
            "configuration": {"root_module": {"resources": [
                {"address": G.SERVICE, "mode": "managed", "depends_on": ["aws_iam_role_policy.ecs_task_execution_logs", *STANDBY_FIRST]},
                {"address": BACKSTOP, "mode": "managed", "expressions": {
                    "recurrence": {"constant_value": "15 0-6,22-23 * * *"}, "time_zone": {"constant_value": "Asia/Tokyo"}}},
                {"address": MEASUREMENT_BACKSTOP.split("[")[0], "mode": "managed", "expressions": {
                    "recurrence": {"constant_value": "30 0-11,16-23 * * *"}, "time_zone": {"constant_value": "Asia/Tokyo"}}}]}},
            "resource_changes": changes, "resource_drift": []}
    task_change = change_of(plan, G.TASK)
    if task_change["actions"] != ["no-op"]:
        service_change = change_of(plan, G.SERVICE)
        service_change["actions"] = ["update"]
        service_change["after"] = {key: value for key, value in service_change["before"].items() if key != "task_definition"}
        service_change["after_unknown"] = {"task_definition": True}
    return plan


def change_of(plan, address):
    return next(r["change"] for r in plan["resource_changes"] if r["address"] == address)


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


def statement(document, sid):
    return next(s for s in json.loads(document)["Statement"] if s["Sid"] == sid)


class GateCase(unittest.TestCase):
    def passes(self, plan, *read_back):
        try:
            return G.gate(plan, *read_back)
        except G.Rejected as error:
            self.fail("valid plan refused: %s" % error)

    def refuses(self, plan, prefix, *read_back):
        with self.assertRaises(G.Rejected) as raised:
            G.gate(plan, *read_back)
        self.assertTrue(str(raised.exception).startswith(prefix), "refused with %r, not %r" % (str(raised.exception), prefix))


class StepTests(GateCase):
    """Each step, both ways, and the reviewed values it moves to."""

    def test_off_to_parameters(self):
        plan = build("off", "parameters")
        self.assertEqual(self.passes(plan), {"result": "PASS", "from": "off", "to": "parameters", "new_checkouts": None,
                                             "add": 3, "change": 3, "destroy": 0})
        self.assertEqual((change_of(plan, PROVIDER)["actions"], change_of(plan, PROVIDER)["after"]["value"]), (["create"], "mock"))
        self.assertEqual(statement(change_of(plan, "aws_iam_role_policy.ec2_deployment_state")["after"]["policy"], "ReadDeploymentState")["Resource"],
                         DEPLOYMENT_STATE + RUNTIME_ARNS[:1])
        after = change_of(plan, "aws_iam_role_policy.ecs_task_execution_runtime_secrets")["after"]["policy"]
        self.assertEqual(statement(after, "ReadApiRuntimeSecrets")["Resource"], [DB, JWT] + SECRET_ARNS)
        self.assertIn("X-Payjp-Webhook-Token", change_of(plan, G.ORIGIN_POLICY)["after"]["headers_config"][0]["headers"][0]["items"])

    def test_parameters_to_on(self):
        plan = build("parameters", "on")
        self.assertEqual(self.passes(plan), {"result": "PASS", "from": "parameters", "to": "on", "new_checkouts": "true",
                                             "add": 3, "change": 4, "destroy": 1})
        self.assertEqual((change_of(plan, PROVIDER)["actions"], change_of(plan, PROVIDER)["before"]["value"], change_of(plan, PROVIDER)["after"]["value"]),
                         (["update"], "mock", "payjp"))
        api = next(c for c in json.loads(change_of(plan, G.TASK)["after"]["container_definitions"]) if c["name"] == "api")
        environment = {item["name"]: item["value"] for item in api["environment"]}
        self.assertEqual({k: v for k, v in environment.items() if k.startswith("APP_PAYMENT_")},
                         {"APP_PAYMENT_PROVIDER": "payjp", "APP_PAYMENT_PAYJP_MODE": "test", "APP_PAYMENT_PAYJP_DEMOTESTENABLED": "true",
                          "APP_PAYMENT_PAYJP_PUBLICKEY": PUBLIC_KEY, "APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED": "true"})
        self.assertEqual(statement(change_of(plan, "aws_iam_role_policy.ec2_deployment_state")["after"]["policy"], "ReadDeploymentState")["Resource"],
                         DEPLOYMENT_STATE + RUNTIME_ARNS)

    def test_on_back_to_parameters(self):
        plan = build("on", "parameters")
        self.assertEqual(self.passes(plan), {"result": "PASS", "from": "on", "to": "parameters", "new_checkouts": None,
                                             "add": 1, "change": 4, "destroy": 3})
        # The standby is told the mock, and only its other two settings are deleted (#216, #217).
        self.assertEqual((change_of(plan, PROVIDER)["actions"], change_of(plan, PROVIDER)["after"]["value"]), (["update"], "mock"))
        self.assertEqual([r["address"] for r in plan["resource_changes"] if r["change"]["actions"] == ["delete"]],
                         ["aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0]", "aws_ssm_parameter.runtime_payjp_public_key[0]"])

    def test_parameters_back_to_off(self):
        self.assertEqual(self.passes(build("parameters", "off")), {"result": "PASS", "from": "parameters", "to": "off", "new_checkouts": None,
                                                                   "add": 0, "change": 3, "destroy": 3})

    def test_drain_and_back(self):
        drain = build("on", "on", new_checkouts=False)
        self.assertEqual(self.passes(drain), {"result": "PASS", "from": "on", "to": "on", "new_checkouts": "false",
                                              "add": 1, "change": 2, "destroy": 1})
        self.assertEqual(change_of(drain, "aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0]")["after"]["value"], "false")
        self.passes(build("on", "on", new_checkouts=True, before_settings={"new_checkouts": "false"}))

    def test_same_stage_without_change(self):
        for stage in STAGES:
            result = self.passes(build(stage, stage))
            self.assertEqual((result["add"], result["change"], result["destroy"]), (0, 0, 0), stage)

    def test_runtime_posture_drift_is_left(self):
        plan = build("parameters", "on")
        plan["resource_drift"] = [{"address": "aws_ecs_service.api", "change": {"actions": ["update"], "before": {"desired_count": 0, "name": "x"},
                                                                              "after": {"desired_count": 1, "name": "x"}}}]
        self.passes(plan)

    def test_what_moves_between_two_plans_is_left(self):
        for before, after in (("off", "parameters"), ("parameters", "on"), ("on", "parameters"), ("parameters", "off"), ("on", "on")):
            expected = self.passes(build(before, after))
            everything = build(before, after)
            for address, old in MOVED.items():
                with self.subTest(step=(before, after), address=address):
                    self.assertEqual(self.passes(drift(build(before, after), address, **old), READ_BACK), expected)
                drift(everything, address, **old)
            drift(everything, G.SERVICE, desired_count=0)
            drift(everything, "aws_autoscaling_group.ecs_spot", desired_capacity=0)
            self.assertEqual(self.passes(everything, READ_BACK), expected)

    def test_one_field_of_it_alone(self):
        for address, old in MOVED.items():
            for field, value in old.items():
                with self.subTest(address=address, field=field):
                    self.passes(drift(build("off", "parameters"), address, **{field: value}), READ_BACK)

    def test_the_read_back_is_needed_for_the_desired_image_alone(self):
        plan = build("off", "parameters")
        for address in sorted(set(MOVED) - {DESIRED}):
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

    def test_variables(self):
        plan = build("off", "parameters")
        plan["variables"]["payjp_demo_stage"]["value"] = "live"
        self.refuses(plan, "PJ stage variable")
        plan = build("off", "parameters")
        del plan["variables"]["payjp_demo_stage"]
        self.refuses(plan, "PJ stage variable")
        plan = build("off", "parameters")
        plan["variables"]["payjp_webhook_token"] = {"value": "MOCK"}
        self.refuses(plan, "PJ ephemeral variable in the plan")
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
        plan["resource_drift"] = [{"address": "aws_ecs_service.api", "change": {"actions": ["update"], "before": {"desired_count": 0, "name": "a"},
                                                                              "after": {"desired_count": 1, "name": "b"}}}]
        self.refuses(plan, "PJ drift fields")
        plan = build("off", "parameters")
        plan["resource_drift"] = [{"address": "aws_ecs_service.api", "change": {"actions": ["delete"], "before": {}, "after": None}}]
        self.refuses(plan, "PJ drift aws_ecs_service.api")

    def test_drift_of_another_resource(self):
        """Also of the ones the cold standby gate accepts, or accepted in one mode, and a PAY.JP step cannot show."""
        measurement = {"aws_autoscaling_group.ecs_spot_measurement[0]", "aws_launch_template.ecs_spot_measurement[0]",
                       "aws_iam_role.ecs_spot_measurement[0]", "aws_iam_role.ecs_task_execution_measurement[0]"}
        self.assertEqual(set(G.COLD.DRIFT) - set(MOVED), measurement, "a new address of the shared allow-list: decide on it here too")
        others = measurement | set(G.COLD.P3A2_DRIFT_RULES) | set(G.COLD.P3A3_DRIFT_RULES) | set(G.COLD.P3A7_DRIFT_RULES) | {LAST_GOOD, "aws_db_instance.other"}
        for address in sorted(others):
            with self.subTest(address=address):
                plan = build("off", "parameters")
                plan["resource_drift"] = [{"address": address, "change": {"actions": ["update"], "before": {"start_time": "a"}, "after": {"start_time": "b"}}}]
                self.refuses(plan, "PJ drift " + address, READ_BACK)

    def test_another_field(self):
        """Alone, and next to the fields that may move."""
        others = {
            BACKSTOP: {"end_time": "2026-12-31T15:15:00Z", "autoscaling_group_name": "MOCK-other"},
            MEASUREMENT_BACKSTOP: {"end_time": "2026-12-31T15:30:00Z", "autoscaling_group_name": "MOCK-other"},
            DATABASE: {"engine_version_actual": "10.11.17", "engine_version": "10.6", "instance_class": "db.t4g.small", "allocated_storage": 30,
                       "backup_retention_period": 0, "deletion_protection": False, "publicly_accessible": True, "vpc_security_group_ids": ["sg-OTHER"]},
            ORIGIN: {"allocation_id": "eipalloc-OTHER", "public_ip": "192.0.2.20", "domain": "standard", "tags": {"Name": "other"}},
            HOST: {"ami": "ami-OTHER", "instance_type": "t3.medium", "iam_instance_profile": "other", "vpc_security_group_ids": ["sg-OTHER"], "private_ip": "10.0.0.6"},
            DESIRED: {"type": "SecureString", "tier": "Advanced", "tags": {"Name": "other"}},
        }
        codes = {DATABASE: "PJ drift fields " + DATABASE, DESIRED: "P3C1 desired drift"}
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
            self.refuses(drift(build("off", "parameters"), address), "P3C1 desired drift" if address == DESIRED else "PG4 empty drift", READ_BACK)

    def test_the_database_version_also_after_the_cold_standby_gate_accepts_one(self):
        with mock.patch.dict(G.COLD.DRIFT, {DATABASE: [*G.COLD.DRIFT[DATABASE], "engine_version_actual"]}):
            self.passes(drift(build("off", "parameters"), DATABASE, **MOVED[DATABASE]))
            self.refuses(drift(build("off", "parameters"), DATABASE, engine_version_actual="10.11.17"), "PJ drift fields " + DATABASE)

    def test_gone_replaced_or_changed_by_the_plan(self):
        for address, old in MOVED.items():
            for actions in (["delete"], ["create"], ["delete", "create"], ["create", "delete"]):
                with self.subTest(address=address, actions=actions):
                    self.refuses(drift(build("off", "parameters"), address, actions=actions, **old),
                                 "P3C1 desired drift" if address == DESIRED else "PG4 drift action/unknown", READ_BACK)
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
                self.refuses(plan, "P3C1 desired drift" if address == DESIRED else "PG4 drift refreshed no-op binding", READ_BACK)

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

    def test_the_desired_image(self):
        moved = lambda **old: drift(build("off", "parameters"), DESIRED, **old)
        self.passes(moved(version=8), READ_BACK)
        for name, old in {"another SHA": {"value": "b" * 40, "version": 8}, "another SHA at the same version": {"value": "b" * 40}, "a version that went down": {"version": 10},
                          "a version that is not a number": {"version": "8"}}.items():
            with self.subTest(name):
                self.refuses(moved(**old), "P3C1 desired drift", READ_BACK)
        self.refuses(drift(moved(version=8), DESIRED, version=8), "P3C1 desired drift duplicate", READ_BACK)
        # What AWS holds right before the plan: needed for this drift, and judged whenever it is given.
        self.refuses(moved(version=8), "P3C1 desired read-back format")
        for plan in (moved(version=8), build("off", "parameters")):
            for value in ("", SHA, SHA + "@", SHA + "@09", "latest@9"):
                self.refuses(plan, "P3C1 desired read-back format", value)
            for value in ("b" * 40 + "@9", SHA + "@8", SHA + "@10"):
                self.refuses(plan, "P3C1 desired read-back", value)
        # One release everywhere: the last known good one and the running task's too.
        plan = moved(version=8)
        refreshed(plan, LAST_GOOD, value="b" * 40)
        self.refuses(plan, "P3C1 desired image", READ_BACK)
        plan = moved(version=8)
        for resource_values in (stored_entry(plan, DESIRED)["values"], plan["resource_drift"][0]["change"]["before"], plan["resource_drift"][0]["change"]["after"]):
            resource_values["value"] = "b" * 40
        refreshed(plan, LAST_GOOD, value="b" * 40)
        self.refuses(plan, "P3C1 desired image", "b" * 40 + "@9")
        for address in (DESIRED, LAST_GOOD, G.TASK):
            plan = moved(version=8)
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

    def test_runtime_parameter_values(self):
        cases = [
            ("aws_ssm_parameter.runtime_payment_provider[0]", lambda c: c["after"].update(value="mock"), "PJ runtime value"),
            ("aws_ssm_parameter.runtime_payjp_public_key[0]", lambda c: c["after"].update(value="pk_test_OTHER"), "PJ runtime value"),
            ("aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0]", lambda c: c["after_unknown"].update(value=True), "PJ runtime value"),
            ("aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0]", lambda c: c["after"].update(allowed_pattern=".*"), "PJ runtime pattern"),
        ]
        for address, mutate, prefix in cases:
            plan = build("parameters", "on")
            mutate(change_of(plan, address))
            self.refuses(plan, prefix)

    def test_the_provider_at_parameters(self):
        for before in ("off", "on"):
            plan = build(before, "parameters")
            change_of(plan, PROVIDER)["after"]["value"] = "payjp"
            self.refuses(plan, "PJ runtime value " + PROVIDER)
        plan = build("off", "parameters")
        change_of(plan, PROVIDER)["after"]["allowed_pattern"] = "^payjp$"
        self.refuses(plan, "PJ runtime pattern " + PROVIDER)
        # Deleted on the way back, or never created: the standby could not tell the mock from a failed read.
        plan = build("on", "parameters")
        change_of(plan, PROVIDER).update(actions=["delete"], after=None, after_unknown={})
        self.refuses(plan, "PJ parameter shape " + PROVIDER)
        plan = build("off", "parameters")
        plan["resource_changes"] = [r for r in plan["resource_changes"] if r["address"] != PROVIDER]
        self.refuses(plan, "PJ parameter missing " + PROVIDER)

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
        plan = build("on", "on")
        change_of(plan, "aws_ssm_parameter.runtime_payjp_public_key[0]")["after"]["value"] = "pk_test_OTHER"
        self.refuses(plan, "PJ runtime value")

    def test_kept_parameter_changes(self):
        plan = build("on", "on", new_checkouts=False)
        change_of(plan, "aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0]")["actions"] = ["no-op"]
        self.refuses(plan, "PJ parameter update")
        plan = build("on", "on", new_checkouts=False)
        change = change_of(plan, "aws_ssm_parameter.runtime_payjp_new_checkouts_enabled[0]")
        change["after"]["description"] = "other"
        self.refuses(plan, "PJ parameter fields")
        plan = build("parameters", "on")
        change = change_of(plan, PROVIDER)
        del change["after"]["arn"]
        change["after_unknown"]["arn"] = True
        self.refuses(plan, "PJ parameter unknown")
        plan = build("parameters", "parameters")
        change = change_of(plan, "aws_ssm_parameter.payjp_secret_key[0]")
        change["after"]["value_wo_version"] = 2
        change["actions"] = ["update"]
        self.refuses(plan, "PJ parameter update")
        plan = build("on", "on")
        change_of(plan, "aws_ssm_parameter.runtime_payment_provider[0]")["actions"] = ["update"]
        self.refuses(plan, "PJ parameter no-op")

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
            (edit_statement("ReadApiRuntimeSecrets", lambda s: s.update(Resource=[DB, JWT] + SECRET_ARNS + RUNTIME_ARNS[:1])), "PJ policy resources"),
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
        # The host role reads the secrets only when PAY.JP is on.
        plan = build("off", "parameters")
        change = change_of(plan, "aws_iam_role_policy.ec2_runtime_deployment")
        change["after"]["policy"] = host_secrets_policy("on")
        change["actions"] = ["update"]
        self.refuses(plan, "PJ policy resources aws_iam_role_policy.ec2_runtime_deployment")
        # At parameters it reads the provider and neither of the other two settings.
        for resources in (DEPLOYMENT_STATE, DEPLOYMENT_STATE + RUNTIME_ARNS):
            plan = build("off", "parameters")
            change = change_of(plan, "aws_iam_role_policy.ec2_deployment_state")
            document = json.loads(change["after"]["policy"])
            document["Statement"][0]["Resource"] = resources
            change["after"]["policy"] = json.dumps(document)
            self.refuses(plan, "PJ policy resources aws_iam_role_policy.ec2_deployment_state")
        plan = build("parameters", "on")
        change = change_of(plan, "aws_iam_role_policy.ec2_deployment_state")
        document = json.loads(change["after"]["policy"])
        document["Statement"].append(copy.deepcopy(document["Statement"][0]))
        change["after"]["policy"] = json.dumps(document)
        self.refuses(plan, "PJ policy duplicate Sid")
        plan = build("parameters", "on")
        plan["resource_changes"] = [r for r in plan["resource_changes"] if r["address"] != "aws_iam_role_policy.ec2_deployment_state"]
        self.refuses(plan, "PJ policy missing")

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
        self.refuses(definitions(duplicate_environment), "PJ task environment after")

    def test_the_arn_prefix(self):
        plan = build("off", "parameters")
        for entry in plan["prior_state"]["values"]["root_module"]["resources"]:
            if entry["address"] == "aws_iam_role_policy.ec2_deployment_state":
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
            (edit_api(lambda api, _: api.update(secrets=[s if s["name"] != "APP_PAYMENT_PAYJP_SECRETKEY" else {**s, "valueFrom": RUNTIME_ARNS[0]}
                                                          for s in api["secrets"]])), "PJ task payment secrets"),
            (edit_api(lambda api, _: api.update(secrets=[s for s in api["secrets"] if s["name"] != "DB_PASSWORD"])), "PJ task secrets kept"),
            (edit_api(lambda api, _: api["environment"].append({"name": "X", "value": "1", "extra": True})), "PJ task environment after"),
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

    def test_service(self):
        cases = [
            (lambda c: c.update(actions=["no-op"]), "PJ service update"),
            (lambda c: c.update(after_unknown={}), "PJ service update"),
            (lambda c: c["after"].update(desired_count=2), "PJ service fields"),
            (lambda c: c["after_unknown"].update(cluster=True), "PJ service unknown"),
        ]
        for mutate, prefix in cases:
            plan = build("parameters", "on")
            mutate(change_of(plan, G.SERVICE))
            self.refuses(plan, prefix)
        plan = build("parameters", "parameters")
        change_of(plan, G.SERVICE)["actions"] = ["update"]
        self.refuses(plan, "PJ task no-op")
        plan = build("parameters", "on")
        plan["resource_changes"] = [r for r in plan["resource_changes"] if r["address"] != G.SERVICE]
        self.refuses(plan, "PJ task missing")

    def test_the_service_waits_for_the_standby(self):
        for name in STANDBY_FIRST:
            plan = build("parameters", "on")
            plan["configuration"]["root_module"]["resources"][0]["depends_on"].remove(name)
            self.refuses(plan, "PJ service order")
        plan = build("parameters", "on")
        del plan["configuration"]
        self.refuses(plan, "PJ service order")

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as directory:
            good, bad = Path(directory, "good.json"), Path(directory, "bad.json")
            good.write_text(json.dumps(build("off", "parameters")))
            bad.write_text(json.dumps(build("off", "on")))
            run = lambda *args: subprocess.run([sys.executable, "-I", "-B", str(GATE_PATH), *args], capture_output=True, text=True)
            passed = run(str(good))
            self.assertEqual((passed.returncode, json.loads(passed.stdout)["result"]), (0, "PASS"))
            refused = run(str(bad))
            self.assertEqual((refused.returncode, refused.stderr.strip()), (1, "REFUSED: PJ stage step"))
            moved = Path(directory, "moved.json")
            moved.write_text(json.dumps(drift(build("off", "parameters"), DESIRED, version=8)))
            self.assertEqual(run(str(moved), READ_BACK).returncode, 0)
            self.assertEqual((run(str(moved)).returncode, run(str(moved), SHA + "@8").returncode), (1, 1))
            self.assertEqual((run().returncode, run(str(moved), READ_BACK, "x").returncode), (2, 2))
            self.assertEqual(run(str(Path(directory, "missing.json"))).returncode, 1)


def mutation():
    """Every check() made always true, and each rule of the cold standby gate left out, one at a time: the tests must fail
    on each. The mutants of those rules themselves are in cold-standby-plan-test.py."""
    source = GATE_PATH.read_text()
    sites = [match.start() for match in re.finditer(r"\bcheck\(", source) if not source[:match.start()].endswith("def ")]
    mutants = [(start, start + len("check("), "check(True or ") for start in sites]
    for call, instead in (("COLD.drift_check(rest)", "None"), ("COLD.p3c1_desired(rest, prior, read_back)",
                          '{**rest, "resource_drift": [drift for drift in shared if drift["address"] != COLD.P3C1_DESIRED]}')):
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
