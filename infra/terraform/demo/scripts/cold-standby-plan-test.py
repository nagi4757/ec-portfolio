#!/usr/bin/env python3
"""Real-source offline fixtures and guard mutations. All plan evidence is MOCK.

Only Terraform console is called, in a provider-free temporary directory. No
Terraform plan/init/apply, AWS client, backend, credentials or state is used.
"""
import ast
import base64
import contextlib
import copy
import functools
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import types
import unittest
from unittest import mock

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


ORIGINAL = module("p3a_gate_test_subject", HERE / "cold-standby-plan-gate.py")
SHARDS = module("p3a_gate_mutation_shards", HERE / "cold-standby-plan-gate.shards.py")
G = ORIGINAL
RENDERED = None
GRANTS = None
PLAN = None
FIXTURE_CHECKS = 0
ACCOUNT_SHA = hashlib.sha256(b"000000000000").hexdigest()


def cfg(specification, expected):
    if isinstance(specification, list):
        return [cfg(child, expected[i]) for i, child in enumerate(specification)]
    if set(specification) == {"refs"}:
        return {"references": specification["refs"]} if specification["refs"] else {"constant_value": expected}
    return {key: cfg(value, expected[key]) for key, value in specification.items()}


def make_plan(rendered):
    context = ORIGINAL.exporter.fixture_context()
    prior = {}
    for address in ORIGINAL.EXISTING:
        prior[address] = {"address": address, "mode": "managed", "type": address.split(".")[0], "values": {"MOCK": "existing immutable resource"}}
    for resource_type, names in context.items():
        if resource_type == "data":
            continue
        for name, attributes in names.items():
            address = resource_type + "." + name
            prior[address] = {"address": address, "mode": "managed", "type": resource_type, "values": attributes}
    changes = [{"address": address, "mode": "managed", "type": resource["type"], "change": {"actions": ["no-op"], "before": resource["values"], "after": resource["values"], "after_unknown": {}}} for address, resource in prior.items()]
    configuration = {}
    for address, values in rendered["resources"].items():
        base = address.split("[")[0]
        changes.append({"address": address, "mode": "managed", "type": address.split(".")[0], "change": {"actions": ["create"], "before": None, "after": values, "after_unknown": {}}})
        configuration[base] = {"address": base, "mode": "managed", "provider_config_key": "aws", "expressions": cfg(rendered["expressions"][base], values)}
        if "[" in address:
            configuration[base]["for_each_expression"] = {"references": ["local.runtime_workflows" if base == "aws_sfn_state_machine.runtime" else "local.runtime_orchestration_schedules"]}
    plan = {"MOCK": "OFFLINE FIXTURE NOT AN AWS PLAN", "format_version": "1.2", "terraform_version": "1.16.0", "complete": True, "errored": False, "applyable": True,
            "resource_changes": changes, "resource_drift": [], "output_changes": {},
            "prior_state": {"values": {"root_module": {"resources": list(prior.values())}, "outputs": {}}},
            "planned_values": {"root_module": {"resources": [{"address": r["address"], "mode": "managed", "type": r["type"], "values": r["change"]["after"]} for r in changes]}, "outputs": {}},
            "configuration": {"root_module": {"resources": list(configuration.values())}}}
    # Terraform 1.16 keeps already-read data in refreshed prior_state and may
    # omit it from planned_values and resource_changes entirely.
    plan["prior_state"]["values"]["root_module"]["resources"].append({"address": "data.aws_caller_identity.current", "mode": "data", "values": {"account_id": "000000000000"}})
    plan["configuration"]["root_module"]["resources"].append({"address": "data.aws_caller_identity.current", "mode": "data", "provider_config_key": "aws"})
    plan["configuration"]["root_module"]["resources"] += copy.deepcopy(ACM_CONFIGURATION)
    plan["configuration"]["provider_config"] = copy.deepcopy(PROVIDER_CONFIG)
    plan["timestamp"] = "2026-10-21T00:00:01Z"
    return plan


def resource(plan, address):
    return next(r for r in plan["resource_changes"] if r["address"] == address)


def after(plan, address):
    return resource(plan, address)["change"]["after"]


def synchronize(plan):
    data = [r for r in plan["planned_values"]["root_module"]["resources"] if r.get("mode") == "data"]
    plan["planned_values"]["root_module"]["resources"] = [{"address": r["address"], "mode": r["mode"], "type": r["type"], "values": r["change"].get("after")} for r in plan["resource_changes"]] + data


# The provider configurations and the us-east-1 ACM resource blocks (#107) as
# the 2026-12-10 saved plan of main 7b1db8b has them, written out here rather
# than taken from the gate.
PROVIDER_CONFIG = {
    "aws": {"name": "aws", "full_name": "registry.terraform.io/hashicorp/aws", "version_constraint": "~> 6.62.0", "expressions": {
        "default_tags": [{"tags": {"references": ["local.common_tags"]}}], "region": {"references": ["local.aws_region"]}}},
    "aws.us_east_1": {"name": "aws", "full_name": "registry.terraform.io/hashicorp/aws", "alias": "us_east_1", "version_constraint": "~> 6.62.0", "expressions": {
        "default_tags": [{"tags": {"references": ["local.common_tags"]}}], "region": {"constant_value": "us-east-1"}}}}
ACM_BLOCKS = ("aws_acm_certificate.custom_domain", "aws_acm_certificate_validation.custom_domain")
ACM_CONFIGURATION = [{"address": address, "mode": "managed", "type": address.split(".")[0], "name": "custom_domain", "provider_config_key": "aws.us_east_1",
                      "for_each_expression": {"references": ["local.custom_domain_hostnames"]}} for address in ACM_BLOCKS]


def configuration(plan, address):
    return next(r for r in plan["configuration"]["root_module"]["resources"] if r["address"] == address)


def bind_refreshed(plan, address, values):
    for r in plan["prior_state"]["values"]["root_module"]["resources"]:
        if r["address"] == address:
            r["values"] = copy.deepcopy(values)
    resource(plan, address)["change"].update(before=copy.deepcopy(values), after=copy.deepcopy(values))
    if "planned_values" in plan:
        synchronize(plan)


# The after_unknown AWS provider 6.62.0 gave the 25 creates of the real P3-a
# saved plan (booleans only; no planned value of that plan is kept).
PROVIDER_SHAPE = json.loads((HERE / "fixtures/provider662-p3a-create-unknown.json").read_text())["after_unknown"]


def unknown_to_null(value, unknown):
    """The planned value as the provider leaves it: null wherever it is unknown."""
    if unknown is True:
        return None
    if isinstance(unknown, dict):
        value = dict(value) if isinstance(value, dict) else {}
        for key, child in unknown.items():
            if child is True or child not in ({}, [], False):
                value[key] = unknown_to_null(value.get(key), child)
        return value
    if isinstance(unknown, list) and isinstance(value, list):
        return [unknown_to_null(v, unknown[i]) if i < len(unknown) else v for i, v in enumerate(value)]
    return value


def provider_plan():
    """The fixture plan with the real provider's unknown structure on the 25 creates."""
    plan = copy.deepcopy(PLAN)
    for address, unknown in PROVIDER_SHAPE.items():
        change = resource(plan, address)["change"]
        change["after_unknown"] = copy.deepcopy(unknown)
        change["after"] = unknown_to_null(change["after"], unknown)
    synchronize(plan)
    return plan


class FixtureTests(unittest.TestCase):
    def reject(self, mutate, prefix=None, sync=True, context=False, base=None):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = copy.deepcopy(PLAN if base is None else base)
        mutate(plan)
        if sync:
            synchronize(plan)
        try:
            (G.context_from_plan(plan, ACCOUNT_SHA) if context else G.validate(plan, RENDERED))
        except G.Rejected as error:
            if prefix:
                self.assertTrue(str(error).startswith(prefix), str(error))
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            # Removing a redundant shape check may still reject in a later
            # parser/index operation. That is fail-closed, not a killed mutant.
            pass
        else:
            self.fail("invalid offline fixture accepted")

    def test_positive_real_hcl_console_render_and_fixed_addresses(self):
        self.assertEqual(len(RENDERED["resources"]), 25)
        self.assertEqual(set(RENDERED["resources"]), ORIGINAL.NEW)
        self.assertEqual(G.validate(copy.deepcopy(PLAN), RENDERED)["result"], "PASS")
        self.assertEqual(G.context_from_plan(PLAN, ACCOUNT_SHA), ORIGINAL.exporter.fixture_context())
        for address, values in RENDERED["resources"].items():
            if address.startswith("aws_sfn_state_machine"):
                definition = json.loads(values["definition"])
                self.assertEqual(definition["QueryLanguage"], "JSONata")
                self.assertNotIn("Draft.NotImplemented", values["definition"])
            if address.startswith(("aws_scheduler_schedule.", "aws_cloudwatch_event_rule.")):
                # The P3-a..P3-c0 source; since P3-c the real source differs in exactly this one value.
                self.assertEqual(values["state"], "DISABLED")
                self.assertEqual(RENDERED_LIVE["resources"][address], {**values, "state": "ENABLED"})
            else:
                self.assertEqual(RENDERED_LIVE["resources"][address], values)

    def test_pg0_complete_errored_applyable_format_version(self):
        for key, value in (("complete", False), ("errored", True), ("applyable", False), ("format_version", "unknown"), ("terraform_version", "0.0.0")):
            with self.subTest(key=key):
                self.reject(lambda p: p.update({key: value}), "PG0")

    def test_pg1_exact_create_set_and_no_replace_update_destroy_import_move(self):
        address = "aws_ssm_document.od_readiness"
        for actions in (["delete", "create"], ["create", "delete"], ["update"], ["delete"], ["no-op"]):
            self.reject(lambda p: resource(p, address)["change"].update(actions=actions), "PG1")
        self.reject(lambda p: p["resource_changes"].pop(), "PG1")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_lambda_function.evil", "mode": "managed", "type": "aws_lambda_function", "change": {"actions": ["create"], "before": None, "after": {}}}), "PG1")
        self.reject(lambda p: resource(p, address)["change"].update(before={"existing": True}), "PG1")
        self.reject(lambda p: resource(p, address)["change"].update(importing={"id": "MOCK"}), "PG1")
        self.reject(lambda p: resource(p, address).update(previous_address="aws_ssm_document.old"), "PG1")

    def test_duplicates_modes_and_all_existing_resources_present(self):
        self.reject(lambda p: p["resource_changes"].append(copy.deepcopy(p["resource_changes"][0])), "PG1")
        self.reject(lambda p: resource(p, "aws_ssm_document.od_readiness").update(mode="data"), "PG1")
        self.reject(lambda p: p["prior_state"]["values"]["root_module"]["resources"].pop(0), "PG2")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "PG2")
        self.reject(lambda p: after(p, "aws_instance.demo").update(id="i-00000000000000002"), "PG2")
        self.reject(lambda p: resource(p, "aws_instance.demo")["change"].update(after_unknown={"id": True}), "PG2")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "PG2")
        def missing_from_both(p):
            address = "aws_budgets_budget.monthly_cost"
            p["prior_state"]["values"]["root_module"]["resources"] = [r for r in p["prior_state"]["values"]["root_module"]["resources"] if r["address"] != address]
            p["resource_changes"].remove(resource(p, address))
        self.reject(missing_from_both, "PG2")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_instance.extra", "mode": "managed", "type": "aws_instance", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}), "PG2")

    def test_pg2_planned_values_are_independent_consistent_snapshot(self):
        self.reject(lambda p: p["planned_values"]["root_module"]["resources"].pop(0), "PG2", sync=False)
        self.reject(lambda p: p["planned_values"]["root_module"]["resources"][0]["values"].update(MOCK="tampered"), "PG2", sync=False)
        self.reject(lambda p: p["planned_values"]["root_module"]["resources"].append({"address": "aws_instance.extra", "mode": "managed", "values": {}}), "PG2", sync=False)

    def test_pg3_outputs_unchanged_and_known(self):
        for change in ({"actions": ["update"], "before": 1, "after": 2}, {"actions": ["no-op"], "before": 1, "after": 2}, {"actions": ["no-op"], "before": 1, "after": 1, "after_unknown": True}):
            self.reject(lambda p: p.update(output_changes={"MOCK": change}), "PG3")
        self.reject(lambda p: p["planned_values"].update(outputs={"MOCK": {"value": "extra"}}), "PG3")

    def test_pg4_only_exact_drift_fields(self):
        plan = copy.deepcopy(PLAN)
        value = copy.deepcopy(after(plan, "aws_instance.demo"))
        plan["resource_drift"] = [{"address": "aws_instance.demo", "change": {"actions": ["update"], "before": dict(value, instance_state="running"), "after": dict(value, instance_state="stopped")}}]
        bind_refreshed(plan, "aws_instance.demo", dict(value, instance_state="stopped"))
        self.assertEqual(G.validate(plan, RENDERED)["result"], "PASS")
        self.reject(lambda p: p.update(resource_drift=[{"address": "aws_instance.unexpected", "change": {"before": {}, "after": {}}}]), "PG4")
        def bad_field(p):
            value = copy.deepcopy(after(p, "aws_instance.demo"))
            p["resource_drift"] = [{"address": "aws_instance.demo", "change": {"actions": ["update"], "before": dict(value, instance_type="t3a.medium"), "after": dict(value, instance_type="m7i.48xlarge")}}]
            bind_refreshed(p, "aws_instance.demo", dict(value, instance_type="m7i.48xlarge"))
        self.reject(bad_field, "PG4")

    def test_pg5_schedule_rule_table_document_content(self):
        cases = [("aws_scheduler_schedule.runtime_orchestration[\"day_open\"]", "state", "ENABLED"),
                 ("aws_scheduler_schedule.runtime_orchestration[\"day_close\"]", "schedule_expression", "cron(0 0 * * ? *)"),
                 ("aws_cloudwatch_event_rule.origin_guard_signals", "state", "ENABLED"),
                 ("aws_dynamodb_table.runtime_control", "deletion_protection_enabled", False),
                 ("aws_ssm_document.od_readiness", "document_type", "Automation"),
                 ("aws_ssm_document.spot_smoke", "content", "{}")]
        for address, key, value in cases:
            self.reject(lambda p: after(p, address).update({key: value}), "PG5")
        self.reject(lambda p: after(p, "aws_ssm_document.od_readiness").update(permissions={"type": "Share"}), "PG5")
        self.reject(lambda p: after(p, "aws_dynamodb_table.runtime_control").update(stream_enabled=True), "PG5")
        self.reject(lambda p: after(p, "aws_cloudwatch_event_target.spot_capacity_unavailable").update(dead_letter_config=[{"arn": "MOCK"}]), "PG5")
        self.reject(lambda p: after(p, "aws_iam_role.runtime_events")["tags"].update(Name="unreviewed"), "PG5")

    def test_pg5_real_asl_exactness_arming_write_fence_and_target_scope(self):
        for address in sorted(a for a in ORIGINAL.NEW if a.startswith("aws_sfn_state_machine")):
            def mutate(p):
                definition = json.loads(after(p, address)["definition"])
                definition["StartAt"] = "UnreviewedBypass"
                after(p, address)["definition"] = json.dumps(definition)
            self.reject(mutate, "PG5")
        self.reject(lambda p: after(p, "aws_sfn_state_machine.runtime[\"origin_guard\"]").update(role_arn="arn:aws:iam::000000000000:role/ec-portfolio-demo-runtime-orchestrator"), "PG5")
        self.reject(lambda p: after(p, "aws_sfn_state_machine.runtime[\"day_open\"]").update(publish=True), "PG5")
        self.reject(lambda p: after(p, "aws_sfn_state_machine.runtime[\"day_open\"]").update(logging_configuration=[{"level": "ALL"}]), "PG5")
        self.reject(lambda p: after(p, "aws_cloudwatch_event_target.origin_guard_signals_origin_guard").update(arn="arn:aws:states:ap-northeast-1:000000000000:stateMachine:unreviewed"), "PG5")

    def test_pg5_iam_json_exactness_no_wildcard_no_extra_resource_or_action(self):
        for address, key in (("aws_iam_role_policy.runtime_orchestrator", "policy"), ("aws_iam_role_policy.runtime_eip_writer", "policy"), ("aws_iam_role.runtime_events", "assume_role_policy")):
            def mutate(p):
                policy = json.loads(after(p, address)[key])
                policy["Statement"].append({"Effect": "Allow", "Action": "*", "Resource": "*"})
                after(p, address)[key] = json.dumps(policy)
            self.reject(mutate, "PG5")
        self.reject(lambda p: after(p, "aws_iam_role_policy.runtime_events").update(policy="not JSON"), "PG5")
        def duplicate_policy_key(p):
            policy = after(p, "aws_iam_role_policy.runtime_events")["policy"]
            after(p, "aws_iam_role_policy.runtime_events")["policy"] = '{"Statement":[{"Effect":"Allow","Action":"*","Resource":"*"}],' + policy[1:]
        self.reject(duplicate_policy_key, "PG0 duplicate JSON key")

    def test_pg5_configuration_refs_cannot_be_satisfied_by_unknown_flags(self):
        plan = copy.deepcopy(PLAN)
        address = "aws_sfn_state_machine.runtime[\"day_open\"]"
        after(plan, address)["role_arn"] = None
        resource(plan, address)["change"]["after_unknown"] = {"role_arn": True}
        synchronize(plan)
        self.assertEqual(G.validate(plan, RENDERED)["result"], "PASS")
        for value in ({"references": ["aws_iam_role.unreviewed.arn"]}, {"constant_value": "unreviewed"}):
            self.reject(lambda p: configuration(p, "aws_sfn_state_machine.runtime")["expressions"].update(role_arn=value), "PG5")
        self.reject(lambda p: configuration(p, "aws_sfn_state_machine.runtime").update(provider_config_key="aws.other"), "PG5")
        self.reject(lambda p: configuration(p, "aws_sfn_state_machine.runtime").update(for_each_expression={"references": ["local.unreviewed"]}), "PG5")
        self.reject(lambda p: configuration(p, "aws_cloudwatch_event_rule.origin_guard_signals")["expressions"]["state"].update(constant_value="ENABLED"), "PG5")
        self.reject(lambda p: configuration(p, "aws_scheduler_schedule.runtime_orchestration")["expressions"].update(target=[]), "PG5")
        self.reject(lambda p: configuration(p, "aws_scheduler_schedule.runtime_orchestration")["expressions"]["target"].append({}), "PG5")
        self.reject(lambda p: configuration(p, "aws_iam_role.runtime_events")["expressions"].pop("assume_role_policy"), "PG5")
        self.reject(lambda p: configuration(p, "aws_iam_role.runtime_events")["expressions"].update(permissions_boundary={"constant_value": "MOCK"}), "PG5")
        def unknown_policy(p):
            after(p, "aws_iam_role_policy.runtime_orchestrator")["policy"] = None
            resource(p, "aws_iam_role_policy.runtime_orchestrator")["change"]["after_unknown"] = {"policy": True}
        self.reject(unknown_policy, "PG5")

    def test_unknown_omitted_or_null_and_disabled_provider_defaults(self):
        plan = copy.deepcopy(PLAN)
        address = "aws_sfn_state_machine.runtime[\"day_open\"]"
        after(plan, address)["role_arn"] = None
        resource(plan, address)["change"]["after_unknown"] = {"role_arn": True}
        after(plan, address).update(logging_configuration=[{"level": "OFF", "include_execution_data": False, "log_destination": ""}], tracing_configuration=[{"enabled": False}], encryption_configuration=[{"type": "AWS_OWNED_KEY", "kms_key_id": None, "kms_data_key_reuse_period_seconds": None}])
        after(plan, "aws_dynamodb_table.runtime_control")["point_in_time_recovery"] = [{"enabled": False, "recovery_period_in_days": 35}]
        synchronize(plan)
        target = next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == address)
        target["values"] = copy.deepcopy(after(plan, address))
        target["values"].pop("role_arn")
        self.assertEqual(G.validate(plan, RENDERED)["result"], "PASS")
        target["values"]["role_arn"] = "concrete-unreviewed-value"
        with self.assertRaises(G.Rejected):
            G.validate(plan, RENDERED)
        for key, value in (("logging_configuration", [{"level": "OFF", "include_execution_data": True}]),
                           ("tracing_configuration", [{"enabled": True}]),
                           ("encryption_configuration", [{"type": "CUSTOMER_MANAGED_KMS_KEY", "kms_key_id": "MOCK"}])):
            self.reject(lambda p: after(p, address).update({key: value}), "PG5")
        self.reject(lambda p: after(p, "aws_dynamodb_table.runtime_control").update(point_in_time_recovery=[{"enabled": True, "recovery_period_in_days": 35}]), "PG5")
        for key in ("managed_policy_arns", "inline_policy", "permissions_boundary"):
            self.reject(lambda p: after(p, "aws_iam_role.runtime_events").update({key: ["MOCK_UNREVIEWED_GRANT"]}), "PG5")

    def test_only_schema_computed_unconfigured_role_attachment_observation_may_be_unknown(self):
        plan = copy.deepcopy(PLAN)
        address = "aws_iam_role.runtime_events"
        after(plan, address)["managed_policy_arns"] = None
        resource(plan, address)["change"]["after_unknown"] = {"managed_policy_arns": True}
        synchronize(plan)
        target = next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == address)
        target["values"] = copy.deepcopy(after(plan, address))
        target["values"].pop("managed_policy_arns")
        self.assertEqual(G.validate(plan, RENDERED)["result"], "PASS")
        # inline_policy is the one other role setting the provider computes; it
        # may be unknown as a whole with no planned policy. Boundaries and
        # force-detach have no such exception.
        inline = copy.deepcopy(plan)
        after(inline, address)["inline_policy"] = None
        resource(inline, address)["change"]["after_unknown"]["inline_policy"] = True
        synchronize(inline)
        self.assertEqual(G.validate(inline, RENDERED)["result"], "PASS")
        for field in ("permissions_boundary", "force_detach_policies"):
            def unknown(p):
                after(p, address)[field] = None
                resource(p, address)["change"]["after_unknown"] = {field: True}
            self.reject(unknown, "PG5")
        self.reject(lambda p: configuration(p, address)["expressions"].update(managed_policy_arns={"references": ["aws_iam_policy.unreviewed.arn"]}), "PG5")

    def test_real_provider_662_unknown_shape_passes(self):
        listed = {(base, key) for base, keys in G.COMPUTED_UNKNOWN.items() for key in keys}
        seen = {(address.split("[")[0], key) for address, unknown in PROVIDER_SHAPE.items() for key, value in unknown.items() if value is True}
        self.assertTrue(listed <= seen, sorted(listed - seen))
        self.assertEqual(set(PROVIDER_SHAPE), G.NEW)
        self.assertEqual(G.validate(provider_plan(), RENDERED)["result"], "PASS")

    def test_provider_computed_unknown_only_as_listed_whole_and_unplanned(self):
        base = provider_plan()
        machine = 'aws_sfn_state_machine.runtime["day_open"]'
        table = "aws_dynamodb_table.runtime_control"
        def unknown(address, key, value=None, mark=True):
            def mutate(p):
                after(p, address)[key] = value
                resource(p, address)["change"]["after_unknown"][key] = mark
            return mutate
        for address, key in ((machine, "publish"), (table, "stream_enabled"), (table, "local_secondary_index"), (table, "replica"),
                             ("aws_iam_role.runtime_events", "permissions_boundary"), ("aws_iam_role.runtime_orchestrator", "force_detach_policies")):
            self.reject(unknown(address, key), "PG5 unexpected unknown " + address.split("[")[0] + "/" + key, base=base)
        self.reject(unknown(machine, "tracing_configuration", [], [{"enabled": True}]), "PG5 partially unknown computed setting", base=base)
        # An unknown setting with a planned value is already rejected as an
        # unknown leaf with a concrete value, before the setting checks.
        self.reject(unknown(machine, "logging_configuration", [{"level": "OFF", "include_execution_data": False}]), "PG2 unknown leaf has concrete value", base=base)
        self.reject(unknown("aws_iam_role.runtime_eip_writer", "inline_policy", [{"name": "MOCK", "policy": "{}"}]), "PG2 unknown leaf has concrete value", base=base)
        self.reject(unknown(table, "global_secondary_index", [{"name": "MOCK", "hash_key": "pk", "projection_type": "ALL"}]), "PG2 unknown leaf has concrete value", base=base)
        self.reject(lambda p: configuration(p, "aws_sfn_state_machine.runtime")["expressions"].update(logging_configuration=[{"level": {"constant_value": "OFF"}}]), "PG5", base=base)
        self.reject(lambda p: configuration(p, table)["expressions"].update(point_in_time_recovery=[{"enabled": {"constant_value": False}}]), "PG5", base=base)

    def test_enabled_logging_tracing_kms_pitr_index_stream_and_grants_reject(self):
        base = provider_plan()
        machine = 'aws_sfn_state_machine.runtime["origin_guard"]'
        table = "aws_dynamodb_table.runtime_control"
        role = "aws_iam_role.runtime_orchestrator"
        def known(address, key, value):
            def mutate(p):
                after(p, address)[key] = value
                resource(p, address)["change"]["after_unknown"].pop(key, None)
            return mutate
        for address, key, value in ((machine, "logging_configuration", [{"level": "ALL", "include_execution_data": True, "log_destination": "arn:aws:logs:MOCK"}]),
                                    (machine, "tracing_configuration", [{"enabled": True}]),
                                    (machine, "encryption_configuration", [{"type": "CUSTOMER_MANAGED_KMS_KEY", "kms_key_id": "MOCK"}]),
                                    (machine, "publish", True), (machine, "version_description", "MOCK"),
                                    (table, "point_in_time_recovery", [{"enabled": True, "recovery_period_in_days": 35}]),
                                    (table, "global_secondary_index", [{"name": "MOCK", "hash_key": "pk", "projection_type": "ALL"}]),
                                    (table, "local_secondary_index", [{"name": "MOCK", "range_key": "sk", "projection_type": "ALL"}]),
                                    (table, "stream_enabled", True), (table, "replica", [{"region_name": "us-east-1"}]),
                                    (role, "inline_policy", [{"name": "MOCK", "policy": "{\"Statement\":[]}"}]),
                                    (role, "permissions_boundary", "arn:aws:iam::aws:policy/MOCK"),
                                    (role, "managed_policy_arns", ["arn:aws:iam::aws:policy/MOCK"])):
            self.reject(known(address, key, value), "PG5", base=base)

    def test_pg4_database_restorable_time_drifts_only_with_the_listed_fields(self):
        value = copy.deepcopy(after(PLAN, "aws_db_instance.demo"))
        before = dict(value, status="stopped", latest_restorable_time="2026-10-21T08:00:00Z")
        refreshed = dict(value, status="available", latest_restorable_time="2026-10-29T02:10:00Z")
        def drift(extra=None, actions=None):
            def mutate(p):
                b, a = dict(before), dict(refreshed)
                if extra:
                    b[extra[0]], a[extra[0]] = extra[1], extra[2]
                p["resource_drift"] = [{"address": "aws_db_instance.demo", "change": {"actions": ["update"], "before": b, "after": a}}]
                bind_refreshed(p, "aws_db_instance.demo", a)
                if actions:
                    resource(p, "aws_db_instance.demo")["change"]["actions"] = actions
            return mutate
        plan = copy.deepcopy(PLAN)
        drift()(plan)
        self.assertEqual(G.validate(plan, RENDERED)["result"], "PASS")
        for extra in (("engine_version", "10.11.9", "10.11.10"), ("allocated_storage", 20, 30), ("publicly_accessible", False, True)):
            self.reject(drift(extra), "PG4 unexpected drift fields")
        self.reject(drift(actions=["update"]), "PG1")

    def test_context_rejects_missing_account_identity_targets_and_resource_scope(self):
        prior = lambda p, a: next(r["values"] for r in p["prior_state"]["values"]["root_module"]["resources"] if r["address"] == a)
        for address, key, value in (("aws_iam_role.scheduler", "arn", "arn:aws:iam::000000000000:role/evil"),
                                     ("aws_instance.demo", "id", "i-unreviewed"), ("aws_instance.demo", "primary_network_interface_id", "eni-unreviewed"),
                                     ("aws_eip.ec2_origin", "allocation_id", "eipalloc-unreviewed"), ("aws_db_instance.demo", "identifier", "measurement"),
                                     ("aws_autoscaling_group.ecs_spot", "name", "ec-portfolio-demo-ecs-measure"),
                                     ("aws_ecr_repository.demo_api", "repository_url", "attacker/repo"), ("aws_cloudfront_distribution.api", "domain_name", "attacker.test")):
            self.reject(lambda p: prior(p, address).update({key: value}), "PG0", context=True)
        self.reject(lambda p: prior(p, "aws_instance.demo").pop("primary_network_interface_id"), "PG0", context=True)
        with self.assertRaises(G.Rejected):
            G.context_from_plan(PLAN, hashlib.sha256(b"111111111111").hexdigest())
        self.reject(lambda p: p["planned_values"]["root_module"]["resources"].append({"address": "data.aws_caller_identity.current", "mode": "data", "values": {"account_id": "111111111111"}}), "PG0", context=True)


def without_us_east_1(plan):
    """The provider layout before #107: no alias and no ACM resource block."""
    del plan["configuration"]["provider_config"]["aws.us_east_1"]
    plan["configuration"]["root_module"]["resources"] = [r for r in plan["configuration"]["root_module"]["resources"] if r["address"] not in ACM_BLOCKS]


class ProviderConfigTests(unittest.TestCase):
    """PG0: the default AWS provider and the us-east-1 alias of #107, accepted only
    in the reviewed shape and only for the two ACM resource blocks."""

    def accepted(self, mutate=lambda plan: None):
        plan = copy.deepcopy(PLAN)
        mutate(plan)
        self.assertEqual(G.context_from_plan(plan, ACCOUNT_SHA), G.exporter.fixture_context())
        return plan

    def rejected(self, mutate, code, approved=ACCOUNT_SHA):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = copy.deepcopy(PLAN)
        mutate(plan)
        with self.assertRaises(G.Rejected) as caught:
            G.context_from_plan(plan, approved)
        self.assertEqual(str(caught.exception), code)

    @staticmethod
    def alias(update=None, drop=(), expressions=None, drop_expressions=()):
        def mutate(plan):
            config = plan["configuration"]["provider_config"]["aws.us_east_1"]
            config.update(update or {})
            for key in drop:
                config.pop(key)
            if expressions or drop_expressions:
                config["expressions"].update(expressions or {})
                for key in drop_expressions:
                    config["expressions"].pop(key)
        return mutate

    @staticmethod
    def default(update=None, expressions=None, drop_expressions=()):
        def mutate(plan):
            config = plan["configuration"]["provider_config"]["aws"]
            config.update(update or {})
            config["expressions"].update(expressions or {})
            for key in drop_expressions:
                config["expressions"].pop(key)
        return mutate

    @staticmethod
    def bind(address, key):
        return lambda plan: configuration(plan, address).update(provider_config_key=key)

    def test_default_provider_and_exact_us_east_1_alias_accepted(self):
        plan = self.accepted()
        self.assertEqual(plan["configuration"]["provider_config"], PROVIDER_CONFIG)
        self.assertEqual({r["address"] for r in plan["configuration"]["root_module"]["resources"] if r["provider_config_key"] == "aws.us_east_1"}, set(ACM_BLOCKS))
        self.assertEqual(G.validate(copy.deepcopy(PLAN), RENDERED)["result"], "PASS")

    def test_configuration_without_the_alias_still_accepted(self):
        plan = self.accepted(without_us_east_1)
        self.assertFalse([key for key in plan["configuration"]["provider_config"] if key.startswith("aws.")])
        self.assertEqual(G.validate(plan, RENDERED)["result"], "PASS")

    def test_unknown_alias_rejected(self):
        for key in ("aws.other", "aws.us_west_2", "aws.us_east_1_copy", "aws.US_EAST_1", "aws.us-east-1"):
            def add(plan, key=key):
                plan["configuration"]["provider_config"][key] = copy.deepcopy(PROVIDER_CONFIG["aws.us_east_1"])
            self.rejected(add, "PG0 provider credential override")
            self.rejected(lambda plan, add=add: (without_us_east_1(plan), add(plan)), "PG0 provider credential override")

    def test_alias_metadata_mismatch_rejected(self):
        for mutate in (self.alias({"alias": "us_west_2"}), self.alias({"alias": "US_EAST_1"}), self.alias({"name": "awscc"}),
                       self.alias({"module_address": "module.edge"}), self.alias(drop=("alias",)), self.alias(drop=("name",)),
                       self.alias({"version_constraint": "~> 6.0"}), self.alias(drop=("version_constraint",)), self.alias(drop=("expressions",))):
            self.rejected(mutate, "PG0 us-east-1 provider config")
        for value in ({}, "aws", None, ["us_east_1"]):
            self.rejected(lambda plan, value=value: plan["configuration"]["provider_config"].update({"aws.us_east_1": value}), "PG0 us-east-1 provider config")

    def test_other_provider_full_name_rejected(self):
        for name in ("registry.terraform.io/hashicorp/awscc", "registry.example.com/hashicorp/aws", "hashicorp/aws"):
            self.rejected(self.alias({"full_name": name}), "PG0 us-east-1 provider config")
            self.rejected(self.default({"full_name": name}), "PG0 provider credential override")

    def test_other_region_rejected(self):
        for region in ("us-west-2", "ap-northeast-1", "US-EAST-1", "us-east-1 "):
            self.rejected(self.alias(expressions={"region": {"constant_value": region}}), "PG0 us-east-1 provider config")
        self.rejected(self.default(expressions={"region": {"constant_value": "us-east-1"}}), "PG0 provider credential override")

    def test_region_expression_tampered_rejected(self):
        for region in ({"references": ["local.aws_region"]}, {"references": ["var.region"]},
                       {"constant_value": "us-east-1", "references": ["local.aws_region"]}, {"constant_value": ["us-east-1"]}):
            self.rejected(self.alias(expressions={"region": region}), "PG0 us-east-1 provider config")
        self.rejected(self.alias(drop_expressions=("region",)), "PG0 us-east-1 provider config")
        self.rejected(self.default(expressions={"region": {"references": ["var.region"]}}), "PG0 provider credential override")
        self.rejected(self.default(drop_expressions=("region",)), "PG0 provider credential override")

    def test_default_tags_tampered_rejected(self):
        for tags in ([{"tags": {"references": ["local.other_tags"]}}], [{"tags": {"constant_value": {}}}], [],
                     [{"tags": {"references": ["local.common_tags"]}}, {"tags": {"references": ["local.common_tags"]}}]):
            self.rejected(self.alias(expressions={"default_tags": tags}), "PG0 us-east-1 provider config")
        self.rejected(self.alias(drop_expressions=("default_tags",)), "PG0 us-east-1 provider config")
        self.rejected(self.default(drop_expressions=("default_tags",)), "PG0 provider credential override")

    def test_credential_override_rejected(self):
        for name in ("profile", "access_key", "secret_key", "token", "shared_credentials_files", "shared_config_files"):
            self.rejected(self.alias(expressions={name: {"constant_value": "MOCK"}}), "PG0 us-east-1 provider config")
            self.rejected(self.default(expressions={name: {"constant_value": "MOCK"}}), "PG0 provider credential override")

    def test_assume_role_rejected(self):
        for name in ("assume_role", "assume_role_with_web_identity"):
            block = [{"role_arn": {"constant_value": "arn:aws:iam::000000000000:role/MOCK"}}]
            self.rejected(self.alias(expressions={name: block}), "PG0 us-east-1 provider config")
            self.rejected(self.default(expressions={name: block}), "PG0 provider credential override")

    def test_endpoint_override_rejected(self):
        for name, value in (("endpoints", [{"acm": {"constant_value": "https://acm.example.com"}}]), ("sts_region", {"constant_value": "us-west-2"}),
                            ("use_fips_endpoint", {"constant_value": True}), ("http_proxy", {"constant_value": "http://proxy.example.com"})):
            self.rejected(self.alias(expressions={name: value}), "PG0 us-east-1 provider config")
            self.rejected(self.default(expressions={name: value}), "PG0 provider credential override")

    def test_other_resource_on_the_alias_rejected(self):
        self.rejected(self.bind("aws_sfn_state_machine.runtime", "aws.us_east_1"), "PG0 us-east-1 provider scope")
        self.rejected(lambda plan: plan["configuration"]["root_module"]["resources"].append(
            {"address": "aws_cloudfront_distribution.api", "mode": "managed", "provider_config_key": "aws.us_east_1"}), "PG0 us-east-1 provider scope")
        self.rejected(lambda plan: plan["configuration"]["root_module"]["resources"].append(
            {"address": "aws_route53_record.custom_domain_validation", "mode": "managed", "provider_config_key": "aws.us_east_1",
             "for_each_expression": {"references": ["local.custom_domain_hostnames"]}}), "PG0 us-east-1 provider scope")
        # Without the alias no resource may name it.
        self.rejected(lambda plan: (without_us_east_1(plan), self.bind("aws_sfn_state_machine.runtime", "aws.us_east_1")(plan)), "PG0 us-east-1 provider scope")

    def test_acm_provider_binding_changed_rejected(self):
        for address in ACM_BLOCKS:
            self.rejected(self.bind(address, "aws"), "PG0 us-east-1 provider scope")
            self.rejected(self.bind(address, "aws.other_region"), "PG0 us-east-1 provider scope")
            self.rejected(lambda plan, address=address: plan["configuration"]["root_module"]["resources"].remove(configuration(plan, address)), "PG0 us-east-1 provider scope")
            # Without the alias an ACM block on the default provider would be in the Demo region.
            self.rejected(lambda plan, address=address: (without_us_east_1(plan), plan["configuration"]["root_module"]["resources"].append(
                {**ACM_CONFIGURATION[ACM_BLOCKS.index(address)], "provider_config_key": "aws"})), "PG0 us-east-1 provider scope")

    def test_caller_identity_and_account_digest_still_bound(self):
        self.rejected(self.bind("data.aws_caller_identity.current", "aws.us_east_1"), "PG0 caller provider binding")
        self.rejected(lambda plan: None, "PG0 unapproved account", approved=hashlib.sha256(b"111111111111").hexdigest())
        self.rejected(lambda plan: next(r for r in plan["prior_state"]["values"]["root_module"]["resources"]
                                        if r["address"] == "data.aws_caller_identity.current")["values"].update(account_id="111111111111"), "PG0 refreshed caller account mismatch")


class RevisionTests(unittest.TestCase):
    def view(self):
        return G.load(HERE / "fixtures/terraform116-measurement-drift.json")

    def deny(self, plan, mutation, prefix="PG4"):
        global REVISION_NEGATIVES
        candidate = copy.deepcopy(plan)
        mutation(candidate)
        REVISION_NEGATIVES += 1
        with self.assertRaises(G.Rejected) as rejected:
            G.drift_check(candidate)
        self.assertTrue(str(rejected.exception).startswith(prefix), str(rejected.exception))

    def test_prior_only_caller_layout_and_approved_account_binding(self):
        self.assertFalse(any(r.get("mode") == "data" for r in PLAN["planned_values"]["root_module"]["resources"]))
        self.assertEqual(G.context_from_plan(PLAN, ACCOUNT_SHA), G.exporter.fixture_context())
        for approved in (None, "", "f" * 64, ACCOUNT_SHA.upper(), ACCOUNT_SHA[:-1], "000000000000"):
            with self.assertRaises(G.Rejected):
                G.context_from_plan(PLAN, approved)
        wrong_sha = hashlib.sha256(b"111111111111").hexdigest()
        with self.assertRaises(G.Rejected):
            G.context_from_plan(PLAN, wrong_sha)
        plan = copy.deepcopy(PLAN)
        caller = next(r for r in plan["prior_state"]["values"]["root_module"]["resources"] if r["address"] == "data.aws_caller_identity.current")
        caller["values"]["account_id"] = "111111111111"
        with self.assertRaises(G.Rejected):
            G.context_from_plan(plan, ACCOUNT_SHA)

    def test_provider_overrides_and_aliases_rejected(self):
        for name in ("profile", "access_key", "secret_key", "assume_role", "endpoints", "shared_credentials_files"):
            plan = copy.deepcopy(PLAN)
            plan["configuration"]["provider_config"]["aws"]["expressions"][name] = {"constant_value": "MOCK"}
            with self.assertRaises(G.Rejected):
                G.context_from_plan(plan, ACCOUNT_SHA)
        plan = copy.deepcopy(PLAN)
        plan["configuration"]["provider_config"]["aws.other"] = {}
        with self.assertRaises(G.Rejected):
            G.context_from_plan(plan, ACCOUNT_SHA)
        plan = copy.deepcopy(PLAN)
        configuration(plan, "data.aws_caller_identity.current")["provider_config_key"] = "aws.other"
        with self.assertRaises(G.Rejected):
            G.context_from_plan(plan, ACCOUNT_SHA)

    def test_real_drift_projection_all_five_and_integrated_25_create_plan(self):
        view = self.view()
        self.assertEqual(len(view["resource_drift"]), 5)
        G.drift_check(view)
        plan = copy.deepcopy(PLAN)
        for row in view["prior_state"]["values"]["root_module"]["resources"]:
            bind_refreshed(plan, row["address"], row["values"])
        plan["configuration"]["root_module"]["resources"] += view["configuration"]["root_module"]["resources"]
        plan.update(resource_drift=view["resource_drift"], timestamp=view["timestamp"])
        self.assertEqual(G.validate(plan, RENDERED)["result"], "PASS")
        # A historical convergence plan does not acquire 25 new resources.
        plan["resource_changes"] = [r for r in plan["resource_changes"] if r["address"] not in G.NEW]
        with self.assertRaises(G.Rejected):
            G.validate(plan, RENDERED)

    def test_normalization_only_exact_path_direction_and_shape(self):
        view = self.view()
        group = "aws_autoscaling_group.ecs_spot_measurement[0]"
        drift = lambda p: next(r["change"] for r in p["resource_drift"] if r["address"] == group)
        for value in (["Launch"], {}, "", False):
            def mutation(p):
                drift(p)["after"]["suspended_processes"] = value
                bind_refreshed(p, group, drift(p)["after"])
            self.deny(view, mutation)
        def reverse(p):
            drift(p)["before"]["enabled_metrics"] = []
            drift(p)["after"]["enabled_metrics"] = None
            bind_refreshed(p, group, drift(p)["after"])
        self.deny(view, reverse)
        def hidden_sg(p):
            row = next(r for r in p["resource_drift"] if r["address"].startswith("aws_launch_template."))
            for side in ("before", "after"):
                row["change"][side]["network_interfaces"][0]["security_groups"] = ["sg-" + side]
            bind_refreshed(p, row["address"], row["change"]["after"])
        self.deny(view, hidden_sg)

    def test_drift_unknown_duplicate_new_address_and_action_rejected(self):
        view = self.view()
        for actions in (["delete"], ["create"], ["delete", "create"], ["no-op"]):
            self.deny(view, lambda p: p["resource_drift"][0]["change"].update(actions=actions))
        self.deny(view, lambda p: p["resource_drift"][0]["change"].update(after_unknown={"name": True}))
        self.deny(view, lambda p: p["resource_drift"].append(copy.deepcopy(p["resource_drift"][0])))
        self.deny(view, lambda p: p["resource_drift"][0].update(address=next(iter(G.NEW))))
        self.deny(view, lambda p: p["resource_drift"][0].update(previous_address="aws_instance.old"))

    def test_inline_observation_requires_existing_exact_separate_policy(self):
        view = self.view()
        address = "aws_iam_role.ecs_spot_measurement[0]"
        drift = lambda p: next(r["change"] for r in p["resource_drift"] if r["address"] == address)
        def extra_grant(p):
            policy = json.loads(drift(p)["after"]["inline_policy"][0]["policy"])
            policy["Statement"].append({"Effect": "Allow", "Action": "*", "Resource": "*"})
            drift(p)["after"]["inline_policy"][0]["policy"] = json.dumps(policy)
            bind_refreshed(p, address, drift(p)["after"])
        self.deny(view, extra_grant)
        self.deny(view, lambda p: drift(p)["before"].update(inline_policy=[{"name": "old-policy", "policy": "{}"}]))
        self.deny(view, lambda p: p["prior_state"]["values"]["root_module"]["resources"].pop(-1))
        def changed_policy(p):
            resource(p, "aws_iam_role_policy.ecs_spot_measurement[0]")["change"]["actions"] = ["update"]
        self.deny(view, changed_policy)
        self.deny(view, lambda p: configuration(p, address.split("[")[0])["expressions"].update(inline_policy=[]))
        def wrong_name(p):
            drift(p)["after"]["inline_policy"][0]["name"] = "other"
            bind_refreshed(p, address, drift(p)["after"])
        self.deny(view, wrong_name)

    def test_backstop_next_occurrence_not_arbitrary_timestamp(self):
        view = self.view()
        address = "aws_autoscaling_schedule.ecs_spot_measurement_backstop[0]"
        drift = lambda p: next(r["change"] for r in p["resource_drift"] if r["address"] == address)
        for value in ("2026-10-15T00:31:00Z", "2026-10-15T01:30:00Z", "2026-10-14T23:30:00Z", "2026-10-15T03:30:00Z"):
            def mutation(p):
                drift(p)["after"]["start_time"] = value
                bind_refreshed(p, address, drift(p)["after"])
            self.deny(view, mutation)
        self.deny(view, lambda p: configuration(p, address.split("[")[0])["expressions"].update(start_time={"constant_value": "MOCK"}))
        for key, value in (("recurrence", "* * * * *"), ("time_zone", "UTC"), ("desired_capacity", 1)):
            def mutation(p):
                drift(p)["after"][key] = value
                bind_refreshed(p, address, drift(p)["after"])
            self.deny(view, mutation)
        def wrong_capacity_observation(p):
            drift(p)["before"]["desired_capacity"] = 1
            drift(p)["after"]["desired_capacity"] = 1
            bind_refreshed(p, address, drift(p)["after"])
        self.deny(view, wrong_capacity_observation)

    def test_refresh_noop_must_match_every_allowed_observation(self):
        view = self.view()
        for row in view["resource_drift"]:
            address = row["address"]
            for actions in (["update"], ["delete"], ["create", "delete"]):
                self.deny(view, lambda p: resource(p, address)["change"].update(actions=actions))


def p3a2_plan():
    """The P3-a2 plan: the 25 P3-a resources now exist, and only the template, the
    group and the promotion policy change. Values are MOCK; the shape is the state
    Terraform 1.16 and AWS provider 6.62 keep for these resources."""
    plan = copy.deepcopy(PLAN)
    allocation = ORIGINAL.exporter.fixture_context()["aws_eip"]["ec2_origin"]["allocation_id"]
    prior = plan["prior_state"]["values"]["root_module"]["resources"]
    for entry in plan["resource_changes"]:
        if entry["address"] in ORIGINAL.NEW:
            values = entry["change"]["after"]
            entry["change"] = {"actions": ["no-op"], "before": values, "after": values, "after_unknown": {}}
            prior.append({"address": entry["address"], "mode": "managed", "type": entry["type"], "values": values})
    loader = lambda value: base64.b64encode(("#!/bin/bash\nreadonly BUNDLE=\"v1\"\nreadonly EIP_ALLOCATION_ID_VALUE=\"" + value + "\"\nexit 0\n").encode()).decode()
    template = {"name": "ec-portfolio-demo-ecs-spot", "latest_version": 4, "default_version": 1, "user_data": loader(allocation), "block_device_mappings": []}
    group = {**resource(plan, ORIGINAL.P3A2_GROUP)["change"]["before"], "name": "ec-portfolio-demo-ecs-spot", "capacity_rebalance": True, "min_size": 0, "desired_capacity": 0, "max_size": 2,
             "launch_template": [{"id": "lt-MOCK", "name": "ec-portfolio-demo-ecs-spot", "version": "4"}], "tag": []}
    policy = {"name": "origin-eip-promotion", "role": "ec-portfolio-demo-ecs-spot", "policy": "{}"}
    bind_refreshed(plan, ORIGINAL.P3A2_TEMPLATE, template)
    bind_refreshed(plan, ORIGINAL.P3A2_GROUP, group)
    bind_refreshed(plan, ORIGINAL.P3A2_POLICY, policy)
    change = resource(plan, ORIGINAL.P3A2_TEMPLATE)["change"]
    change.update(actions=["update"], after={**{k: v for k, v in template.items() if k != "latest_version"}, "user_data": loader("")},
                  after_unknown={"latest_version": True, "block_device_mappings": []})
    change = resource(plan, ORIGINAL.P3A2_GROUP)["change"]
    change.update(actions=["update"], after={**group, "capacity_rebalance": False, "launch_template": [{"id": "lt-MOCK", "name": "ec-portfolio-demo-ecs-spot"}]},
                  after_unknown={"launch_template": [{"version": True}], "tag": []})
    entry = resource(plan, ORIGINAL.P3A2_POLICY)
    entry["action_reason"] = "delete_because_no_resource_config"
    entry["change"].update(actions=["delete"], after=None, after_unknown={})
    plan["output_changes"] = {ORIGINAL.P3A2_OUTPUT: {"actions": ["update"], "before": 4, "after_unknown": True},
                              "ecs_spot_launch_template_id": {"actions": ["no-op"], "before": "lt-MOCK", "after": "lt-MOCK", "after_unknown": False}}
    plan["prior_state"]["values"]["outputs"] = {ORIGINAL.P3A2_OUTPUT: {"value": 4}, "ecs_spot_launch_template_id": {"value": "lt-MOCK"}}
    plan["configuration"]["root_module"]["resources"] = [r for r in plan["configuration"]["root_module"]["resources"] if r["address"] != ORIGINAL.P3A2_POLICY]
    p3a2_sync(plan)
    return plan


def p3a2_sync(plan):
    data = [r for r in plan["planned_values"]["root_module"]["resources"] if r.get("mode") == "data"]
    planned = [{"address": r["address"], "mode": r["mode"], "type": r["type"], "values": r["change"].get("after")}
               for r in plan["resource_changes"] if r["change"]["actions"] != ["delete"]]
    plan["planned_values"]["root_module"]["resources"] = planned + data
    plan["planned_values"]["outputs"] = {"ecs_spot_launch_template_id": {"value": "lt-MOCK"}}


class P3a2Tests(unittest.TestCase):
    """validate_p3a2 on the exact 0 / 2 / 1 plan and on one violation at a time."""

    def reject(self, mutate, prefix, sync=True):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = p3a2_plan()
        mutate(plan)
        if sync:
            p3a2_sync(plan)
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3a2(plan)
        self.assertTrue(str(caught.exception).startswith(prefix), str(caught.exception))

    @staticmethod
    def change(plan, address):
        return resource(plan, address)["change"]

    def test_positive_exact_plan(self):
        result = G.validate_p3a2(p3a2_plan())
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3a2", 0, 2, 1))

    def test_plan_format_is_shared_with_p3a(self):
        for key, value, prefix in (("terraform_version", "1.15.0", "PG0 plan format/version"), ("complete", False, "PG0 incomplete plan"),
                                   ("errored", True, "PG0 errored plan"), ("applyable", False, "PG0 non-applyable plan")):
            self.reject(lambda plan, k=key, v=value: plan.update({k: v}), prefix)

    def test_exact_changed_set(self):
        address = "aws_instance.demo"
        self.reject(lambda p: self.change(p, address).update(actions=["update"]), "P3A2 exact 2 updates and 1 delete")
        self.reject(lambda p: self.change(p, ORIGINAL.P3A2_POLICY).update(actions=["no-op"]), "P3A2 exact 2 updates and 1 delete")
        self.reject(lambda p: self.change(p, 'aws_scheduler_schedule.runtime_orchestration["day_open"]').update(actions=["update"]), "P3A2 exact 2 updates and 1 delete")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_iam_role_policy.extra", "mode": "managed", "type": "aws_iam_role_policy", "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}}), "P3A2 exact 2 updates and 1 delete")

    def test_root_and_existing_resources(self):
        def remove_prior(plan, address):
            plan["prior_state"]["values"]["root_module"]["resources"] = [r for r in plan["prior_state"]["values"]["root_module"]["resources"] if r["address"] != address]
        self.reject(lambda p: remove_prior(p, "aws_instance.demo"), "P3A2 wrong/incomplete root")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}), "P3A2 all prior resources represented")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3A2 all prior resources represented")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(after={"MOCK": "other"}), "P3A2 existing changed aws_instance.demo", sync=False)
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(after_unknown={"arn": True}), "P3A2 existing unknown/moved", sync=False)
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3A2 existing unknown/moved", sync=False)

    def test_update_is_in_place_bound_and_exactly_unknown(self):
        for address in (ORIGINAL.P3A2_TEMPLATE, ORIGINAL.P3A2_GROUP):
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["delete", "create"]), "P3A2 update action " + address)
            self.reject(lambda p, a=address: resource(p, a).update(previous_address="aws_x.old"), "P3A2 update import/move " + address)
            self.reject(lambda p, a=address: self.change(p, a).update(importing={"id": "x"}), "P3A2 update import/move " + address)
            self.reject(lambda p, a=address: self.change(p, a)["before"].update(name="stale"), "P3A2 update not bound to refreshed state " + address)
            self.reject(lambda p, a=address: self.change(p, a)["after_unknown"].update(name=True), "P3A2 update unknown " + address)

    def test_template_changes_only_the_allocation_line(self):
        t = ORIGINAL.P3A2_TEMPLATE
        encode = lambda text: base64.b64encode(text.encode()).decode()
        allocation = ORIGINAL.exporter.fixture_context()["aws_eip"]["ec2_origin"]["allocation_id"]
        self.reject(lambda p: self.change(p, t)["after"].update(default_version=5), "P3A2 template changed fields")
        self.reject(lambda p: self.change(p, t)["after"].update(user_data=self.change(p, t)["before"]["user_data"]), "P3A2 template changed fields")
        self.reject(lambda p: (self.change(p, t)["before"].update(latest_version=5), bind_refreshed_only(p, t)), "P3A2 template version")
        self.reject(lambda p: self.change(p, t)["after"].update(latest_version=5), "P3A2 template version", sync=False)
        extra = "#!/bin/bash\nreadonly BUNDLE=\"v1\"\nreadonly EIP_ALLOCATION_ID_VALUE=\"\"\nexit 0\nmore\n"
        self.reject(lambda p: self.change(p, t)["after"].update(user_data=encode(extra)), "P3A2 loader line count")
        bundle = "#!/bin/bash\nreadonly BUNDLE=\"v2\"\nreadonly EIP_ALLOCATION_ID_VALUE=\"\"\nexit 0\n"
        self.reject(lambda p: self.change(p, t)["after"].update(user_data=encode(bundle)), "P3A2 loader change")
        other = "#!/bin/bash\nreadonly BUNDLE=\"v1\"\nreadonly EIP_ALLOCATION_ID_VALUE=\"eipalloc-other\"\nexit 0\n"
        self.reject(lambda p: self.change(p, t)["after"].update(user_data=encode(other)), "P3A2 loader change")
        self.assertTrue(allocation)

    def test_group_changes_only_rebalance_and_version(self):
        g = ORIGINAL.P3A2_GROUP
        self.reject(lambda p: self.change(p, g)["after"].update(capacity_rebalance=True), "P3A2 group changed fields")
        self.reject(lambda p: self.change(p, g)["after"].update(health_check_type="ELB"), "P3A2 group changed fields")
        self.reject(lambda p: self.change(p, g)["after"].update(desired_capacity=1), "P3A2 group changed fields")
        def rebalance_off_before(plan):
            self.change(plan, g)["before"]["capacity_rebalance"] = False
            self.change(plan, g)["after"]["capacity_rebalance"] = True
            bind_refreshed_only(plan, g)
        self.reject(rebalance_off_before, "P3A2 capacity rebalance")
        def wrong_capacity(plan):
            for side in ("before", "after"):
                self.change(plan, g)[side]["max_size"] = 3
            bind_refreshed_only(plan, g)
        self.reject(wrong_capacity, "P3A2 group capacity")
        self.reject(lambda p: self.change(p, g)["after"]["launch_template"][0].update(id="lt-other"), "P3A2 group template reference")
        self.reject(lambda p: self.change(p, g)["after"]["launch_template"][0].update(version="5"), "P3A2 group template reference", sync=False)
        def old_reference(plan):
            self.change(plan, g)["before"]["launch_template"][0]["version"] = "3"
            bind_refreshed_only(plan, g)
        self.reject(old_reference, "P3A2 group template reference")

    def test_only_the_promotion_policy_is_removed_from_the_source(self):
        a = ORIGINAL.P3A2_POLICY
        self.reject(lambda p: resource(p, a).update(action_reason="delete_because_count_index"), "P3A2 policy delete")
        self.reject(lambda p: self.change(p, a).update(after={"name": "x"}), "P3A2 policy delete")
        self.reject(lambda p: self.change(p, a)["before"].update(name="stale"), "P3A2 policy identity")
        def other_policy(plan):
            self.change(plan, a)["before"]["name"] = "session-manager-core"
            bind_refreshed_only(plan, a)
        self.reject(other_policy, "P3A2 policy identity")
        def other_role(plan):
            self.change(plan, a)["before"]["role"] = "ec-portfolio-demo-ec2"
            bind_refreshed_only(plan, a)
        self.reject(other_role, "P3A2 policy identity")
        self.reject(lambda p: p["configuration"]["root_module"]["resources"].append({"address": a, "mode": "managed"}), "P3A2 policy still configured")

    def test_planned_values_are_consistent(self):
        def remove_planned(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(remove_planned, "P3A2 planned resource coverage", sync=False)
        def keep_policy(plan):
            plan["planned_values"]["root_module"]["resources"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "values": {}})
        self.reject(keep_policy, "P3A2 planned resource coverage", sync=False)
        def inconsistent(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == "aws_instance.demo")["values"] = {"MOCK": "other"}
        self.reject(inconsistent, "P3A2 planned value inconsistency", sync=False)

    def test_outputs(self):
        o = ORIGINAL.P3A2_OUTPUT
        self.reject(lambda p: p["output_changes"].pop(o), "P3A2 version output")
        self.reject(lambda p: p["output_changes"][o].update(actions=["no-op"]), "P3A2 version output")
        self.reject(lambda p: p["output_changes"][o].update(before=3), "P3A2 version output")
        self.reject(lambda p: p["output_changes"][o].update(after_unknown=False), "P3A2 version output")
        self.reject(lambda p: p["output_changes"]["ecs_spot_launch_template_id"].update(actions=["update"]), "P3A2 output changed")
        self.reject(lambda p: p["output_changes"]["ecs_spot_launch_template_id"].update(after="lt-other"), "P3A2 output changed")
        self.reject(lambda p: p["output_changes"]["ecs_spot_launch_template_id"].update(after_unknown=True), "P3A2 output changed")
        def snapshot(plan):
            plan["planned_values"]["outputs"]["ecs_spot_launch_template_id"] = {"value": "lt-other"}
        self.reject(snapshot, "P3A2 output snapshot changed", sync=False)

    def test_drift_is_still_checked(self):
        def drift(plan):
            plan["resource_drift"] = [{"address": "aws_iam_role.ecs_spot", "change": {"actions": ["update"], "before": {}, "after": {}, "after_unknown": {}}}]
        self.reject(drift, "PG4 unexpected drift")

    def test_only_true_leaves_count_as_unknown(self):
        self.assertEqual(G.unknown_leaves({"a": [{"b": True}, {}], "c": False, "d": {}, "e": True}), {"/a/0/b", "/e"})
        self.assertEqual(G.unknown_leaves(None), set())


FIRST_REFRESH = json.loads((HERE / "fixtures/terraform116-provider662-p3a2-first-refresh-drift.json").read_text())
FIRST_REFRESH_ADDRESSES = {"aws_iam_role.runtime_eip_writer", "aws_iam_role.runtime_events", "aws_iam_role.runtime_orchestrator",
                           "aws_ssm_document.od_readiness", "aws_ssm_document.spot_smoke"}


def add_first_refresh(plan, address):
    """The first-refresh observation in the shape of the real rejected plan: its
    attribute names and changed values, with the MOCK values of this plan."""
    shape = FIRST_REFRESH["resources"][address]
    current = resource(plan, address)["change"]["after"]
    values = {name: current.get(name, "MOCK") for name in shape["attributes"]}
    before, refreshed = dict(values, **shape["before"]), dict(values)
    if address.startswith("aws_iam_role."):
        policy = after(plan, ORIGINAL.P3A2_DRIFT_RULES[address]["observed_inline_policy"])
        refreshed["inline_policy"] = [{"name": name, "policy": policy["policy"]} for name in shape["after_observed_policy_names"]]
    else:
        refreshed.update(shape["after"])
    plan["resource_drift"].append({"address": address, "mode": "managed", "type": shape["type"], "name": shape["name"],
                                   "change": {"actions": shape["actions"], "before": before, "after": refreshed, "after_unknown": {}}})
    bind_refreshed(plan, address, refreshed)
    p3a2_sync(plan)


def add_approved_refresh(plan):
    """The three drifts the rejected plan had that the gate already allowed: the
    host and the database stopped, and the measurement backstop's next occurrence."""
    measurement = json.loads((HERE / "fixtures/terraform116-measurement-drift.json").read_text())
    address = "aws_autoscaling_schedule.ecs_spot_measurement_backstop[0]"
    row = next(r for r in measurement["resource_drift"] if r["address"] == address)
    plan["resource_drift"].append(copy.deepcopy(row))
    plan["timestamp"] = measurement["timestamp"]
    plan["configuration"]["root_module"]["resources"].append(copy.deepcopy(next(r for r in measurement["configuration"]["root_module"]["resources"] if r["address"] == address.split("[")[0])))
    bind_refreshed(plan, address, row["change"]["after"])
    for name, attributes in (("aws_db_instance.demo", {"status": ("available", "stopped"), "latest_restorable_time": ("2026-10-21T08:00:00Z", "2026-10-29T02:10:00Z")}),
                             ("aws_instance.demo", {"instance_state": ("running", "stopped")})):
        current = resource(plan, name)["change"]["after"]
        before, refreshed = dict(current), dict(current)
        for key, (old, new) in attributes.items():
            before[key], refreshed[key] = old, new
        plan["resource_drift"].append({"address": name, "mode": "managed", "type": name.split(".")[0], "change": {"actions": ["update"], "before": before, "after": refreshed, "after_unknown": {}}})
        bind_refreshed(plan, name, refreshed)
    p3a2_sync(plan)


class P3a2FirstRefreshTests(unittest.TestCase):
    """The drift of the first plan that refreshes the P3-a resources: exactly five
    addresses, each with one exact value change, and only in the p3a2 mode."""

    def plan(self, *addresses):
        plan = p3a2_plan()
        for address in addresses:
            add_first_refresh(plan, address)
        return plan

    def assert_rejected(self, plan, code, direct=False):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        with self.assertRaises(G.Rejected) as caught:
            G.drift_check(plan, G.P3A2_DRIFT_RULES) if direct else G.validate_p3a2(plan)
        self.assertEqual(str(caught.exception), code)

    def refreshed(self, address, change, code):
        """Change the observation, keep it bound to the refreshed no-op, and expect `code`."""
        plan = self.plan(address)
        row = next(r for r in plan["resource_drift"] if r["address"] == address)
        change(row["change"])
        bind_refreshed(plan, address, row["change"]["after"])
        p3a2_sync(plan)
        self.assert_rejected(plan, code)

    def test_rules_are_exactly_the_five_addresses_and_separate_from_the_general_allowlist(self):
        self.assertEqual(set(G.P3A2_DRIFT_RULES), FIRST_REFRESH_ADDRESSES)
        self.assertEqual(set(FIRST_REFRESH["resources"]), FIRST_REFRESH_ADDRESSES)
        self.assertLessEqual(FIRST_REFRESH_ADDRESSES, G.NEW)
        self.assertFalse(FIRST_REFRESH_ADDRESSES & set(G.DRIFT))
        self.assertFalse(FIRST_REFRESH_ADDRESSES & set(G.ADDRESSES["MEASUREMENT_DRIFT_RULES"]))
        self.assertEqual(len(G.DRIFT), 9)
        self.assertEqual(len(G.ADDRESSES["MEASUREMENT_DRIFT_RULES"]), 5)
        self.assertEqual(set(G.ADDRESSES["CUTOVER_DRIFT_RULES"]), {"aws_autoscaling_schedule.ecs_spot_backstop"})
        self.assertFalse(FIRST_REFRESH_ADDRESSES & set(G.ADDRESSES["CUTOVER_DRIFT_RULES"]))
        for address, rule in G.P3A2_DRIFT_RULES.items():
            self.assertEqual(rule["fields"], ["inline_policy" if ".runtime_" in address and "iam_role" in address else "permissions"])

    def test_positive_all_five_alone_and_with_the_approved_three(self):
        for addresses in [FIRST_REFRESH_ADDRESSES, *[{address} for address in sorted(FIRST_REFRESH_ADDRESSES)]]:
            result = G.validate_p3a2(self.plan(*sorted(addresses)))
            self.assertEqual((result["result"], result["creates"], result["changes"], result["destroys"]), ("PASS", 0, 2, 1))
        plan = self.plan(*sorted(FIRST_REFRESH_ADDRESSES))
        add_approved_refresh(plan)
        self.assertEqual({r["address"] for r in plan["resource_drift"]}, set(FIRST_REFRESH["resource_drift_order"]))
        plan["resource_drift"].sort(key=lambda r: FIRST_REFRESH["resource_drift_order"].index(r["address"]))
        self.assertEqual(G.validate_p3a2(plan)["result"], "PASS")
        changed = {r["address"]: r["change"]["actions"] for r in plan["resource_changes"] if r["change"]["actions"] != ["no-op"]}
        self.assertEqual(changed, {G.P3A2_TEMPLATE: ["update"], G.P3A2_GROUP: ["update"], G.P3A2_POLICY: ["delete"]})

    def test_observed_inline_policy_must_be_the_one_separate_policy(self):
        role = "aws_iam_role.runtime_eip_writer"
        policy_address = G.P3A2_DRIFT_RULES[role]["observed_inline_policy"]
        def name(change):
            change["after"]["inline_policy"][0]["name"] = "other"
        self.refreshed(role, name, "PG4 inline separate-policy binding")
        def grant(change):
            document = json.loads(change["after"]["inline_policy"][0]["policy"])
            document["Statement"].append({"Effect": "Allow", "Action": "*", "Resource": "*"})
            change["after"]["inline_policy"][0]["policy"] = json.dumps(document)
        self.refreshed(role, grant, "PG4 inline policy content")
        def second(change):
            change["after"]["inline_policy"].append(dict(change["after"]["inline_policy"][0], name="second"))
        self.refreshed(role, second, "PG4 inline observation shape")
        def no_policy(change):
            change["after"]["inline_policy"] = []
        self.refreshed(role, no_policy, "PG4 empty drift")
        def stored_before(change):
            change["before"]["inline_policy"] = [{"name": "old", "policy": "{}"}]
        self.refreshed(role, stored_before, "PG4 inline observation shape")
        def extra_key(change):
            change["after"]["inline_policy"][0]["path"] = "/"
        self.refreshed(role, extra_key, "PG4 inline separate-policy binding")
        def bind_policy(plan, **values):
            bind_refreshed(plan, policy_address, dict(after(plan, policy_address), **values))
            p3a2_sync(plan)
        plan = self.plan(role)
        bind_policy(plan, role="ec-portfolio-demo-ecs-spot")
        self.assert_rejected(plan, "PG4 inline separate-policy binding")
        # The separate policy and the observation agree, on a name the rule does not know.
        plan = self.plan(role)
        bind_policy(plan, name="other")
        row = next(r for r in plan["resource_drift"] if r["address"] == role)
        row["change"]["after"]["inline_policy"][0]["name"] = "other"
        bind_refreshed(plan, role, row["change"]["after"])
        p3a2_sync(plan)
        self.assert_rejected(plan, "PG4 inline separate-policy binding")
        plan = self.plan(role)
        configuration(plan, role)["expressions"]["inline_policy"] = []
        self.assert_rejected(plan, "PG4 configured inline policy")

    def test_separate_policy_and_observed_resource_stay_no_op(self):
        role = "aws_iam_role.runtime_events"
        plan = self.plan(role)
        resource(plan, G.P3A2_DRIFT_RULES[role]["observed_inline_policy"])["change"]["actions"] = ["update"]
        self.assert_rejected(plan, "P3A2 exact 2 updates and 1 delete")
        plan = self.plan(role)
        resource(plan, G.P3A2_DRIFT_RULES[role]["observed_inline_policy"])["change"]["actions"] = ["update"]
        self.assert_rejected(plan, "PG4 inline separate-policy binding", direct=True)
        for address in FIRST_REFRESH_ADDRESSES:
            plan = self.plan(address)
            resource(plan, address)["change"]["actions"] = ["update"]
            self.assert_rejected(plan, "P3A2 exact 2 updates and 1 delete")
            plan = self.plan(address)
            resource(plan, address)["change"]["actions"] = ["update"]
            self.assert_rejected(plan, "PG4 drift refreshed no-op binding", direct=True)
            plan = self.plan(address)
            next(r for r in plan["resource_drift"] if r["address"] == address)["change"]["after_unknown"] = {"name": True}
            self.assert_rejected(plan, "PG4 drift action/unknown")
            plan = self.plan(address)
            next(r for r in plan["resource_drift"] if r["address"] == address)["change"]["actions"] = ["delete"]
            self.assert_rejected(plan, "PG4 drift action/unknown")

    def test_no_other_field_of_a_role_or_document_may_drift(self):
        role_fields = {"permissions_boundary": ("", "arn:aws:iam::000000000000:policy/other"), "assume_role_policy": ("{}", "{\"Version\":\"2012-10-17\"}"),
                       "managed_policy_arns": ([], ["arn:aws:iam::aws:policy/AdministratorAccess"]), "max_session_duration": (3600, 43200), "path": ("/", "/other/")}
        document_fields = {"content": ("{}", "{\"changed\":true}"), "document_version": ("1", "2"), "default_version": ("1", "2"), "latest_version": ("1", "2"), "hash": ("a", "b"), "status": ("Active", "Failed")}
        for address in FIRST_REFRESH_ADDRESSES:
            for name, (old, new) in (role_fields if "iam_role" in address else document_fields).items():
                def change(row, name=name, old=old, new=new):
                    row["before"][name], row["after"][name] = old, new
                self.refreshed(address, change, "PG4 unexpected drift fields")

    def test_document_permissions_are_exactly_null_to_empty(self):
        for address in ("aws_ssm_document.od_readiness", "aws_ssm_document.spot_smoke"):
            for value in ({"type": "Share", "account_ids": "all"}, {"type": "Share", "account_ids": "111111111111"}, {"type": "Share"}, [], "", None):
                def shared(change, value=value):
                    change["after"]["permissions"] = value
                self.refreshed(address, shared, "PG4 document permissions" if value is not None else "PG4 empty drift")
            def stored(change):
                change["before"]["permissions"] = {"type": "Share", "account_ids": "111111111111"}
            self.refreshed(address, stored, "PG4 drift object keys")
            def stored_other_shape(change):
                change["before"]["permissions"] = "Share"
            self.refreshed(address, stored_other_shape, "PG4 document permissions")
            def empty_before(change):
                change["before"]["permissions"] = {}
            self.refreshed(address, empty_before, "PG4 empty drift")
            def missing(change):
                del change["before"]["permissions"]
            self.refreshed(address, missing, "PG4 drift object keys")
            def renamed(change):
                change["after"]["name"] = change["before"]["name"] = "ec-portfolio-demo-other"
            self.refreshed(address, renamed, "PG4 document permissions")
            plan = self.plan(address)
            configuration(plan, address)["expressions"]["permissions"] = {"constant_value": {}}
            self.assert_rejected(plan, "PG4 configured document permissions")

    def test_same_drift_on_any_other_role_document_or_new_resource_rejected(self):
        def foreign(address, source):
            plan = self.plan(source)
            row = plan["resource_drift"][0]
            row["address"] = address
            if not any(r["address"] == address for r in plan["resource_changes"]):
                plan["resource_changes"].append({"address": address, "mode": "managed", "type": address.split(".")[0], "change": {"actions": ["no-op"], "before": row["change"]["after"], "after": row["change"]["after"], "after_unknown": {}}})
                plan["prior_state"]["values"]["root_module"]["resources"].append({"address": address, "mode": "managed", "type": address.split(".")[0], "values": row["change"]["after"]})
            bind_refreshed(plan, address, row["change"]["after"])
            p3a2_sync(plan)
            return plan
        role, document = "aws_iam_role.runtime_events", "aws_ssm_document.spot_smoke"
        for address in ("aws_iam_role.ecs_spot", "aws_iam_role.runtime_other", "aws_iam_role.ec2"):
            self.assert_rejected(foreign(address, role), "PG4 unexpected drift")
        self.assert_rejected(foreign("aws_ssm_document.other", document), "PG4 unexpected drift")
        # Every other P3-a resource stays out: this is not a NEW-wide allowance.
        others = G.NEW - FIRST_REFRESH_ADDRESSES
        self.assertEqual(len(others), 20)
        for address in sorted(others):
            self.assert_rejected(foreign(address, role), "PG4 unexpected drift")

    def test_extra_terraform_change_and_other_refresh_drift_rejected(self):
        plan = self.plan(*sorted(FIRST_REFRESH_ADDRESSES))
        add_approved_refresh(plan)
        plan["resource_changes"].append({"address": "aws_iam_role_policy.extra", "mode": "managed", "type": "aws_iam_role_policy", "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}})
        self.assert_rejected(plan, "P3A2 exact 2 updates and 1 delete")
        plan = self.plan(*sorted(FIRST_REFRESH_ADDRESSES))
        add_approved_refresh(plan)
        row = next(r for r in plan["resource_drift"] if r["address"] == "aws_instance.demo")
        row["change"]["before"]["instance_type"], row["change"]["after"]["instance_type"] = "t3a.medium", "m7i.48xlarge"
        bind_refreshed(plan, "aws_instance.demo", row["change"]["after"])
        p3a2_sync(plan)
        self.assert_rejected(plan, "PG4 unexpected drift fields")

    def test_guards_hold_if_the_contract_file_is_widened(self):
        role, document = "aws_iam_role.runtime_events", "aws_ssm_document.od_readiness"
        for address, field, old, new, code in ((role, "path", "/", "/other/", "PG4 inline observation shape"), (document, "content", "{}", "{\"changed\":true}", "PG4 document permissions")):
            def change(row, field=field, old=old, new=new):
                row["before"][field], row["after"][field] = old, new
            with mock.patch.dict(G.P3A2_DRIFT_RULES[address], {"fields": [*G.P3A2_DRIFT_RULES[address]["fields"], field]}):
                self.refreshed(address, change, code)
        # A P3-a resource listed in the general allowlist stays rejected there.
        with mock.patch.dict(G.DRIFT, {role: ["inline_policy"]}):
            with self.assertRaises(G.Rejected) as caught:
                G.drift_check(self.plan(role))
            self.assertEqual(str(caught.exception), "PG4 unexpected drift")

    def test_p3a_mode_cannot_use_the_rules(self):
        global FIXTURE_CHECKS
        for address in sorted(FIRST_REFRESH_ADDRESSES):
            refreshed = self.plan(address)
            with self.assertRaises(G.Rejected) as caught:
                G.drift_check(refreshed)
            self.assertEqual(str(caught.exception), "PG4 unexpected drift")
            plan = copy.deepcopy(PLAN)
            plan["resource_drift"] = copy.deepcopy(refreshed["resource_drift"])
            with self.assertRaises(G.Rejected) as caught:
                G.validate(plan, RENDERED)
            self.assertEqual(str(caught.exception), "PG4 unexpected drift")
            FIXTURE_CHECKS += 2


def bind_refreshed_only(plan, address):
    values = resource(plan, address)["change"]["before"]
    for r in plan["prior_state"]["values"]["root_module"]["resources"]:
        if r["address"] == address:
            r["values"] = copy.deepcopy(values)


class EntryTests(unittest.TestCase):
    """The command-line entry points the saved-plan -> review -> apply flow calls.

    `terraform show` and `git` are answered by a stand-in; only the
    provider-free `terraform console` render really runs.
    """
    COMMIT = "a" * 40

    def setUp(self):
        self.real_run = subprocess.run
        self.commits = [self.COMMIT]
        self.status = ""
        self.git_exit = 0
        self.show_plan = PLAN
        self.show_exit = 0
        self.adopted = False

    def fake_run(self, args, *positional, **keywords):
        if args[1:2] == ["console"]:
            return self.real_run(args, *positional, **keywords)
        if args[0] == "git":
            if "rev-parse" in args:
                commit = self.commits[0] if len(self.commits) == 1 else self.commits.pop(0)
                return types.SimpleNamespace(returncode=self.git_exit, stdout=(commit + "\n").encode(), stderr=b"")
            self.assertEqual(args[-3:], ["--", "infra/terraform/demo", "infra/runtime/demo"])
            return types.SimpleNamespace(returncode=self.git_exit, stdout=self.status.encode(), stderr=b"")
        self.assertEqual(args[1:3], ["show", "-json"])
        self.assertFalse(any(key.startswith("AWS_") for key in keywords["env"]))
        return types.SimpleNamespace(returncode=self.show_exit, stdout=json.dumps(self.show_plan).encode(), stderr=b"")

    def call(self, *argv, demo=None):
        """Every mode before the cutover is judged against the source it was planned from, where the new schedules
        and rules are DISABLED; p3c, p3c1 to p3c9, cognito and the backend release modes against today's without the change of
        spot-alerts and release-workflow, spot-alerts against today's without that of release-workflow, and release-workflow
        against today's. adopted: every mode against today's. demo= runs the gate on another source tree instead."""
        stdout, stderr = io.StringIO(), io.StringIO()
        source_export = G.exporter.export
        merged_export = source_export if argv[:1] == ("release-workflow",) or self.adopted else (lambda *a, **k: before_release_workflow(source_export(*a, **k)))
        live_export = merged_export if argv[:1] in (("spot-alerts",), ("release-workflow",)) or self.adopted else (lambda *a, **k: before_spot_alerts(merged_export(*a, **k)))
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(G.subprocess, "run", side_effect=self.fake_run))
            stack.enter_context(mock.patch.object(sys, "stdout", stdout))
            stack.enter_context(mock.patch.object(sys, "stderr", stderr))
            stack.enter_context(mock.patch.object(G.exporter, "export", side_effect=live_export))
            if demo is not None:
                stack.enter_context(mock.patch.object(G.exporter, "DEMO", demo))
            elif argv[:1] not in (("p3c",), ("p3c1",), ("p3c2",), ("p3c3",), ("p3c4",), ("p3c5",), ("p3c6",), ("p3c7",), ("p3c9",), ("p3c8",), ("spot-alerts",), ("cognito",), ("release-workflow",), *((mode,) for mode in G.API_ARGUMENTS)):
                planned_from = p3a7_reviewed if argv[:1] == ("p3a7",) else (lambda rendered: rendered)
                stack.enter_context(mock.patch.object(G.exporter, "export", side_effect=lambda *a, **k: planned_from(inert(live_export(*a, **k)))))
            code = G.main(["cold-standby-plan-gate.py", *argv])
        return code, stdout.getvalue(), stderr.getvalue()

    def files(self, temporary, plan):
        saved = Path(temporary) / "p3a.tfplan"
        saved.write_bytes(b"MOCK saved plan bytes")
        path = Path(temporary) / "plan.json"
        path.write_text(json.dumps(plan))
        return saved, path

    def gate(self, plan, account=ACCOUNT_SHA):
        with tempfile.TemporaryDirectory(prefix="p3a-MOCK-plan-") as temporary:
            saved, path = self.files(temporary, plan)
            code, out, err = self.call("p3a", str(saved), str(path), account)
            return code, out, err, hashlib.sha256(saved.read_bytes()).hexdigest(), hashlib.sha256(path.read_bytes()).hexdigest()

    def test_pass_records_saved_plan_plan_json_commit_and_account(self):
        code, out, _, saved_sha, plan_sha = self.gate(PLAN)
        self.assertEqual(code, 0)
        result = json.loads(out)
        self.assertEqual((result["result"], result["creates"], result["changes"], result["destroys"]), ("PASS", 25, 0, 0))
        self.assertEqual((result["saved_plan_sha256"], result["plan_json_sha256"], result["source_commit"],
                          result["approved_account_sha256"], result["terraform_version"]),
                         (saved_sha, plan_sha, self.COMMIT, ACCOUNT_SHA, "1.16.0"))

    def test_plan_json_must_be_the_saved_plan(self):
        shown = copy.deepcopy(PLAN)
        shown["timestamp"] = "2026-10-21T00:00:02Z"
        self.show_plan = shown
        code, out, err, _, _ = self.gate(PLAN)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("PG0 plan JSON is not the saved plan", err)
        self.show_plan, self.show_exit = PLAN, 1
        self.assertIn("PG0 terraform show of the saved plan failed", self.gate(PLAN)[2])

    def test_source_must_be_committed_readable_and_unchanged(self):
        self.status = "?? infra/terraform/demo/extra.tf\n"
        self.assertIn("PG0 uncommitted Demo source", self.gate(PLAN)[2])
        # The runtime directory the Spot bundle and the measurement commands are read from: untracked, changed, deleted.
        for status in ("?? infra/runtime/demo/extra.sh\n", " M infra/runtime/demo/promote-origin-eip.sh\n", "D  infra/runtime/demo/imds-guard.sh\n"):
            self.status = status
            self.assertIn("PG0 uncommitted Demo source", self.gate(PLAN)[2])
        self.status, self.git_exit = "", 1
        self.assertIn("PG0 Git source state unreadable", self.gate(PLAN)[2])
        self.git_exit, self.commits = 0, ["not-a-commit"]
        self.assertIn("PG0 source commit", self.gate(PLAN)[2])
        self.commits = [self.COMMIT, "b" * 40]
        self.assertIn("PG0 source changed during the gate", self.gate(PLAN)[2])

    def test_wrong_account_and_invalid_plan_reject(self):
        self.assertEqual(self.gate(PLAN, hashlib.sha256(b"111111111111").hexdigest())[0], 1)
        plan = copy.deepcopy(PLAN)
        resource(plan, "aws_dynamodb_table.runtime_control")["change"]["actions"] = ["delete", "create"]
        self.show_plan = plan
        code, out, err, _, _ = self.gate(plan)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("REJECT", err)

    def test_source_that_switches_a_schedule_or_rule_on_still_fails(self):
        # The source itself is changed consistently (every instance of the
        # block, its configuration and its rendered value), so only the
        # source-independent inert check can still reject it.
        for base in ("aws_scheduler_schedule.runtime_orchestration", "aws_cloudwatch_event_rule.spot_capacity_unavailable"):
            rendered = copy.deepcopy(RENDERED)
            plan = copy.deepcopy(PLAN)
            for address in [a for a in rendered["resources"] if a.split("[")[0] == base]:
                rendered["resources"][address]["state"] = "ENABLED"
                after(plan, address)["state"] = "ENABLED"
            configuration(plan, base)["expressions"]["state"] = cfg(rendered["expressions"][base]["state"], "ENABLED")
            synchronize(plan)
            with self.assertRaises(G.Rejected) as rejected:
                G.validate(plan, rendered)
            self.assertEqual(str(rejected.exception), "PG5 new schedule/rule not DISABLED")

    def test_p3a3_mode_runs_its_own_validation(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3a3_plan()
            self.show_plan = plan
            saved, path = self.files(temporary, plan)
            code, out, err = self.call("p3a3", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 0, err)
            result = json.loads(out)
            self.assertEqual((result["mode"], result["changes"], result["destroys"]), ("p3a3", 4, 0))
            self.assertEqual(result["source_commit"], self.COMMIT)
            code, out, err = self.call("p3a2", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3A2 exact", err)
            plan = p3a2_plan()
            self.show_plan = plan
            saved, path = self.files(temporary, plan)
            code, out, err = self.call("p3a3", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3A3 exact updates", err)

    def test_p3a2_mode_records_the_same_evidence_and_rejects_the_p3a_plan(self):
        self.show_plan = p3a2_plan()
        with tempfile.TemporaryDirectory(prefix="p3a2-MOCK-plan-") as temporary:
            saved, path = self.files(temporary, self.show_plan)
            code, out, err = self.call("p3a2", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual((code, err), (0, ""))
            result = json.loads(out)
            self.assertEqual((result["mode"], result["changes"], result["destroys"]), ("p3a2", 2, 1))
            self.assertEqual(result["saved_plan_sha256"], hashlib.sha256(saved.read_bytes()).hexdigest())
            self.assertEqual(result["source_commit"], self.COMMIT)
            code, out, err = self.call("p3a", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
        self.show_plan = PLAN
        with tempfile.TemporaryDirectory(prefix="p3a2-MOCK-plan-") as temporary:
            saved, path = self.files(temporary, PLAN)
            code, out, err = self.call("p3a2", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
            self.assertIn("P3A2 exact 2 updates and 1 delete", err)

    def test_p3a2_first_refresh_passes_only_in_the_p3a2_mode_and_keeps_the_bindings(self):
        self.show_plan = p3a2_plan()
        for address in sorted(FIRST_REFRESH_ADDRESSES):
            add_first_refresh(self.show_plan, address)
        add_approved_refresh(self.show_plan)
        with tempfile.TemporaryDirectory(prefix="p3a2-MOCK-plan-") as temporary:
            saved, path = self.files(temporary, self.show_plan)
            code, out, err = self.call("p3a2", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual((code, err), (0, ""))
            result = json.loads(out)
            self.assertEqual((result["creates"], result["changes"], result["destroys"]), (0, 2, 1))
            self.assertEqual(result["saved_plan_sha256"], hashlib.sha256(saved.read_bytes()).hexdigest())
            self.assertEqual(result["plan_json_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual((result["source_commit"], result["approved_account_sha256"]), (self.COMMIT, ACCOUNT_SHA))
            code, out, err = self.call("p3a", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
            code, out, err = self.call("p3a2", str(saved), str(path), hashlib.sha256(b"111111111111").hexdigest())
            self.assertEqual(code, 1)
        self.show_plan = PLAN

    def test_verify_before_apply(self):
        with tempfile.TemporaryDirectory(prefix="p3a-MOCK-plan-") as temporary:
            saved, _ = self.files(temporary, PLAN)
            digest = hashlib.sha256(saved.read_bytes()).hexdigest()
            code, out, _ = self.call("verify", str(saved), digest, self.COMMIT)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["result"], "VERIFIED")
            self.assertIn("PG0 saved plan changed since review", self.call("verify", str(saved), "b" * 64, self.COMMIT)[2])
            self.assertIn("PG0 saved plan changed since review", self.call("verify", str(saved), digest[:-1], self.COMMIT)[2])
            self.assertIn("PG0 source commit changed since review", self.call("verify", str(saved), digest, "b" * 40)[2])
            self.status = " M infra/terraform/demo/runtime_iam.tf\n"
            self.assertIn("PG0 uncommitted Demo source", self.call("verify", str(saved), digest, self.COMMIT)[2])
            saved.write_bytes(b"changed after review")
            self.assertEqual(self.call("verify", str(saved), digest, self.COMMIT)[0], 1)

    def test_usage_and_extra_arguments_rejected(self):
        for argv in ([], ["p3a"], ["p3a", "saved", "plan.json"], ["p3d", "saved", "plan.json", ACCOUNT_SHA],
                     ["p3a", "saved", "plan.json", ACCOUNT_SHA, "--allow"], ["verify", "saved", "a" * 64]):
            self.assertEqual(self.call(*argv)[0], 2)

    def test_symlink_and_missing_files_rejected(self):
        with tempfile.TemporaryDirectory(prefix="p3a-MOCK-plan-") as temporary:
            saved, path = self.files(temporary, PLAN)
            for name, target in (("saved-link.tfplan", saved), ("plan-link.json", path)):
                (Path(temporary) / name).symlink_to(target)
            absent = str(Path(temporary) / "absent")
            self.assertIn("PG0 saved plan is not a regular file", self.call("p3a", str(Path(temporary) / "saved-link.tfplan"), str(path), ACCOUNT_SHA)[2])
            self.assertIn("PG0 plan JSON is not a regular file", self.call("p3a", str(saved), str(Path(temporary) / "plan-link.json"), ACCOUNT_SHA)[2])
            self.assertEqual(self.call("p3a", absent, str(path), ACCOUNT_SHA)[0], 1)
            self.assertIn("PG0 saved plan is not a regular file", self.call("verify", str(Path(temporary) / "saved-link.tfplan"), "a" * 64, self.COMMIT)[2])

    def test_gate_does_not_depend_on_the_p3a_approval_machinery(self):
        source = (HERE / "cold-standby-plan-gate.py").read_text()
        for name in ("capture", "bridge", "live", "trust", "proof", "sdk", "apply-preflight"):
            self.assertNotIn("cold-standby-plan-" + name, source)
        for name in ("capture", "bridge", "live", "trust", "proof", "sdk-worker", "apply-preflight"):
            self.assertFalse((HERE / ("cold-standby-plan-" + name + ".py")).exists())


def p3a3_plan():
    """The P3-a3 plan: the state after P3-a2, and only the two documents and the two
    workflows that send commands change. Unknowns are those of AWS provider 6.62.0."""
    plan = p3a2_plan()
    plan["prior_state"]["values"]["root_module"]["resources"] = [r for r in plan["prior_state"]["values"]["root_module"]["resources"] if r["address"] != ORIGINAL.P3A2_POLICY]
    plan["resource_changes"] = [r for r in plan["resource_changes"] if r["address"] != ORIGINAL.P3A2_POLICY]
    for address in (ORIGINAL.P3A2_TEMPLATE, ORIGINAL.P3A2_GROUP):
        change = resource(plan, address)["change"]
        change.update(actions=["no-op"], after=change["before"], after_unknown={})
    plan["output_changes"] = {name: {"actions": ["no-op"], "before": value, "after": value, "after_unknown": False}
                              for name, value in (("ecs_spot_launch_template_version", 5), ("ecs_spot_launch_template_id", "lt-MOCK"))}
    plan["prior_state"]["values"]["outputs"] = {name: {"value": value["after"]} for name, value in plan["output_changes"].items()}
    for address, name in ORIGINAL.P3A3_DOCUMENTS.items():
        content = RENDERED["resources"][address]["content"]
        stored = {"name": name, "content": content.replace("NOT_READY", "OLD_SOURCE"), "default_version": "1", "document_version": "1", "latest_version": "1",
                  "hash": "MOCK-hash", "parameter": [{"name": "checkMode"}], "permissions": {}, "tags": {"Name": name}}
        bind_refreshed(plan, address, stored)
        resource(plan, address)["change"].update(actions=["update"], after={key: value for key, value in {**stored, "content": content}.items() if key not in ("default_version", "document_version", "hash", "latest_version", "parameter")},
                                                 after_unknown={"default_version": True, "document_version": True, "hash": True, "latest_version": True, "parameter": True, "tags": {}})
    for address in ORIGINAL.P3A3_MACHINES:
        definition = RENDERED["resources"][address]["definition"]
        stored = {**after(plan, address), "definition": definition.replace('"DocumentVersion": "2"', '"DocumentVersion": "1"').replace("P3-a real", "P3-a old")}
        bind_refreshed(plan, address, stored)
        resource(plan, address)["change"].update(actions=["update"], after={**stored, "definition": definition}, after_unknown={"tags_all": {}})
    configuration(plan, "aws_sfn_state_machine.runtime")["depends_on"] = ["aws_iam_role_policy.runtime_orchestrator", "aws_iam_role_policy.runtime_eip_writer", *ORIGINAL.P3A3_DOCUMENTS]
    plan["configuration"]["root_module"]["resources"] = [r for r in plan["configuration"]["root_module"]["resources"] if r["address"] != ORIGINAL.P3A2_POLICY]
    p3a3_sync(plan)
    return plan


def p3a3_sync(plan):
    p3a2_sync(plan)
    plan["planned_values"]["outputs"] = copy.deepcopy(plan["prior_state"]["values"]["outputs"])


def p3a3_stale_role(plan):
    """The stored role still lists the policy P3-a2 deleted, as the sealed convergence plan shows."""
    role = "aws_iam_role.ecs_spot"
    kept = [{"name": "ecr-image-pull", "policy": "{}"}, {"name": "session-manager-core", "policy": "{}"}]
    stale = [kept[0], {"name": "origin-eip-promotion", "policy": "{}"}, kept[1]]
    values = {**resource(plan, role)["change"]["before"], "name": "ec-portfolio-demo-ecs-spot", "inline_policy": kept}
    bind_refreshed(plan, role, values)
    plan["resource_drift"] = [{"address": role, "mode": "managed", "type": "aws_iam_role", "change": {"actions": ["update"], "before": {**values, "inline_policy": stale}, "after": values, "after_unknown": {}}}]
    p3a3_sync(plan)
    return plan


class P3a3Tests(unittest.TestCase):
    """validate_p3a3 on the exact 0 / 4 / 0 plan and on one violation at a time."""

    def reject(self, mutate, prefix, sync=True, rendered=None, base=p3a3_plan):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = base()
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3a3(plan, rendered or RENDERED)
        self.assertTrue(str(caught.exception).startswith(prefix), str(caught.exception))

    def change(self, plan, address):
        return resource(plan, address)["change"]

    def test_exact_plan_passes(self):
        result = G.validate_p3a3(p3a3_plan(), RENDERED)
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3a3", 0, 4, 0))
        self.assertEqual(G.validate_p3a3(p3a3_stale_role(p3a3_plan()), RENDERED)["result"], "PASS")

    def test_format_is_checked(self):
        self.reject(lambda p: p.update(terraform_version="1.15.0"), "PG0 plan format/version")

    def test_exact_changes(self):
        for address in sorted(G.P3A3_CHANGED):
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["no-op"]), "P3A3 exact updates")
        for other in ('aws_sfn_state_machine.runtime["origin_guard"]', 'aws_sfn_state_machine.runtime["ready_check"]', 'aws_sfn_state_machine.runtime["day_close"]',
                      "aws_iam_role_policy.runtime_orchestrator", ORIGINAL.P3A2_TEMPLATE, ORIGINAL.P3A2_GROUP, 'aws_scheduler_schedule.runtime_orchestration["day_open"]'):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3A3 exact updates")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_iam_role_policy.extra", "mode": "managed", "type": "aws_iam_role_policy", "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}}), "P3A3 exact updates")

    def test_root_and_existing_resources(self):
        def remove_prior(p, address):
            p["prior_state"]["values"]["root_module"]["resources"] = [r for r in p["prior_state"]["values"]["root_module"]["resources"] if r["address"] != address]
        self.reject(lambda p: remove_prior(p, "aws_instance.demo"), "P3A3 wrong/incomplete root")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}), "P3A3 all prior resources")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3A3 all prior resources")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(after={"MOCK": "other"}), "P3A3 existing changed")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(after_unknown={"arn": True}), "P3A3 existing unknown/moved")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3A3 existing unknown/moved")

    def test_deleted_promotion_policy_stays_deleted(self):
        def returned(p):
            values = {"name": "origin-eip-promotion"}
            p["prior_state"]["values"]["root_module"]["resources"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "values": values})
            p["resource_changes"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "change": {"actions": ["no-op"], "before": values, "after": values, "after_unknown": {}}})
        self.reject(returned, "P3A3 promotion policy returned")

    def test_update_binding(self):
        for address in sorted(G.P3A3_CHANGED):
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["delete", "create"]), "P3A3 update action")
            self.reject(lambda p, a=address: resource(p, a).update(previous_address="aws_x.old"), "P3A3 update import/move")
            self.reject(lambda p, a=address: self.change(p, a).update(importing={"id": "x"}), "P3A3 update import/move")
            self.reject(lambda p, a=address: self.change(p, a)["before"].update(name="stale"), "P3A3 update not bound")
            self.reject(lambda p, a=address: self.change(p, a)["after_unknown"].update(name=True), "P3A3 update unknown")

    def test_documents(self):
        for address in sorted(G.P3A3_DOCUMENTS):
            change = lambda p, a=address: self.change(p, a)
            self.reject(lambda p, a=address: self.change(p, a)["after_unknown"].pop("hash"), "P3A3 update unknown")
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(document_format="JSON"), "P3A3 document changed fields")
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(permissions={"account_ids": "all", "type": "Share"}), "P3A3 document changed fields")
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(content=self.change(p, a)["before"]["content"]), "P3A3 document changed fields")
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(content="OTHER"), "P3A3 document reviewed content")
            for key in ("default_version", "document_version", "latest_version"):
                def moved(p, a=address, k=key):
                    values = {**self.change(p, a)["before"], k: "2"}
                    self.change(p, a)["before"] = values
                    bind_refreshed_only(p, a)
                self.reject(moved, "P3A3 document version before")
            def renamed(p, a=address):
                values = {**self.change(p, a)["before"], "name": "ec-portfolio-demo-other"}
                self.change(p, a)["before"] = values
                self.change(p, a)["after"]["name"] = "ec-portfolio-demo-other"
                bind_refreshed_only(p, a)
            self.reject(renamed, "P3A3 document identity")
            def shared(p, a=address):
                values = {**self.change(p, a)["before"], "permissions": {"account_ids": "all", "type": "Share"}}
                self.change(p, a)["before"] = values
                self.change(p, a)["after"]["permissions"] = values["permissions"]
                bind_refreshed_only(p, a)
            self.reject(shared, "P3A3 document identity")

    def test_document_ordering(self):
        for name in sorted(G.P3A3_DOCUMENTS):
            self.reject(lambda p, n=name: configuration(p, "aws_sfn_state_machine.runtime")["depends_on"].remove(n), "P3A3 document ordering")
        self.reject(lambda p: configuration(p, "aws_sfn_state_machine.runtime").pop("depends_on"), "P3A3 document ordering")

    def test_machines(self):
        for address in sorted(G.P3A3_MACHINES):
            self.reject(lambda p, a=address: self.change(p, a)["after_unknown"].update(revision_id=True), "P3A3 update unknown")
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(publish=True), "P3A3 machine changed fields")
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(role_arn="arn:aws:iam::000000000000:role/other"), "P3A3 machine changed fields")
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(definition=json.dumps({"States": {}})), "P3A3 machine reviewed definition")
            # The same stale or floating pin in the plan and the source: the reviewed definition alone would match.
            for pin in ("1", "$LATEST", "$DEFAULT"):
                source = copy.deepcopy(RENDERED)
                source["resources"][address]["definition"] = source["resources"][address]["definition"].replace('"DocumentVersion": "2"', '"DocumentVersion": "' + pin + '"')
                self.reject(lambda p, a=address, s=source: self.change(p, a)["after"].update(definition=s["resources"][a]["definition"]), "P3A3 machine document pin", rendered=source)
            def one_document(p, a=address):
                definition = json.loads(self.change(p, a)["after"]["definition"])
                definition["States"] = {n: s for n, s in definition["States"].items() if not (s.get("Resource", "").endswith(":sendCommand") and "spot-smoke" in s["Arguments"]["DocumentName"])}
                return json.dumps(definition)
            source = copy.deepcopy(RENDERED)
            source["resources"][address]["definition"] = one_document(p3a3_plan())
            self.reject(lambda p, a=address, s=source: self.change(p, a)["after"].update(definition=s["resources"][a]["definition"]), "P3A3 machine document coverage", rendered=source)
            def no_commands(p, a=address):
                definition = json.loads(self.change(p, a)["after"]["definition"])
                definition["States"] = {n: s for n, s in definition["States"].items() if not s.get("Resource", "").endswith(":sendCommand")}
                return json.dumps(definition)
            source = copy.deepcopy(RENDERED)
            source["resources"][address]["definition"] = no_commands(p3a3_plan())
            self.reject(lambda p, a=address, s=source: self.change(p, a)["after"].update(definition=s["resources"][a]["definition"]), "P3A3 machine document pin", rendered=source)
            def foreign(p, a=address):
                definition = json.loads(self.change(p, a)["after"]["definition"])
                state = next(s for s in definition["States"].values() if s.get("Resource", "").endswith(":sendCommand"))
                state["Arguments"]["DocumentName"] = "{% 'AWS-RunShellScript' %}"
                return json.dumps(definition)
            source = copy.deepcopy(RENDERED)
            source["resources"][address]["definition"] = foreign(p3a3_plan())
            self.reject(lambda p, a=address, s=source: self.change(p, a)["after"].update(definition=s["resources"][a]["definition"]), "P3A3 machine document coverage", rendered=source)

    def test_planned_and_outputs(self):
        def remove_planned(p):
            p3a3_sync(p)
            p["planned_values"]["root_module"]["resources"] = [r for r in p["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(remove_planned, "P3A3 planned resource coverage", sync=False)
        def inconsistent(p):
            p3a3_sync(p)
            planned = next(r for r in p["planned_values"]["root_module"]["resources"] if r["address"] == "aws_ssm_document.od_readiness")
            planned["values"] = {**planned["values"], "content": "OTHER"}
        self.reject(inconsistent, "P3A3 planned value inconsistency", sync=False)
        name = "ecs_spot_launch_template_version"
        self.reject(lambda p: p["output_changes"][name].update(actions=["update"]), "P3A3 output changed")
        self.reject(lambda p: p["output_changes"][name].update(after=6), "P3A3 output changed")
        self.reject(lambda p: p["output_changes"][name].update(after_unknown=True), "P3A3 output changed")
        def snapshot(p):
            p3a3_sync(p)
            p["planned_values"]["outputs"][name] = {"value": 6}
        self.reject(snapshot, "P3A3 output snapshot changed", sync=False)

    def test_stale_role_rule_is_exact(self):
        role = "aws_iam_role.ecs_spot"
        base = lambda: p3a3_stale_role(p3a3_plan())
        drift = lambda p: p["resource_drift"][0]["change"]
        self.reject(lambda p: drift(p)["before"].update(inline_policy=drift(p)["after"]["inline_policy"]), "PG4 empty drift", base=base)
        self.reject(lambda p: drift(p)["before"].update(inline_policy=None), "PG4 removed inline exact policy", base=base)
        self.reject(lambda p: drift(p)["before"]["inline_policy"].append({"name": "origin-eip-promotion", "policy": "{}"}), "PG4 removed inline exact policy", base=base)
        self.reject(lambda p: drift(p)["before"].update(name="another-role"), "PG4 unexpected drift fields", base=base)
        self.reject(lambda p: drift(p)["before"]["inline_policy"].append({"name": "another", "policy": "{}"}), "PG4 removed inline exact policy", base=base)
        self.reject(lambda p: drift(p)["before"]["inline_policy"].__setitem__(1, {"name": "other-policy", "policy": "{}"}), "PG4 removed inline exact policy", base=base)
        self.reject(lambda p: drift(p)["before"]["inline_policy"].__setitem__(0, {"name": "ecr-image-pull", "policy": "{\"changed\": true}"}), "PG4 removed inline exact policy", base=base)
        def policy_in_prior(p):
            p["prior_state"]["values"]["root_module"]["resources"].append({"address": "aws_iam_role_policy.ecs_spot_origin_eip_promotion", "mode": "data", "type": "aws_iam_role_policy", "values": {}})
        self.reject(policy_in_prior, "PG4 removed inline separate-policy", base=base)
        self.reject(lambda p: p["configuration"]["root_module"]["resources"].append({"address": "aws_iam_role_policy.ecs_spot_origin_eip_promotion", "mode": "managed", "type": "aws_iam_role_policy"}), "PG4 removed inline separate-policy", base=base)
        self.reject(lambda p: p["configuration"]["root_module"]["resources"].append({"address": role, "mode": "managed", "type": "aws_iam_role", "expressions": {"inline_policy": {"constant_value": []}}}), "PG4 removed inline separate-policy", base=base)

    def test_rule_belongs_to_this_mode_only(self):
        plan = p3a3_stale_role(p3a3_plan())
        with self.assertRaises(G.Rejected) as caught:
            G.drift_check(plan)
        self.assertEqual(str(caught.exception), "PG4 unexpected drift")
        with self.assertRaises(G.Rejected) as caught:
            G.drift_check(plan, G.P3A2_DRIFT_RULES)
        self.assertEqual(str(caught.exception), "PG4 unexpected drift")
        self.assertEqual(set(G.P3A3_DRIFT_RULES), {"aws_iam_role.ecs_spot"})

    def test_other_modes_reject_this_plan(self):
        with self.assertRaises(G.Rejected):
            G.validate_p3a2(p3a3_plan())
        with self.assertRaises(G.Rejected):
            G.validate(p3a3_plan(), RENDERED)

    def test_real_source_pins_and_covers_both_documents(self):
        for address in G.P3A3_MACHINES:
            pins = G.p3a3_pins(json.loads(RENDERED["resources"][address]["definition"]))
            self.assertEqual({version for _, version in pins}, {G.P3A3_VERSION_AFTER})
            self.assertEqual({name for name, _ in pins}, set(G.P3A3_DOCUMENTS.values()))


def p3a4_plan():
    """The integrated P3-a3 and P3-a4 plan: the four updates and origin_guard."""
    plan = p3a3_plan()
    address = next(iter(ORIGINAL.P3A4_COMMANDLESS))
    definition = RENDERED["resources"][address]["definition"]
    stored = {**after(plan, address), "definition": definition.replace("P3-a real", "P3-a old")}
    bind_refreshed(plan, address, stored)
    resource(plan, address)["change"].update(actions=["update"], after={**stored, "definition": definition}, after_unknown={"tags_all": {}})
    p3a3_sync(plan)
    return plan


class P3a4Tests(unittest.TestCase):
    """validate_p3a4 on the exact 0 / 5 / 0 plan. The four updates share the p3a3 checks."""
    GUARD = 'aws_sfn_state_machine.runtime["origin_guard"]'

    def reject(self, mutate, prefix, rendered=None, plan_factory=p3a4_plan):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = plan_factory()
        mutate(plan)
        p3a3_sync(plan)
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3a4(plan, rendered or RENDERED)
        self.assertTrue(str(caught.exception).startswith(prefix), str(caught.exception))

    def change(self, plan, address):
        return resource(plan, address)["change"]

    def test_exact_plan_passes(self):
        result = G.validate_p3a4(p3a4_plan(), RENDERED)
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3a4", 0, 5, 0))
        self.assertEqual(G.validate_p3a4(p3a3_stale_role(p3a4_plan()), RENDERED)["result"], "PASS")

    def test_modes_stay_exact(self):
        self.reject(lambda p: None, "P3A3 exact updates", plan_factory=p3a3_plan)
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3a3(p3a4_plan(), RENDERED)
        self.assertEqual(str(caught.exception), "P3A3 exact updates")
        for other in ('aws_sfn_state_machine.runtime["day_close"]', 'aws_sfn_state_machine.runtime["ready_check"]', "aws_iam_role_policy.runtime_eip_writer", "aws_iam_role_policy.runtime_orchestrator", 'aws_scheduler_schedule.runtime_orchestration["origin_guard_tick"]'):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3A3 exact updates")
        for address in sorted(G.P3A3_CHANGED):
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["no-op"]), "P3A3 exact updates")

    def test_every_p3a3_check_still_runs(self):
        for address in sorted(G.P3A3_DOCUMENTS):
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(content="OTHER"), "P3A3 document reviewed content")
            self.reject(lambda p, a=address: self.change(p, a)["after_unknown"].pop("hash"), "P3A3 update unknown")
        self.reject(lambda p: configuration(p, "aws_sfn_state_machine.runtime").pop("depends_on"), "P3A3 document ordering")
        source = copy.deepcopy(RENDERED)
        pinned = 'aws_sfn_state_machine.runtime["od_standby"]'
        source["resources"][pinned]["definition"] = source["resources"][pinned]["definition"].replace('"DocumentVersion": "2"', '"DocumentVersion": "1"')
        self.reject(lambda p: self.change(p, pinned)["after"].update(definition=source["resources"][pinned]["definition"]), "P3A3 machine document pin", rendered=source)

    def test_origin_guard(self):
        g = self.GUARD
        self.reject(lambda p: self.change(p, g).update(actions=["delete", "create"]), "P3A3 update action")
        self.reject(lambda p: resource(p, g).update(previous_address="aws_x.old"), "P3A3 update import/move")
        self.reject(lambda p: self.change(p, g)["before"].update(name="stale"), "P3A3 update not bound")
        self.reject(lambda p: self.change(p, g)["after_unknown"].update(revision_id=True), "P3A3 update unknown")
        self.reject(lambda p: self.change(p, g)["after"].update(publish=True), "P3A3 machine changed fields")
        self.reject(lambda p: self.change(p, g)["after"].update(role_arn="arn:aws:iam::000000000000:role/other"), "P3A3 machine changed fields")
        self.reject(lambda p: self.change(p, g)["after"].update(definition=json.dumps({"States": {}})), "P3A3 machine reviewed definition")
        definition = json.loads(RENDERED["resources"][g]["definition"])
        definition["States"]["Extra"] = {"Type": "Task", "Resource": "arn:aws:states:::aws-sdk:ssm:sendCommand", "Arguments": {"DocumentName": '{% "ec-portfolio-demo-od-readiness" %}', "DocumentVersion": "2"}}
        source = copy.deepcopy(RENDERED)
        source["resources"][g]["definition"] = json.dumps(definition)
        self.reject(lambda p: self.change(p, g)["after"].update(definition=source["resources"][g]["definition"]), "P3A3 commandless machine sends a command", rendered=source)

    def test_real_source_keeps_the_guard_commandless(self):
        self.assertEqual(G.p3a3_pins(json.loads(RENDERED["resources"][self.GUARD]["definition"])), [])

    def test_entry_point(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3a4_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3a4", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 0, err)
            self.assertEqual((json.loads(out)["mode"], json.loads(out)["changes"]), ("p3a4", 5))
            code, out, err = entry.call("p3a3", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3A3 exact updates", err)


def p3a5_plan():
    """The integrated plan after P3-a5: the five updates of P3-a4 and day_close."""
    plan = p3a4_plan()
    address = 'aws_sfn_state_machine.runtime["day_close"]'
    definition = RENDERED["resources"][address]["definition"]
    stored = {**after(plan, address), "definition": definition.replace("P3-a real", "P3-a old")}
    bind_refreshed(plan, address, stored)
    resource(plan, address)["change"].update(actions=["update"], after={**stored, "definition": definition}, after_unknown={"tags_all": {}})
    p3a3_sync(plan)
    return plan


class P3a5Tests(unittest.TestCase):
    """validate_p3a5 on the exact 0 / 6 / 0 plan. The earlier updates share their checks."""
    CLOSE = 'aws_sfn_state_machine.runtime["day_close"]'
    GUARD = 'aws_sfn_state_machine.runtime["origin_guard"]'

    def reject(self, mutate, prefix, rendered=None, plan_factory=p3a5_plan):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = plan_factory()
        mutate(plan)
        p3a3_sync(plan)
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3a5(plan, rendered or RENDERED)
        self.assertTrue(str(caught.exception).startswith(prefix), str(caught.exception))

    def change(self, plan, address):
        return resource(plan, address)["change"]

    def test_exact_plan_passes(self):
        result = G.validate_p3a5(p3a5_plan(), RENDERED)
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3a5", 0, 6, 0))
        self.assertEqual(G.validate_p3a5(p3a3_stale_role(p3a5_plan()), RENDERED)["result"], "PASS")

    def test_every_mode_stays_exact(self):
        self.reject(lambda p: None, "P3A3 exact updates", plan_factory=p3a4_plan)
        self.reject(lambda p: None, "P3A3 exact updates", plan_factory=p3a3_plan)
        for validate in (lambda p: G.validate_p3a3(p, RENDERED), lambda p: G.validate_p3a4(p, RENDERED)):
            with self.assertRaises(G.Rejected) as caught:
                validate(p3a5_plan())
            self.assertEqual(str(caught.exception), "P3A3 exact updates")

    def test_unexpected_changes(self):
        for other in ('aws_sfn_state_machine.runtime["ready_check"]', "aws_iam_role_policy.runtime_eip_writer", "aws_iam_role_policy.runtime_orchestrator", ORIGINAL.P3A2_GROUP, ORIGINAL.P3A2_TEMPLATE,
                      'aws_scheduler_schedule.runtime_orchestration["day_close"]', 'aws_scheduler_schedule.runtime_orchestration["origin_guard_tick"]', "aws_instance.demo"):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3A3 exact updates")
        for address in sorted(G.P3A3_CHANGED | G.P3A5_COMMANDLESS):
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["no-op"]), "P3A3 exact updates")
        self.reject(lambda p: p["output_changes"]["ecs_spot_launch_template_version"].update(actions=["update"]), "P3A3 output changed")

    def test_day_close(self):
        c = self.CLOSE
        self.reject(lambda p: self.change(p, c).update(actions=["delete", "create"]), "P3A3 update action")
        self.reject(lambda p: self.change(p, c)["before"].update(name="stale"), "P3A3 update not bound")
        self.reject(lambda p: self.change(p, c)["after_unknown"].update(revision_id=True), "P3A3 update unknown")
        self.reject(lambda p: self.change(p, c)["after"].update(publish=True), "P3A3 machine changed fields")
        self.reject(lambda p: self.change(p, c)["after"].update(role_arn="arn:aws:iam::000000000000:role/other"), "P3A3 machine changed fields")
        self.reject(lambda p: self.change(p, c)["after"].update(definition=json.dumps({"States": {}})), "P3A3 machine reviewed definition")
        definition = json.loads(RENDERED["resources"][c]["definition"])
        definition["States"]["Extra"] = {"Type": "Task", "Resource": "arn:aws:states:::aws-sdk:ssm:sendCommand", "Arguments": {"DocumentName": '{% "ec-portfolio-demo-od-readiness" %}', "DocumentVersion": "2"}}
        source = copy.deepcopy(RENDERED)
        source["resources"][c]["definition"] = json.dumps(definition)
        self.reject(lambda p: self.change(p, c)["after"].update(definition=source["resources"][c]["definition"]), "P3A3 commandless machine sends a command", rendered=source)

    def test_earlier_checks_still_run(self):
        self.reject(lambda p: self.change(p, "aws_ssm_document.od_readiness")["after"].update(content="OTHER"), "P3A3 document reviewed content")
        self.reject(lambda p: configuration(p, "aws_sfn_state_machine.runtime").pop("depends_on"), "P3A3 document ordering")
        self.reject(lambda p: self.change(p, self.GUARD)["after"].update(definition=json.dumps({"States": {}})), "P3A3 machine reviewed definition")

    def test_real_source_keeps_day_close_commandless(self):
        self.assertEqual(G.p3a3_pins(json.loads(RENDERED["resources"][self.CLOSE]["definition"])), [])

    def test_entry_point(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3a5_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3a5", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 0, err)
            self.assertEqual((json.loads(out)["mode"], json.loads(out)["changes"]), ("p3a5", 6))
            for other in ("p3a3", "p3a4"):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA)
                self.assertEqual(code, 1)
                self.assertIn("REJECT P3A3 exact updates", err)


def p3a6_plan():
    """P3-a6 on the converged P3-a5 state: the documents are at version 2, origin_guard and ready_check
    are no-op, and day_open, od_standby and day_close update their definitions only."""
    plan = p3a5_plan()
    for address, name in ORIGINAL.P3A3_DOCUMENTS.items():
        content = RENDERED["resources"][address]["content"]
        stored = {"name": name, "content": content, "default_version": "2", "document_version": "2", "latest_version": "2",
                  "hash": "MOCK-hash-2", "parameter": [{"name": "checkMode"}], "permissions": {}, "tags": {"Name": name}}
        bind_refreshed(plan, address, stored)
        resource(plan, address)["change"].update(actions=["no-op"], after=copy.deepcopy(stored), after_unknown={})
    for address in sorted(ORIGINAL.P3A3_MACHINES | ORIGINAL.P3A5_COMMANDLESS):
        definition = RENDERED["resources"][address]["definition"]
        if address in ORIGINAL.P3A6_MACHINES:
            stored = {**after(plan, address), "definition": definition.replace("P3-a real", "P3-a old")}
            bind_refreshed(plan, address, stored)
            resource(plan, address)["change"].update(actions=["update"], after={**stored, "definition": definition}, after_unknown={"tags_all": {}})
        else:
            stored = {**after(plan, address), "definition": definition}
            bind_refreshed(plan, address, stored)
            resource(plan, address)["change"].update(actions=["no-op"], after=copy.deepcopy(stored), after_unknown={})
    p3a3_sync(plan)
    return plan


class P3a6Tests(unittest.TestCase):
    """validate_p3a6 on the exact 0 / 3 / 0 plan over the converged P3-a5 state."""
    OPEN = 'aws_sfn_state_machine.runtime["day_open"]'
    STANDBY = 'aws_sfn_state_machine.runtime["od_standby"]'
    CLOSE = 'aws_sfn_state_machine.runtime["day_close"]'
    GUARD = 'aws_sfn_state_machine.runtime["origin_guard"]'

    def reject(self, mutate, prefix, rendered=None, plan_factory=p3a6_plan, sync=True):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = plan_factory()
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3a6(plan, rendered or RENDERED)
        self.assertTrue(str(caught.exception).startswith(prefix), str(caught.exception))

    def change(self, plan, address):
        return resource(plan, address)["change"]

    def test_exact_plan_passes(self):
        result = G.validate_p3a6(p3a6_plan(), RENDERED)
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3a6", 0, 3, 0))

    def test_every_mode_stays_exact(self):
        for plan_factory in (p3a5_plan, p3a4_plan, p3a3_plan):
            self.reject(lambda p: None, "P3A6 exact updates", plan_factory=plan_factory)
        for validate in (G.validate_p3a3, G.validate_p3a4, G.validate_p3a5):
            with self.assertRaises(G.Rejected) as caught:
                validate(p3a6_plan(), RENDERED)
            self.assertEqual(str(caught.exception), "P3A3 exact updates")

    def test_unexpected_changes(self):
        for other in (self.GUARD, 'aws_sfn_state_machine.runtime["ready_check"]', "aws_ssm_document.od_readiness", "aws_ssm_document.spot_smoke", "aws_iam_role_policy.runtime_orchestrator",
                      "aws_iam_role_policy.runtime_eip_writer", ORIGINAL.P3A2_GROUP, ORIGINAL.P3A2_TEMPLATE, 'aws_scheduler_schedule.runtime_orchestration["day_close"]', "aws_instance.demo"):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3A6 exact updates")
        for address in sorted(G.P3A6_MACHINES):
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["no-op"]), "P3A6 exact updates")
        self.reject(lambda p: self.change(p, self.GUARD)["after"].update(definition="{}"), "P3A6 existing changed")
        self.reject(lambda p: self.change(p, self.GUARD).update(after_unknown={"definition": True}), "P3A6 existing unknown/moved")
        self.reject(lambda p: p["output_changes"]["ecs_spot_launch_template_version"].update(actions=["update"]), "P3A6 output changed")
        def snapshot(p):
            p3a3_sync(p)
            p["planned_values"]["outputs"]["ecs_spot_launch_template_version"] = {"value": 6}
        self.reject(snapshot, "P3A6 output snapshot changed", sync=False)
        self.reject(p3a3_stale_role, "PG4 unexpected drift")

    def test_root_and_existing_resources(self):
        def remove_prior(p, address):
            p["prior_state"]["values"]["root_module"]["resources"] = [r for r in p["prior_state"]["values"]["root_module"]["resources"] if r["address"] != address]
        self.reject(lambda p: remove_prior(p, "aws_instance.demo"), "P3A6 wrong/incomplete root")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}), "P3A6 all prior resources represented")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3A6 all prior resources represented")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3A6 existing unknown/moved")
        def returned(p):
            values = {"name": "origin-eip-promotion"}
            p["prior_state"]["values"]["root_module"]["resources"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "values": values})
            p["resource_changes"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "change": {"actions": ["no-op"], "before": values, "after": values, "after_unknown": {}}})
        self.reject(returned, "P3A6 promotion policy returned")

    def test_documents_are_the_pinned_version(self):
        for address in G.P3A3_DOCUMENTS:
            for key in ("default_version", "document_version", "latest_version"):
                self.reject(lambda p, a=address, k=key: bind_refreshed(p, a, {**after(p, a), k: "1"}), "P3A6 document version " + address)
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "name": "other"}), "P3A6 document version " + address)
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "content": "OTHER"}), "P3A6 document reviewed content " + address)

    def test_machines(self):
        for address in sorted(G.P3A6_MACHINES):
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["delete", "create"]), "P3A3 update action")
            self.reject(lambda p, a=address: self.change(p, a)["before"].update(name="stale"), "P3A3 update not bound")
            self.reject(lambda p, a=address: self.change(p, a)["after_unknown"].update(revision_id=True), "P3A3 update unknown")
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(publish=True), "P3A6 machine changed fields " + address)
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(definition=json.dumps({"States": {}})), "P3A6 machine reviewed definition " + address)
        for address in (self.OPEN, self.STANDBY):
            definition = json.loads(RENDERED["resources"][address]["definition"])
            for state in definition["States"].values():
                if state.get("Resource", "").endswith(":sendCommand"):
                    state["Arguments"]["DocumentVersion"] = "1"
            source = copy.deepcopy(RENDERED)
            source["resources"][address]["definition"] = json.dumps(definition)
            self.reject(lambda p, a=address, s=source: self.change(p, a)["after"].update(definition=s["resources"][a]["definition"]), "P3A6 machine document pin " + address, rendered=source)
            definition = json.loads(RENDERED["resources"][address]["definition"])
            definition["States"] = {k: v for k, v in definition["States"].items() if not (v.get("Resource", "").endswith(":sendCommand") and "spot-smoke" in json.dumps(v["Arguments"]))}
            source = copy.deepcopy(RENDERED)
            source["resources"][address]["definition"] = json.dumps(definition)
            self.reject(lambda p, a=address, s=source: self.change(p, a)["after"].update(definition=s["resources"][a]["definition"]), "P3A6 machine document coverage " + address, rendered=source)
            definition = json.loads(RENDERED["resources"][address]["definition"])
            definition["States"] = {k: v for k, v in definition["States"].items() if not v.get("Resource", "").endswith(":sendCommand")}
            source = copy.deepcopy(RENDERED)
            source["resources"][address]["definition"] = json.dumps(definition)
            self.reject(lambda p, a=address, s=source: self.change(p, a)["after"].update(definition=s["resources"][a]["definition"]), "P3A6 machine document pin " + address, rendered=source)
        definition = json.loads(RENDERED["resources"][self.CLOSE]["definition"])
        definition["States"]["Extra"] = {"Type": "Task", "Resource": "arn:aws:states:::aws-sdk:ssm:sendCommand", "Arguments": {"DocumentName": '{% "ec-portfolio-demo-od-readiness" %}', "DocumentVersion": "2"}}
        source = copy.deepcopy(RENDERED)
        source["resources"][self.CLOSE]["definition"] = json.dumps(definition)
        self.reject(lambda p: self.change(p, self.CLOSE)["after"].update(definition=source["resources"][self.CLOSE]["definition"]), "P3A6 commandless machine sends a command", rendered=source)

    def test_planned_values(self):
        def remove_planned(p):
            p3a3_sync(p)
            p["planned_values"]["root_module"]["resources"] = [r for r in p["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(remove_planned, "P3A6 planned resource coverage", sync=False)
        def inconsistent(p):
            p3a3_sync(p)
            planned = next(r for r in p["planned_values"]["root_module"]["resources"] if r["address"] == self.GUARD)
            planned["values"] = {**planned["values"], "definition": "{}"}
        self.reject(inconsistent, "P3A6 planned value inconsistency", sync=False)

    def test_the_real_source_waits_in_exactly_these_machines(self):
        for address, definition in ((a, json.loads(RENDERED["resources"][a]["definition"])) for a in sorted(G.P3A3_MACHINES | G.P3A5_COMMANDLESS | {'aws_sfn_state_machine.runtime["ready_check"]'})):
            waits = sorted(n for n in definition["States"] if n.endswith("LeaseWaitChoice"))
            self.assertEqual(bool(waits), address in G.P3A6_MACHINES, address)
        self.assertEqual(G.p3a3_pins(json.loads(RENDERED["resources"][self.CLOSE]["definition"])), [])

    def test_entry_point(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3a6_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3a6", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 0, err)
            self.assertEqual((json.loads(out)["mode"], json.loads(out)["changes"]), ("p3a6", 3))
            for other in ("p3a3", "p3a4", "p3a5"):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA)
                self.assertEqual(code, 1)
                self.assertIn("REJECT P3A3 exact updates", err)


def p3c0_plan():
    """P3-c0 on the converged P3-a6 state: all five definitions are the reviewed ones and no-op, the documents
    are at version 2, the new schedules and rules DISABLED, the legacy four as they run, and only the two
    policy documents gain their statement."""
    plan = p3a6_plan()
    account = "000000000000"
    for address in ORIGINAL.P3C0_MACHINES:
        values = after(plan, address)
        stored = {**values, "definition": RENDERED["resources"][address]["definition"], "arn": "arn:aws:states:ap-northeast-1:" + account + ":stateMachine:" + values["name"]}
        bind_refreshed(plan, address, stored)
        resource(plan, address)["change"].update(actions=["no-op"], after=copy.deepcopy(stored), after_unknown={})
    for address in ("aws_cloudwatch_event_rule.origin_guard_signals",) + ORIGINAL.P3C0_NOTIFYING_RULES:
        values = after(plan, address)
        stored = {**values, "arn": "arn:aws:events:ap-northeast-1:" + account + ":rule/" + values["name"]}
        bind_refreshed(plan, address, stored)
    for address, expression in ORIGINAL.P3C0_LEGACY.items():
        bind_refreshed(plan, address, {"name": "ec-portfolio-demo-" + address.split('"')[1].replace("_", "-"), "group_name": "ec-portfolio-demo-runtime", "state": "ENABLED",
                                       "schedule_expression": expression, "schedule_expression_timezone": "Asia/Tokyo"})
    for address in ORIGINAL.P3C0_POLICIES:
        new = GRANTS["resources"][address]["policy"]
        document = json.loads(new)
        old = json.dumps({**document, "Statement": document["Statement"][:-1]}, separators=(",", ":"))
        stored = {"name": "runtime-start-stop", "role": "ec-portfolio-demo-scheduler"} if "iam" in address else {"arn": after(plan, "aws_sns_topic.alerts")["arn"]}
        stored["policy"] = old
        bind_refreshed(plan, address, stored)
        resource(plan, address)["change"].update(actions=["update"], after={**stored, "policy": new}, after_unknown={})
    p3a3_sync(plan)
    return plan


def p3c0_grants(edit):
    """A render of a changed source: the plan is made to match it, so only the gate's own content checks can refuse."""
    grants = copy.deepcopy(GRANTS)
    for address, values in grants["resources"].items():
        document = json.loads(values["policy"])
        edit(address, document)
        values["policy"] = json.dumps(document, separators=(",", ":"))
    return grants


class P3c0Tests(unittest.TestCase):
    """validate_p3c0 on the exact 0 / 2 / 0 plan over the converged P3-a6 state."""
    ROLE = "aws_iam_role_policy.scheduler_runtime_control"
    TOPIC = "aws_sns_topic_policy.alerts"

    def reject(self, mutate, prefix, grants=None, sync=True):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = p3c0_plan()
        if grants is not None:
            for address in ORIGINAL.P3C0_POLICIES:
                resource(plan, address)["change"]["after"]["policy"] = grants["resources"][address]["policy"]
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3c0(plan, RENDERED, grants or GRANTS)
        self.assertTrue(str(caught.exception).startswith(prefix), str(caught.exception))

    def policy(self, plan, address, side="after"):
        return json.loads(resource(plan, address)["change"][side]["policy"])

    def set_policy(self, plan, address, document, side="after"):
        resource(plan, address)["change"][side]["policy"] = json.dumps(document)

    def test_exact_plan_passes(self):
        result = G.validate_p3c0(p3c0_plan(), RENDERED, GRANTS)
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3c0", 0, 2, 0))

    def test_the_render_is_the_reviewed_grant(self):
        role, topic = (json.loads(GRANTS["resources"][a]["policy"]) for a in (self.ROLE, self.TOPIC))
        self.assertEqual([s["Sid"] for s in role["Statement"]], ["ControlDemoEc2", "ControlDemoRds", "StartRuntimeWorkflows"])
        self.assertEqual(role["Statement"][2]["Resource"], ["arn:aws:states:ap-northeast-1:000000000000:stateMachine:ec-portfolio-demo-" + k for k in ("day-close", "day-open", "origin-guard", "ready-check")])
        self.assertEqual([s["Action"] for s in role["Statement"][:2]], [["ec2:StartInstances", "ec2:StopInstances"], ["rds:StartDBInstance", "rds:StopDBInstance"]])
        self.assertEqual([s["Sid"] for s in topic["Statement"]], ["AllowBudgetNotifications", "AllowSchedulerAlarmNotifications", "AllowRuntimeOrchestrationNotifications"])
        self.assertEqual(topic["Statement"][2]["Condition"]["ArnEquals"]["aws:SourceArn"], ["arn:aws:events:ap-northeast-1:000000000000:rule/ec-portfolio-demo-" + k for k in ("spot-capacity-unavailable", "runtime-orchestration-failed")])

    def test_anything_else_changing_rejects(self):
        def enable(plan):
            change = resource(plan, 'aws_scheduler_schedule.runtime_orchestration["day_open"]')["change"]
            change.update(actions=["update"], after={**change["before"], "state": "ENABLED"})
        self.reject(enable, "P3C0 exact updates")
        def machine(plan):
            change = resource(plan, 'aws_sfn_state_machine.runtime["day_open"]')["change"]
            change.update(actions=["update"], after={**change["before"], "definition": change["before"]["definition"].replace("P3-a real", "P3-a newer")})
        self.reject(machine, "P3C0 exact updates")
        def no_change(plan):
            change = resource(plan, self.TOPIC)["change"]
            change.update(actions=["no-op"], after=copy.deepcopy(change["before"]))
        self.reject(no_change, "P3C0 exact updates")

    def test_state_p3a6_left_is_required(self):
        def enabled(plan):
            address = 'aws_scheduler_schedule.runtime_orchestration["ready_check"]'
            bind_refreshed(plan, address, {**after(plan, address), "state": "ENABLED"})
        self.reject(enabled, "P3C0 schedule/rule not DISABLED")
        def rule(plan):
            address = "aws_cloudwatch_event_rule.runtime_orchestration_failed"
            bind_refreshed(plan, address, {**after(plan, address), "state": "ENABLED"})
        self.reject(rule, "P3C0 schedule/rule not DISABLED")
        def legacy(plan):
            address = 'aws_scheduler_schedule.runtime["ec2_stop"]'
            bind_refreshed(plan, address, {**after(plan, address), "schedule_expression": "cron(15 22-23 ? * * *)"})
        self.reject(legacy, "P3C0 legacy schedule")
        def legacy_off(plan):
            address = 'aws_scheduler_schedule.runtime["rds_start"]'
            bind_refreshed(plan, address, {**after(plan, address), "state": "DISABLED"})
        self.reject(legacy_off, "P3C0 legacy schedule")
        def old_definition(plan):
            address = 'aws_sfn_state_machine.runtime["od_standby"]'
            bind_refreshed(plan, address, {**after(plan, address), "definition": after(plan, address)["definition"].replace("P3-a real", "P3-a old")})
        self.reject(old_definition, "P3C0 machine definition")
        def document(plan):
            address = "aws_ssm_document.spot_smoke"
            bind_refreshed(plan, address, {**after(plan, address), "latest_version": "3"})
        self.reject(document, "P3C0 document version")

    def test_policy_update_shape(self):
        def other_field(plan):
            resource(plan, self.ROLE)["change"]["after"]["name"] = "runtime-start-stop-2"
        self.reject(other_field, "P3C0 policy changed fields")
        def unknown(plan):
            resource(plan, self.ROLE)["change"]["after_unknown"] = {"policy": True}
        self.reject(unknown, "P3A3 update unknown")
        def not_reviewed(plan):
            document = self.policy(plan, self.ROLE); document["Statement"][2]["Resource"].append("arn:aws:states:ap-northeast-1:000000000000:stateMachine:ec-portfolio-demo-od-standby")
            self.set_policy(plan, self.ROLE, document)
        self.reject(not_reviewed, "P3C0 reviewed policy")
        def same(plan):
            change = resource(plan, self.TOPIC)["change"]
            bind_refreshed(plan, self.TOPIC, {**change["before"], "policy": change["after"]["policy"]})
            change.update(actions=["update"])
        self.reject(same, "P3C0 policy changed fields")
        def reordered(plan):
            change = resource(plan, self.ROLE)["change"]
            document = json.loads(change["before"]["policy"]); document["Statement"].reverse()
            stored = {**change["before"], "policy": json.dumps(document)}
            planned = change["after"]
            bind_refreshed(plan, self.ROLE, stored)
            change.update(actions=["update"], after=planned)
        self.reject(reordered, "P3C0 existing statements " + self.ROLE)
        def extra_key(plan):
            change = resource(plan, self.TOPIC)["change"]
            planned = change["after"]
            bind_refreshed(plan, self.TOPIC, {**change["before"], "policy": json.dumps({**json.loads(change["before"]["policy"]), "Id": "old"})})
            change.update(actions=["update"], after=planned)
        self.reject(extra_key, "P3C0 policy document shape " + self.TOPIC)
        def version(address, document):
            document["Version"] = "2008-10-17"
        self.reject(lambda plan: None, "P3C0 policy document shape", grants=p3c0_grants(version))

    def test_existing_statements_kept_even_when_the_source_changes_them(self):
        def widen(address, document):
            if address == self.ROLE:
                document["Statement"][0]["Action"].append("ec2:TerminateInstances")
        self.reject(lambda plan: None, "P3C0 existing statements kept", grants=p3c0_grants(widen))
        def two(address, document):
            document["Statement"].append(dict(document["Statement"][-1], Sid="Second"))
        self.reject(lambda plan: None, "P3C0 existing statements kept", grants=p3c0_grants(two))
        def removed(address, document):
            if address == self.TOPIC:
                document["Statement"] = document["Statement"][1:]
        self.reject(lambda plan: None, "P3C0 existing statements kept", grants=p3c0_grants(removed))
        def sid(address, document):
            document["Statement"][-1]["Sid"] = "Other"
        self.reject(lambda plan: None, "P3C0 new statement id", grants=p3c0_grants(sid))

    def test_start_statement_by_content(self):
        def standby(address, document):
            if address == self.ROLE:
                document["Statement"][2]["Resource"].append("arn:aws:states:ap-northeast-1:000000000000:stateMachine:ec-portfolio-demo-od-standby")
        self.reject(lambda plan: None, "P3C0 start scope", grants=p3c0_grants(standby))
        def missing(address, document):
            if address == self.ROLE:
                document["Statement"][2]["Resource"] = document["Statement"][2]["Resource"][:3]
        self.reject(lambda plan: None, "P3C0 start scope", grants=p3c0_grants(missing))
        def star(address, document):
            if address == self.ROLE:
                document["Statement"][2]["Resource"] = ["arn:aws:states:ap-northeast-1:000000000000:stateMachine:*"]
        self.reject(lambda plan: None, "P3C0 start scope", grants=p3c0_grants(star))
        def duplicate(address, document):
            if address == self.ROLE:
                document["Statement"][2]["Resource"] = document["Statement"][2]["Resource"] + document["Statement"][2]["Resource"][:1]
        self.reject(lambda plan: None, "P3C0 start scope", grants=p3c0_grants(duplicate))
        def actions(address, document):
            if address == self.ROLE:
                document["Statement"][2]["Action"] = ["states:StartExecution", "states:StopExecution"]
        self.reject(lambda plan: None, "P3C0 start action", grants=p3c0_grants(actions))
        def redrive(address, document):
            if address == self.ROLE:
                document["Statement"][2]["Action"] = "states:RedriveExecution"
        self.reject(lambda plan: None, "P3C0 start action", grants=p3c0_grants(redrive))
        def condition(address, document):
            if address == self.ROLE:
                document["Statement"][2]["Condition"] = {"StringEquals": {"aws:SourceAccount": "000000000000"}}
        self.reject(lambda plan: None, "P3C0 start action", grants=p3c0_grants(condition))
        def deny(address, document):
            if address == self.ROLE:
                document["Statement"][2]["Effect"] = "Deny"
        self.reject(lambda plan: None, "P3C0 start action", grants=p3c0_grants(deny))

    def test_notification_statement_by_content(self):
        def signals(address, document):
            if address == self.TOPIC:
                document["Statement"][2]["Condition"]["ArnEquals"]["aws:SourceArn"].append("arn:aws:events:ap-northeast-1:000000000000:rule/ec-portfolio-demo-origin-guard-signals")
        self.reject(lambda plan: None, "P3C0 notification scope", grants=p3c0_grants(signals))
        def anywhere(address, document):
            if address == self.TOPIC:
                document["Statement"][2]["Condition"] = {"ArnEquals": document["Statement"][2]["Condition"]["ArnEquals"]}
        self.reject(lambda plan: None, "P3C0 notification scope", grants=p3c0_grants(anywhere))
        def like(address, document):
            if address == self.TOPIC:
                document["Statement"][2]["Condition"]["ArnLike"] = document["Statement"][2]["Condition"].pop("ArnEquals")
        self.reject(lambda plan: None, "P3C0 notification scope", grants=p3c0_grants(like))
        def principal(address, document):
            if address == self.TOPIC:
                document["Statement"][2]["Principal"] = "*"
        self.reject(lambda plan: None, "P3C0 notification principal", grants=p3c0_grants(principal))
        def publish_more(address, document):
            if address == self.TOPIC:
                document["Statement"][2]["Action"] = ["sns:Publish", "sns:Subscribe"]
        self.reject(lambda plan: None, "P3C0 notification principal", grants=p3c0_grants(publish_more))
        def other_topic(address, document):
            if address == self.TOPIC:
                document["Statement"][2]["Resource"] = "*"
        self.reject(lambda plan: None, "P3C0 notification principal", grants=p3c0_grants(other_topic))
        def target(plan):
            address = "aws_cloudwatch_event_target.runtime_orchestration_failed"
            bind_refreshed(plan, address, {**after(plan, address), "arn": "arn:aws:sns:ap-northeast-1:000000000000:other"})
        self.reject(target, "P3C0 notification target")

    def test_root_existing_documents_and_planned_values(self):
        def remove_prior(p, address):
            p["prior_state"]["values"]["root_module"]["resources"] = [r for r in p["prior_state"]["values"]["root_module"]["resources"] if r["address"] != address]
        self.reject(lambda p: remove_prior(p, "aws_instance.demo"), "P3C0 wrong/incomplete root")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}), "P3C0 all prior resources represented")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3C0 all prior resources represented")
        def returned(p):
            values = {"name": "origin-eip-promotion"}
            p["prior_state"]["values"]["root_module"]["resources"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "values": values})
            p["resource_changes"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "change": {"actions": ["no-op"], "before": values, "after": values, "after_unknown": {}}})
        self.reject(returned, "P3C0 promotion policy returned")
        guard = 'aws_sfn_state_machine.runtime["origin_guard"]'
        self.reject(lambda p: resource(p, guard)["change"]["after"].update(definition="{}"), "P3C0 existing changed")
        self.reject(lambda p: resource(p, guard)["change"].update(after_unknown={"definition": True}), "P3C0 existing unknown/moved")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C0 existing unknown/moved")
        for address in ORIGINAL.P3A3_DOCUMENTS:
            for key in ("default_version", "document_version"):
                self.reject(lambda p, a=address, k=key: bind_refreshed(p, a, {**after(p, a), k: "1"}), "P3C0 document version " + address)
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "content": "OTHER"}), "P3C0 document reviewed content " + address)
        def remove_planned(p):
            p3a3_sync(p)
            p["planned_values"]["root_module"]["resources"] = [r for r in p["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(remove_planned, "P3C0 planned resource coverage", sync=False)
        def inconsistent(p):
            p3a3_sync(p)
            planned = next(r for r in p["planned_values"]["root_module"]["resources"] if r["address"] == self.ROLE)
            planned["values"] = {**planned["values"], "policy": "{}"}
        self.reject(inconsistent, "P3C0 planned value inconsistency", sync=False)
        def snapshot(p):
            p3a3_sync(p)
            p["planned_values"]["outputs"]["ecs_spot_launch_template_version"] = {"value": 6}
        self.reject(snapshot, "P3C0 output snapshot changed", sync=False)

    def test_outputs_and_drift(self):
        def output(plan):
            plan["output_changes"]["ecs_spot_launch_template_version"] = {"actions": ["update"], "before": 5, "after": 6, "after_unknown": False}
        self.reject(output, "P3C0 output changed")
        def drift(plan):
            address = "aws_iam_role.scheduler"
            values = after(plan, address)
            plan["resource_drift"] = [{"address": address, "mode": "managed", "type": "aws_iam_role", "change": {"actions": ["update"], "before": {**values, "description": "x"}, "after": values, "after_unknown": {}}}]
        self.reject(drift, "PG4 unexpected drift")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c0_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c0", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 0, err)
            self.assertEqual((json.loads(out)["mode"], json.loads(out)["changes"]), ("p3c0", 2))
            code, out, err = entry.call("p3a6", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1); self.assertIn("REJECT P3A6 exact updates", err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3a6_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c0", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1); self.assertIn("REJECT P3C0 exact updates", err)


def p3a7_reviewed(rendered):
    """A render as the source P3-a7 was planned from gives it: day_open without P3-c8, which adds a status (#213) to the very
    wait P3-a7 pins."""
    resources, address = rendered["resources"], ORIGINAL.P3A7_MACHINE
    return {**rendered, "resources": {**resources, address: {**resources[address], "definition": without_runtime_recovery(address, resources[address]["definition"])}}}


def p3a7_source(edit):
    """A render of a changed day_open source: the plan is made to match it, so only the gate's own content checks can refuse."""
    source = copy.deepcopy(p3a7_reviewed(RENDERED))
    definition = json.loads(source["resources"][ORIGINAL.P3A7_MACHINE]["definition"])
    edit(definition)
    source["resources"][ORIGINAL.P3A7_MACHINE]["definition"] = json.dumps(definition)
    return source


def p3a7_stored(definition, edit=None):
    """What P3-c0 left in day_open: the given definition with the previous wait condition, then any further edit."""
    document = json.loads(definition)
    choices = document["States"].get(ORIGINAL.P3A7_STATE, {}).get("Choices")
    if isinstance(choices, list) and len(choices) > 1 and isinstance(choices[1], dict):
        choices[1]["Condition"] = ORIGINAL.P3A7_WAIT_BEFORE
    if edit:
        edit(document)
    return json.dumps(document)


def p3a7_plan(rendered=None, stored=None):
    """P3-a7 on the converged P3-c0 state: both grants hold their new statement and are no-op, and day_open alone
    updates its definition, from the reviewed one with the previous wait condition to the reviewed one."""
    plan = p3c0_plan()
    for address in ORIGINAL.P3C0_POLICIES:
        bind_refreshed(plan, address, resource(plan, address)["change"]["after"])
        resource(plan, address)["change"].update(actions=["no-op"], after_unknown={})
    address = ORIGINAL.P3A7_MACHINE
    definition = (rendered or p3a7_reviewed(RENDERED))["resources"][address]["definition"]
    values = {**after(plan, address), "definition": p3a7_stored(definition, stored)}
    bind_refreshed(plan, address, values)
    resource(plan, address)["change"].update(actions=["update"], after={**values, "definition": definition}, after_unknown={"tags_all": {}})
    p3a3_sync(plan)
    return plan


class P3a7Tests(unittest.TestCase):
    """validate_p3a7 on the exact 0 / 1 / 0 plan over the converged P3-c0 state."""
    OPEN = 'aws_sfn_state_machine.runtime["day_open"]'
    STANDBY = 'aws_sfn_state_machine.runtime["od_standby"]'
    GUARD = 'aws_sfn_state_machine.runtime["origin_guard"]'
    ROLE = "aws_iam_role_policy.scheduler_runtime_control"
    TOPIC = "aws_sns_topic_policy.alerts"

    def reject(self, mutate, prefix, rendered=None, stored=None, sync=True, plan_factory=None):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = plan_factory() if plan_factory else p3a7_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3a7(plan, rendered or p3a7_reviewed(RENDERED), GRANTS)
        self.assertTrue(str(caught.exception).startswith(prefix), str(caught.exception))

    def change(self, plan, address):
        return resource(plan, address)["change"]

    @staticmethod
    def wait(definition):
        return definition["States"][ORIGINAL.P3A7_STATE]

    def test_exact_plan_passes(self):
        result = G.validate_p3a7(p3a7_plan(), p3a7_reviewed(RENDERED), GRANTS)
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3a7", 0, 1, 0))

    def test_the_real_source_is_the_reviewed_wait(self):
        self.assertEqual(self.OPEN, G.P3A7_MACHINE)
        definition = json.loads(p3a7_reviewed(RENDERED)["resources"][self.OPEN]["definition"])
        self.assertEqual(G.p3a7_wait(definition, "after"), G.P3A7_WAIT_AFTER)
        self.assertEqual(G.p3a7_wait(json.loads(p3a7_stored(p3a7_reviewed(RENDERED)["resources"][self.OPEN]["definition"])), "before"), G.P3A7_WAIT_BEFORE)
        # Two statuses more, the same poll limit and deadline, and available alone still goes on.
        self.assertEqual(G.P3A7_WAIT_AFTER.replace(",'configuring-enhanced-monitoring','backing-up'", ""), G.P3A7_WAIT_BEFORE)
        self.assertTrue(G.P3A7_WAIT_AFTER.endswith(" and $polls<40 and $millis()<$rdsWaitUntil %}"))
        self.assertEqual(G.P3A7_OPEN, "{% $dbStatus='available' and $millis()<=$rdsWaitUntil %}")
        leading_on = sorted(name for name, state in definition["States"].items() if "OpenMode" in [state.get("Next"), state.get("Default")] + [c.get("Next") for c in state.get("Choices", [])])
        self.assertEqual(leading_on, ["RdsAvailable", "RdsChoice"])
        for address in G.P3C0_MACHINES:
            if address != self.OPEN:
                self.assertNotIn(G.P3A7_STATE, json.loads(RENDERED["resources"][address]["definition"])["States"], address)

    def test_every_mode_stays_exact(self):
        for plan_factory in (p3c0_plan, p3a6_plan):
            self.reject(lambda p: None, "P3A7 exact updates", plan_factory=plan_factory)
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3c0(p3a7_plan(), RENDERED, GRANTS)
        self.assertEqual(str(caught.exception), "P3C0 exact updates")
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3a6(p3a7_plan(), RENDERED)
        self.assertEqual(str(caught.exception), "P3A6 exact updates")

    def test_anything_else_changing_rejects(self):
        for other in (self.GUARD, self.STANDBY, 'aws_sfn_state_machine.runtime["ready_check"]', 'aws_sfn_state_machine.runtime["day_close"]', "aws_ssm_document.od_readiness",
                      "aws_ssm_document.spot_smoke", "aws_iam_role_policy.runtime_orchestrator", "aws_iam_role_policy.runtime_eip_writer", self.ROLE, self.TOPIC, ORIGINAL.P3A2_GROUP,
                      ORIGINAL.P3A2_TEMPLATE, 'aws_scheduler_schedule.runtime_orchestration["day_open"]', 'aws_scheduler_schedule.runtime["rds_start"]', "aws_instance.demo"):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3A7 exact updates")
        def enable(plan):
            change = self.change(plan, 'aws_scheduler_schedule.runtime_orchestration["day_open"]')
            change.update(actions=["update"], after={**change["before"], "state": "ENABLED"})
        self.reject(enable, "P3A7 exact updates")
        def create(plan):
            plan["resource_changes"].append({"address": "aws_sfn_state_machine.extra", "mode": "managed", "type": "aws_sfn_state_machine", "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}})
        self.reject(create, "P3A7 exact updates")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(actions=["delete"], after=None), "P3A7 exact updates")
        self.reject(lambda p: self.change(p, self.GUARD).update(actions=["delete", "create"]), "P3A7 exact updates")
        self.reject(lambda p: self.change(p, self.OPEN).update(actions=["no-op"]), "P3A7 exact updates")
        self.reject(lambda p: self.change(p, self.GUARD)["after"].update(definition="{}"), "P3A7 existing changed")
        self.reject(lambda p: self.change(p, self.GUARD).update(after_unknown={"definition": True}), "P3A7 existing unknown/moved")

    def test_root_and_existing_resources(self):
        def remove_prior(p, address):
            p["prior_state"]["values"]["root_module"]["resources"] = [r for r in p["prior_state"]["values"]["root_module"]["resources"] if r["address"] != address]
        self.reject(lambda p: remove_prior(p, "aws_instance.demo"), "P3A7 wrong/incomplete root")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}), "P3A7 all prior resources represented")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3A7 all prior resources represented")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3A7 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-MOCK"}), "P3A7 existing unknown/moved")
        def returned(p):
            values = {"name": "origin-eip-promotion"}
            p["prior_state"]["values"]["root_module"]["resources"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "values": values})
            p["resource_changes"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "change": {"actions": ["no-op"], "before": values, "after": values, "after_unknown": {}}})
        self.reject(returned, "P3A7 promotion policy returned")

    def test_state_p3c0_left_is_required(self):
        for address in G.P3A3_DOCUMENTS:
            for key in ("default_version", "document_version", "latest_version"):
                self.reject(lambda p, a=address, k=key: bind_refreshed(p, a, {**after(p, a), k: "1"}), "P3A7 document version " + address)
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "name": "other"}), "P3A7 document version " + address)
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "content": "OTHER"}), "P3A7 document reviewed content " + address)
        for address in G.P3C0_MACHINES:
            if address != self.OPEN:
                definition = json.loads(RENDERED["resources"][address]["definition"])
                definition["Comment"] = "another revision"
                self.reject(lambda p, a=address, d=json.dumps(definition): bind_refreshed(p, a, {**after(p, a), "definition": d}), "P3A7 machine definition " + address)
        def no_grant(plan):
            document = json.loads(after(plan, self.ROLE)["policy"])
            document["Statement"] = document["Statement"][:-1]
            bind_refreshed(plan, self.ROLE, {**after(plan, self.ROLE), "policy": json.dumps(document)})
        self.reject(no_grant, "P3A7 reviewed policy " + self.ROLE)
        def wider(plan):
            document = json.loads(after(plan, self.TOPIC)["policy"])
            document["Statement"][-1]["Condition"]["ArnEquals"]["aws:SourceArn"].append("arn:aws:events:ap-northeast-1:000000000000:rule/ec-portfolio-demo-origin-guard-signals")
            bind_refreshed(plan, self.TOPIC, {**after(plan, self.TOPIC), "policy": json.dumps(document)})
        self.reject(wider, "P3A7 reviewed policy " + self.TOPIC)
        for address in G.P3C0_NEW_INERT:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "ENABLED"}), "P3A7 schedule/rule not DISABLED " + address)
        for address, expression in G.P3C0_LEGACY.items():
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3A7 legacy schedule " + address)
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "schedule_expression": "cron(15 22-23 ? * * *)"}), "P3A7 legacy schedule " + address)
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "schedule_expression_timezone": "UTC"}), "P3A7 legacy schedule " + address)

    def test_machine_update_shape(self):
        self.reject(lambda p: self.change(p, self.OPEN).update(actions=["delete", "create"]), "P3A3 update action")
        self.reject(lambda p: self.change(p, self.OPEN).update(actions=["create"]), "P3A3 update action")
        self.reject(lambda p: self.change(p, self.OPEN)["before"].update(name="stale"), "P3A3 update not bound")
        self.reject(lambda p: self.change(p, self.OPEN)["after_unknown"].update(revision_id=True), "P3A3 update unknown")
        self.reject(lambda p: self.change(p, self.OPEN)["after_unknown"].update(definition=True), "P3A3 update unknown")
        self.reject(lambda p: self.change(p, self.OPEN).update(importing={"id": "MOCK"}), "P3A3 update import/move")
        self.reject(lambda p: resource(p, self.OPEN).update(previous_address='aws_sfn_state_machine.runtime["open"]'), "P3A3 update import/move")
        self.reject(lambda p: self.change(p, self.OPEN)["after"].update(publish=True), "P3A7 machine changed fields")
        self.reject(lambda p: self.change(p, self.OPEN)["after"].update(role_arn="arn:aws:iam::000000000000:role/other"), "P3A7 machine changed fields")
        self.reject(lambda p: self.change(p, self.OPEN)["after"].update(name="ec-portfolio-demo-day-open-2"), "P3A7 machine changed fields")
        def already_applied(plan):
            change = self.change(plan, self.OPEN)
            bind_refreshed(plan, self.OPEN, change["after"])
            change.update(actions=["update"])
        self.reject(already_applied, "P3A7 machine changed fields")
        self.reject(lambda p: self.change(p, self.OPEN)["after"].update(definition=json.dumps({"States": {}})), "P3A7 machine reviewed definition")
        def unreviewed(plan):
            definition = json.loads(self.change(plan, self.OPEN)["after"]["definition"])
            definition["States"]["WaitRds"]["Seconds"] = 5
            self.change(plan, self.OPEN)["after"]["definition"] = json.dumps(definition)
        self.reject(unreviewed, "P3A7 machine reviewed definition")

    def test_document_pins(self):
        def stale(definition):
            for state in definition["States"].values():
                if state.get("Resource", "").endswith(":sendCommand"):
                    state["Arguments"]["DocumentVersion"] = "1"
        self.reject(lambda p: None, "P3A7 machine document pin", rendered=p3a7_source(stale))
        def floating(definition):
            for state in definition["States"].values():
                if state.get("Resource", "").endswith(":sendCommand"):
                    state["Arguments"]["DocumentVersion"] = "$LATEST"
        self.reject(lambda p: None, "P3A7 machine document pin", rendered=p3a7_source(floating))
        def no_command(definition):
            definition["States"] = {k: v for k, v in definition["States"].items() if not v.get("Resource", "").endswith(":sendCommand")}
        self.reject(lambda p: None, "P3A7 machine document pin", rendered=p3a7_source(no_command))
        def one_document(definition):
            definition["States"] = {k: v for k, v in definition["States"].items() if not (v.get("Resource", "").endswith(":sendCommand") and "spot-smoke" in json.dumps(v["Arguments"]))}
        self.reject(lambda p: None, "P3A7 machine document coverage", rendered=p3a7_source(one_document))

    def test_the_stored_definition_is_the_previous_reviewed_one(self):
        def other_wait(document):
            self.wait(document)["Choices"][1]["Condition"] = G.P3A7_WAIT_BEFORE.replace(",'stopped'", "")
        self.reject(lambda p: None, "P3A7 wait condition before", stored=other_wait)
        def any_status(document):
            self.wait(document)["Choices"][1]["Condition"] = "{% $polls<40 and $millis()<$rdsWaitUntil %}"
        self.reject(lambda p: None, "P3A7 wait condition before", stored=any_status)
        def other_poll(document):
            document["States"]["WaitRds"]["Seconds"] = 60
        self.reject(lambda p: None, "P3A7 definition changes beyond the wait condition", stored=other_poll)
        def other_timeout(document):
            document["TimeoutSeconds"] = document["TimeoutSeconds"] + 1
        self.reject(lambda p: None, "P3A7 definition changes beyond the wait condition", stored=other_timeout)
        def missing_state(document):
            document["States"].pop("OpenMissed")
        self.reject(lambda p: None, "P3A7 definition changes beyond the wait condition", stored=missing_state)
        def other_deadline(document):
            document["States"]["StartRds"]["Assign"]["rdsWaitUntil"] = "{% $millis()+3600000 %}"
        self.reject(lambda p: None, "P3A7 definition changes beyond the wait condition", stored=other_deadline)
        def other_fence(document):
            document["States"]["FenceStartRds"]["Arguments"]["TransactItems"].pop(0)
        self.reject(lambda p: None, "P3A7 definition changes beyond the wait condition", stored=other_fence)

    def test_the_new_wait_is_the_reviewed_one(self):
        after_wait = G.P3A7_WAIT_AFTER
        for wait in (after_wait.replace("'backing-up'", "'backing-up','modifying'"), after_wait.replace(",'backing-up'", ""), "{% $polls<40 and $millis()<$rdsWaitUntil %}",
                     after_wait.replace(" and $polls<40", ""), after_wait.replace(" and $millis()<$rdsWaitUntil", ""), after_wait.replace("$polls<40", "$polls<400"), "{% true %}"):
            self.reject(lambda p: None, "P3A7 wait condition after", rendered=p3a7_source(lambda d, w=wait: self.wait(d)["Choices"][1].update(Condition=w)))
        for condition in ("{% $dbStatus in ['available','backing-up'] and $millis()<=$rdsWaitUntil %}", "{% $dbStatus='available' %}", "{% $dbStatus!='failed' and $millis()<=$rdsWaitUntil %}"):
            self.reject(lambda p: None, "P3A7 open condition", rendered=p3a7_source(lambda d, c=condition: self.wait(d)["Choices"][0].update(Condition=c)))
        shapes = {
            "fails open": lambda d: self.wait(d).update(Default="WaitRds"),
            "opens by default": lambda d: self.wait(d).update(Default="OpenMode"),
            "no default": lambda d: self.wait(d).pop("Default"),
            "a third branch": lambda d: self.wait(d)["Choices"].append({"Condition": "{% $dbStatus='backing-up' %}", "Next": "OpenMode"}),
            "one branch": lambda d: self.wait(d)["Choices"].pop(),
            "branches swapped": lambda d: self.wait(d)["Choices"].reverse(),
            "on past the mode write": lambda d: self.wait(d)["Choices"][0].update(Next="FenceSetDesired"),
            "the wait starts again": lambda d: self.wait(d)["Choices"][1].update(Next="FenceStartRds"),
            "another key in a branch": lambda d: self.wait(d)["Choices"][1].update(Assign={"polls": 0}),
            "another key in the choice": lambda d: self.wait(d).update(Assign={"polls": 0}),
            "not a choice": lambda d: self.wait(d).update(Type="Pass"),
            "branches not a list": lambda d: self.wait(d).update(Choices={"0": {}}),
            "no such state": lambda d: d["States"].pop(G.P3A7_STATE),
        }
        # Where the previous wait cannot be put back, the stored definition still differs, so the update itself is well formed.
        for label, edit in shapes.items():
            with self.subTest(label):
                self.reject(lambda p: None, "P3A7 wait shape", rendered=p3a7_source(edit), stored=lambda d: d.update(Comment="the previous revision"))

    def test_planned_values(self):
        def remove_planned(p):
            p3a3_sync(p)
            p["planned_values"]["root_module"]["resources"] = [r for r in p["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(remove_planned, "P3A7 planned resource coverage", sync=False)
        def inconsistent(p):
            p3a3_sync(p)
            planned = next(r for r in p["planned_values"]["root_module"]["resources"] if r["address"] == self.OPEN)
            planned["values"] = {**planned["values"], "definition": "{}"}
        self.reject(inconsistent, "P3A7 planned value inconsistency", sync=False)

    def test_outputs_and_drift(self):
        self.reject(lambda p: p["output_changes"]["ecs_spot_launch_template_version"].update(actions=["update"]), "P3A7 output changed")
        def output(plan):
            plan["output_changes"]["ecs_spot_launch_template_version"] = {"actions": ["update"], "before": 5, "after": 6, "after_unknown": False}
        self.reject(output, "P3A7 output changed")
        def snapshot(p):
            p3a3_sync(p)
            p["planned_values"]["outputs"]["ecs_spot_launch_template_version"] = {"value": 6}
        self.reject(snapshot, "P3A7 output snapshot changed", sync=False)
        self.reject(p3a3_stale_role, "PG4 unexpected drift")
        def drift(plan):
            # The scheduler role may drift in its grant mirror alone (P3a7MirrorTests); any other field fails.
            address = "aws_iam_role.scheduler"
            values = {**after(plan, address), "description": "y"}
            bind_refreshed(plan, address, values)
            plan["resource_drift"] = [{"address": address, "mode": "managed", "type": "aws_iam_role", "change": {"actions": ["update"], "before": {**values, "description": "x"}, "after": values, "after_unknown": {}}}]
        self.reject(drift, "PG4 unexpected drift fields")
        def machine_drift(plan):
            values = self.change(plan, self.OPEN)["before"]
            plan["resource_drift"] = [{"address": self.OPEN, "mode": "managed", "type": "aws_sfn_state_machine", "change": {"actions": ["update"], "before": {**values, "definition": "{}"}, "after": values, "after_unknown": {}}}]
        self.reject(machine_drift, "PG4 unexpected drift")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3a7_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3a7", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 0, err)
            self.assertEqual((json.loads(out)["mode"], json.loads(out)["creates"], json.loads(out)["changes"], json.loads(out)["destroys"]), ("p3a7", 0, 1, 0))
            for other, refusal in (("p3c0", "REJECT P3C0 exact updates"), ("p3a6", "REJECT P3A6 exact updates"), ("p3a3", "REJECT P3A3 exact updates")):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA)
                self.assertEqual(code, 1); self.assertIn(refusal, err)
        for plan_factory in (p3c0_plan, p3a6_plan):
            with tempfile.TemporaryDirectory() as temporary:
                plan = plan_factory()
                entry.show_plan = plan
                saved, path = entry.files(temporary, plan)
                code, out, err = entry.call("p3a7", str(saved), str(path), ACCOUNT_SHA)
                self.assertEqual(code, 1); self.assertIn("REJECT P3A7 exact updates", err)


P3A7_ROLE, P3A7_TOPIC = "aws_iam_role.scheduler", "aws_sns_topic.alerts"
P3A7_GRANT = {P3A7_ROLE: "aws_iam_role_policy.scheduler_runtime_control", P3A7_TOPIC: "aws_sns_topic_policy.alerts"}


def p3a7_mirrors(plan, only=(P3A7_ROLE, P3A7_TOPIC)):
    """The grant mirrors as the refresh of the P3-c0 convergence plan (2026-11-07) showed them: the role holds the
    reviewed grant as its one inline policy and the topic its policy, and before the refresh each held that document
    without the statement P3-c0 added. The documents are the render; the refreshed side is bound to the State."""
    for mirror in only:
        grant = json.loads(GRANTS["resources"][P3A7_GRANT[mirror]]["policy"])
        new = GRANTS["resources"][P3A7_GRANT[mirror]]["policy"]
        old = json.dumps({**grant, "Statement": grant["Statement"][:-1]}, separators=(",", ":"))
        if mirror == P3A7_ROLE:
            refreshed = {**after(plan, mirror), "name": "ec-portfolio-demo-scheduler", "inline_policy": [{"name": "runtime-start-stop", "policy": new}]}
            stale = {**refreshed, "inline_policy": [{"name": "runtime-start-stop", "policy": old}]}
        else:
            refreshed = {**after(plan, mirror), "policy": new}
            stale = {**refreshed, "policy": old}
        bind_refreshed(plan, mirror, refreshed)
        plan["resource_drift"].append({"address": mirror, "mode": "managed", "type": mirror.split(".")[0], "name": mirror.split(".")[1], "provider_name": "registry.terraform.io/hashicorp/aws",
                                       "change": {"actions": ["update"], "before": stale, "after": refreshed, "after_unknown": {}, "before_sensitive": {}, "after_sensitive": {}}})
    p3a3_sync(plan)
    return plan


def p3a7_mirror_plan(only=(P3A7_ROLE, P3A7_TOPIC)):
    return p3a7_mirrors(p3a7_plan(), only)


class P3a7MirrorTests(unittest.TestCase):
    """The grant mirrors left in State serial 55: accepted by p3a7 only as the stored grant without its reviewed statement."""

    def drift(self, plan, address):
        return next(r for r in plan["resource_drift"] if r["address"] == address)["change"]

    @staticmethod
    def document(change, mirror, side):
        value = change[side]["inline_policy"][0]["policy"] if mirror == P3A7_ROLE else change[side]["policy"]
        return json.loads(value)

    def put(self, plan, mirror, side, document):
        """One side of a mirror drift; the refreshed side stays bound to the State and its no-op change."""
        change = self.drift(plan, mirror)
        text = json.dumps(document, separators=(",", ":"))
        if mirror == P3A7_ROLE:
            change[side] = {**change[side], "inline_policy": [{**change[side]["inline_policy"][0], "policy": text}]}
        else:
            change[side] = {**change[side], "policy": text}
        if side == "after":
            bind_refreshed(plan, mirror, change["after"])

    def edit(self, mirror, side, edit):
        def mutate(plan):
            change = self.drift(plan, mirror)
            document = self.document(change, mirror, side)
            edit(document)
            self.put(plan, mirror, side, document)
        return mutate

    def accepts(self, plan):
        try:
            result = G.validate_p3a7(plan, p3a7_reviewed(RENDERED), GRANTS)
        except G.Rejected as error:
            self.fail("p3a7 refused the grant mirrors: " + str(error))
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3a7", 0, 1, 0))

    def reject(self, mutate, prefix, only=(P3A7_ROLE, P3A7_TOPIC), direct=False):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = p3a7_mirror_plan(only)
        mutate(plan)
        p3a3_sync(plan)
        with self.assertRaises(G.Rejected) as caught:
            G.drift_check(plan, G.P3A7_DRIFT_RULES) if direct else G.validate_p3a7(plan, p3a7_reviewed(RENDERED), GRANTS)
        self.assertTrue(str(caught.exception).startswith(prefix), str(caught.exception))

    def test_the_refresh_of_serial_55_passes(self):
        self.accepts(p3a7_mirror_plan())
        for only in ((P3A7_ROLE,), (P3A7_TOPIC,), ()):
            self.accepts(p3a7_mirror_plan(only))
        # With the database drift of the same refresh, as on 2026-11-07.
        plan = p3a7_mirror_plan()
        values = {**after(plan, "aws_db_instance.demo"), "status": "stopped", "latest_restorable_time": "2026-11-06T08:05:00Z"}
        bind_refreshed(plan, "aws_db_instance.demo", values)
        plan["resource_drift"].append({"address": "aws_db_instance.demo", "mode": "managed", "type": "aws_db_instance", "change": {"actions": ["update"], "before": {**values, "latest_restorable_time": "2026-11-05T08:05:00Z"}, "after": values, "after_unknown": {}}})
        p3a3_sync(plan)
        self.accepts(plan)

    def test_the_fixture_is_the_shape_of_that_refresh(self):
        plan = p3a7_mirror_plan()
        for mirror, (kept, added) in ((P3A7_ROLE, (["ControlDemoEc2", "ControlDemoRds"], "StartRuntimeWorkflows")),
                                      (P3A7_TOPIC, (["AllowBudgetNotifications", "AllowSchedulerAlarmNotifications"], "AllowRuntimeOrchestrationNotifications"))):
            change = self.drift(plan, mirror)
            fields = sorted(k for k in set(change["before"]) | set(change["after"]) if change["before"].get(k) != change["after"].get(k))
            self.assertEqual(fields, G.P3A7_DRIFT_RULES[mirror]["fields"])
            self.assertEqual([s["Sid"] for s in self.document(change, mirror, "before")["Statement"]], kept)
            self.assertEqual([s["Sid"] for s in self.document(change, mirror, "after")["Statement"]], kept + [added])
            self.assertEqual(self.document(change, mirror, "after"), json.loads(after(plan, P3A7_GRANT[mirror])["policy"]))
        self.assertEqual({a: r["policy_mirror"] for a, r in G.P3A7_DRIFT_RULES.items()}, P3A7_GRANT)

    def test_the_previous_value_is_exactly_the_grant_without_its_statement(self):
        for mirror in (P3A7_ROLE, P3A7_TOPIC):
            with self.subTest(mirror):
                self.reject(self.edit(mirror, "before", lambda d: d["Statement"].pop(0)), "PG4 mirror previous value")
                self.reject(self.edit(mirror, "before", lambda d: d["Statement"][0].update(Action="*")), "PG4 mirror previous value")
                self.reject(self.edit(mirror, "before", lambda d: d["Statement"][0].update(Effect="Deny")), "PG4 mirror previous value")
                self.reject(self.edit(mirror, "before", lambda d: d["Statement"].append({"Sid": "Legacy", "Effect": "Allow", "Action": "sns:Publish", "Resource": "*"})), "PG4 mirror previous value")
                self.reject(self.edit(mirror, "before", lambda d: d["Statement"].reverse()), "PG4 mirror previous value")
                self.reject(self.edit(mirror, "before", lambda d: d.update(Version="2008-10-17")), "PG4 mirror previous value")
                self.reject(self.edit(mirror, "before", lambda d: d.update(Statement=[])), "PG4 mirror previous value")
                # The statement P3-c0 added already there, another one missing.
                grant = json.loads(GRANTS["resources"][P3A7_GRANT[mirror]]["policy"])
                self.reject(self.edit(mirror, "before", lambda d, g=grant: d.update(Statement=g["Statement"][1:])), "PG4 mirror previous value")
                self.reject(lambda p, m=mirror: self.drift(p, m).update(before=copy.deepcopy(self.drift(p, m)["after"])), "PG4 empty drift")
                # The whole grant before, in another layout: the same document, so it differs from the State only in text.
                def whole(plan, m=mirror, g=grant):
                    change = self.drift(plan, m)
                    text = json.dumps(g, indent=1)
                    if m == P3A7_ROLE:
                        change["before"] = {**change["before"], "inline_policy": [{**change["before"]["inline_policy"][0], "policy": text}]}
                    else:
                        change["before"] = {**change["before"], "policy": text}
                self.reject(whole, "PG4 mirror previous value")

    def test_the_refreshed_value_is_exactly_the_stored_grant(self):
        wide = {"Sid": "Wide", "Effect": "Allow", "Action": "*", "Resource": "*"}
        for mirror in (P3A7_ROLE, P3A7_TOPIC):
            with self.subTest(mirror):
                self.reject(self.edit(mirror, "after", lambda d: d["Statement"].append(dict(wide))), "PG4 mirror refreshed value")
                self.reject(self.edit(mirror, "after", lambda d: d["Statement"][-1].update(Resource="*")), "PG4 mirror refreshed value")
                self.reject(self.edit(mirror, "after", lambda d: d["Statement"][-1].update(Sid="Other")), "PG4 mirror refreshed value")
                self.reject(self.edit(mirror, "after", lambda d: d["Statement"][0].update(Action="*")), "PG4 mirror refreshed value")
        def wider_rules(plan):
            arn = after(plan, "aws_cloudwatch_event_rule.origin_guard_signals")["arn"]
            self.edit(P3A7_TOPIC, "after", lambda d: d["Statement"][-1]["Condition"]["ArnEquals"]["aws:SourceArn"].append(arn))(plan)
        self.reject(wider_rules, "PG4 mirror refreshed value")
        def od_standby(plan):
            arn = after(plan, 'aws_sfn_state_machine.runtime["od_standby"]')["arn"]
            self.edit(P3A7_ROLE, "after", lambda d: d["Statement"][-1].update(Resource=d["Statement"][-1]["Resource"] + [arn]))(plan)
        self.reject(od_standby, "PG4 mirror refreshed value")

    def test_the_role_mirror_is_its_one_grant(self):
        def items(side, value):
            def mutate(plan):
                change = self.drift(plan, P3A7_ROLE)
                change[side] = {**change[side], "inline_policy": value(change[side]["inline_policy"])}
                if side == "after":
                    bind_refreshed(plan, P3A7_ROLE, change["after"])
            return mutate
        wide = json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]})
        self.reject(items("after", lambda v: v + [{"name": "runtime-start-stop", "policy": wide}]), "PG4 mirror inline binding")
        self.reject(items("before", lambda v: v + [{"name": "runtime-start-stop", "policy": wide}]), "PG4 mirror inline binding")
        self.reject(items("before", lambda v: []), "PG4 mirror inline binding")
        self.reject(items("before", lambda v: [{**v[0], "name": "other"}]), "PG4 mirror inline binding")
        self.reject(items("after", lambda v: [{**v[0], "name": "other"}]), "PG4 mirror inline binding")
        self.reject(lambda p: (items("before", lambda v: [{**v[0], "name": "other"}])(p), items("after", lambda v: [{**v[0], "name": "other"}])(p)), "PG4 mirror inline binding")
        self.reject(lambda p: (items("before", lambda v: [{**v[0], "extra": "x"}])(p), items("after", lambda v: [{**v[0], "extra": "y"}])(p)), "PG4 mirror inline binding")
        self.reject(lambda p: bind_refreshed(p, P3A7_GRANT[P3A7_ROLE], {**after(p, P3A7_GRANT[P3A7_ROLE]), "role": "ec-portfolio-demo-other"}), "PG4 mirror inline binding")
        self.reject(lambda p: bind_refreshed(p, P3A7_GRANT[P3A7_ROLE], {**after(p, P3A7_GRANT[P3A7_ROLE]), "name": "other"}), "PG4 mirror inline binding")

    def test_the_topic_mirror_is_its_grant(self):
        self.reject(lambda p: bind_refreshed(p, P3A7_GRANT[P3A7_TOPIC], {**after(p, P3A7_GRANT[P3A7_TOPIC]), "arn": after(p, P3A7_TOPIC)["arn"] + "-other"}), "PG4 mirror topic binding")
        def no_previous(plan):
            change = self.drift(plan, P3A7_TOPIC)
            change["before"] = {**change["before"], "policy": None}
        self.reject(no_previous, "PG4 mirror document shape")

    def test_only_the_mirror_field_and_only_the_two_mirrors(self):
        def also(mirror, field, previous, now):
            def mutate(plan):
                change = self.drift(plan, mirror)
                change["after"] = {**change["after"], field: now}
                change["before"] = {**change["before"], field: previous}
                bind_refreshed(plan, mirror, change["after"])
            return mutate
        self.reject(also(P3A7_ROLE, "description", "previous", "now"), "PG4 unexpected drift fields")
        self.reject(also(P3A7_ROLE, "assume_role_policy", "{}", '{"Statement":[]}'), "PG4 unexpected drift fields")
        self.reject(also(P3A7_TOPIC, "delivery_policy", "{}", '{"http":{}}'), "PG4 unexpected drift fields")
        def other(address, field):
            def mutate(plan):
                values = {field: "now", **after(plan, address)}
                bind_refreshed(plan, address, values)
                plan["resource_drift"].append({"address": address, "mode": "managed", "type": address.split(".")[0], "change": {"actions": ["update"], "before": {**values, field: "previous"}, "after": copy.deepcopy(values), "after_unknown": {}}})
            return mutate
        for address, field in (("aws_iam_role.ecs_spot", "inline_policy"), ("aws_iam_role.runtime_orchestrator", "inline_policy"), (P3A7_GRANT[P3A7_ROLE], "policy"), (P3A7_GRANT[P3A7_TOPIC], "policy"),
                               ("aws_sns_topic_policy.alerts", "arn"), ("aws_iam_role_policy.runtime_orchestrator", "policy")):
            self.reject(other(address, field), "PG4 unexpected drift")
        self.reject(other("aws_instance.demo", "instance_type"), "PG4 unexpected drift fields")
        def configured(plan):
            plan["configuration"]["root_module"]["resources"].append({"address": P3A7_ROLE, "mode": "managed", "provider_config_key": "aws", "expressions": {"inline_policy": [{"policy": {"references": ["data.aws_iam_policy_document.x.json"]}}]}})
        self.reject(configured, "PG4 configured mirror")
        self.reject(lambda p: self.drift(p, P3A7_ROLE).update(actions=["delete", "create"]), "PG4 drift action/unknown")
        self.reject(lambda p: self.drift(p, P3A7_TOPIC).update(after_unknown={"policy": True}), "PG4 drift action/unknown")
        def unbound(plan):
            for r in plan["prior_state"]["values"]["root_module"]["resources"]:
                if r["address"] == P3A7_TOPIC:
                    r["values"] = self.drift(plan, P3A7_TOPIC)["before"]
        self.reject(unbound, "PG4 drift refreshed no-op binding", direct=True)

    def test_the_rule_itself_binds_the_grant(self):
        """drift_check alone, so a guard the p3a7 checks before it would also catch is still exercised."""
        self.reject(lambda p: resource(p, P3A7_GRANT[P3A7_ROLE])["change"].update(actions=["update"]), "PG4 mirror separate-policy binding", direct=True)
        self.reject(lambda p: resource(p, P3A7_GRANT[P3A7_TOPIC])["change"].update(before={}), "PG4 mirror separate-policy binding", direct=True)
        def renamed(mirror, edit):
            """A stored grant that differs from the reviewed one, its mirror consistent with it."""
            def mutate(plan):
                grant = P3A7_GRANT[mirror]
                document = json.loads(after(plan, grant)["policy"])
                edit(document)
                bind_refreshed(plan, grant, {**after(plan, grant), "policy": json.dumps(document)})
                self.put(plan, mirror, "after", document)
                self.put(plan, mirror, "before", {**document, "Statement": document["Statement"][:-1]})
            return mutate
        for mirror in (P3A7_ROLE, P3A7_TOPIC):
            with self.subTest(mirror):
                self.reject(renamed(mirror, lambda d: d["Statement"][-1].update(Sid="Other")), "PG4 mirror previous value", direct=True)
                self.reject(renamed(mirror, lambda d: d["Statement"][0].update(Sid="Other")), "PG4 mirror previous value", direct=True)
                self.reject(renamed(mirror, lambda d: d["Statement"].append(dict(d["Statement"][-1], Sid="Again"))), "PG4 mirror previous value", direct=True)
                self.reject(renamed(mirror, lambda d: d.update(Extra=True)), "PG4 mirror previous value", direct=True)

    def test_other_modes_do_not_accept_the_mirrors(self):
        for name, factory, validate in (("p3c0", p3c0_plan, lambda p: G.validate_p3c0(p, RENDERED, GRANTS)), ("p3a6", p3a6_plan, lambda p: G.validate_p3a6(p, RENDERED))):
            with self.subTest(name):
                plan = p3a7_mirrors(factory())
                with self.assertRaises(G.Rejected) as caught:
                    validate(plan)
                self.assertEqual(str(caught.exception), "PG4 unexpected drift")
        with self.assertRaises(G.Rejected) as caught:
            G.drift_check(p3a7_mirror_plan(), {})
        self.assertEqual(str(caught.exception), "PG4 unexpected drift")
        with self.assertRaises(G.Rejected) as caught:
            G.drift_check(p3a7_mirror_plan(), G.P3A3_DRIFT_RULES)
        self.assertEqual(str(caught.exception), "PG4 unexpected drift")

    def test_entry_point(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3a7_mirror_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3a7", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 0, err)
            self.assertEqual((json.loads(out)["mode"], json.loads(out)["changes"]), ("p3a7", 1))
            for other, refusal in (("p3c0", "REJECT P3C0 exact updates"), ("p3a6", "REJECT P3A6 exact updates")):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA)
                self.assertEqual(code, 1); self.assertIn(refusal, err)


def suite():
    return unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(FixtureTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(RevisionTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(ProviderConfigTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3a2Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3a2FirstRefreshTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3a3Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3a4Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3a5Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3a6Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3c0Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3a7Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3a7MirrorTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3a8Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3cTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3rTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3c1Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3c2Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3c3Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(SpotMixedTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3c4Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3c5Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(SpotBundleTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3c6Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3c7Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3c9Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(P3c8Tests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(SpotAlertsTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(CutoverDriftTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(DatabasePatchTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(RolePoliciesTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(RolePolicyCopyTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(CognitoTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(ApiReleaseTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(ApiConvergedTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(ApiRollbackTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(ApiSettleTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(ApiEntryTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(RuntimePostureTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(EntryTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(ReleaseWorkflowTests),
                               unittest.defaultTestLoader.loadTestsFromTestCase(AdoptedStateTests)])


def p3a8_source(edit):
    """A render of a changed day_close source: the plan is made to match it, so only the gate's own content checks can refuse."""
    source = copy.deepcopy(RENDERED)
    definition = json.loads(source["resources"][ORIGINAL.P3A8_MACHINE]["definition"])
    edit(definition)
    source["resources"][ORIGINAL.P3A8_MACHINE]["definition"] = json.dumps(definition)
    return source


def p3a8_stored(definition, edit=None):
    """What P3-a7 left in day_close: the given definition with the previous holder read, then any further edit."""
    document = json.loads(definition)
    read = document["States"].get(ORIGINAL.P3A8_READ)
    if isinstance(read, dict) and isinstance(read.get("Assign"), dict):
        read["Assign"]["actualHolder"] = ORIGINAL.P3A8_HOLDER_BEFORE
    if edit:
        edit(document)
    return json.dumps(document)


def p3a8_plan(rendered=None, stored=None):
    """P3-a8 on the converged P3-a7 state: day_open holds its P3-a7 definition (the reviewed source), both grants their
    statement, all no-op; day_close alone updates, from the reviewed one with the previous holder read to the reviewed one."""
    plan = p3c0_plan()
    for address in ORIGINAL.P3C0_POLICIES:
        bind_refreshed(plan, address, resource(plan, address)["change"]["after"])
        resource(plan, address)["change"].update(actions=["no-op"], after_unknown={})
    address = ORIGINAL.P3A8_MACHINE
    definition = (rendered or RENDERED)["resources"][address]["definition"]
    values = {**after(plan, address), "definition": p3a8_stored(definition, stored)}
    bind_refreshed(plan, address, values)
    resource(plan, address)["change"].update(actions=["update"], after={**values, "definition": definition}, after_unknown={"tags_all": {}})
    p3a3_sync(plan)
    return plan


class P3a8Tests(unittest.TestCase):
    """validate_p3a8 on the exact 0 / 1 / 0 plan over the converged P3-a7 state (REHEARSAL-20261122 day-close ReadPark)."""
    CLOSE = 'aws_sfn_state_machine.runtime["day_close"]'
    OPEN = 'aws_sfn_state_machine.runtime["day_open"]'
    GUARD = 'aws_sfn_state_machine.runtime["origin_guard"]'

    def reject(self, mutate, prefix, rendered=None, stored=None, sync=True, plan_factory=None):
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        plan = plan_factory() if plan_factory else p3a8_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        with self.assertRaises(G.Rejected) as caught:
            G.validate_p3a8(plan, rendered or RENDERED, GRANTS)
        self.assertTrue(str(caught.exception).startswith(prefix), str(caught.exception))

    def change(self, plan, address):
        return resource(plan, address)["change"]

    @staticmethod
    def states(definition):
        return definition["States"]

    def test_exact_plan_passes(self):
        result = G.validate_p3a8(p3a8_plan(), RENDERED, GRANTS)
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3a8", 0, 1, 0))

    def test_the_real_source_is_the_reviewed_read(self):
        self.assertEqual(self.CLOSE, G.P3A8_MACHINE)
        definition = json.loads(RENDERED["resources"][self.CLOSE]["definition"])
        self.assertEqual(G.p3a8_park(definition, "after"), G.P3A8_HOLDER_AFTER)
        self.assertEqual(G.p3a8_park(json.loads(p3a8_stored(RENDERED["resources"][self.CLOSE]["definition"])), "before"), G.P3A8_HOLDER_BEFORE)
        # The same field read, '' only when it is absent; the poll bound and the On-Demand-only way on unchanged.
        self.assertEqual(G.P3A8_HOLDER_AFTER, "{% $exists($states.result.Addresses[0].InstanceId) ? $states.result.Addresses[0].InstanceId : '' %}")
        self.assertEqual(G.P3A8_HOLDER_BEFORE, "{% $states.result.Addresses[0].InstanceId %}")
        self.assertEqual(G.P3A8_POLL, "{% $attempts<8 %}")
        self.assertIsNotNone(G.P3A8_ON.fullmatch(self.states(definition)["ParkChoice"]["Choices"][0]["Condition"]))
        for address in G.P3C0_MACHINES:
            if address != self.CLOSE:
                self.assertNotIn(G.P3A8_READ, json.loads(RENDERED["resources"][address]["definition"])["States"], address)

    def test_every_mode_stays_exact(self):
        for plan_factory in (p3c0_plan, p3a7_plan):
            self.reject(lambda p: None, "P3A8 exact updates", plan_factory=plan_factory)
        for validate, refusal in ((lambda p: G.validate_p3a7(p, RENDERED, GRANTS), "P3A7 exact updates"), (lambda p: G.validate_p3c0(p, RENDERED, GRANTS), "P3C0 exact updates"),
                                  (lambda p: G.validate_p3a6(p, RENDERED), "P3A6 exact updates")):
            with self.assertRaises(G.Rejected) as caught:
                validate(p3a8_plan())
            self.assertEqual(str(caught.exception), refusal)

    def test_anything_else_changing_rejects(self):
        for other in (self.OPEN, self.GUARD, 'aws_sfn_state_machine.runtime["od_standby"]', 'aws_sfn_state_machine.runtime["ready_check"]', "aws_ssm_document.od_readiness",
                      "aws_iam_role_policy.runtime_orchestrator", "aws_iam_role_policy.runtime_eip_writer", "aws_iam_role_policy.scheduler_runtime_control", "aws_sns_topic_policy.alerts",
                      'aws_scheduler_schedule.runtime_orchestration["day_close"]', 'aws_scheduler_schedule.runtime["rds_stop"]', "aws_instance.demo"):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3A8 exact updates")
        def create(plan):
            plan["resource_changes"].append({"address": "aws_sfn_state_machine.extra", "mode": "managed", "type": "aws_sfn_state_machine", "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}})
        self.reject(create, "P3A8 exact updates")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(actions=["delete"], after=None), "P3A8 exact updates")
        self.reject(lambda p: self.change(p, self.CLOSE).update(actions=["no-op"]), "P3A8 exact updates")
        self.reject(lambda p: self.change(p, self.GUARD)["after"].update(definition="{}"), "P3A8 existing changed")
        self.reject(lambda p: self.change(p, self.GUARD).update(after_unknown={"definition": True}), "P3A8 existing unknown/moved")

    def test_root_and_existing_resources(self):
        def remove_prior(p, address):
            p["prior_state"]["values"]["root_module"]["resources"] = [r for r in p["prior_state"]["values"]["root_module"]["resources"] if r["address"] != address]
        self.reject(lambda p: remove_prior(p, "aws_instance.demo"), "P3A8 wrong/incomplete root")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}), "P3A8 all prior resources represented")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3A8 all prior resources represented")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3A8 existing unknown/moved")
        def returned(p):
            values = {"name": "origin-eip-promotion"}
            p["prior_state"]["values"]["root_module"]["resources"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "values": values})
            p["resource_changes"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "change": {"actions": ["no-op"], "before": values, "after": values, "after_unknown": {}}})
        self.reject(returned, "P3A8 promotion policy returned")

    def test_state_p3a7_left_is_required(self):
        for address in G.P3A3_DOCUMENTS:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "latest_version": "1"}), "P3A8 document version " + address)
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "content": "OTHER"}), "P3A8 document reviewed content " + address)
        # day_open must hold the P3-a7 wait: the previous one (before P3-a7) is refused.
        self.reject(lambda p: bind_refreshed(p, self.OPEN, {**after(p, self.OPEN), "definition": p3a7_stored(RENDERED["resources"][self.OPEN]["definition"])}), "P3A8 machine definition " + self.OPEN)
        for address in G.P3C0_MACHINES:
            if address != self.CLOSE:
                definition = json.loads(RENDERED["resources"][address]["definition"])
                definition["Comment"] = "another revision"
                self.reject(lambda p, a=address, d=json.dumps(definition): bind_refreshed(p, a, {**after(p, a), "definition": d}), "P3A8 machine definition " + address)
        for address in G.P3C0_POLICIES:
            def narrower(plan, a=address):
                document = json.loads(after(plan, a)["policy"])
                document["Statement"] = document["Statement"][:-1]
                bind_refreshed(plan, a, {**after(plan, a), "policy": json.dumps(document)})
            self.reject(narrower, "P3A8 reviewed policy " + address)
        for address in G.P3C0_NEW_INERT:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "ENABLED"}), "P3A8 schedule/rule not DISABLED " + address)
        for address in G.P3C0_LEGACY:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3A8 legacy schedule " + address)
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "schedule_expression_timezone": "UTC"}), "P3A8 legacy schedule " + address)

    def test_machine_update_shape(self):
        self.reject(lambda p: self.change(p, self.CLOSE).update(actions=["delete", "create"]), "P3A3 update action")
        self.reject(lambda p: self.change(p, self.CLOSE)["after_unknown"].update(definition=True), "P3A3 update unknown")
        self.reject(lambda p: self.change(p, self.CLOSE)["after"].update(publish=True), "P3A8 machine changed fields")
        self.reject(lambda p: self.change(p, self.CLOSE)["after"].update(role_arn="arn:aws:iam::000000000000:role/other"), "P3A8 machine changed fields")
        def already_applied(plan):
            change = self.change(plan, self.CLOSE)
            bind_refreshed(plan, self.CLOSE, change["after"])
            change.update(actions=["update"])
        self.reject(already_applied, "P3A8 machine changed fields")
        self.reject(lambda p: self.change(p, self.CLOSE)["after"].update(definition=json.dumps({"States": {}})), "P3A8 machine reviewed definition")
        def unreviewed(plan):
            definition = json.loads(self.change(plan, self.CLOSE)["after"]["definition"])
            definition["States"]["WaitPark"]["Seconds"] = 5
            self.change(plan, self.CLOSE)["after"]["definition"] = json.dumps(definition)
        self.reject(unreviewed, "P3A8 machine reviewed definition")

    def test_the_stored_definition_is_the_previous_reviewed_one(self):
        def already_guarded(document):
            self.states(document)["ReadPark"]["Assign"]["actualHolder"] = G.P3A8_HOLDER_AFTER
        # Stored already with the new read: not the previous reviewed definition.
        self.reject(lambda p: None, "P3A8 holder read before", stored=already_guarded)
        def other_read(document):
            self.states(document)["ReadPark"]["Assign"]["actualHolder"] = "{% $states.result.Addresses[0].PublicIp %}"
        self.reject(lambda p: None, "P3A8 holder read before", stored=other_read)
        def other_timeout(document):
            document["TimeoutSeconds"] = document["TimeoutSeconds"] + 1
        self.reject(lambda p: None, "P3A8 definition changes beyond the holder read", stored=other_timeout)
        def other_stop(document):
            self.states(document).pop("StopRds")
        self.reject(lambda p: None, "P3A8 definition changes beyond the holder read", stored=other_stop)
        def other_wait(document):
            self.states(document)["WaitPark"]["Seconds"] = 30
        self.reject(lambda p: None, "P3A8 park wait before", stored=other_wait)

    def test_the_new_read_is_the_reviewed_one(self):
        od = "i-01aab176822e4e38c"
        for holder in ("{% $exists($states.result.Addresses[0].InstanceId) ? $states.result.Addresses[0].InstanceId : '" + od + "' %}",
                       "{% $states.result.Addresses[0].InstanceId ? $states.result.Addresses[0].InstanceId : '' %}", "{% '' %}"):
            self.reject(lambda p: None, "P3A8 holder read after", rendered=p3a8_source(lambda d, h=holder: self.states(d)["ReadPark"]["Assign"].update(actualHolder=h)))
        # A render that keeps the previous read is no update at all.
        self.reject(lambda p: None, "P3A8 machine changed fields", rendered=p3a8_source(lambda d: self.states(d)["ReadPark"]["Assign"].update(actualHolder=G.P3A8_HOLDER_BEFORE)))
        shapes = {
            "park wait": ("P3A8 park wait", lambda d: self.states(d)["WaitPark"].update(Seconds=1)),
            "no wait": ("P3A8 park wait", lambda d: self.states(d).pop("WaitPark")),
            "read without catch": ("P3A8 park read shape", lambda d: self.states(d)["ReadPark"].pop("Catch")),
            "read skips the choice": ("P3A8 park read shape", lambda d: self.states(d)["ReadPark"].update(Next="ReacquireClose")),
            "read caught to Released": ("P3A8 park read shape", lambda d: self.states(d)["ReadPark"].update(Catch=[{"ErrorEquals": ["States.ALL"], "Next": "ReacquireClose"}])),
            "read another field": ("P3A8 park read shape", lambda d: self.states(d)["ReadPark"]["Assign"].update(extra="{% 1 %}")),
            "attempts not counted": ("P3A8 park read shape", lambda d: self.states(d)["ReadPark"]["Assign"].update(attempts="{% $attempts %}")),
            "read another API": ("P3A8 park read shape", lambda d: self.states(d)["ReadPark"].update(Resource="arn:aws:states:::aws-sdk:ec2:describeInstances")),
            "more reads": ("P3A8 park choice", lambda d: self.states(d)["ParkChoice"]["Choices"][1].update(Condition="{% $attempts<20 %}")),
            "any holder goes on": ("P3A8 park choice", lambda d: self.states(d)["ParkChoice"]["Choices"][0].update(Condition="{% $actualHolder!='' %}")),
            "fails open": ("P3A8 park choice", lambda d: self.states(d)["ParkChoice"].update(Default="ReacquireClose")),
            "branches swapped": ("P3A8 park choice", lambda d: self.states(d)["ParkChoice"]["Choices"].reverse()),
            "a third branch": ("P3A8 park choice", lambda d: self.states(d)["ParkChoice"]["Choices"].append({"Condition": "{% $actualHolder='' %}", "Next": "ReacquireClose"})),
            "another key in a branch": ("P3A8 park choice", lambda d: self.states(d)["ParkChoice"]["Choices"][1].update(Assign={"attempts": 0})),
            "not a choice": ("P3A8 park choice", lambda d: self.states(d)["ParkChoice"].update(Type="Pass")),
        }
        for label, (prefix, edit) in shapes.items():
            with self.subTest(label):
                self.reject(lambda p: None, prefix, rendered=p3a8_source(edit))

    def test_planned_values_outputs_and_drift(self):
        def remove_planned(p):
            p3a3_sync(p)
            p["planned_values"]["root_module"]["resources"] = [r for r in p["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(remove_planned, "P3A8 planned resource coverage", sync=False)
        def inconsistent(p):
            p3a3_sync(p)
            planned = next(r for r in p["planned_values"]["root_module"]["resources"] if r["address"] == self.CLOSE)
            planned["values"] = {**planned["values"], "definition": "{}"}
        self.reject(inconsistent, "P3A8 planned value inconsistency", sync=False)
        self.reject(lambda p: p["output_changes"]["ecs_spot_launch_template_version"].update(actions=["update"]), "P3A8 output changed")
        def snapshot(p):
            p3a3_sync(p)
            p["planned_values"]["outputs"]["ecs_spot_launch_template_version"] = {"value": 6}
        self.reject(snapshot, "P3A8 output snapshot changed", sync=False)
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        def machine_drift(plan):
            values = self.change(plan, self.GUARD)["before"]
            plan["resource_drift"] = [{"address": self.GUARD, "mode": "managed", "type": "aws_sfn_state_machine", "change": {"actions": ["update"], "before": {**values, "definition": "{}"}, "after": values, "after_unknown": {}}}]
        self.reject(machine_drift, "PG4 unexpected drift")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3a8_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3a8", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 0, err)
            self.assertEqual((json.loads(out)["mode"], json.loads(out)["changes"]), ("p3a8", 1))
            for other, refusal in (("p3a7", "REJECT P3A7 exact updates"), ("p3c0", "REJECT P3C0 exact updates")):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA)
                self.assertEqual(code, 1); self.assertIn(refusal, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3a7_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3a8", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1); self.assertIn("REJECT P3A8 exact updates", err)


# P3-c and its rollback P3-r. The fixture constants are written out here, not read from the gate, so a gate
# that misreads the day-open interlock or the source cannot agree with them by construction.
OPEN = 'aws_sfn_state_machine.runtime["day_open"]'
GUARD = 'aws_sfn_state_machine.runtime["origin_guard"]'
BACKSTOP = "aws_autoscaling_schedule.ecs_spot_backstop"
GROUP = "aws_autoscaling_group.ecs_spot"
LEGACY_TODAY = {'aws_scheduler_schedule.runtime["rds_start"]': ("ENABLED", "cron(50 9 ? * MON-FRI *)"),
                'aws_scheduler_schedule.runtime["ec2_start"]': ("ENABLED", "cron(0 10 ? * MON-FRI *)"),
                'aws_scheduler_schedule.runtime["ec2_stop"]': ("ENABLED", "cron(0 17 ? * MON-FRI *)"),
                'aws_scheduler_schedule.runtime["rds_stop"]': ("ENABLED", "cron(10 17 ? * MON-FRI *)")}
LEGACY_CUTOVER = {'aws_scheduler_schedule.runtime["rds_start"]': ("DISABLED", "cron(50 9 ? * MON-FRI *)"),
                  'aws_scheduler_schedule.runtime["ec2_start"]': ("DISABLED", "cron(0 10 ? * MON-FRI *)"),
                  'aws_scheduler_schedule.runtime["ec2_stop"]': ("ENABLED", "cron(15 0-6,22-23 * * ? *)"),
                  'aws_scheduler_schedule.runtime["rds_stop"]': ("ENABLED", "cron(30 22 ? * MON-FRI *)")}
BACKSTOP_SOURCE = {"scheduled_action_name": "ec-portfolio-demo-ecs-spot-backstop", "autoscaling_group_name": "ec-portfolio-demo-ecs-spot",
                   "recurrence": "15 0-6,22-23 * * *", "time_zone": "Asia/Tokyo", "min_size": 0, "max_size": 2, "desired_capacity": 0}
# 2026-10-21T00:00:01Z is 09:00:01 in Tokyo: the last backstop ran at 06:15, the next runs at 22:15.
BACKSTOP_LAST, BACKSTOP_NEXT = "2026-10-20T21:15:00Z", "2026-10-21T13:15:00Z"
# Today's source, and the one every mode before spot-alerts was planned from: without the change of #184.
SOURCE_ADOPTED = None
RELEASE_SOURCE = None
SOURCE_LIVE = None
RENDERED_LIVE = None
CUTOVER = None
ROLLBACK = None


def inert(rendered):
    """The P3-c0 source. Since P3-c the reviewed source switches the new schedules and rules on; every mode
    before the cutover is judged against the source it was planned from, where they are DISABLED."""
    result = copy.deepcopy(rendered)
    for address, values in result["resources"].items():
        if address.split(".")[0] in ORIGINAL.INERT_TYPES:
            values["state"] = "DISABLED"
    return result


def rollback_source(cutover):
    """The P3-r source: the legacy four as they run before the cutover, and no backstop."""
    result = copy.deepcopy(cutover)
    result["resources"].pop(BACKSTOP, None)
    result["expressions"].pop(BACKSTOP, None)
    for address, (state, expression) in LEGACY_TODAY.items():
        result["resources"][address].update(state=state, schedule_expression=expression)
    result["expressions"]["aws_scheduler_schedule.runtime"]["state"] = {"refs": []}  # one literal state again
    return result


def reverted_source(directory):
    """A copy of the real Demo root as P3-r makes it, by exact text edits of today's source: the legacy
    schedules as before the cutover, the new schedules and rules DISABLED, no backstop, no ignore_changes."""
    demo = Path(directory) / "demo"
    demo.mkdir()
    for path in ORIGINAL.exporter.DEMO.glob("*.tf"):
        shutil.copy2(path, demo / path.name)
    for asset in ("state-machines", "ssm-documents"):
        shutil.copytree(ORIGINAL.exporter.DEMO / asset, demo / asset)
    def edit(name, *replacements):
        text = (demo / name).read_text()
        for pattern, replacement, count in replacements:
            text, done = re.subn(pattern, replacement, text)
            if done != count:
                raise AssertionError("reverted source: %s matched %d times in %s" % (pattern, done, name))
        (demo / name).write_text(text)
    edit("scheduler.tf", (r'\n      state               = "(ENABLED|DISABLED)"[^\n]*', "", 4),
         (r"state                        = each\.value\.state", 'state                        = "ENABLED"', 1),
         (re.escape('"cron(15 0-6,22-23 * * ? *)"'), '"cron(0 17 ? * MON-FRI *)"', 1),
         (re.escape('"cron(30 22 ? * MON-FRI *)"'), '"cron(10 17 ? * MON-FRI *)"', 1))
    edit("runtime_orchestration.tf", (r'\n(  state +)= "ENABLED"', r'\n\1= "DISABLED"', 4))
    edit("compute_spot.tf", (r"\n  lifecycle \{\n    ignore_changes = \[desired_capacity\]\n  \}\n", "\n", 1),
         (r'(?s)\nresource "aws_autoscaling_schedule" "ecs_spot_backstop" \{.*?\n\}\n', "\n", 1))
    return demo


def noop(plan, address):
    change = resource(plan, address)["change"]
    change.update(actions=["no-op"], after=copy.deepcopy(change["before"]), after_unknown={})


def prior_entry(plan, address):
    return next(r for r in plan["prior_state"]["values"]["root_module"]["resources"] if r["address"] == address)


def p3c_plan():
    """P3-c on the converged state after P3-c0: the grants are in place, the legacy four move to the production
    interlock values, the four schedules and three rules are switched on, and the backstop is created."""
    plan = p3c0_plan()
    account = "000000000000"
    for address in ORIGINAL.P3C0_POLICIES:
        bind_refreshed(plan, address, after(plan, address))
        resource(plan, address)["change"].update(actions=["no-op"], after_unknown={})
    for address, (state, expression) in LEGACY_TODAY.items():
        name = CUTOVER["resources"][address]["name"]
        stored = {**copy.deepcopy(CUTOVER["resources"][address]), "state": state, "schedule_expression": expression,
                  "arn": "arn:aws:scheduler:ap-northeast-1:" + account + ":schedule/ec-portfolio-demo-runtime/" + name, "id": "ec-portfolio-demo-runtime/" + name,
                  "description": "", "kms_key_arn": "", "start_date": "", "end_date": "", "action_after_completion": "NONE", "name_prefix": ""}
        bind_refreshed(plan, address, stored)
        moved_state, moved_expression = LEGACY_CUTOVER[address]
        resource(plan, address)["change"].update(actions=["update"], after={**copy.deepcopy(stored), "state": moved_state, "schedule_expression": moved_expression}, after_unknown={})
    for address in ORIGINAL.P3C_NEW:
        resource(plan, address)["change"].update(actions=["update"], after={**copy.deepcopy(after(plan, address)), "state": "ENABLED"}, after_unknown={})
    for base in ORIGINAL.P3C_ORDERED:
        configuration(plan, base)["depends_on"] = ["aws_scheduler_schedule.runtime"]
    bind_refreshed(plan, GROUP, {**after(plan, GROUP), "name": "ec-portfolio-demo-ecs-spot", "min_size": 0, "desired_capacity": 0, "max_size": 2})
    values = copy.deepcopy(CUTOVER["resources"][BACKSTOP])
    values["region"] = "ap-northeast-1"
    plan["resource_changes"].append({"address": BACKSTOP, "mode": "managed", "type": "aws_autoscaling_schedule", "change": {
        "actions": ["create"], "before": None, "after": values, "after_unknown": {"arn": True, "id": True, "start_time": True, "end_time": True}}})
    plan["configuration"]["root_module"]["resources"].append({"address": BACKSTOP, "mode": "managed", "provider_config_key": "aws",
                                                              "expressions": cfg(CUTOVER["expressions"][BACKSTOP], values)})
    p3a3_sync(plan)
    return plan


def p3c_converged():
    """A plan on the state P3-c leaves: every value applied, the backstop created at its next start, all no-op."""
    plan = p3c_plan()
    plan["resource_drift"] = []
    for address in ORIGINAL.P3C_UPDATES:
        bind_refreshed(plan, address, after(plan, address))
        resource(plan, address)["change"].update(actions=["no-op"], after_unknown={})
    stored = {**copy.deepcopy(after(plan, BACKSTOP)), "arn": "arn:aws:autoscaling:ap-northeast-1:000000000000:scheduledUpdateGroupAction:MOCK",
              "id": "ec-portfolio-demo-ecs-spot-backstop", "start_time": BACKSTOP_NEXT, "end_time": None}
    plan["prior_state"]["values"]["root_module"]["resources"].append({"address": BACKSTOP, "mode": "managed", "type": "aws_autoscaling_schedule", "values": copy.deepcopy(stored)})
    resource(plan, BACKSTOP)["change"].update(actions=["no-op"], before=copy.deepcopy(stored), after=copy.deepcopy(stored), after_unknown={})
    p3a3_sync(plan)
    return plan


def backstop_drift(plan, last=BACKSTOP_LAST):
    """The hourly observation: AWS moved start_time from the last run to the next one."""
    values = prior_entry(plan, BACKSTOP)["values"]
    return {"address": BACKSTOP, "mode": "managed", "type": "aws_autoscaling_schedule",
            "change": {"actions": ["update"], "before": {**copy.deepcopy(values), "start_time": last}, "after": copy.deepcopy(values), "after_unknown": {}}}


def p3r_sync(plan):
    """Planned values hold no deleted resource (p3a2_sync already leaves them out)."""
    p3a3_sync(plan)


def p3r_plan():
    """P3-r on the converged P3-c state: the same eleven updates back, and the backstop destroyed."""
    plan = p3c_converged()
    for address, (state, expression) in LEGACY_TODAY.items():
        resource(plan, address)["change"].update(actions=["update"], after={**copy.deepcopy(after(plan, address)), "state": state, "schedule_expression": expression})
    for address in ORIGINAL.P3C_NEW:
        resource(plan, address)["change"].update(actions=["update"], after={**copy.deepcopy(after(plan, address)), "state": "DISABLED"})
    entry = resource(plan, BACKSTOP)
    entry["change"].update(actions=["delete"], after=None, after_unknown={})
    entry["action_reason"] = "delete_because_no_resource_config"
    plan["configuration"]["root_module"]["resources"] = [r for r in plan["configuration"]["root_module"]["resources"] if r["address"] != BACKSTOP]
    p3r_sync(plan)
    return plan


def edited_source(source, address, **values):
    result = copy.deepcopy(source)
    result["resources"][address].update(values)
    return result


def with_definition(rendered, address, definition):
    result = copy.deepcopy(rendered)
    result["resources"][address]["definition"] = definition
    return result


def bind_definition(plan, address, definition):
    bind_refreshed(plan, address, {**after(plan, address), "definition": definition})


def arming_item(plan, actions=("no-op",)):
    values = {"table_name": "ec-portfolio-demo-runtime-control", "hash_key": "pk", "item": '{"pk":{"S":"mode"},"scope":{"S":"production"}}'}
    plan["resource_changes"].append({"address": "aws_dynamodb_table_item.mode", "mode": "managed", "type": "aws_dynamodb_table_item",
                                     "change": {"actions": list(actions), "before": values if actions == ("no-op",) else None, "after": values, "after_unknown": {}}})
    if actions == ("no-op",):
        plan["prior_state"]["values"]["root_module"]["resources"].append({"address": "aws_dynamodb_table_item.mode", "mode": "managed", "type": "aws_dynamodb_table_item", "values": values})


class CutoverCase(unittest.TestCase):
    def judge(self, call, prefix):
        """Only a gate rejection with the expected code counts. Any other exception means a mutant let the
        input reach a later parser, which is a failure here, not a kill by accident."""
        global FIXTURE_CHECKS
        FIXTURE_CHECKS += 1
        try:
            call()
        except G.Rejected as error:
            self.assertTrue(str(error).startswith(prefix), str(error))
        except Exception as error:  # noqa: BLE001 - see the docstring
            self.fail("not a gate rejection: %r" % (error,))
        else:
            self.fail("invalid offline fixture accepted")

    def change(self, plan, address):
        return resource(plan, address)["change"]


class P3cTests(CutoverCase):
    """validate_p3c on the exact 1 / 11 / 0 plan over the converged state after P3-c0."""

    def reject(self, mutate, prefix, rendered=None, cutover=None, ignores=None, sync=True):
        plan = p3c_plan()
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c(plan, rendered or RENDERED_LIVE, GRANTS, cutover or CUTOVER, ignores), prefix)

    def test_exact_plan_passes(self):
        plan = p3c_plan()
        self.assertEqual(after(plan, BACKSTOP)["region"], "ap-northeast-1")
        result = G.validate_p3c(plan, RENDERED_LIVE, GRANTS, CUTOVER)
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3c", 1, 11, 0))
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["create"]), actions.count(["update"]), sum(a not in (["create"], ["update"], ["no-op"]) for a in actions)), (1, 11, 0))

    def test_real_source_is_the_reviewed_cutover(self):
        self.assertEqual(G.legacy_interlock(RENDERED_LIVE["resources"][OPEN]["definition"]), {"production": LEGACY_CUTOVER, "rehearsal": LEGACY_TODAY})
        for address, (state, expression) in LEGACY_CUTOVER.items():
            values = CUTOVER["resources"][address]
            self.assertEqual((values["state"], values["schedule_expression"], values["schedule_expression_timezone"], values["flexible_time_window"]),
                             (state, expression, "Asia/Tokyo", [{"mode": "OFF"}]))
        self.assertEqual(CUTOVER["resources"][BACKSTOP], BACKSTOP_SOURCE)
        self.assertEqual(G.group_ignores(), ["[desired_capacity]"])
        self.assertEqual(inert(RENDERED_LIVE), RENDERED)
        self.assertEqual(sorted(a for a, v in RENDERED_LIVE["resources"].items() if v.get("state") == "ENABLED"), sorted(ORIGINAL.P3C_NEW))
        self.assertEqual([a for a in ORIGINAL.P3C0_MACHINES if G.eip_writer(RENDERED_LIVE["resources"][a]["definition"])], [GUARD])
        schedules_only = ORIGINAL.exporter.export_cutover(ORIGINAL.exporter.fixture_context(), backstop=False)
        self.assertEqual(schedules_only, {"resources": {a: v for a, v in CUTOVER["resources"].items() if a != BACKSTOP},
                                          "expressions": {a: v for a, v in CUTOVER["expressions"].items() if a != BACKSTOP}})

    def test_interlock_must_be_readable(self):
        definition = RENDERED_LIVE["resources"][OPEN]["definition"]
        self.judge(lambda: G.legacy_interlock(definition.replace("$legacyEc2Stop.ScheduleExpression", "$legacyEc2Stop.Expression")), "P3C legacy interlock unreadable")
        self.judge(lambda: G.legacy_interlock("{}"), "P3C legacy interlock unreadable")

    def test_partial_cutover_rejected(self):
        def legacy_only(plan):
            for address in ORIGINAL.P3C_NEW:
                noop(plan, address)
        def new_only(plan):
            for address in LEGACY_TODAY:
                noop(plan, address)
        self.reject(legacy_only, "P3C exact changes")
        self.reject(new_only, "P3C exact changes")
        for address in sorted(ORIGINAL.P3C_UPDATES):
            self.reject(lambda plan, a=address: noop(plan, a), "P3C exact changes")
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["configuration"]["root_module"]["resources"].remove(configuration(plan, BACKSTOP))
        self.reject(no_backstop, "P3C exact changes")
        def group_written(plan):
            self.change(plan, GROUP).update(actions=["update"], after={**after(plan, GROUP), "desired_capacity": 1})
        self.reject(group_written, "P3C exact changes")
        def grants_again(plan):
            self.change(plan, "aws_sns_topic_policy.alerts").update(actions=["update"])
        self.reject(grants_again, "P3C exact changes")

    def test_exact_actions(self):
        self.reject(lambda plan: self.change(plan, BACKSTOP).update(actions=["create", "delete"]), "P3C exact actions")
        for address in ('aws_scheduler_schedule.runtime["ec2_start"]', 'aws_scheduler_schedule.runtime_orchestration["day_open"]'):
            self.reject(lambda plan, a=address: self.change(plan, a).update(actions=["delete", "create"]), "P3C exact actions")
        def exists(plan):
            plan["prior_state"]["values"]["root_module"]["resources"].append({"address": BACKSTOP, "mode": "managed", "type": "aws_autoscaling_schedule", "values": BACKSTOP_SOURCE})
        self.reject(exists, "P3C all prior resources represented")

    def test_legacy_moves_exactly_to_the_production_interlock(self):
        start, stop, rds_stop = ('aws_scheduler_schedule.runtime["ec2_start"]', 'aws_scheduler_schedule.runtime["ec2_stop"]', 'aws_scheduler_schedule.runtime["rds_stop"]')
        # A source that disagrees with day-open, applied consistently: only the interlock binding can refuse it.
        for address, values in ((start, {"state": "ENABLED"}), (stop, {"schedule_expression": "cron(0 22 * * ? *)"}), (rds_stop, {"schedule_expression": "cron(10 17 ? * MON-FRI *)"})):
            self.reject(lambda plan, a=address, v=values: self.change(plan, a)["after"].update(v), "P3C legacy after " + address, cutover=edited_source(CUTOVER, address, **values))
        def not_today(plan):
            bind_refreshed(plan, stop, {**self.change(plan, stop)["before"], "schedule_expression": "cron(5 17 ? * MON-FRI *)"})
            self.change(plan, stop).update(actions=["update"], after={**self.change(plan, stop)["before"], "schedule_expression": LEGACY_CUTOVER[stop][1]})
        self.reject(not_today, "P3C legacy before " + stop)
        target = [{**CUTOVER["resources"][stop]["target"][0], "input": '{"InstanceIds":["i-00000000000000009"]}'}]
        self.reject(lambda plan: self.change(plan, stop)["after"].update(target=copy.deepcopy(target)), "P3C legacy changed fields", cutover=edited_source(CUTOVER, stop, target=target))
        self.reject(lambda plan: self.change(plan, stop)["after"].update(schedule_expression_timezone="UTC"), "P3C legacy changed fields",
                    cutover=edited_source(CUTOVER, stop, schedule_expression_timezone="UTC"))
        self.reject(lambda plan: None, "PG5 reviewed", cutover=edited_source(CUTOVER, stop, target=target))
        self.reject(lambda plan: self.change(plan, stop).update(after_unknown={"state": True}), "P3A3 update unknown")
        self.reject(lambda plan: self.change(plan, stop)["before"].update(state="DISABLED"), "P3A3 update not bound")

    def test_no_second_start_owner(self):
        # day-open itself would accept a legacy start left on: only the start-owner check refuses it.
        for start, variable in (('aws_scheduler_schedule.runtime["rds_start"]', "legacyRdsStart"), ('aws_scheduler_schedule.runtime["ec2_start"]', "legacyEc2Start")):
            old = "'production' ? ($" + variable + ".State = 'DISABLED'"
            definition = RENDERED_LIVE["resources"][OPEN]["definition"]
            self.assertEqual(definition.count(old), 1)
            definition = definition.replace(old, "'production' ? ($" + variable + ".State = 'ENABLED'")
            def mutate(plan, a=start, d=definition):
                bind_definition(plan, OPEN, d)
                self.change(plan, a)["after"]["state"] = "ENABLED"
            self.reject(mutate, "P3C legacy start owner", rendered=with_definition(RENDERED_LIVE, OPEN, definition), cutover=edited_source(CUTOVER, start, state="ENABLED"))

    def test_new_schedules_and_rules_only_switch_on(self):
        for address in ORIGINAL.P3C_NEW:
            self.reject(lambda plan, a=address: self.change(plan, a)["after"].update(state="DISABLED"), "P3C new state " + address,
                        rendered=edited_source(RENDERED_LIVE, address, state="DISABLED"))
        day_open = 'aws_scheduler_schedule.runtime_orchestration["day_open"]'
        def already_on(plan):
            bind_refreshed(plan, day_open, {**self.change(plan, day_open)["before"], "state": "ENABLED"})
            self.change(plan, day_open).update(actions=["update"], after={**self.change(plan, day_open)["before"]})
        self.reject(already_on, "P3C new state " + day_open)
        moved = "cron(0 7 ? * MON-FRI *)"
        self.reject(lambda plan: self.change(plan, day_open)["after"].update(schedule_expression=moved), "P3C new state " + day_open,
                    rendered=edited_source(RENDERED_LIVE, day_open, schedule_expression=moved))
        self.reject(lambda plan: None, "PG5 reviewed", rendered=edited_source(RENDERED_LIVE, day_open, schedule_expression=moved))
        self.reject(lambda plan: self.change(plan, day_open).update(after_unknown={"target": True}), "P3A3 update unknown")

    def test_new_switch_on_only_after_the_legacy_schedules(self):
        for base in ORIGINAL.P3C_ORDERED:
            self.reject(lambda plan, b=base: configuration(plan, b).pop("depends_on"), "P3C apply order " + base)
            self.reject(lambda plan, b=base: configuration(plan, b).update(depends_on=["aws_iam_role.scheduler"]), "P3C apply order " + base)

    def test_backstop_is_exactly_the_reviewed_night_action(self):
        self.reject(lambda plan: resource(plan, BACKSTOP).update(previous_address="aws_autoscaling_schedule.old"), "P3C backstop create")
        self.reject(lambda plan: self.change(plan, BACKSTOP).update(importing={"id": "x"}), "P3C backstop create")
        def unknown(plan):
            self.change(plan, BACKSTOP)["after_unknown"]["recurrence"] = True
            del self.change(plan, BACKSTOP)["after"]["recurrence"]
        self.reject(unknown, "P3C backstop unknown")
        self.reject(lambda plan: self.change(plan, BACKSTOP)["after"].update(MOCK="extra"), "P3C backstop computed values")
        def configured_time(plan):
            self.change(plan, BACKSTOP)["after"]["start_time"] = "2026-10-21T13:15:00Z"
            self.change(plan, BACKSTOP)["after_unknown"].pop("start_time")
        self.reject(configured_time, "P3C backstop computed values")
        self.reject(lambda plan: None, "PG5 reviewed", cutover=edited_source(CUTOVER, BACKSTOP, scheduled_action_name="ec-portfolio-demo-ecs-spot-other"))
        for key, value in (("max_size", 1), ("max_size", 3), ("min_size", 1), ("desired_capacity", 1), ("time_zone", "UTC"), ("recurrence", "15 0-5,22-23 * * *")):
            self.reject(lambda plan, k=key, v=value: self.change(plan, BACKSTOP)["after"].update({k: v}), "P3C backstop values", cutover=edited_source(CUTOVER, BACKSTOP, **{key: value}))
        def other_group(plan):
            bind_refreshed(plan, GROUP, {**after(plan, GROUP), "name": "ec-portfolio-demo-ecs-other"})
        self.reject(other_group, "P3C backstop values")
        self.reject(lambda plan: configuration(plan, BACKSTOP)["expressions"].update(start_time={"constant_value": "2026-10-21T13:15:00Z"}), "P3C backstop drift rule")
        self.reject(lambda plan: configuration(plan, BACKSTOP)["expressions"].update(end_time={"constant_value": "2027-01-01T00:00:00Z"}), "P3C backstop drift rule")

    def test_backstop_requires_known_tokyo_region(self):
        for region in ("us-east-1", None):
            with self.subTest(region=region):
                self.reject(lambda plan: after(plan, BACKSTOP).update(region=region), "P3C backstop region")
        self.reject(lambda plan: after(plan, BACKSTOP).pop("region"), "P3C backstop region")

        def unknown_region(plan):
            after(plan, BACKSTOP).pop("region")
            self.change(plan, BACKSTOP)["after_unknown"]["region"] = True
        self.reject(unknown_region, "P3C backstop unknown")

    def test_backstop_contract_cannot_be_widened(self):
        rule = G.ADDRESSES["CUTOVER_DRIFT_RULES"][BACKSTOP]
        for patch, edit, prefix in ((G.ADDRESSES["DRIFT_ALLOWLIST"], {BACKSTOP: ["start_time", "desired_capacity"]}, "P3C backstop drift rule"),
                                    (G.ADDRESSES["CUTOVER_DRIFT_RULES"], {BACKSTOP: {**rule, "sizes": [0, 3, 0]}}, "P3C backstop values"),
                                    (G.ADDRESSES["CUTOVER_DRIFT_RULES"], {BACKSTOP: {**rule, "time_zone": "UTC"}}, "P3C backstop values"),
                                    (G.ADDRESSES["CUTOVER_DRIFT_RULES"], {BACKSTOP: {**rule, "recurrence": "15 0-7,22-23 * * *"}}, "P3C backstop in service hours"),
                                    (G.ADDRESSES["CUTOVER_DRIFT_RULES"], {BACKSTOP: {**rule, "recurrence": "15 21-23 * * *"}}, "P3C backstop in service hours"),
                                    (G.ADDRESSES["CUTOVER_DRIFT_RULES"], {BACKSTOP: {**rule, "recurrence": "15 * * * *"}}, "PG4 backstop recurrence shape")):
            changed = edit[BACKSTOP]
            source = edited_source(CUTOVER, BACKSTOP, **{k: changed[k] for k in ("recurrence", "time_zone") if k in changed})
            if "sizes" in changed:
                source = edited_source(source, BACKSTOP, min_size=changed["sizes"][0], max_size=changed["sizes"][1], desired_capacity=changed["sizes"][2])
            def mutate(plan, s=source):
                self.change(plan, BACKSTOP)["after"].update(copy.deepcopy(s["resources"][BACKSTOP]))
                configuration(plan, BACKSTOP)["expressions"] = cfg(CUTOVER["expressions"][BACKSTOP], s["resources"][BACKSTOP])
            with mock.patch.dict(patch, edit):
                self.reject(mutate, prefix, cutover=source)

    def test_group_is_at_rest_and_given_to_the_workflows(self):
        for key, value in (("desired_capacity", 1), ("max_size", 3), ("min_size", 1)):
            self.reject(lambda plan, k=key, v=value: bind_refreshed(plan, GROUP, {**after(plan, GROUP), k: v}), "P3C group at rest")
        for ignores in ([], ["[desired_capacity,max_size]"], ["[desired_capacity]", "[desired_capacity]"], ["[min_size]"]):
            self.reject(lambda plan: None, "P3C group desired owner", ignores=ignores)

    def test_group_source_is_read_from_the_one_group_block(self):
        text = (ORIGINAL.exporter.DEMO / "compute_spot.tf").read_text()
        start = text.index('resource "aws_autoscaling_group" "ecs_spot" {')
        end = text.index("\n}\n", start) + 3
        block = text[start:end]
        self.assertEqual(block.count("ignore_changes = [desired_capacity]"), 1)
        with tempfile.TemporaryDirectory(prefix="p3c-MOCK-source-") as temporary:
            for name, content, expected in (("twice", text + "\n" + block, None), ("none", text.replace(block, ""), None),
                                            ("no-lifecycle", text.replace("  lifecycle {\n    ignore_changes = [desired_capacity]\n  }\n", ""), [])):
                directory = Path(temporary) / name
                directory.mkdir()
                (directory / "compute_spot.tf").write_text(content)
                with mock.patch.object(G.exporter, "DEMO", directory):
                    if expected is None:
                        self.judge(G.group_ignores, "P3C group source")
                    else:
                        self.assertEqual(G.group_ignores(), expected)

    def test_starting_state_is_p3c0_converged_with_one_eip_writer(self):
        self.reject(lambda plan: bind_refreshed(plan, "aws_sns_topic_policy.alerts", {**after(plan, "aws_sns_topic_policy.alerts"), "policy": json.dumps({"Version": "2012-10-17", "Statement": []})}),
                    "P3C P3-c0 grant not applied aws_sns_topic_policy.alerts")
        def returned(plan):
            values = {"name": "origin-eip-promotion", "role": "ec-portfolio-demo-ecs-spot", "policy": "{}"}
            plan["prior_state"]["values"]["root_module"]["resources"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "values": values})
            plan["resource_changes"].append({"address": ORIGINAL.P3A2_POLICY, "mode": "managed", "type": "aws_iam_role_policy", "change": {"actions": ["no-op"], "before": values, "after": values, "after_unknown": {}}})
        self.reject(returned, "P3C promotion policy returned")
        self.reject(lambda plan: bind_definition(plan, OPEN, after(plan, OPEN)["definition"].replace("P3-a real", "P3-a old")), "P3C machine definition " + OPEN)
        document = "aws_ssm_document.spot_smoke"
        self.reject(lambda plan: bind_refreshed(plan, document, {**after(plan, document), "default_version": "1"}), "P3C document " + document)
        self.reject(lambda plan: bind_refreshed(plan, document, {**after(plan, document), "content": "OTHER"}), "P3C document " + document)
        # A second EIP writer, or none: the reviewed source changed consistently, only the writer check refuses it.
        writer = json.loads(RENDERED_LIVE["resources"][OPEN]["definition"])
        writer["States"]["MOCK associate"] = {"Type": "Task", "Resource": "arn:aws:states:::aws-sdk:ec2:associateAddress", "End": True}
        writer = json.dumps(writer)
        self.reject(lambda plan: bind_definition(plan, OPEN, writer), "P3C EIP writer " + OPEN, rendered=with_definition(RENDERED_LIVE, OPEN, writer))
        guard = RENDERED_LIVE["resources"][GUARD]["definition"]
        self.assertTrue(G.eip_writer(guard))
        silent = guard.replace("ec2:associateAddress", "ec2:describeAddresses").replace("ec2:disassociateAddress", "ec2:describeAddresses")
        self.reject(lambda plan: bind_definition(plan, GUARD, silent), "P3C EIP writer " + GUARD, rendered=with_definition(RENDERED_LIVE, GUARD, silent))
        self.reject(lambda plan: arming_item(plan), "P3C arming item in Terraform")
        self.reject(lambda plan: arming_item(plan, ("create",)), "P3C arming item in Terraform")
        def no_instance(plan):
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, "aws_instance.demo"))
        self.reject(no_instance, "P3C wrong/incomplete root")

    def test_everything_else_unchanged(self):
        self.reject(lambda plan: self.change(plan, "aws_instance.demo")["after"].update(MOCK="changed"), "P3C existing changed aws_instance.demo")
        self.reject(lambda plan: self.change(plan, "aws_instance.demo").update(after_unknown={"MOCK": True}), "P3C existing unknown/moved")
        self.reject(lambda plan: resource(plan, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C existing unknown/moved")
        self.reject(lambda plan: self.change(plan, "aws_instance.demo").update(importing={"id": "i-1"}), "P3C existing unknown/moved")
        self.reject(lambda plan: plan["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}),
                    "P3C all prior resources represented")
        self.reject(lambda plan: plan["resource_changes"].remove(resource(plan, "aws_instance.demo")), "P3C all prior resources represented")
        def remove_planned(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != BACKSTOP]
        self.reject(remove_planned, "P3C planned resource coverage", sync=False)
        def inconsistent(plan):
            entry = next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == BACKSTOP)
            entry["values"] = {**entry["values"], "max_size": 1}
        self.reject(inconsistent, "P3C planned value inconsistency", sync=False)
        def output(plan):
            plan["output_changes"]["ecs_spot_launch_template_version"] = {"actions": ["update"], "before": 5, "after": 6, "after_unknown": False}
        self.reject(output, "P3C output changed")
        def snapshot(plan):
            plan["planned_values"]["outputs"] = {"MOCK": {"value": 1}}
        self.reject(snapshot, "P3C output snapshot changed", sync=False)
        # Any drift beyond the allow-list: a role, the separate P3-c0 grants, the deploy parameter a run wrote.
        for address in ("aws_iam_role.runtime_orchestrator", "aws_iam_role_policy.scheduler_runtime_control", "aws_sns_topic_policy.alerts", "aws_ssm_parameter.deploy_desired_image_sha"):
            def drift(plan, a=address):
                values = after(plan, a)
                plan["resource_drift"].insert(0, {"address": a, "mode": "managed", "type": a.split(".")[0], "change": {"actions": ["update"], "before": {**values, "description": "x"}, "after": values, "after_unknown": {}}})
            self.reject(drift, "PG4 unexpected drift")
        # The P3-c0 grant mirrors: the P3-a7 apply stored them, and only p3a7 ever accepted them.
        self.reject(p3a7_mirrors, "PG4 unexpected drift")
        self.reject(lambda plan: p3a7_mirrors(plan, (P3A7_TOPIC,)), "PG4 unexpected drift")
        self.reject(lambda plan: plan.update(complete=False), "PG0 incomplete plan")

    def test_allowed_refresh_passes_and_is_not_widened(self):
        # As in the real plans since P3-c0: the measurement backstop, the database and the host beside the cutover.
        plan = p3c_plan()
        add_approved_refresh(plan)
        p3a3_sync(plan)
        self.assertEqual(G.validate_p3c(plan, RENDERED_LIVE, GRANTS, CUTOVER)["result"], "PASS")
        def database(plan, key, old, new):
            add_approved_refresh(plan)
            row = next(d for d in plan["resource_drift"] if d["address"] == "aws_db_instance.demo")
            row["change"]["before"][key], row["change"]["after"][key] = old, new
            bind_refreshed(plan, "aws_db_instance.demo", row["change"]["after"])
        self.reject(lambda plan: database(plan, "allocated_storage", 20, 30), "PG4 unexpected drift fields")
        def backstop(plan):
            add_approved_refresh(plan)
            row = next(d for d in plan["resource_drift"] if d["address"] == "aws_autoscaling_schedule.ecs_spot_measurement_backstop[0]")
            row["change"]["before"]["max_size"] = 2
        self.reject(backstop, "PG4 unexpected drift fields")

    def test_modes_stay_separate(self):
        self.judge(lambda: G.validate_p3c0(p3c_plan(), RENDERED, GRANTS), "P3C0 exact updates")
        self.judge(lambda: G.validate_p3a6(p3c_plan(), RENDERED), "P3A6 exact updates")
        self.judge(lambda: G.validate_p3c(p3c0_plan(), RENDERED_LIVE, GRANTS, CUTOVER), "P3C P3-c0 grant not applied")
        self.judge(lambda: G.validate_p3c(p3c_converged(), RENDERED_LIVE, GRANTS, CUTOVER), "P3C exact changes")
        self.judge(lambda: G.validate_p3c(p3r_plan(), RENDERED_LIVE, GRANTS, CUTOVER), "P3C exact actions")
        self.judge(lambda: G.validate_p3a8(p3c_plan(), RENDERED, GRANTS), "P3A8 exact updates")
        self.judge(lambda: G.validate_p3r(p3c_plan(), RENDERED, GRANTS, ROLLBACK, []), "P3R exact actions")

    def test_entry_point(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys")}, {"mode": "p3c", "creates": 1, "changes": 11, "destroys": 0})
            # The four-argument form only.
            self.assertEqual(entry.call("p3c", str(saved), str(path), ACCOUNT_SHA, str(path))[0], 2)
            for other, message in (("p3c0", "REJECT P3C0 exact updates"), ("p3a6", "REJECT P3A6 exact updates"), ("p3a8", "REJECT P3A8 exact updates"), ("p3r", "REJECT P3R exact actions")):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA)
                self.assertEqual(code, 1)
                self.assertIn(message, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c0_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C P3-c0 grant not applied", err)


class P3rTests(CutoverCase):
    """validate_p3r on the exact 0 / 11 / 1 plan over the converged P3-c state, from the reverted source."""

    def reject(self, mutate, prefix, rendered=None, cutover=None, ignores=(), sync=True):
        plan = p3r_plan()
        mutate(plan)
        if sync:
            p3r_sync(plan)
        self.judge(lambda: G.validate_p3r(plan, rendered or RENDERED, GRANTS, cutover or ROLLBACK, None if ignores is None else list(ignores)), prefix)

    def test_exact_plan_passes_with_and_without_the_backstop_observation(self):
        result = G.validate_p3r(p3r_plan(), RENDERED, GRANTS, ROLLBACK, [])
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3r", 0, 11, 1))
        plan = p3r_plan()
        plan["resource_drift"] = [backstop_drift(plan)]
        self.assertEqual(G.validate_p3r(plan, RENDERED, GRANTS, ROLLBACK, [])["result"], "PASS")

    def test_partial_rollback_rejected(self):
        for address in sorted(ORIGINAL.P3C_UPDATES) + [BACKSTOP]:
            def keep(plan, a=address):
                if a == BACKSTOP:
                    resource(plan, a).pop("action_reason")
                noop(plan, a)
            self.reject(keep, "P3R exact changes")
        self.reject(lambda plan: self.change(plan, "aws_sns_topic_policy.alerts").update(actions=["update"]), "P3R exact changes")
        def backstop_updated(plan):
            self.change(plan, BACKSTOP).update(actions=["update"], after={**self.change(plan, BACKSTOP)["before"], "max_size": 1})
        self.reject(backstop_updated, "P3R exact actions")
        self.reject(lambda plan: self.change(plan, 'aws_scheduler_schedule.runtime["ec2_start"]').update(actions=["delete", "create"]), "P3R exact actions")
        def never_created(plan):
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(never_created, "P3R all prior resources represented")

    def test_legacy_back_to_today_exactly(self):
        stop, start = 'aws_scheduler_schedule.runtime["ec2_stop"]', 'aws_scheduler_schedule.runtime["ec2_start"]'
        for address, values in ((stop, {"schedule_expression": LEGACY_CUTOVER[stop][1]}), (start, {"state": "DISABLED"})):
            self.reject(lambda plan, a=address, v=values: self.change(plan, a)["after"].update(v), "P3R legacy after " + address, cutover=edited_source(ROLLBACK, address, **values))
        def not_cut_over(plan):
            bind_refreshed(plan, stop, {**self.change(plan, stop)["before"], "schedule_expression": "cron(5 22 * * ? *)"})
            self.change(plan, stop).update(actions=["update"], after={**self.change(plan, stop)["before"], "schedule_expression": LEGACY_TODAY[stop][1]})
        self.reject(not_cut_over, "P3R legacy before " + stop)
        target = [{**ROLLBACK["resources"][stop]["target"][0], "input": '{"InstanceIds":["i-00000000000000009"]}'}]
        self.reject(lambda plan: self.change(plan, stop)["after"].update(target=copy.deepcopy(target)), "P3R legacy changed fields", cutover=edited_source(ROLLBACK, stop, target=target))
        self.reject(lambda plan: None, "PG5 reviewed", cutover=edited_source(ROLLBACK, stop, target=target))

    def test_new_schedules_and_rules_switch_off(self):
        for address in ORIGINAL.P3C_NEW:
            self.reject(lambda plan, a=address: self.change(plan, a)["after"].update(state="ENABLED"), "P3R new state " + address, rendered=edited_source(RENDERED, address, state="ENABLED"))
        day_open = 'aws_scheduler_schedule.runtime_orchestration["day_open"]'
        self.reject(lambda plan: None, "PG5 reviewed", rendered=edited_source(RENDERED, day_open, schedule_expression="cron(0 7 ? * MON-FRI *)"))

    def test_backstop_is_destroyed_because_the_source_dropped_it(self):
        self.reject(lambda plan: resource(plan, BACKSTOP).update(action_reason="delete_because_count_index"), "P3R backstop destroy")
        self.reject(lambda plan: self.change(plan, BACKSTOP)["before"].update(max_size=1), "P3R backstop destroy")
        def configured(plan):
            plan["configuration"]["root_module"]["resources"].append({"address": BACKSTOP, "mode": "managed", "provider_config_key": "aws", "expressions": cfg(CUTOVER["expressions"][BACKSTOP], BACKSTOP_SOURCE)})
        self.reject(configured, "P3R backstop still in source")
        kept = rollback_source(CUTOVER)
        kept["resources"][BACKSTOP], kept["expressions"][BACKSTOP] = copy.deepcopy(BACKSTOP_SOURCE), copy.deepcopy(CUTOVER["expressions"][BACKSTOP])
        self.reject(lambda plan: None, "P3R backstop still in source", cutover=kept)

    def test_group_at_rest_and_owned_by_terraform_again(self):
        self.reject(lambda plan: bind_refreshed(plan, GROUP, {**after(plan, GROUP), "desired_capacity": 1}), "P3R group at rest")
        for ignores in (["[desired_capacity]"], [""], None):
            self.reject(lambda plan: None, "P3R group desired owner", ignores=ignores)

    def test_backstop_observation_is_judged_here(self):
        def drift(plan, edit=None, count=1, actions=("update",)):
            item = backstop_drift(plan)
            item["change"]["actions"] = list(actions)
            if edit:
                edit(item["change"])
            plan["resource_drift"] = [copy.deepcopy(item) for _ in range(count)]
        self.reject(lambda plan: drift(plan, lambda c: c["before"].update(min_size=1)), "P3R backstop drift")
        self.reject(lambda plan: drift(plan, lambda c: c["after"].update(start_time="2026-10-22T13:15:00Z")), "P3R backstop drift")
        self.reject(lambda plan: drift(plan, actions=("create",)), "P3R backstop drift")
        self.reject(lambda plan: drift(plan, count=2), "P3R backstop drift duplicate")
        def other(plan):
            drift(plan)
            values = after(plan, "aws_iam_role.scheduler")
            plan["resource_drift"].append({"address": "aws_iam_role.scheduler", "mode": "managed", "type": "aws_iam_role", "change": {"actions": ["update"], "before": {**values, "description": "x"}, "after": values, "after_unknown": {}}})
        self.reject(other, "PG4 unexpected drift")
        # The P3-c0 grant mirrors: only p3a7 ever accepted them.
        self.reject(p3a7_mirrors, "PG4 unexpected drift")

    def test_starting_state_and_everything_else(self):
        self.reject(lambda plan: arming_item(plan), "P3R arming item in Terraform")
        self.reject(lambda plan: bind_refreshed(plan, "aws_iam_role_policy.scheduler_runtime_control", {**after(plan, "aws_iam_role_policy.scheduler_runtime_control"), "policy": "{}"}),
                    "P3R P3-c0 grant not applied")
        self.reject(lambda plan: self.change(plan, "aws_instance.demo")["after"].update(MOCK="changed"), "P3R existing changed aws_instance.demo")
        self.reject(lambda plan: self.change(plan, "aws_instance.demo").update(after_unknown={"MOCK": True}), "P3R existing unknown/moved")
        def deleted_still_planned(plan):
            p3r_sync(plan)
            plan["planned_values"]["root_module"]["resources"].append({"address": BACKSTOP, "mode": "managed", "type": "aws_autoscaling_schedule", "values": copy.deepcopy(prior_entry(plan, BACKSTOP)["values"])})
        self.reject(deleted_still_planned, "P3R planned resource coverage", sync=False)
        def output(plan):
            plan["output_changes"]["ecs_spot_launch_template_version"] = {"actions": ["update"], "before": 5, "after": 6, "after_unknown": False}
        self.reject(output, "P3R output changed")

    def test_reverted_source_renders_as_the_rollback_fixtures(self):
        with tempfile.TemporaryDirectory(prefix="p3r-MOCK-source-") as temporary:
            demo = reverted_source(temporary)
            with mock.patch.object(ORIGINAL.exporter, "DEMO", demo):
                context = ORIGINAL.exporter.fixture_context()
                self.assertEqual(before_spot_alerts(before_release_workflow(ORIGINAL.exporter.export(context))), RENDERED)
                self.assertEqual(ORIGINAL.exporter.export_cutover(context, backstop=False), ROLLBACK)
                self.assertRaises(ValueError, ORIGINAL.exporter.export_cutover, context)
                self.assertEqual(ORIGINAL.group_ignores(), [])

    def test_entry_point_needs_the_reverted_source(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3r_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3r", str(saved), str(path), ACCOUNT_SHA, demo=reverted_source(temporary))
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys")}, {"mode": "p3r", "creates": 0, "changes": 11, "destroys": 1})
            # Today's source is the cutover: a rollback plan cannot pass against it.
            code, out, err = entry.call("p3r", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
            self.assertIn("REJECT ", err)
            code, out, err = entry.call("p3c", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C exact actions", err)


# P3-c1: origin_guard and od_standby update on the P3-c state (Issue #138). The stored definitions are built here by
# their own edits, not read from the gate, and anchored to main's render: a gate that undoes the change wrongly cannot
# agree with them by construction.
STANDBY = 'aws_sfn_state_machine.runtime["od_standby"]'
CLOSE = 'aws_sfn_state_machine.runtime["day_close"]'
# sha256 of the canonical JSON (sorted keys, no spaces) of each definition rendered with fixture_context(): the stored
# ones from main 63853c8, the one P3-c1 replaces, and the reviewed ones of this change. The next change to either
# template moves its own anchors here; until then a render that moves fails this transition's tests.
P3C1_MAIN = {GUARD: "2d7e6b23f2bc40a0ee7736eb3fb906bebdd81e8970ccbea36e511b2b9334a615",
             STANDBY: "48d7c12ca82f41021fcbecf0eaae66299a81cfb0402c37e9e663f4d0f80a9793"}
P3C1_REVIEWED = {GUARD: "37f5defe247fba995d8abb04edbb5c9b3834a5488c322704c1786da2a94341f6",
                 STANDBY: "af4751888a5dc31fcc593d31e531593d8f637fc482d6559c7ac95055557fa15e"}
# The next change, to od_standby alone (#152): the refresh-superseded states and the RecordHealthFailure cancellation catch,
# on the definition P3-c1 applied. The P3-c1 transition is judged on the source without them. p3c1 refuses its plan
# (test_p3c1_refuses_the_next_change); p3c2 is the mode of its own (P3c2Tests).
SUPERSEDED_STATES = ("ClassifyRefreshConflict", "ReadSupersedeMode", "ReadSupersedeMaintenance", "ReadSupersedeRecord", "ReadSupersedeAddress",
                     "ReadSupersedeLease", "SupersededChoice", "ReleaseRefreshSuperseded", "RefreshSuperseded")
SUPERSEDED_REVIEWED = {STANDBY: "f62eac3d1416d0254f52a4e10e5d2e0313151b615e3c9af2fedd3e88596ac0ac"}


def canonical_digest(definition):
    return hashlib.sha256(json.dumps(json.loads(definition), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def without_superseded(address, definition):
    """The definition P3-c1 applied: the reviewed source without the #152 states and catch (od_standby only)."""
    document = json.loads(definition)
    if address == STANDBY:
        states = document["States"]
        for name in SUPERSEDED_STATES:
            del states[name]
        catch = states["RecordHealthFailure"]["Catch"]
        assert [entry["Next"] for entry in catch] == ["ClassifyRefreshConflict", "Failure"], catch
        states["RecordHealthFailure"]["Catch"] = catch[1:]
    return json.dumps(document)


# The next change (#154): the Spot launch loop breaker on origin_guard and od_standby. The definitions P3-c2 left are the
# reviewed source without it, undone here by its own edits (not read from the gate) and anchored to main's render:
# P3C1_REVIEWED for origin_guard and SUPERSEDED_REVIEWED for od_standby. p3c3 is the mode of its own (P3c3Tests).
LAUNCH_BREAKER_REVIEWED = {GUARD: "fa65e62e59bf2f8ab38e27d025c81a1d8129adf8e93c512d83f664143a6a5f03",
                           STANDBY: "3f81c4e5e915cd8061f4bce75bd233df486aa293a379cd516d2b841dcee07296"}
LAUNCH_BREAKER_BEFORE = {
    "RecordLaunchDay": {"UpdateExpression": "SET launchWindowStart=:window, launchCount=:count, abandonCount=:abandon, #ttl=:ttl", "ExpressionAttributeValues": {":window": {"N": "{% $string($exists($launchDay.launchWindowStart.N) and $number($launchDay.launchWindowStart.N)>$millis()-3600000 ? $number($launchDay.launchWindowStart.N) : $millis()) %}"}, ":count": {"N": "{% $string(($exists($launchDay.launchWindowStart.N) and $number($launchDay.launchWindowStart.N)>$millis()-3600000 ? $number($launchDay.launchCount.N) : 0)+1) %}"}, ":abandon": {"N": "{% $string(($exists($launchDay.launchWindowStart.N) and $number($launchDay.launchWindowStart.N)>$millis()-3600000 and $exists($launchDay.abandonCount.N) ? $number($launchDay.abandonCount.N) : 0)+($event.\"detail-type\"='EC2 Instance Launch Unsuccessful' and $contains($lowercase(($exists($event.detail.StatusMessage) ? $string($event.detail.StatusMessage) : '') & ' ' & ($exists($event.detail.Cause) ? $string($event.detail.Cause) : '')),'abandon') ? 1 : 0)) %}"}, ":ttl": {"N": "{% $string($floor($millis()/1000)+172800) %}"}}},
    "ResumePath": "{% $mode.state.S='od-active' and $exists($day.cooldownUntil.N) and $number($day.cooldownUntil.N)>0 and $number($day.cooldownUntil.N)<=$millis() and $fromMillis($millis(),'[H01]:[m01]','+0900')<'21:00' %}",
    "CooldownPath": "{% $mode.state.S='od-active' and $number($day.launchWindowStart.N)>$millis()-3600000 and ($number($day.launchCount.N)>=3 or $number($day.abandonCount.N)>=2) %}",
    "RecordCooldown": {":until": {"N": "{% $string($millis()+3600000) %}"}},
    "ResetCooldown": {"UpdateExpression": "SET cooldownUntil=:zero, launchCount=:zero, abandonCount=:zero, launchWindowStart=:now", "ExpressionAttributeValues": {":zero": {"N": "0"}, ":now": {"N": "{% $string($millis()) %}"}}}}


def without_launch_breaker(address, definition):
    """The definition P3-c2 left: the reviewed source without the #154 state and edits."""
    document = json.loads(definition)
    states = document["States"]

    def day(name):
        updates = [item["Update"] for item in states[name]["Arguments"]["TransactItems"] if item.get("Update", {}).get("Key") == {"pk": {"S": "{% $dayKey %}"}}]
        assert len(updates) == 1, name
        return updates[0]
    if address == GUARD:
        del states["LaunchTally"]
        states["ReadLaunchDay"]["Next"] = "RecordLaunchDay"
        day("RecordLaunchDay").update(LAUNCH_BREAKER_BEFORE["RecordLaunchDay"])
    elif address == STANDBY:
        for name in ("ReadCandidateRecord", "ReadCooldownDay", "ReadCooldownHold", "ReadCooldownMode", "ReadCooldownRecord", "CooldownRecheck", "ReleaseCooldownSuperseded", "CooldownSuperseded"):
            del states[name]
        states["ReadHold"]["Next"] = "ActionChoice"
        next(choice for choice in states["PathChoice"]["Choices"] if choice["Condition"] == "{% $path='cooldown' %}")["Next"] = "ReadCooldownGroup"
        states["ReadCooldownInstances"]["Next"] = "CooldownReIpGate"
        for choice in states["Supervision"]["Choices"]:
            if choice["Next"] in ("ResumePath", "CooldownPath"):
                choice["Condition"] = LAUNCH_BREAKER_BEFORE[choice["Next"]]
        day("RecordCooldown")["ExpressionAttributeValues"] = LAUNCH_BREAKER_BEFORE["RecordCooldown"]
        day("ResetCooldown").update(LAUNCH_BREAKER_BEFORE["ResetCooldown"])
    return json.dumps(document)


# The next change (#141): the promotion of a healthy Spot to an unheld address, on origin_guard alone. The definition P3-c3
# left is the reviewed source without it, undone here by its own edits and anchored to LAUNCH_BREAKER_REVIEWED. p3c4 is the
# mode of its own (P3c4Tests).
UNHELD_SPOT_REVIEWED = {GUARD: "bb5118e9acb332ec078194306b6d5a799634d6749d8a946fd64d312923d27a37"}
UNHELD_SPOT_STATES = ("UnheldSpot", "ReadUnheldReady", "ReadUnheldRecord", "ReadUnheldPromotion", "UnheldSpotPolicy", "RecoverUnheld")


def without_unheld_spot(address, definition):
    """The definition P3-c3 left: the reviewed source without the #141 states and its two branches (origin_guard only)."""
    document = json.loads(definition)
    if address == GUARD:
        states = document["States"]
        for name in UNHELD_SPOT_STATES:
            del states[name]
        reconcile = states["Reconcile"]["Choices"]
        assert [choice["Next"] for choice in reconcile].count("UnheldSpot") == 1, reconcile
        states["Reconcile"]["Choices"] = [choice for choice in reconcile if choice["Next"] != "UnheldSpot"]
        stable = states["StablePromotionPolicy"]["Choices"]
        assert [choice["Next"] for choice in stable] == ["AbortOdMode", "Release", "StableTarget"], stable
        states["StablePromotionPolicy"]["Choices"] = [stable[0], stable[2]]
    return json.dumps(document)


# The next change after #141 (#124): the conditional skip of origin_guard's WaitStable for a promote-od child, on
# origin_guard alone. The definition P3-c4 left is the reviewed source without it, undone here by its own states and edits
# (written out, not read from the gate) and anchored to UNHELD_SPOT_REVIEWED. p3c5 is the mode of its own (P3c5Tests).
STABLE_SKIP_REVIEWED = {GUARD: "8e2fb4d29509b9cb1f4dc99a3ce980b147df2bdf765ce2659a7d8bb3c791171a"}
STABLE_SKIP_STATES = ("StableSkipChoice", "SkipStable", "StableSkipConfirm", "StableSkipConfirmed", "StableSkipRevoked")
STABLE_SKIP_HOLDER_BEFORE = "($holder = '' or $instances[InstanceId=$holder][0].State.Name in ['shutting-down','terminated'])"
STABLE_SKIP_HOLDER_AFTER = ("(($holder = '' or $instances[InstanceId=$holder][0].State.Name in ['shutting-down','terminated'])"
                            " or ($stableSkip = 'confirmed' and $holder in $group.Instances.InstanceId and $instances[InstanceId=$holder][0].InstanceLifecycle = 'spot'"
                            " and ($exists($holderRecord.interruptionAt.N) or $exists($holderRecord.terminatingAt.N))))")


def without_stable_skip(address, definition):
    """The definition P3-c4 left: the reviewed source without the #124 states, edges, variable and retry clause (origin_guard only)."""
    document = json.loads(definition)
    if address == GUARD:
        states = document["States"]
        for name in STABLE_SKIP_STATES:
            del states[name]
        assert states["Dispatch"]["Default"] == "StableSkipChoice", states["Dispatch"]
        states["Dispatch"]["Default"] = "WaitStable"
        assert states["ReadHolderRecord"]["Next"] == "StableSkipConfirm", states["ReadHolderRecord"]
        states["ReadHolderRecord"]["Next"] = "StablePromotionPolicy"
        assert states["Init"]["Assign"].pop("stableSkip") == ""
        choice = states["ClassifyAssociateError"]["Choices"][0]
        assert choice["Condition"].count(STABLE_SKIP_HOLDER_AFTER) == 1, choice
        choice["Condition"] = choice["Condition"].replace(STABLE_SKIP_HOLDER_AFTER, STABLE_SKIP_HOLDER_BEFORE)
    return json.dumps(document)


# The next change after #124 (#203): the holder-loss record before FailoverMode, on od_standby alone. The definition P3-c3
# applied (the runtime bundle left it as it was) is the reviewed source without it, undone here by its own state and branch
# (written out, not read from the gate) and anchored to LAUNCH_BREAKER_REVIEWED. p3c6 is the mode of its own (P3c6Tests).
HOLDER_LOSS_REVIEWED = {STANDBY: "b4c9df882bf2a8119efe028401a3600226351179a918b95a2ab725d37998e82c"}
HOLDER_LOSS_BRANCH = "{% $path='prepare' and $request.trigger='event' and ("
HOLDER_LOSS_RECORD = {"Key": {"pk": {"S": "{% 'instance#' & $holder %}"}}, "UpdateExpression": "SET #signal = if_not_exists(#signal, :now)",
                      "ExpressionAttributeNames": {"#signal": "{% $event.source='aws.ec2' ? 'interruptionAt' : 'terminatingAt' %}"},
                      "ExpressionAttributeValues": {":now": {"N": "{% $string($millis()) %}"}}}


def without_holder_loss(address, definition):
    """The definition the runtime bundle left: the reviewed source without the #203 state and its PathChoice branch (od_standby only)."""
    document = json.loads(definition)
    if address == STANDBY:
        states = document["States"]
        del states["RecordHolderLoss"]
        branches = [choice for choice in states["PathChoice"]["Choices"] if choice["Next"] == "RecordHolderLoss"]
        assert len(branches) == 1 and branches[0]["Condition"].startswith(HOLDER_LOSS_BRANCH), branches
        states["PathChoice"]["Choices"].remove(branches[0])
    return json.dumps(document)


# The next change after #203 (#204): the holder's failed-refresh count read by origin_guard, on origin_guard alone. The
# definition P3-c5 applied (the runtime bundle and P3-c6 left it as it was) is the reviewed source without it, undone here by
# its two clauses, its Comment and the re-read under the lease (its five states and ReadHolderReady's edge to them; written
# out, not read from the gate) and anchored to STABLE_SKIP_REVIEWED. p3c7 is the mode of its own (P3c7Tests).
HEALTH_FAILURES_REVIEWED = {GUARD: "297a0196753d1006c11715b1bda1b1183e20b00a678fe24c53f7d57b70e8ff06"}
HEALTH_FAILURES = "($exists($holderRecord.healthFailures.N) and $number($holderRecord.healthFailures.N)>=2)"
HEALTH_FAILURES_NOTICE = "($exists($holderRecord.interruptionAt.N) or $exists($holderRecord.terminatingAt.N)"
HEALTH_FAILURES_COMMENT = ("A prepare is replacing a Spot holder that is going away; ",
                           "A prepare is replacing a Spot holder that is going away or failed its refresh twice; ")
HEALTH_FAILURES_STABLE = ("StableIntentChoice", "ReadStableMode", "ReadStableDay", "StablePrepareChoice", "StablePrepareOwns")


def without_health_failures(address, definition):
    """The definition P3-c6 left: the reviewed source without the #204 clauses, Comment and re-read under the lease
    (origin_guard only)."""
    document = json.loads(definition)
    if address == GUARD:
        states = document["States"]
        owns = [choice for choice in states["Reconcile"]["Choices"] if choice["Next"] == "PrepareOwnsFailover"]
        clause = HEALTH_FAILURES_NOTICE + " or " + HEALTH_FAILURES + ")"
        assert len(owns) == 1 and owns[0]["Condition"].count(clause) == 1, owns
        owns[0]["Condition"] = owns[0]["Condition"].replace(clause, HEALTH_FAILURES_NOTICE + ")")
        recovered = [choice for choice in states["StablePromotionPolicy"]["Choices"] if choice["Next"] == "AbortOdMode"]
        tail = " and $not(" + HEALTH_FAILURES + ") %}"
        assert len(recovered) == 1 and recovered[0]["Condition"].endswith(tail), recovered
        recovered[0]["Condition"] = recovered[0]["Condition"][:-len(tail)] + " %}"
        comment = states["PrepareOwnsFailover"]["Comment"]
        assert comment.startswith(HEALTH_FAILURES_COMMENT[1]), comment
        states["PrepareOwnsFailover"]["Comment"] = HEALTH_FAILURES_COMMENT[0] + comment[len(HEALTH_FAILURES_COMMENT[1]):]
        for name in HEALTH_FAILURES_STABLE:
            del states[name]
        assert states["ReadHolderReady"]["Next"] == "StableIntentChoice", states["ReadHolderReady"]
        states["ReadHolderReady"]["Next"] = "ReadHolderRecord"
    return json.dumps(document)


# The next change after #204 (P3-c9): on od_standby alone, the refresh's smoke and proof fenced on spot-active with the
# #152 path for a refusal of that fence, and an operator's prepare: its input, the address read again under the lease and
# the Spot's lapsed ready# in the transaction that moves the mode. The definition P3-c7 kept is the reviewed source without
# them, undone here (written out, not read from the gate) and anchored to HOLDER_LOSS_REVIEWED. p3c9 is the mode of its own
# (P3c9Tests).
OPERATOR_PREPARE_REVIEWED = {STANDBY: "8144664eb207806ae8fd73d27023d50b98204fdec7bd5ecbf4e17751a57eee51"}
OPERATOR_PREPARE_STATES = ("ClassifyRefreshFence", "ReadPlannedHolder", "PlannedHolderChoice", "PlannedFailoverMode")
OPERATOR_PREPARE_MODES = ("off", "spot-active", "failover-prep", "od-active", "failback", "day-close", "degraded")
OPERATOR_PREPARE_FENCED = ("FenceRefreshSpotSmoke", "RefreshSpotAttest")


def transaction_mode(state):
    """The mode check of a state's transaction."""
    return next(item["ConditionCheck"] for item in state["Arguments"]["TransactItems"] if item.get("ConditionCheck", {}).get("Key") == {"pk": {"S": "mode"}})


def without_operator_prepare(address, definition):
    """The definition P3-c7 kept: the reviewed source without the P3-c9 states, fences, input and branch (od_standby only)."""
    document = json.loads(definition)
    if address == STANDBY:
        states = document["States"]
        for name in OPERATOR_PREPARE_STATES:
            del states[name]
        for name in OPERATOR_PREPARE_FENCED:
            fence = transaction_mode(states[name])
            assert fence["ConditionExpression"].count("#state IN (:s0)") == 1 and fence["ExpressionAttributeValues"][":s0"] == {"S": "spot-active"}, name
            fence["ConditionExpression"] = fence["ConditionExpression"].replace("(:s0)", "(" + ", ".join(":s%d" % i for i in range(7)) + ")")
            fence["ExpressionAttributeValues"].update({":s%d" % i: {"S": mode} for i, mode in enumerate(OPERATOR_PREPARE_MODES)})
        assert [entry["Next"] for entry in states["FenceRefreshSpotSmoke"]["Catch"]] == ["ClassifyRefreshFence", "Failure"]
        states["FenceRefreshSpotSmoke"]["Catch"].pop(0)
        action = states["ActionChoice"]
        assert ([choice["Next"] for choice in action["Choices"]], action["Default"]) == (["BootstrapStop", "Supervision", "PrepareGate"], "BadInput"), action
        action["Choices"][2]["Condition"], action["Default"] = "{% $not($exists($request.action)) or $request.action='prepare' %}", "Failed"
        path = states["PathChoice"]
        assert [choice["Next"] for choice in path["Choices"]].count("ReadPlannedHolder") == 1, path
        path["Choices"] = [choice for choice in path["Choices"] if choice["Next"] != "ReadPlannedHolder"]
    return json.dumps(document)


# The next change after P3-c9 (P3-c8: #205, #213, #214, #220, #222): on day_open and od_standby, the count reset at each Spot
# attestation, the database status upgrading, the mode read again before a duplicate prepare is refused and before a
# requested stop, and the input and the second address read of an operator's stop. The definitions P3-c9 left are the reviewed source without them, undone here
# (written out, not read from the gate); od_standby is anchored to OPERATOR_PREPARE_REVIEWED, day_open to its own digest: no
# step from P3-c1 to P3-c9 changed it. p3c8 is the mode of its own (P3c8Tests).
RUNTIME_RECOVERY_BEFORE = {OPEN: "c4dc6e6eb4bc6e3751e5d27ada73a975e307be74cde5ded778625c74fe08f769"}
RUNTIME_RECOVERY_REVIEWED = {OPEN: "d1f8ff4935a3876d49f04524be1dcd84bc611dce150c6bb0d41353a64c8acbe4", STANDBY: "8a97dab9df27f9ea60e041bde09bd6f6bb6ffa7e81fe56c109f3a990f1f223b0"}
RUNTIME_RECOVERY_STATES = ("ReadGateMode", "GatePeerChoice", "ReadStopMode", "StopModeChoice")
RUNTIME_RECOVERY_ATTESTED = {OPEN: ("AttestSpot", "RefreshReadyAttest"), STANDBY: ("AttestFailback",)}
RUNTIME_RECOVERY_RESET = {"Key": {"pk": {"S": "{% 'instance#' & $target %}"}}, "UpdateExpression": "SET healthFailures=:none", "ExpressionAttributeValues": {":none": {"N": "0"}}}


def without_runtime_recovery(address, definition):
    """The definition P3-c9 left: the reviewed source without the P3-c8 resets, status, states, branches and inputs."""
    document = json.loads(definition)
    states = document["States"]
    for name in RUNTIME_RECOVERY_ATTESTED.get(address, ()):
        update = states[name]["Arguments"]["TransactItems"].pop()["Update"]
        assert {key: value for key, value in update.items() if key != "TableName"} == RUNTIME_RECOVERY_RESET, update
    if address == OPEN:
        polls = states["RdsAvailable"]["Choices"][1]
        assert polls["Next"] == "WaitRds" and polls["Condition"].count(",'upgrading']") == 1, polls
        polls["Condition"] = polls["Condition"].replace(",'upgrading']", "]")
    if address == STANDBY:
        for name in RUNTIME_RECOVERY_STATES:
            del states[name]
        assert states["PrepareGate"]["Choices"].pop()["Next"] == "ReadGateMode"
        stop = states["ActionChoice"]["Choices"][0]
        assert stop["Next"] == "BootstrapStop", stop
        stop["Condition"] = "{% $request.action='stop' %}"
        path = {choice["Next"]: choice for choice in states["PathChoice"]["Choices"]}
        assert path["FenceStopOd"]["Condition"] == "{% $path='stop' and $request.action='supervise' %}", path
        assert path["ReadStopMode"]["Condition"] == "{% $path='stop' %}", path
        states["PathChoice"]["Choices"].remove(path["ReadStopMode"])
        path["FenceStopOd"]["Condition"] = "{% $path='stop' %}"
        holder = states["PlannedHolderChoice"]["Choices"]
        assert [choice["Next"] for choice in holder] == ["PlannedFailoverMode", "FenceStopOd"], holder
        holder.pop()
        holder[0]["Condition"] = "{% $plannedHolder=$request.expectedHolder %}"
    return json.dumps(document)


def before_runtime_recovery(rendered):
    """A render as the source P3-c9 was applied from gives it: without P3-c8. p3c9 reads the very states P3-c8 changes next, so
    its own cases are judged on that source."""
    resources = rendered["resources"]
    return {**rendered, "resources": {**resources, **{address: {**resources[address], "definition": without_runtime_recovery(address, resources[address]["definition"])}
                                                      for address in (OPEN, STANDBY)}}}


# The next change after P3-c8 (spot-alerts, #184): in origin_guard and od_standby the release after a recorded launch, after the
# pause of the launches and after their resume is a state of its own that can end with an outcome, and the rule and the target
# of the Spot mails take those outcomes. The source P3-c8 was applied from is today's without them, undone here (written out,
# not read from the gate) and anchored to the digests of that source. spot-alerts is the mode of its own (SpotAlertsTests).
SPOT_ALERTS_REVIEWED = {GUARD: "00d8fba8e828e6a4524bfd9962591f036061fc01eac684a70b70c69a0f3b75ff", STANDBY: "26459a04b58243e952a7a1d0d0821219efcfa9788eca0ba37b006380cfd697fd"}
SPOT_ALERTS_STATES = {GUARD: {"RecordLaunchDay": ("ReleaseLaunchTally", "LaunchNoticeChoice", "SpotLaunchFailing")},
                      STANDBY: {"CoolSpot": ("ReleaseCooldown", "SpotCooldownStarted"), "ResetCooldown": ("ReleaseResume", "SpotResumed")}}
SPOT_RULE, SPOT_TARGET = "aws_cloudwatch_event_rule.spot_capacity_unavailable", "aws_cloudwatch_event_target.spot_capacity_unavailable"
# Both as provider 6.62.0 plans the change on the values the state holds (2026-12-23, offline plan with MOCK credentials):
# an update in place, nothing unknown, the emptied block an empty list.
SPOT_ALERTS_REAL = json.loads((HERE / "fixtures/terraform116-provider662-spot-alerts.json").read_text())


def without_spot_alerts(address, definition):
    """The definition before #184: the reviewed source without the states it adds, their work back on the shared Release."""
    document = json.loads(definition)
    states = document["States"]
    for work, added in SPOT_ALERTS_STATES.get(address, {}).items():
        assert states[work]["Next"] == added[0], (address, work)
        states[work]["Next"] = "Release"
        for name in added:
            del states[name]
    return json.dumps(document)


def before_spot_alerts(rendered):
    """A render as the source before #184 gives it: the two definitions, the rule and its target. A tree that never had the
    change (the P3-r source is today's edited) is taken the same way."""
    result = copy.deepcopy(rendered)
    resources, expressions = result["resources"], result["expressions"]
    for address in SPOT_ALERTS_STATES:
        resources[address]["definition"] = without_spot_alerts(address, resources[address]["definition"])
    rule, target = (SPOT_ALERTS_REAL[address]["before"] for address in (SPOT_RULE, SPOT_TARGET))
    resources[SPOT_RULE].update(description=rule["description"], event_pattern=rule["event_pattern"])
    expressions[SPOT_RULE]["event_pattern"] = {"refs": ["aws_autoscaling_group.ecs_spot.name"]}
    del resources[SPOT_TARGET]["input_path"], expressions[SPOT_TARGET]["input_path"]
    resources[SPOT_TARGET]["input_transformer"] = copy.deepcopy(target["input_transformer"])
    expressions[SPOT_TARGET]["input_transformer"] = [{"input_paths": {"refs": []}, "input_template": {"refs": []}}]
    return result


# The change after spot-alerts (release-workflow, api_release.tf): origin_guard ends quietly when a release holds the lease,
# and the failure mail takes the new workflow. Undone here, written out, for every mode before it.
RELEASE_GUARD_STATES = ("ReadBusyLease", "BusyLeaseChoice", "ReleaseInProgress")
FAILED_RULE = "aws_cloudwatch_event_rule.runtime_orchestration_failed"


def before_release_workflow(rendered):
    result = copy.deepcopy(rendered)
    guard = json.loads(result["resources"][GUARD]["definition"])
    assert guard["States"]["BootstrapBusy"]["Choices"].pop() == {"Condition": "{% $dispatch='refresh' %}", "Next": "ReadBusyLease"}
    for name in RELEASE_GUARD_STATES:
        del guard["States"][name]
    result["resources"][GUARD]["definition"] = json.dumps(guard)
    pattern = json.loads(result["resources"][FAILED_RULE]["event_pattern"])
    assert pattern["detail"]["stateMachineArn"].pop().endswith(":stateMachine:ec-portfolio-demo-api-release")
    result["resources"][FAILED_RULE]["event_pattern"] = json.dumps(pattern)
    result["expressions"][FAILED_RULE]["event_pattern"]["refs"] = [r for r in result["expressions"][FAILED_RULE]["event_pattern"]["refs"] if r != "local.api_release_arn"]
    return result


def p3c1_stored(address, edit=None, source=None):
    """What the P3-c state holds before P3-c1: the reviewed source (or `source`) without the adoption states and branches,
    without the Ec2.Ec2Exception catch, and with the orphan quiet time from the start alone; then any further edit."""
    document = json.loads(RENDERED_LIVE["resources"][address]["definition"] if source is None else source)
    states = document["States"]
    if address == GUARD:
        for name in ("ClassifyAssociateError", "ReadAdoptReady", "AdoptChoice", "BootstrapAdopt", "FenceRequestAdopt", "RequestAdopt"):
            del states[name]
        states["Dispatch"]["Choices"] = [c for c in states["Dispatch"]["Choices"] if c["Condition"] != "{% $dispatch='adopt' %}"]
        states["Reconcile"]["Choices"] = [c for c in states["Reconcile"]["Choices"] if "$mode.state.S='degraded' and $holder='' and " not in c["Condition"]]
        states["Associate"]["Catch"] = [c for c in states["Associate"]["Catch"] if "Assign" not in c]
        for name, day in (("Reconcile", "$tickDay"), ("OrphanRecheck", "$orphanDay")):
            for c in states[name]["Choices"]:
                c["Condition"] = c["Condition"].replace("$max([$number(%s.odStartedAt.N), $exists(%s.adoptedAt.N) ? $number(%s.adoptedAt.N) : 0])" % (day, day, day),
                                                        "$number(%s.odStartedAt.N)" % day)
    else:
        for name in ("AdoptGate", "ReadAdoptReady", "AdoptChoice", "AdoptDeclined", "AdoptPath", "AdoptMode"):
            del states[name]
        states["PathChoice"]["Choices"] = [c for c in states["PathChoice"]["Choices"] if c["Condition"] != "{% $path='adopt' %}"]
        states["Supervision"]["Choices"] = [c for c in states["Supervision"]["Choices"] if c["Condition"] != "{% $request.reason='unheld-od-adopt' %}"]
    if edit:
        edit(address, document)
    return json.dumps(document)


def p3c1_source(address, edit):
    """A render of a changed source: the plan is made to match it, so only the gate's own content checks can refuse."""
    source = copy.deepcopy(RENDERED_LIVE)
    definition = json.loads(source["resources"][address]["definition"])
    edit(definition["States"])
    source["resources"][address]["definition"] = json.dumps(definition)
    return source


# The desired image parameter as the runtime keeps it: written again every day with the same SHA. Synthetic values.
P3C1_SHA = "1234567890abcdef1234567890abcdef12345678"
P3C1_READ_BACK = P3C1_SHA + "@31"
DESIRED = "aws_ssm_parameter.deploy_desired_image_sha"
LAST_GOOD = "aws_ssm_parameter.deploy_last_known_good_image_sha"
TASK = "aws_ecs_task_definition.api"


def ssm_values(name, value, version):
    """The attributes AWS provider 6.62.0 plans for a String parameter (the keys of the real refresh), with synthetic values."""
    return {"allowed_pattern": "^[0-9a-f]{40}$", "arn": "arn:aws:ssm:ap-northeast-1:000000000000:parameter" + name, "data_type": "text",
            "description": "MOCK", "has_value_wo": None, "id": name, "insecure_value": None, "key_id": "", "name": name, "overwrite": None,
            "region": "ap-northeast-1", "tags": {"Name": "MOCK"}, "tags_all": {"Name": "MOCK"}, "tier": "Standard", "type": "String",
            "value": value, "value_wo": None, "value_wo_version": None, "version": version}


def running(plan, containers):
    bind_refreshed(plan, TASK, {**after(plan, TASK), "container_definitions": json.dumps(containers)})


def desired_drift(plan, before=None, after=None, change=None):
    """The daily rewrite observed by the refresh: the stored parameter one version back, now the refreshed one."""
    refreshed = copy.deepcopy(prior_entry(plan, DESIRED)["values"])
    item = {"address": DESIRED, "mode": "managed", "type": "aws_ssm_parameter", "change": {
        "actions": ["update"], "before": {**refreshed, "version": refreshed["version"] - 1, **(before or {})}, "after": {**refreshed, **(after or {})}, "after_unknown": {}}}
    item["change"].update(change or {})
    return item


def other_drift(plan, address):
    """A refresh drift of another resource, bound to its refreshed state: a parameter one version back."""
    values = copy.deepcopy(prior_entry(plan, address)["values"])
    before = {**values, "version": values["version"] - 1} if "version" in values else copy.deepcopy(values)
    return {"address": address, "mode": "managed", "type": address.split(".")[0], "change": {
        "actions": ["update"], "before": before, "after": values, "after_unknown": {}}}


def p3c1_plan(rendered=None, stored=None):
    """P3-c1 on the converged P3-c state: origin_guard and od_standby alone update, from the stored definitions to the
    reviewed source, in place and definition only; everything else no-op. The desired and last-known-good image
    parameters and the running task definition hold the same SHA."""
    plan = p3c_converged()
    for address in (GUARD, STANDBY):
        values = {**after(plan, address), "definition": p3c1_stored(address, stored)}
        bind_refreshed(plan, address, values)
        resource(plan, address)["change"].update(actions=["update"], after={**values, "definition": (rendered or RENDERED_LIVE)["resources"][address]["definition"]}, after_unknown={})
    bind_refreshed(plan, DESIRED, ssm_values("/ec-portfolio/demo/deploy/desired-image-sha", P3C1_SHA, 31))
    bind_refreshed(plan, LAST_GOOD, ssm_values("/ec-portfolio/demo/deploy/last-known-good-image-sha", P3C1_SHA, 12))
    bind_refreshed(plan, "aws_ssm_parameter.deploy_pending_migration_image_sha", ssm_values("/ec-portfolio/demo/deploy/pending-migration-image-sha", "none", 3))
    running(plan, [{"name": "api", "image": "000000000000.dkr.ecr.ap-northeast-1.amazonaws.com/ec-portfolio-demo-api:" + P3C1_SHA}, {"name": "valkey", "image": "valkey/valkey:8"}])
    p3a3_sync(plan)
    return plan


class P3c1Tests(CutoverCase):
    """validate_p3c1 on the exact 0 / 2 / 0 plan over the converged P3-c state."""

    def reject(self, mutate, prefix, rendered=None, stored=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = p3c1_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c1(plan, rendered or RENDERED_LIVE, GRANTS, read_back, ignores), prefix)

    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = p3c1_plan()
        result = G.validate_p3c1(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK)
        self.assertEqual((result["mode"], result["creates"], result["changes"], result["destroys"]), ("p3c1", 0, 2, 0))
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["update"]), sum(a not in (["update"], ["no-op"]) for a in actions)), (2, 0))
        plan["resource_drift"] = [backstop_drift(plan)]
        self.assertEqual(G.validate_p3c1(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK)["result"], "PASS")
        # The origin moved by the runtime: only the allow-listed EIP fields.
        self.assertEqual(G.validate_p3c1(self.eip_drift(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK)["result"], "PASS")

    @staticmethod
    def eip_drift(**before):
        """The EIP as the runtime left it (on the On-Demand), observed moved from the Spot."""
        plan = p3c1_plan()
        refreshed = {**after(plan, "aws_eip.ec2_origin"), "instance": "i-0fedcba9876543210", "network_interface": "eni-0fedcba9876543210", "public_ipv4_pool": "amazon"}
        bind_refreshed(plan, "aws_eip.ec2_origin", refreshed)
        plan["resource_drift"] = [{"address": "aws_eip.ec2_origin", "mode": "managed", "type": "aws_eip", "change": {
            "actions": ["update"], "before": {**refreshed, "instance": "i-0123456789abcdef0", "network_interface": "eni-0123456789abcdef0", **before}, "after": copy.deepcopy(refreshed), "after_unknown": {}}}]
        return plan

    def test_the_transition_is_from_main_to_the_reviewed_source(self):
        for address in (GUARD, STANDBY):
            applied = without_superseded(address, without_launch_breaker(address, without_unheld_spot(address, without_stable_skip(address, without_holder_loss(
                address, without_health_failures(address, without_operator_prepare(address, without_runtime_recovery(address, RENDERED_LIVE["resources"][address]["definition"]))))))))
            self.assertEqual(canonical_digest(p3c1_stored(address, source=applied)), P3C1_MAIN[address], address)
            self.assertEqual(canonical_digest(applied), P3C1_REVIEWED[address], address)
            # The gate undoes exactly this change.
            self.assertEqual(G.p3c1_previous(address, json.loads(applied)), json.loads(p3c1_stored(address, source=applied)))

    def test_the_next_change_moves_its_own_anchors(self):
        """#152 changes od_standby alone, from the definition P3-c1 applied by exactly its states and catch; #154 then
        changes both, from the definitions P3-c2 left by exactly its states and edits; #141 then changes origin_guard
        alone, from the definition P3-c3 left by exactly its states and branches; #124 then changes origin_guard alone,
        from the definition P3-c4 left by exactly its states and edits; #203 then changes od_standby alone, from the
        definition P3-c3 applied (kept by P3-c4, P3-c5 and the runtime bundle) by exactly its state and branch; #204 then
        changes origin_guard alone, from the definition P3-c5 applied (kept by the runtime bundle and P3-c6) by exactly its
        two clauses and Comment; P3-c9 then changes od_standby alone, from the definition P3-c6 applied (kept by P3-c7) by
        exactly its states; P3-c8 then changes od_standby from the definition P3-c9 applied, and day_open from the one every
        step since P3-c1 kept, by exactly its states."""
        live = RENDERED_LIVE["resources"]
        self.assertEqual(canonical_digest(live[GUARD]["definition"]), HEALTH_FAILURES_REVIEWED[GUARD])
        for address in (OPEN, STANDBY):
            self.assertEqual(canonical_digest(live[address]["definition"]), RUNTIME_RECOVERY_REVIEWED[address], address)
        p3c9_left = {address: without_runtime_recovery(address, live[address]["definition"]) for address in (OPEN, GUARD, STANDBY)}
        self.assertEqual(p3c9_left[GUARD], json.dumps(json.loads(live[GUARD]["definition"])))
        self.assertEqual(canonical_digest(p3c9_left[OPEN]), RUNTIME_RECOVERY_BEFORE[OPEN])
        self.assertEqual(canonical_digest(p3c9_left[STANDBY]), OPERATOR_PREPARE_REVIEWED[STANDBY])
        p3c7_left = {address: without_operator_prepare(address, p3c9_left[address]) for address in (GUARD, STANDBY)}
        self.assertEqual(p3c7_left[GUARD], json.dumps(json.loads(live[GUARD]["definition"])))
        p3c6_left = {address: without_health_failures(address, p3c7_left[address]) for address in (GUARD, STANDBY)}
        self.assertEqual(p3c6_left[STANDBY], p3c7_left[STANDBY])
        self.assertEqual(canonical_digest(p3c6_left[STANDBY]), HOLDER_LOSS_REVIEWED[STANDBY])
        bundle_left = {address: without_holder_loss(address, p3c6_left[address]) for address in (GUARD, STANDBY)}
        self.assertEqual(bundle_left[GUARD], p3c6_left[GUARD])
        self.assertEqual(canonical_digest(bundle_left[GUARD]), STABLE_SKIP_REVIEWED[GUARD])
        p3c4_left = {address: without_stable_skip(address, bundle_left[address]) for address in (GUARD, STANDBY)}
        self.assertEqual(p3c4_left[STANDBY], bundle_left[STANDBY])
        self.assertEqual(canonical_digest(p3c4_left[GUARD]), UNHELD_SPOT_REVIEWED[GUARD])
        p3c3_left = {address: without_unheld_spot(address, p3c4_left[address]) for address in (GUARD, STANDBY)}
        self.assertEqual(p3c3_left[STANDBY], bundle_left[STANDBY])
        self.assertEqual(canonical_digest(p3c3_left[GUARD]), LAUNCH_BREAKER_REVIEWED[GUARD])
        self.assertEqual(canonical_digest(p3c3_left[STANDBY]), LAUNCH_BREAKER_REVIEWED[STANDBY])
        p3c2_left = {address: without_launch_breaker(address, p3c3_left[address]) for address in (GUARD, STANDBY)}
        self.assertEqual(canonical_digest(p3c2_left[GUARD]), P3C1_REVIEWED[GUARD])
        self.assertEqual(canonical_digest(p3c2_left[STANDBY]), SUPERSEDED_REVIEWED[STANDBY])
        self.assertEqual(canonical_digest(without_superseded(STANDBY, p3c2_left[STANDBY])), P3C1_REVIEWED[STANDBY])

    def test_p3c1_refuses_the_next_change(self):
        """The plan of #152 on the P3-c1 state: origin_guard no-op, od_standby from the definition P3-c1 applied to the
        reviewed source. It is not P3-c1's transition, so the gate refuses it."""
        plan = p3c1_plan()
        for address in (GUARD, STANDBY):
            live = RENDERED_LIVE["resources"][address]["definition"]
            values = {**after(plan, address), "definition": without_superseded(address, live)}
            bind_refreshed(plan, address, values)
            if address == STANDBY:
                resource(plan, address)["change"].update(actions=["update"], after={**values, "definition": live}, after_unknown={})
            else:
                resource(plan, address)["change"].update(actions=["no-op"])
        p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c1(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 exact updates")
        # Written out, not read from the gate.
        self.assertEqual(G.P3C1_RETRIED, ["Ec2.InvalidNetworkInterfaceID.NotFoundException", "Ec2.RequestLimitExceededException", "Ec2.ThrottlingException"])
        self.assertEqual((G.P3C1_GUARD, G.P3C1_STANDBY), (GUARD, STANDBY))
        self.assertEqual(set(G.P3C1_APIS), {"arn:aws:states:::dynamodb:getItem", "arn:aws:states:::aws-sdk:dynamodb:transactWriteItems", "arn:aws:states:::aws-sdk:sfn:startExecution"})
        self.assertIsNone(G.P3C1_APIS["arn:aws:states:::aws-sdk:sfn:startExecution"])
        self.assertEqual([entry["MaxAttempts"] for entry in G.P3C1_APIS["arn:aws:states:::dynamodb:getItem"] + G.P3C1_APIS["arn:aws:states:::aws-sdk:dynamodb:transactWriteItems"]], [2, 2])

    def test_every_mode_stays_exact(self):
        self.judge(lambda: G.validate_p3c1(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 exact updates")
        self.judge(lambda: G.validate_p3c1(p3c_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 exact updates")
        self.judge(lambda: G.validate_p3c(p3c1_plan(), RENDERED_LIVE, GRANTS, CUTOVER), "P3C machine definition " + GUARD)
        self.judge(lambda: G.validate_p3r(p3c1_plan(), RENDERED, GRANTS, ROLLBACK, []), "P3R machine definition " + GUARD)
        self.judge(lambda: G.validate_p3a8(p3c1_plan(), RENDERED, GRANTS), "P3A8 exact updates")

    def test_anything_else_changing_rejects(self):
        for other in (OPEN, CLOSE, 'aws_sfn_state_machine.runtime["ready_check"]', "aws_ssm_document.od_readiness", "aws_iam_role_policy.runtime_orchestrator",
                      "aws_iam_role_policy.runtime_eip_writer", "aws_iam_role_policy.scheduler_runtime_control", BACKSTOP, GROUP,
                      'aws_scheduler_schedule.runtime["ec2_start"]', 'aws_scheduler_schedule.runtime_orchestration["day_close"]', "aws_instance.demo",
                      "aws_ssm_parameter.deploy_desired_image_sha", "aws_ssm_parameter.deploy_last_known_good_image_sha"):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3C1 exact updates")
        def create(plan):
            plan["resource_changes"].append({"address": "aws_sfn_state_machine.extra", "mode": "managed", "type": "aws_sfn_state_machine", "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}})
        self.reject(create, "P3C1 exact updates")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(actions=["delete"], after=None), "P3C1 exact updates")
        self.reject(lambda p: self.change(p, GUARD).update(actions=["no-op"]), "P3C1 exact updates")
        self.reject(lambda p: self.change(p, STANDBY).update(actions=["delete", "create"]), "P3A3 update action")
        self.reject(lambda p: self.change(p, STANDBY).update(actions=["create", "delete"]), "P3A3 update action")
        self.reject(lambda p: resource(p, GUARD).update(previous_address='aws_sfn_state_machine.runtime["old"]'), "P3A3 update import/move")
        self.reject(lambda p: self.change(p, OPEN)["after"].update(definition="{}"), "P3C1 existing changed")
        self.reject(lambda p: self.change(p, OPEN).update(after_unknown={"definition": True}), "P3C1 existing unknown/moved")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C1 existing unknown/moved")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3C1 all prior resources represented")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}),
                    "P3C1 all prior resources represented")
        self.reject(lambda p: arming_item(p), "P3C1 arming item in Terraform")
        self.reject(lambda p: arming_item(p, ("create",)), "P3C1 arming item in Terraform")

    def test_the_state_p3c_left_is_required(self):
        for address, today in LEGACY_TODAY.items():
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "P3C1 legacy schedule " + address)
        for address in G.P3C_NEW:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3C1 schedule/rule not ENABLED " + address)
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(no_backstop, "P3C1 backstop missing")
        self.reject(lambda p: None, "P3C1 group desired owner", ignores=[])
        self.reject(lambda p: None, "P3C1 group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        # The other three definitions, the documents and both grants as the reviewed source.
        for address in (OPEN, CLOSE, 'aws_sfn_state_machine.runtime["ready_check"]'):
            definition = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            definition["Comment"] = "another revision"
            self.reject(lambda p, a=address, d=json.dumps(definition): bind_definition(p, a, d), "P3C1 machine definition " + address)
        for address in G.P3A3_DOCUMENTS:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "latest_version": "1"}), "P3C1 document " + address)
        for address in G.P3C0_POLICIES:
            def narrower(plan, a=address):
                document = json.loads(after(plan, a)["policy"])
                document["Statement"] = document["Statement"][:-1]
                bind_refreshed(plan, a, {**after(plan, a), "policy": json.dumps(document)})
            self.reject(narrower, "P3C1 P3-c0 grant not applied " + address)
        def writes_eip(states):
            states["AdoptPath"] = {"Type": "Task", "Resource": "arn:aws:states:::aws-sdk:ec2:associateAddress", "Arguments": {}, "Next": "BootstrapGate"}
        self.reject(lambda p: None, "P3C1 EIP writer " + STANDBY, rendered=p3c1_source(STANDBY, writes_eip))

    def test_machine_update_shape(self):
        self.reject(lambda p: self.change(p, GUARD)["after_unknown"].update(definition=True), "P3A3 update unknown")
        self.reject(lambda p: self.change(p, STANDBY)["after"].update(publish=True), "P3C1 machine changed fields " + STANDBY)
        self.reject(lambda p: self.change(p, GUARD)["after"].update(role_arn="arn:aws:iam::000000000000:role/other"), "P3C1 machine changed fields " + GUARD)
        def already_applied(plan):
            change = self.change(plan, STANDBY)
            bind_refreshed(plan, STANDBY, change["after"])
            change.update(actions=["update"])
        self.reject(already_applied, "P3C1 machine changed fields " + STANDBY)
        def unreviewed(plan):
            definition = json.loads(self.change(plan, GUARD)["after"]["definition"])
            definition["States"]["WaitRetryAssociate"]["Seconds"] = 5
            self.change(plan, GUARD)["after"]["definition"] = json.dumps(definition)
        self.reject(unreviewed, "P3C1 machine reviewed definition " + GUARD)

    def test_the_stored_definitions_are_the_ones_replaced(self):
        def on(address, edit):
            return lambda a, d: edit(d["States"]) if a == address else None
        def timeout(a, d):
            if a == STANDBY:
                d["TimeoutSeconds"] += 1
        self.reject(lambda p: None, "P3C1 definition changes beyond the reviewed states " + STANDBY, stored=timeout)
        cases = {
            # P0 already stored without P1, or another retry bound: not the definition this change replaces.
            "the catch already stored": (GUARD, "P3C1 changed states", lambda s: s.update(Associate=json.loads(json.dumps(json.loads(RENDERED_LIVE["resources"][GUARD]["definition"])["States"]["Associate"])))),
            "another retry bound": (GUARD, "P3C1 changed states", lambda s: s["RetryAssociate"]["Choices"][0].update(Condition="{% $attempts<20 %}")),
            "the orphan time already moved": (GUARD, "P3C1 changed states", lambda s: s.update(OrphanRecheck=json.loads(RENDERED_LIVE["resources"][GUARD]["definition"])["States"]["OrphanRecheck"])),
            "a state missing from the stored one": (STANDBY, "P3C1 added states", lambda s: s.pop("StartOd")),
            "a state the change would remove": (STANDBY, "P3C1 added states", lambda s: s.update(Extra={"Type": "Succeed"})),
            "an adoption state stored": (GUARD, "P3C1 added states", lambda s: s.update(ClassifyAssociateError={"Type": "Choice", "Choices": [], "Default": "Failure"})),
            "the named retries missing": (GUARD, "P3C1 definition changes beyond the reviewed states", lambda s: s["Associate"].update(Catch=s["Associate"]["Catch"][1:])),
            "the branches in another order": (STANDBY, "P3C1 definition changes beyond the reviewed states", lambda s: s["Supervision"]["Choices"].reverse()),
            "another reconcile default": (GUARD, "P3C1 definition changes beyond the reviewed states", lambda s: s["Reconcile"].update(Default="Failure")),
        }
        for label, (address, prefix, edit) in cases.items():
            with self.subTest(label):
                self.reject(lambda p: None, prefix + " " + address, stored=on(address, edit))
        def stored_text(plan, text):
            reviewed = self.change(plan, STANDBY)["after"]["definition"]
            bind_definition(plan, STANDBY, text)
            self.change(plan, STANDBY)["after"]["definition"] = reviewed
        for text in ("{}", "[]", "null", '{"States": {}}'):
            with self.subTest(text):
                self.reject(lambda p, t=text: stored_text(p, t), "P3C1 definition shape before")

    def test_the_new_content_is_the_reviewed_one(self):
        cause = G.P3C1_STALE_CAUSE
        def classifier(edit):
            return lambda s: edit(s["ClassifyAssociateError"])
        guard = {
            "classifier fails open": ("P3C1 associate classifier", classifier(lambda c: c.update(Default="AssociateFailure"))),
            "classifier retries more": ("P3C1 associate classifier", classifier(lambda c: c["Choices"].append({"Condition": "{% $associateError='Ec2.Ec2Exception' %}", "Next": "AssociateFailure"}))),
            "classifier to another state": ("P3C1 associate classifier", classifier(lambda c: c["Choices"][0].update(Next="Release"))),
            "classifier any cause": ("P3C1 associate classifier", classifier(lambda c: c["Choices"][0].update(Condition=c["Choices"][0]["Condition"].replace(cause, "/does not exist/")))),
            "classifier any error": ("P3C1 associate classifier", classifier(lambda c: c["Choices"][0].update(Condition=c["Choices"][0]["Condition"].replace("$associateError = 'Ec2.Ec2Exception' and ", "")))),
            "classifier any address": ("P3C1 associate classifier", classifier(lambda c: c["Choices"][0].update(Condition=c["Choices"][0]["Condition"].replace("$addresses[0].NetworkInterfaceId = $eni", "true")))),
            "classifier the target's interface": ("P3C1 associate classifier", classifier(lambda c: c["Choices"][0].update(Condition=c["Choices"][0]["Condition"].replace(" and $holder != $target", "")))),
            "classifier a running holder": ("P3C1 associate classifier", classifier(lambda c: c["Choices"][0].update(Condition=c["Choices"][0]["Condition"].replace("['shutting-down','terminated']", "['running','shutting-down','terminated']")))),
            "classifier another key": ("P3C1 associate classifier", classifier(lambda c: c.update(Comment="x"))),
            "catch straight to the retry": ("P3C1 associate catch", lambda s: s["Associate"]["Catch"][1].update(Next="AssociateFailure")),
            "catch-all retried": ("P3C1 associate catch", lambda s: s["Associate"]["Catch"][2].update(Next="AssociateFailure")),
            "catch before the named ones": ("P3C1 associate catch", lambda s: s["Associate"]["Catch"].insert(0, s["Associate"]["Catch"].pop(1))),
            "catch another error": ("P3C1 associate catch", lambda s: s["Associate"]["Catch"][1].update(ErrorEquals=["States.TaskFailed"])),
            "catch assigns more": ("P3C1 associate catch", lambda s: s["Associate"]["Catch"][1]["Assign"].update(attempts="{% 0 %}")),
            "catch a named one dropped": ("P3C1 associate catch", lambda s: s["Associate"]["Catch"].pop(0)),
            "a new task starts the On-Demand": ("P3C1 added task", lambda s: s["RequestAdopt"].update(Resource="arn:aws:states:::aws-sdk:ec2:startInstances")),
            "a new read retried more": ("P3C1 added task", lambda s: s["ReadAdoptReady"]["Retry"][0].update(MaxAttempts=5)),
            "a new read retried on any error": ("P3C1 added task", lambda s: s["ReadAdoptReady"]["Retry"][0].update(ErrorEquals=["States.ALL"])),
            "the child start retried": ("P3C1 added task", lambda s: s["RequestAdopt"].update(Retry=[{"ErrorEquals": ["States.TaskFailed"], "IntervalSeconds": 2, "MaxAttempts": 2, "BackoffRate": 2}])),
            "a transaction without its retry": ("P3C1 added task", lambda s: s["FenceRequestAdopt"].pop("Retry")),
            "a branch twice": ("P3C1 new branch " + GUARD + " Dispatch", lambda s: s["Dispatch"]["Choices"].append(copy.deepcopy(s["Dispatch"]["Choices"][0]))),
            "reconcile keeps the start alone": ("P3C1 orphan quiet time Reconcile", lambda s: [c.update(Condition=c["Condition"].replace(
                "$max([$number($tickDay.odStartedAt.N), $exists($tickDay.adoptedAt.N) ? $number($tickDay.adoptedAt.N) : 0])", "$number($tickDay.odStartedAt.N)")) for c in s["Reconcile"]["Choices"]]),
            "the recheck keeps the start alone": ("P3C1 changed states " + GUARD, lambda s: s.update(OrphanRecheck=json.loads(p3c1_stored(GUARD))["States"]["OrphanRecheck"])),
            "an unreviewed state changed": ("P3C1 changed states " + GUARD, lambda s: s["WaitRetryAssociate"].update(Seconds=5)),
            "a reviewed state changed more": ("P3C1 definition changes beyond the reviewed states " + GUARD, lambda s: s["Dispatch"].update(Default="Failure")),
        }
        standby = {
            "the adoption writes through a new API": ("P3C1 added task", lambda s: s["AdoptMode"].update(Resource="arn:aws:states:::aws-sdk:ssm:putParameter")),
            "the adoption failure goes on": ("P3C1 added task", lambda s: s["AdoptMode"].update(Catch=[{"ErrorEquals": ["States.ALL"], "Next": "AdoptDeclined"}])),
            "a new state of another type": ("P3C1 added state type", lambda s: s["AdoptDeclined"].update(Type="Parallel")),
            "an added state missing": ("P3C1 added states " + STANDBY, lambda s: s.pop("AdoptDeclined")),
            "another state added": ("P3C1 added states " + STANDBY, lambda s: s.update(AdoptExtra={"Type": "Succeed"})),
            "a branch dropped": ("P3C1 changed states " + STANDBY, lambda s: s.update(PathChoice=json.loads(p3c1_stored(STANDBY))["States"]["PathChoice"])),
        }
        for address, cases in ((GUARD, guard), (STANDBY, standby)):
            for label, (prefix, edit) in cases.items():
                with self.subTest(label):
                    self.reject(lambda p: None, prefix, rendered=p3c1_source(address, edit))
        self.reject(lambda p: None, "P3C1 definition shape after", rendered=p3c1_source(STANDBY, lambda s: s.clear()))

    def test_planned_values_outputs_and_drift(self):
        def remove_planned(p):
            p3a3_sync(p)
            p["planned_values"]["root_module"]["resources"] = [r for r in p["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(remove_planned, "P3C1 planned resource coverage", sync=False)
        def inconsistent(p):
            p3a3_sync(p)
            planned = next(r for r in p["planned_values"]["root_module"]["resources"] if r["address"] == GUARD)
            planned["values"] = {**planned["values"], "definition": "{}"}
        self.reject(inconsistent, "P3C1 planned value inconsistency", sync=False)
        self.reject(lambda p: p["output_changes"]["ecs_spot_launch_template_version"].update(actions=["update"]), "P3C1 output changed")
        def snapshot(p):
            p3a3_sync(p)
            p["planned_values"]["outputs"]["ecs_spot_launch_template_version"] = {"value": 6}
        self.reject(snapshot, "P3C1 output snapshot changed", sync=False)
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        def machine_drift(plan):
            values = self.change(plan, OPEN)["before"]
            plan["resource_drift"] = [{"address": OPEN, "mode": "managed", "type": "aws_sfn_state_machine", "change": {"actions": ["update"], "before": {**values, "definition": "{}"}, "after": values, "after_unknown": {}}}]
        self.reject(machine_drift, "PG4 unexpected drift")
        # The last-known-good image parameter is held neither by the allow-list nor by the desired rule of p3c1
        # (test_the_desired_image_parameter): a plan that observes it rewritten, even with the same SHA, is refused.
        def last_good_drift(plan):
            values = self.change(plan, LAST_GOOD)["before"]
            plan["resource_drift"] = [{"address": LAST_GOOD, "mode": "managed", "type": "aws_ssm_parameter", "change": {"actions": ["update"], "before": {**values, "version": 1}, "after": values, "after_unknown": {}}}]
        self.reject(last_good_drift, "PG4 unexpected drift")
        self.judge(lambda: G.validate_p3c1(self.eip_drift(public_ipv4_pool="other"), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "PG4 unexpected drift fields")

    def test_the_desired_image_parameter(self):
        """The one runtime drift p3c1 accepts beyond the allow-list: the desired image parameter written again with the
        same SHA (version up), read back right before the plan, equal to the last-known-good one and the running image."""
        def passes(plan, read_back=P3C1_READ_BACK):
            return G.validate_p3c1(plan, RENDERED_LIVE, GRANTS, read_back)
        plan = p3c1_plan()
        plan["resource_drift"] = [desired_drift(plan)]
        result = passes(plan)
        self.assertEqual((result["result"], result["desired_image_sha"], result["desired_version"]), ("PASS", P3C1_SHA, 31))
        self.assertEqual(self.change(plan, DESIRED)["actions"], ["no-op"])
        # Alongside the allow-listed drift: the backstop's next start and the EIP moved by the runtime.
        plan = self.eip_drift()
        plan["resource_drift"] += [backstop_drift(plan), desired_drift(plan)]
        self.assertEqual(passes(plan)["result"], "PASS")
        # Several daily rewrites since the last refresh.
        plan = p3c1_plan()
        plan["resource_drift"] = [desired_drift(plan, before={"version": 20})]
        self.assertEqual(passes(plan)["result"], "PASS")

        def drift(**before):
            return lambda p: p["resource_drift"].append(desired_drift(p, before=before))
        refused = {
            "another SHA": (drift(value="0" * 40), "P3C1 desired drift"),
            "version down": (drift(version=32), "P3C1 desired drift"),
            "the same version": (drift(version=31), "P3C1 desired drift"),
            "a version that is not a number": (drift(version="30"), "P3C1 desired drift"),
            "tags": (drift(version=30, tags={"Name": "other"}), "P3C1 desired drift"),
            "type": (drift(version=30, type="SecureString"), "P3C1 desired drift"),
            "tier": (drift(version=30, tier="Advanced"), "P3C1 desired drift"),
            "description": (drift(version=30, description="other"), "P3C1 desired drift"),
            "allowed pattern": (drift(version=30, allowed_pattern=".*"), "P3C1 desired drift"),
            "a key only before": (drift(version=30, extra="x"), "P3C1 desired drift"),
            "unknown": (lambda p: p["resource_drift"].append(desired_drift(p, change={"after_unknown": {"value": True}})), "P3C1 desired drift"),
            "another action": (lambda p: p["resource_drift"].append(desired_drift(p, change={"actions": ["delete", "create"]})), "P3C1 desired drift"),
            "imported": (lambda p: p["resource_drift"].append(desired_drift(p, change={"importing": {"id": "x"}})), "P3C1 desired drift"),
            "moved": (lambda p: p["resource_drift"].append({**desired_drift(p), "previous_address": "aws_ssm_parameter.old"}), "P3C1 desired drift"),
            "not the refreshed state": (lambda p: p["resource_drift"].append(desired_drift(p, after={"version": 32})), "P3C1 desired drift"),
            "twice": (lambda p: p["resource_drift"].extend([desired_drift(p), desired_drift(p)]), "P3C1 desired drift duplicate"),
            "the last-known-good": (lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift"),
            "the pending migration": (lambda p: p["resource_drift"].append(other_drift(p, "aws_ssm_parameter.deploy_pending_migration_image_sha")), "PG4 unexpected drift"),
            "the API service": (lambda p: p["resource_drift"].append(other_drift(p, "aws_ecs_service.api")), "PG4 unexpected drift"),
            "planned update": (lambda p: self.change(p, DESIRED).update(actions=["update"]), "P3C1 exact updates"),
            "replaced": (lambda p: self.change(p, DESIRED).update(actions=["delete", "create"]), "P3C1 exact updates"),
            "deleted": (lambda p: self.change(p, DESIRED).update(actions=["delete"], after=None), "P3C1 exact updates"),
            "planned unknown": (lambda p: self.change(p, DESIRED).update(after_unknown={"value": True}), "P3C1 existing unknown/moved"),
            "planned other value": (lambda p: self.change(p, DESIRED)["after"].update(value="0" * 40), "P3C1 existing changed"),
            "last-known-good another SHA": (lambda p: bind_refreshed(p, LAST_GOOD, {**after(p, LAST_GOOD), "value": "0" * 40}), "P3C1 desired image"),
            "another running image": (lambda p: running(p, [{"name": "api", "image": "repo/api:" + "0" * 40}]), "P3C1 desired image"),
            "no api container": (lambda p: running(p, [{"name": "valkey", "image": "valkey:8"}]), "P3C1 running image"),
            "two api containers": (lambda p: running(p, [{"name": "api", "image": "repo/api:" + P3C1_SHA}] * 2), "P3C1 running image"),
            "a tag that is not a SHA": (lambda p: running(p, [{"name": "api", "image": "repo/api:latest"}]), "P3C1 running image"),
            "a digest instead of a tag": (lambda p: running(p, [{"name": "api", "image": "repo/api@sha256:" + "0" * 64}]), "P3C1 running image"),
            "no definitions": (lambda p: bind_refreshed(p, TASK, {**after(p, TASK), "container_definitions": "{}"}), "P3C1 running image"),
            "a version that is not a number in the state": (lambda p: bind_refreshed(p, DESIRED, {**after(p, DESIRED), "version": "31"}), "P3C1 desired read-back"),
        }
        for label, (mutate, prefix) in refused.items():
            with self.subTest(label):
                self.reject(mutate, prefix)
        read_backs = {
            "another SHA": ("0" * 40 + "@31", "P3C1 desired read-back"),
            "another version": (P3C1_SHA + "@30", "P3C1 desired read-back"),
            "a later version": (P3C1_SHA + "@32", "P3C1 desired read-back"),
            "empty": ("", "P3C1 desired read-back format"),
            "no version": (P3C1_SHA, "P3C1 desired read-back format"),
            "version zero": (P3C1_SHA + "@0", "P3C1 desired read-back format"),
            "a short SHA": (P3C1_SHA[:7] + "@31", "P3C1 desired read-back format"),
            "upper case": (P3C1_SHA.upper() + "@31", "P3C1 desired read-back format"),
            "trailing space": (P3C1_SHA + "@31 ", "P3C1 desired read-back format"),
            "none": (None, "P3C1 desired read-back format"),
        }
        for label, (read_back, prefix) in read_backs.items():
            with self.subTest("read-back " + label):
                self.reject(lambda p: None, prefix, read_back=read_back)
                plan = p3c1_plan()
                plan["resource_drift"] = [desired_drift(plan)]
                self.judge(lambda: passes(plan, read_back), prefix)

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c1_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c1", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                             {"mode": "p3c1", "creates": 0, "changes": 2, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("p3c1", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            # p3c1 alone takes the read-back, and always.
            self.assertEqual(entry.call("p3c1", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            self.assertEqual(entry.call("p3c", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)[0], 2)
            self.assertEqual(entry.call("verify", str(saved), "a" * 64, "b" * 40, P3C1_READ_BACK)[0], 2)
            for other, refusal in (("p3c", "REJECT P3C machine definition"), ("p3a8", "REJECT P3A8 exact updates")):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA)
                self.assertEqual(code, 1)
                self.assertIn(refusal, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c_converged()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c1", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 exact updates", err)
        self.assertIn("cold-standby-plan-gate.sh p3c1 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


def p3c2_plan(rendered=None, stored=None):
    """#152 on the state P3-c1 left: od_standby alone updates, from the definition P3-c1 applied (or `stored`) to the
    reviewed source (or `rendered`), in place and definition only; origin_guard and everything else no-op. The image
    parameters and the running task definition are those of p3c1_plan."""
    plan = p3c1_plan()
    guard = {**after(plan, GUARD), "definition": RENDERED_LIVE["resources"][GUARD]["definition"]}
    bind_refreshed(plan, GUARD, guard)
    resource(plan, GUARD)["change"].update(actions=["no-op"], after_unknown={})
    live = RENDERED_LIVE["resources"][STANDBY]["definition"]
    values = {**after(plan, STANDBY), "definition": without_superseded(STANDBY, live) if stored is None else stored}
    bind_refreshed(plan, STANDBY, values)
    resource(plan, STANDBY)["change"].update(actions=["update"], after={**values, "definition": (rendered or RENDERED_LIVE)["resources"][STANDBY]["definition"]}, after_unknown={})
    p3a3_sync(plan)
    return plan


def p3c2_stored(edit):
    """The definition P3-c1 applied, then an edit of its states."""
    document = json.loads(without_superseded(STANDBY, RENDERED_LIVE["resources"][STANDBY]["definition"]))
    edit(document["States"])
    return json.dumps(document)


class P3c2Tests(CutoverCase):
    """validate_p3c2 on the exact 0 / 1 / 0 plan over the state P3-c1 left (#152)."""

    def reject(self, mutate, prefix, rendered=None, stored=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = p3c2_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c2(plan, rendered or RENDERED_LIVE, GRANTS, read_back, ignores), prefix)

    def passes(self, plan, read_back=P3C1_READ_BACK):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return G.validate_p3c2(plan, RENDERED_LIVE, GRANTS, read_back)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = p3c2_plan()
        result = self.passes(plan)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "p3c2", "creates": 0, "changes": 1, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["update"]), sum(a not in (["update"], ["no-op"]) for a in actions)), (1, 0))
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(plan)
        # The origin moved by the runtime: only the allow-listed EIP fields.
        plan = p3c2_plan()
        refreshed = {**after(plan, "aws_eip.ec2_origin"), "instance": "i-0fedcba9876543210", "network_interface": "eni-0fedcba9876543210", "public_ipv4_pool": "amazon"}
        bind_refreshed(plan, "aws_eip.ec2_origin", refreshed)
        plan["resource_drift"] = [{"address": "aws_eip.ec2_origin", "mode": "managed", "type": "aws_eip", "change": {
            "actions": ["update"], "before": {**refreshed, "instance": "i-0123456789abcdef0", "network_interface": "eni-0123456789abcdef0"}, "after": copy.deepcopy(refreshed), "after_unknown": {}}}]
        self.passes(plan)

    def test_the_transition_is_from_p3c1_to_the_reviewed_source(self):
        """Before: the definition P3-c1 applied. After: the reviewed one. The gate undoes exactly this change."""
        change = resource(p3c2_plan(), STANDBY)["change"]
        # Judged on the source without #154, #203, P3-c9 and P3-c8, which leave the #152 transition as it was.
        self.assertEqual(canonical_digest(without_launch_breaker(STANDBY, without_holder_loss(STANDBY, without_operator_prepare(STANDBY, without_runtime_recovery(STANDBY, change["before"]["definition"]))))), P3C1_REVIEWED[STANDBY])
        self.assertEqual(canonical_digest(without_launch_breaker(STANDBY, without_holder_loss(STANDBY, without_operator_prepare(STANDBY, without_runtime_recovery(STANDBY, change["after"]["definition"]))))), SUPERSEDED_REVIEWED[STANDBY])
        live = RENDERED_LIVE["resources"][STANDBY]["definition"]
        self.assertEqual(G.p3c2_previous(json.loads(live)), json.loads(without_superseded(STANDBY, live)))
        # Written out, not read from the gate.
        self.assertEqual((G.P3C2_STANDBY, G.P3C2_ADDED, G.P3C2_RECORD), (STANDBY, frozenset(SUPERSEDED_STATES), "RecordHealthFailure"))
        self.assertEqual(G.P3C2_READ_RETRY, [{"ErrorEquals": ["States.TaskFailed"], "IntervalSeconds": 2, "MaxAttempts": 2, "BackoffRate": 2}])
        self.assertEqual(sorted(set(G.P3C2_READS.values())), ["arn:aws:states:::aws-sdk:ec2:describeAddresses", "arn:aws:states:::dynamodb:getItem"])

    def test_every_mode_stays_exact(self):
        self.judge(lambda: G.validate_p3c2(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C2 exact updates")
        self.judge(lambda: G.validate_p3c2(p3c1_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C2 machine definition " + GUARD)
        self.judge(lambda: G.validate_p3c1(p3c2_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 exact updates")
        self.judge(lambda: G.validate_p3c(p3c2_plan(), RENDERED_LIVE, GRANTS, CUTOVER), "P3C machine definition " + STANDBY)
        self.judge(lambda: G.validate_p3a8(p3c2_plan(), RENDERED, GRANTS), "P3A8 exact updates")

    def test_anything_else_changing_rejects(self):
        for other in (GUARD, OPEN, CLOSE, "aws_iam_role_policy.runtime_orchestrator", "aws_iam_role_policy.scheduler_runtime_control", BACKSTOP, GROUP,
                      'aws_scheduler_schedule.runtime["ec2_start"]', "aws_instance.demo", "aws_eip.ec2_origin", "aws_db_instance.demo",
                      "aws_ecs_service.api", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3C2 exact updates")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(actions=["delete"], after=None), "P3C2 exact updates")
        self.reject(lambda p: self.change(p, "aws_db_instance.demo").update(actions=["delete", "create"]), "P3C2 exact updates")
        self.reject(lambda p: self.change(p, STANDBY).update(actions=["no-op"]), "P3C2 exact updates")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.new", "mode": "managed", "type": "aws_x", "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}}),
                    "P3C2 exact updates")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3C2 all prior resources represented")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}),
                    "P3C2 all prior resources represented")
        self.reject(lambda p: self.change(p, OPEN)["after"].update(definition="{}"), "P3C2 existing changed " + OPEN)
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "P3C2 existing changed")
        self.reject(lambda p: self.change(p, OPEN).update(after_unknown={"definition": True}), "P3C2 existing unknown/moved")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C2 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "P3C2 existing unknown/moved")
        self.reject(lambda p: self.change(p, STANDBY).update(actions=["delete", "create"]), "P3A3 update action " + STANDBY)

    def test_the_state_p3c1_left_is_required(self):
        for address, today in LEGACY_TODAY.items():
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "P3C2 legacy schedule " + address)
        for address in G.P3C_NEW:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3C2 schedule/rule not ENABLED " + address)
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(no_backstop, "P3C2 backstop missing")
        self.reject(lambda p: None, "P3C2 group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        for address in (OPEN, GUARD, CLOSE):
            definition = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            definition["Comment"] = "another revision"
            self.reject(lambda p, a=address, d=json.dumps(definition): bind_definition(p, a, d), "P3C2 machine definition " + address)

    def test_machine_update_shape(self):
        self.reject(lambda p: self.change(p, STANDBY)["after"].update(name="another"), "P3C2 machine changed fields")
        self.reject(lambda p: self.change(p, STANDBY).update(after_unknown={"definition": True}), "P3A3 update unknown " + STANDBY)
        self.reject(lambda p: resource(p, STANDBY).update(previous_address='aws_sfn_state_machine.runtime["old"]'), "P3A3 update import/move " + STANDBY)
        self.reject(lambda p: self.change(p, STANDBY).update(before={**self.change(p, STANDBY)["before"], "name": "stale"}), "P3A3 update not bound to refreshed state " + STANDBY)
        unreviewed = json.loads(RENDERED_LIVE["resources"][STANDBY]["definition"])
        unreviewed["States"]["RefreshSuperseded"]["Output"] = {"outcome": "done"}
        self.reject(lambda p: self.change(p, STANDBY)["after"].update(definition=json.dumps(unreviewed)), "P3C2 machine reviewed definition")

    def test_the_stored_definition_is_the_one_p3c1_applied(self):
        def keep_end(states):
            states["RefreshSuperseded"] = {"Type": "Succeed", "Output": {"outcome": "refresh-superseded"}}
        self.reject(lambda p: None, "P3C2 added states", stored=p3c2_stored(keep_end))
        def extra(states):
            states["Retired"] = {"Type": "Succeed"}
        self.reject(lambda p: None, "P3C2 added states", stored=p3c2_stored(extra))
        def other_timeout(states):
            states["Release"]["TimeoutSeconds"] = 99
        self.reject(lambda p: None, "P3C2 changed states", stored=p3c2_stored(other_timeout))
        def record_retry(states):
            states["RecordHealthFailure"]["Retry"] = []
        self.reject(lambda p: None, "P3C2 definition changes beyond the reviewed states", stored=p3c2_stored(record_retry))
        # The state before P3-c1 is not this transition's start.
        before_p3c1 = p3c1_stored(STANDBY, source=without_superseded(STANDBY, RENDERED_LIVE["resources"][STANDBY]["definition"]))
        self.reject(lambda p: None, "P3C2 added states", stored=before_p3c1)
        # Already applied: nothing to change.
        self.reject(lambda p: None, "P3C2 machine changed fields", stored=RENDERED_LIVE["resources"][STANDBY]["definition"])

    def test_the_new_content_is_the_reviewed_one(self):
        """A source that differs from the reviewed one in the new states alone: the plan is made to match it, so only the
        gate's reading of the new content can refuse."""
        def edited(edit):
            return p3c1_source(STANDBY, edit)
        cases = {
            "a read retried more": (lambda s: s["ReadSupersedeAddress"]["Retry"][0].update(MaxAttempts=5), "P3C2 added read ReadSupersedeAddress"),
            "a read failing open": (lambda s: s["ReadSupersedeLease"].update(Catch=[{"ErrorEquals": ["States.ALL"], "Next": "SupersededChoice"}]), "P3C2 added read ReadSupersedeLease"),
            "a read of another API": (lambda s: s["ReadSupersedeMode"].update(Resource="arn:aws:states:::aws-sdk:dynamodb:scan"), "P3C2 added read ReadSupersedeMode"),
            "a write among the reads": (lambda s: s["ReadSupersedeRecord"].update(Resource="arn:aws:states:::dynamodb:updateItem"), "P3C2 added read ReadSupersedeRecord"),
            "the classifier failing open": (lambda s: s["ClassifyRefreshConflict"].update(Default="ReadSupersedeMode"), "P3C2 added choice ClassifyRefreshConflict"),
            "the classifier with a second branch": (lambda s: s["ClassifyRefreshConflict"]["Choices"].append({"Condition": "{% true %}", "Next": "ReadSupersedeMode"}), "P3C2 added choice ClassifyRefreshConflict"),
            "the classifier taking any reasons": (lambda s: s["ClassifyRefreshConflict"]["Choices"][0].update(Condition=s["ClassifyRefreshConflict"]["Choices"][0]["Condition"].replace("None, ConditionalCheckFailed, None, None", ".*")), "P3C2 refresh classifier"),
            "the choice failing open": (lambda s: s["SupersededChoice"].update(Default="ReleaseRefreshSuperseded"), "P3C2 added choice SupersededChoice"),
            "the choice with a second branch": (lambda s: s["SupersededChoice"]["Choices"].append({"Condition": "{% true %}", "Next": "RefreshSuperseded"}), "P3C2 added choice SupersededChoice"),
            "a release without the lease fence": (lambda s: s["ReleaseRefreshSuperseded"]["Arguments"]["TransactItems"].pop(), "P3C2 fenced release"),
            "a release that ends elsewhere": (lambda s: s["ReleaseRefreshSuperseded"].update(Next="Done"), "P3C2 fenced release"),
            "another outcome": (lambda s: s["RefreshSuperseded"].update(Output={"outcome": "succeeded"}), "P3C2 superseded end"),
            "an end that is not a success": (lambda s: s["RefreshSuperseded"].update(Type="Pass", Next="Done"), "P3C2 superseded end"),
            "the new catch takes everything": (lambda s: s["RecordHealthFailure"]["Catch"][0].update(ErrorEquals=["States.ALL"]), "P3C2 record catch"),
            "the new catch keeps more": (lambda s: s["RecordHealthFailure"]["Catch"][0]["Assign"].update(extra="{% 1 %}"), "P3C2 record catch"),
            "the catch-all first": (lambda s: s["RecordHealthFailure"]["Catch"].reverse(), "P3C2 record catch"),
        }
        for label, (edit, prefix) in cases.items():
            with self.subTest(label):
                source = edited(edit)
                self.reject(lambda p: None, prefix, rendered=source)

    def test_planned_values_outputs_and_drift(self):
        def planned_missing(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(planned_missing, "P3C2 planned resource coverage", sync=False)
        def planned_other(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == STANDBY)["values"] = {**after(plan, STANDBY), "definition": "{}"}
        self.reject(planned_other, "P3C2 planned value inconsistency", sync=False)
        def output_changed(plan):
            plan["output_changes"]["aws_region"] = {"actions": ["update"], "before": "ap-northeast-1", "after": "us-east-1", "after_unknown": False}
        self.reject(output_changed, "P3C2 output changed")
        def output_snapshot(plan):
            plan["planned_values"].setdefault("outputs", {})["extra"] = {"sensitive": False, "value": "x"}
        self.reject(output_snapshot, "P3C2 output snapshot changed", sync=False)
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=P3C1_SHA + "@30")
        self.reject(lambda p: bind_refreshed(p, LAST_GOOD, {**after(p, LAST_GOOD), "value": "0" * 40}), "P3C1 desired image")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c2_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c2", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                             {"mode": "p3c2", "creates": 0, "changes": 1, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("p3c2", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            self.assertEqual(entry.call("p3c2", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            for other, refusal in (("p3c1", "REJECT P3C1 exact updates"), ("cognito", "REJECT COGNITO machine definition " + STANDBY)):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
                self.assertEqual(code, 1, other)
                self.assertIn(refusal, err)
            code, out, err = entry.call("p3c", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C machine definition", err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c1_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c2", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C2 machine definition " + GUARD, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = cognito_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c2", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C2 exact updates", err)
        self.assertIn("cold-standby-plan-gate.sh p3c2 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


def p3c3_plan(rendered=None, stored=None):
    """#154 on the state P3-c2 left: origin_guard and od_standby update, from the definitions P3-c2 left (or `stored`,
    by address) to the reviewed source (or `rendered`), in place and definition only; everything else no-op. The image
    parameters and the running task definition are those of p3c1_plan."""
    plan = p3c1_plan()
    for address in (GUARD, STANDBY):
        live = RENDERED_LIVE["resources"][address]["definition"]
        values = {**after(plan, address), "definition": (stored or {}).get(address, without_launch_breaker(address, live))}
        bind_refreshed(plan, address, values)
        resource(plan, address)["change"].update(actions=["update"], after={**values, "definition": (rendered or RENDERED_LIVE)["resources"][address]["definition"]}, after_unknown={})
    p3a3_sync(plan)
    return plan


def p3c3_stored(address, edit):
    """The definition P3-c2 left, then an edit of its states."""
    document = json.loads(without_launch_breaker(address, RENDERED_LIVE["resources"][address]["definition"]))
    edit(document["States"])
    return {address: json.dumps(document)}


def day_update(states, name):
    return next(item["Update"] for item in states[name]["Arguments"]["TransactItems"] if item.get("Update", {}).get("Key") == {"pk": {"S": "{% $dayKey %}"}})


def branch(states, target):
    return next(choice for choice in states["Supervision"]["Choices"] if choice["Next"] == target)


def cooldown_path(states):
    return next(choice for choice in states["PathChoice"]["Choices"] if choice["Condition"] == "{% $path='cooldown' %}")


class P3c3Tests(CutoverCase):
    """validate_p3c3 on the exact 0 / 2 / 0 plan over the state P3-c2 left (#154)."""

    def reject(self, mutate, prefix, rendered=None, stored=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = p3c3_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c3(plan, rendered or RENDERED_LIVE, GRANTS, read_back, ignores), prefix)

    def passes(self, plan, read_back=P3C1_READ_BACK):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return G.validate_p3c3(plan, RENDERED_LIVE, GRANTS, read_back)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)


    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = p3c3_plan()
        result = self.passes(plan)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "p3c3", "creates": 0, "changes": 2, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["update"]), sum(a not in (["update"], ["no-op"]) for a in actions)), (2, 0))
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(plan)
        # The origin moved by the runtime: only the allow-listed EIP fields.
        plan = p3c3_plan()
        refreshed = {**after(plan, "aws_eip.ec2_origin"), "instance": "i-0fedcba9876543210", "network_interface": "eni-0fedcba9876543210", "public_ipv4_pool": "amazon"}
        bind_refreshed(plan, "aws_eip.ec2_origin", refreshed)
        plan["resource_drift"] = [{"address": "aws_eip.ec2_origin", "mode": "managed", "type": "aws_eip", "change": {
            "actions": ["update"], "before": {**refreshed, "instance": "i-0123456789abcdef0", "network_interface": "eni-0123456789abcdef0"}, "after": copy.deepcopy(refreshed), "after_unknown": {}}}]
        self.passes(plan)

    def test_the_transition_is_from_p3c2_to_the_reviewed_source(self):
        """Before: the definitions P3-c2 left (main's render). After: the reviewed ones. The gate undoes exactly this change."""
        plan = p3c3_plan()
        for address, main in ((GUARD, P3C1_REVIEWED[GUARD]), (STANDBY, SUPERSEDED_REVIEWED[STANDBY])):
            change = resource(plan, address)["change"]
            # The source also carries #141, #124 and #204 (origin_guard) and #203, P3-c9 and P3-c8 (od_standby), the next
            # transitions: P3c4Tests, P3c5Tests, P3c6Tests, P3c7Tests, P3c9Tests and P3c8Tests.
            self.assertEqual(canonical_digest(without_unheld_spot(address, without_stable_skip(address, without_holder_loss(address, without_health_failures(
                address, without_operator_prepare(address, without_runtime_recovery(address, change["before"]["definition"]))))))), main, address)
            self.assertEqual(canonical_digest(without_unheld_spot(address, without_stable_skip(address, without_holder_loss(address, without_health_failures(
                address, without_operator_prepare(address, without_runtime_recovery(address, change["after"]["definition"]))))))), LAUNCH_BREAKER_REVIEWED[address], address)
            live = RENDERED_LIVE["resources"][address]["definition"]
            self.assertEqual(G.p3c3_previous(address, json.loads(live)), json.loads(without_launch_breaker(address, live)), address)
        # Written out, not read from the gate.
        self.assertEqual((G.P3C3_GUARD, G.P3C3_STANDBY), (GUARD, STANDBY))
        self.assertEqual(G.P3C3_ADDED, {GUARD: frozenset({"LaunchTally"}), STANDBY: frozenset({"ReadCandidateRecord", "ReadCooldownDay", "ReadCooldownHold", "ReadCooldownMode",
                                                                                           "ReadCooldownRecord", "CooldownRecheck", "ReleaseCooldownSuperseded", "CooldownSuperseded"})})
        self.assertEqual(G.P3C3_CHANGED, {GUARD: frozenset({"ReadLaunchDay", "RecordLaunchDay"}),
                                          STANDBY: frozenset({"ReadHold", "Supervision", "RecordCooldown", "ResetCooldown", "PathChoice", "ReadCooldownInstances"})})

    def test_every_mode_stays_exact(self):
        self.judge(lambda: G.validate_p3c3(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C3 exact updates")
        self.judge(lambda: G.validate_p3c3(p3c2_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C3 exact updates")
        self.judge(lambda: G.validate_p3c3(p3c1_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C3 added states ")
        self.judge(lambda: G.validate_p3c2(p3c3_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C2 machine definition " + GUARD)
        self.judge(lambda: G.validate_p3c1(p3c3_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 added states ")
        self.judge(lambda: G.validate_p3c(p3c3_plan(), RENDERED_LIVE, GRANTS, CUTOVER), "P3C machine definition ")

    def test_anything_else_changing_rejects(self):
        for other in (OPEN, CLOSE, 'aws_sfn_state_machine.runtime["ready_check"]', "aws_iam_role_policy.runtime_orchestrator", "aws_iam_role_policy.scheduler_runtime_control",
                      BACKSTOP, GROUP, 'aws_scheduler_schedule.runtime["ec2_start"]', "aws_instance.demo", "aws_eip.ec2_origin", "aws_db_instance.demo",
                      "aws_ecs_service.api", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3C3 exact updates")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(actions=["delete"], after=None), "P3C3 exact updates")
        self.reject(lambda p: self.change(p, "aws_db_instance.demo").update(actions=["delete", "create"]), "P3C3 exact updates")
        for address in (GUARD, STANDBY):
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["no-op"]), "P3C3 exact updates")
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["delete", "create"]), "P3A3 update action " + address)
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.new", "mode": "managed", "type": "aws_x", "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}}),
                    "P3C3 exact updates")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3C3 all prior resources represented")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}),
                    "P3C3 all prior resources represented")
        self.reject(lambda p: self.change(p, OPEN)["after"].update(definition="{}"), "P3C3 existing changed " + OPEN)
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "P3C3 existing changed")
        self.reject(lambda p: self.change(p, OPEN).update(after_unknown={"definition": True}), "P3C3 existing unknown/moved")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C3 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "P3C3 existing unknown/moved")

    def test_the_state_p3c2_left_is_required(self):
        for address, today in LEGACY_TODAY.items():
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "P3C3 legacy schedule " + address)
        for address in G.P3C_NEW:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3C3 schedule/rule not ENABLED " + address)
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(no_backstop, "P3C3 backstop missing")
        self.reject(lambda p: None, "P3C3 group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        for address in (OPEN, CLOSE):
            definition = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            definition["Comment"] = "another revision"
            self.reject(lambda p, a=address, d=json.dumps(definition): bind_definition(p, a, d), "P3C3 machine definition " + address)

    def test_machine_update_shape(self):
        for address in (GUARD, STANDBY):
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(name="another"), "P3C3 machine changed fields " + address)
            self.reject(lambda p, a=address: self.change(p, a).update(after_unknown={"definition": True}), "P3A3 update unknown " + address)
            self.reject(lambda p, a=address: resource(p, a).update(previous_address='aws_sfn_state_machine.runtime["old"]'), "P3A3 update import/move " + address)
            self.reject(lambda p, a=address: self.change(p, a).update(before={**self.change(p, a)["before"], "name": "stale"}), "P3A3 update not bound to refreshed state " + address)
        for address, state in ((GUARD, "LaunchTally"), (STANDBY, "ReadCandidateRecord"), (STANDBY, "CooldownRecheck")):
            unreviewed = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            unreviewed["States"][state]["Comment"] = "unreviewed"
            self.reject(lambda p, a=address, d=json.dumps(unreviewed): self.change(p, a)["after"].update(definition=d), "P3C3 machine reviewed definition " + address)

    def test_the_stored_definitions_are_the_ones_p3c2_left(self):
        def tally_kept(states):
            states["LaunchTally"] = {"Type": "Pass", "Next": "RecordLaunchDay"}
        self.reject(lambda p: None, "P3C3 added states " + GUARD, stored=p3c3_stored(GUARD, tally_kept))
        def extra(states):
            states["Retired"] = {"Type": "Succeed"}
        for address in (GUARD, STANDBY):
            self.reject(lambda p: None, "P3C3 added states " + address, stored=p3c3_stored(address, extra))
        def other_timeout(states):
            states["Release"]["TimeoutSeconds"] = 99
        for address in (GUARD, STANDBY):
            self.reject(lambda p: None, "P3C3 changed states " + address, stored=p3c3_stored(address, other_timeout))
        # A reviewed state that also differs elsewhere than its reviewed piece.
        def launch_retry(states):
            states["RecordLaunchDay"]["Retry"] = []
        self.reject(lambda p: None, "P3C3 definition changes beyond the reviewed states " + GUARD, stored=p3c3_stored(GUARD, launch_retry))
        def cooldown_retry(states):
            states["RecordCooldown"]["Retry"] = []
        self.reject(lambda p: None, "P3C3 definition changes beyond the reviewed states " + STANDBY, stored=p3c3_stored(STANDBY, cooldown_retry))
        def other_branch(states):
            branch(states, "SelectFailback")["Condition"] = "{% false %}"
        self.reject(lambda p: None, "P3C3 definition changes beyond the reviewed states " + STANDBY, stored=p3c3_stored(STANDBY, other_branch))
        # The od_standby P3-c1 applied (before #152) is not this transition's start.
        before_p3c2 = without_superseded(STANDBY, without_launch_breaker(STANDBY, RENDERED_LIVE["resources"][STANDBY]["definition"]))
        self.reject(lambda p: None, "P3C3 added states " + STANDBY, stored={STANDBY: before_p3c2})
        # Already applied: nothing to change.
        for address in (GUARD, STANDBY):
            self.reject(lambda p, a=address: None, "P3C3 machine changed fields " + address, stored={address: RENDERED_LIVE["resources"][address]["definition"]})

    def test_the_new_content_is_the_reviewed_one(self):
        """A source that differs from the reviewed one in the reviewed states alone: the plan is made to match it, so only
        the gate's reading of the new content can refuse."""
        profile = "'" + vars_profile() + "'"
        cases = {
            "the tally assigning another value": (GUARD, lambda s: s["LaunchTally"]["Assign"].update(launchTally="{% {} %}"), "P3C3 launch tally"),
            "the tally going elsewhere": (GUARD, lambda s: s["LaunchTally"].update(Next="Release"), "P3C3 launch tally"),
            "the day read going elsewhere": (GUARD, lambda s: s["ReadLaunchDay"].update(Next="Release"), "P3C3 launch day read"),
            "the day record writing more": (GUARD, lambda s: day_update(s, "RecordLaunchDay").update(UpdateExpression=day_update(s, "RecordLaunchDay")["UpdateExpression"] + ", cooldownUntil=:count"), "P3C3 launch day record"),
            "the day record counting every launch as a failure": (GUARD, lambda s: day_update(s, "RecordLaunchDay")["ExpressionAttributeValues"].update({":failures": {"N": "{% $string($launchTally.count) %}"}}), "P3C3 launch day record"),
            "two day updates": (GUARD, lambda s: s["RecordLaunchDay"]["Arguments"]["TransactItems"].append({"Update": copy.deepcopy(day_update(s, "RecordLaunchDay"))}), "P3C3 day update"),
            "the hold read going elsewhere": (STANDBY, lambda s: s["ReadHold"].update(Next="Release"), "P3C3 hold read"),
            "the candidate read failing open": (STANDBY, lambda s: s["ReadCandidateRecord"].update(Catch=[{"ErrorEquals": ["States.ALL"], "Next": "ActionChoice"}]), "P3C3 candidate read"),
            "the candidate read retried more": (STANDBY, lambda s: s["ReadCandidateRecord"]["Retry"][0].update(MaxAttempts=5), "P3C3 candidate read"),
            "a write as the candidate read": (STANDBY, lambda s: s["ReadCandidateRecord"].update(Resource="arn:aws:states:::dynamodb:updateItem"), "P3C3 candidate read"),
            "the candidate read of another item": (STANDBY, lambda s: s["ReadCandidateRecord"]["Arguments"]["Key"]["pk"].update(S="{% 'instance#' & $holder %}"), "P3C3 candidate read"),
            "a resume that ignores the daily caps": (STANDBY, lambda s: branch(s, "ResumePath").update(Condition=LAUNCH_BREAKER_BEFORE["ResumePath"]), "P3C3 resume condition"),
            "a cooldown without the grace": (STANDBY, lambda s: branch(s, "CooldownPath").update(Condition=branch(s, "CooldownPath")["Condition"].replace("<3000000", "<0")), "P3C3 cooldown condition"),
            "a cooldown naming another profile": (STANDBY, lambda s: branch(s, "CooldownPath").update(Condition=branch(s, "CooldownPath")["Condition"].replace(profile, "'arn:aws:iam::111111111111:instance-profile/foreign'")), "P3C3 cooldown condition"),
            "two resume branches": (STANDBY, lambda s: s["Supervision"]["Choices"].insert(0, copy.deepcopy(branch(s, "ResumePath"))), "P3C3 supervision branch ResumePath"),
            "the cooldown end corrected by a minute": (STANDBY, lambda s: day_update(s, "RecordCooldown").update(ExpressionAttributeValues={":until": {"N": "{% $string($millis()+3540000) %}"}}), "P3C3 cooldown end"),
            "the cooldown end on the day read before the lease": (STANDBY, lambda s: day_update(s, "RecordCooldown")["ExpressionAttributeValues"][":until"].update(N=day_update(s, "RecordCooldown")["ExpressionAttributeValues"][":until"]["N"].replace("$coolDay.", "$day.")), "P3C3 cooldown end"),
            "a grace for a Spot without a record that never ends": (STANDBY, lambda s: branch(s, "CooldownPath").update(Condition=branch(s, "CooldownPath")["Condition"].replace("$toMillis($i.LaunchTime)", "$millis()")), "P3C3 cooldown condition"),
            "the cooldown path skipping the day read": (STANDBY, lambda s: cooldown_path(s).update(Next="ReadCooldownHold"), "P3C3 lease reads order"),
            "the instance read skipping the candidate read": (STANDBY, lambda s: s["ReadCooldownInstances"].update(Next="CooldownRecheck"), "P3C3 lease reads order"),
            "two cooldown paths": (STANDBY, lambda s: s["PathChoice"]["Choices"].insert(0, copy.deepcopy(cooldown_path(s))), "P3C3 cooldown path"),
            "a lease read of another item": (STANDBY, lambda s: s["ReadCooldownDay"]["Arguments"]["Key"]["pk"].update(S="mode"), "P3C3 lease read ReadCooldownDay"),
            "a lease read that is not consistent": (STANDBY, lambda s: s["ReadCooldownMode"]["Arguments"].update(ConsistentRead=False), "P3C3 lease read ReadCooldownMode"),
            "the hold read under the lease assigning another value": (STANDBY, lambda s: s["ReadCooldownHold"]["Assign"].update(coolHold="{% false %}"), "P3C3 lease read ReadCooldownHold"),
            "the candidate read under the lease failing open": (STANDBY, lambda s: s["ReadCooldownRecord"].update(Catch=[{"ErrorEquals": ["States.ALL"], "Next": "CooldownRecheck"}]), "P3C3 lease read ReadCooldownRecord"),
            "the candidate read under the lease of the group read before it": (STANDBY, lambda s: s["ReadCooldownRecord"]["Arguments"]["Key"]["pk"].update(S=s["ReadCandidateRecord"]["Arguments"]["Key"]["pk"]["S"]), "P3C3 lease read ReadCooldownRecord"),
            "a recheck on the reads before the lease": (STANDBY, lambda s: s["CooldownRecheck"]["Choices"][0].update(Condition=branch(s, "CooldownPath")["Condition"]), "P3C3 cooldown recheck"),
            "a recheck that always goes on": (STANDBY, lambda s: s["CooldownRecheck"]["Choices"][0].update(Condition="{% true %}"), "P3C3 cooldown recheck"),
            "a superseded cooldown that fails the run": (STANDBY, lambda s: s["CooldownRecheck"].update(Default="Failure"), "P3C3 cooldown recheck"),
            "a superseded cooldown that keeps the lease": (STANDBY, lambda s: s.update(ReleaseCooldownSuperseded={"Type": "Pass", "Next": "CooldownSuperseded"}), "P3C3 cooldown superseded"),
            "a superseded cooldown reporting another outcome": (STANDBY, lambda s: s["CooldownSuperseded"].update(Output={"outcome": "failed"}), "P3C3 cooldown superseded"),
            "a reset that keeps the failures": (STANDBY, lambda s: day_update(s, "ResetCooldown").update(UpdateExpression=day_update(s, "ResetCooldown")["UpdateExpression"].replace("launchFailures=:zero, ", "")), "P3C3 cooldown reset"),
        }
        for label, (address, edit, prefix) in cases.items():
            with self.subTest(label):
                self.reject(lambda p: None, prefix, rendered=p3c1_source(address, edit))
        # The profile the cooldown names is the one FailbackIdentity names, and only one.
        def two_profiles(states):
            identity = states["FailbackIdentity"]["Choices"][0]
            identity["Condition"] = identity["Condition"].replace("$candidate.InstanceId=$target", "$candidate.InstanceId=$target and ($candidate.IamInstanceProfile.Arn='arn:aws:iam::111111111111:instance-profile/foreign' or true)")
        source = p3c1_source(STANDBY, two_profiles)
        self.reject(lambda p: None, "P3C3 spot instance profile", rendered=source, stored={STANDBY: without_launch_breaker(STANDBY, source["resources"][STANDBY]["definition"])})

    def test_planned_values_outputs_and_drift(self):
        def planned_missing(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(planned_missing, "P3C3 planned resource coverage", sync=False)
        def planned_other(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == GUARD)["values"] = {**after(plan, GUARD), "definition": "{}"}
        self.reject(planned_other, "P3C3 planned value inconsistency", sync=False)
        def output_changed(plan):
            plan["output_changes"]["aws_region"] = {"actions": ["update"], "before": "ap-northeast-1", "after": "us-east-1", "after_unknown": False}
        self.reject(output_changed, "P3C3 output changed")
        def output_snapshot(plan):
            plan["planned_values"].setdefault("outputs", {})["extra"] = {"sensitive": False, "value": "x"}
        self.reject(output_snapshot, "P3C3 output snapshot changed", sync=False)
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=P3C1_SHA + "@30")
        self.reject(lambda p: bind_refreshed(p, LAST_GOOD, {**after(p, LAST_GOOD), "value": "0" * 40}), "P3C1 desired image")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c3_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c3", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                             {"mode": "p3c3", "creates": 0, "changes": 2, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("p3c3", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            self.assertEqual(entry.call("p3c3", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            for other, refusal in (("p3c2", "REJECT P3C2 machine definition " + GUARD), ("p3c1", "REJECT P3C1 added states "), ("cognito", "REJECT COGNITO machine definition ")):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
                self.assertEqual(code, 1, other)
                self.assertIn(refusal, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c2_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c3", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C3 exact updates", err)
        self.assertIn("cold-standby-plan-gate.sh p3c3 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


def p3c4_plan(rendered=None, stored=None):
    """#141 on the state P3-c3 left: origin_guard alone updates, from the definition P3-c3 applied (or `stored`) to the
    reviewed source (or `rendered`), in place and definition only; od_standby and everything else no-op. The image
    parameters and the running task definition are those of p3c1_plan."""
    plan = p3c1_plan()
    standby = {**after(plan, STANDBY), "definition": RENDERED_LIVE["resources"][STANDBY]["definition"]}
    bind_refreshed(plan, STANDBY, standby)
    resource(plan, STANDBY)["change"].update(actions=["no-op"], after_unknown={})
    live = RENDERED_LIVE["resources"][GUARD]["definition"]
    values = {**after(plan, GUARD), "definition": without_unheld_spot(GUARD, live) if stored is None else stored}
    bind_refreshed(plan, GUARD, values)
    resource(plan, GUARD)["change"].update(actions=["update"], after={**values, "definition": (rendered or RENDERED_LIVE)["resources"][GUARD]["definition"]}, after_unknown={})
    p3a3_sync(plan)
    return plan


def p3c4_stored(edit):
    """The definition P3-c3 left, then an edit of its states."""
    document = json.loads(without_unheld_spot(GUARD, RENDERED_LIVE["resources"][GUARD]["definition"]))
    edit(document["States"])
    return json.dumps(document)


def p3c4_rendered(edit):
    """The reviewed source with an edit of the new origin_guard."""
    rendered = copy.deepcopy(RENDERED_LIVE)
    document = json.loads(rendered["resources"][GUARD]["definition"])
    edit(document["States"])
    rendered["resources"][GUARD]["definition"] = json.dumps(document)
    return rendered


class P3c4Tests(CutoverCase):
    """validate_p3c4 on the exact 0 / 1 / 0 plan over the state P3-c3 left (#141)."""

    def reject(self, mutate, prefix, rendered=None, stored=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = p3c4_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c4(plan, rendered or RENDERED_LIVE, GRANTS, read_back, ignores), prefix)

    def passes(self, plan, read_back=P3C1_READ_BACK):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return G.validate_p3c4(plan, RENDERED_LIVE, GRANTS, read_back)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = p3c4_plan()
        result = self.passes(plan)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "p3c4", "creates": 0, "changes": 1, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["update"]), sum(a not in (["update"], ["no-op"]) for a in actions)), (1, 0))
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(plan)

    def test_the_transition_is_from_p3c3_to_the_reviewed_source(self):
        """Before: the definition P3-c3 left. After: the reviewed one. The gate undoes exactly this change."""
        change = resource(p3c4_plan(), GUARD)["change"]
        # The source also carries #124 and #204 (origin_guard), the next transitions: P3c5Tests and P3c7Tests.
        self.assertEqual(canonical_digest(without_stable_skip(GUARD, without_health_failures(GUARD, change["before"]["definition"]))), LAUNCH_BREAKER_REVIEWED[GUARD])
        self.assertEqual(canonical_digest(without_stable_skip(GUARD, without_health_failures(GUARD, change["after"]["definition"]))), UNHELD_SPOT_REVIEWED[GUARD])
        live = RENDERED_LIVE["resources"][GUARD]["definition"]
        self.assertEqual(G.p3c4_previous(json.loads(live)), json.loads(without_unheld_spot(GUARD, live)))
        # Written out, not read from the gate.
        self.assertEqual(G.P3C4_GUARD, GUARD)
        self.assertEqual(G.P3C4_ADDED, frozenset(UNHELD_SPOT_STATES))
        self.assertEqual(G.P3C4_CHANGED, frozenset({"Reconcile", "StablePromotionPolicy"}))

    def test_every_mode_stays_exact(self):
        self.judge(lambda: G.validate_p3c4(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C4 exact updates")
        self.judge(lambda: G.validate_p3c4(p3c3_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C4 machine definition " + STANDBY)
        self.judge(lambda: G.validate_p3c4(p3c2_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C4 machine definition " + STANDBY)
        self.judge(lambda: G.validate_p3c3(p3c4_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C3 exact updates")
        self.judge(lambda: G.validate_p3c2(p3c4_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C2 machine definition " + GUARD)
        self.judge(lambda: G.validate_p3c1(p3c4_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 exact updates")

    def test_anything_else_changing_rejects(self):
        for other in (STANDBY, OPEN, CLOSE, "aws_iam_role_policy.runtime_orchestrator", GROUP, "aws_instance.demo", "aws_eip.ec2_origin", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3C4 exact updates")
        self.reject(lambda p: self.change(p, GUARD).update(actions=["no-op"]), "P3C4 exact updates")
        self.reject(lambda p: self.change(p, GUARD).update(actions=["delete", "create"]), "P3A3 update action " + GUARD)
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3C4 all prior resources represented")
        self.reject(lambda p: self.change(p, OPEN)["after"].update(definition="{}"), "P3C4 existing changed " + OPEN)
        self.reject(lambda p: self.change(p, OPEN).update(after_unknown={"definition": True}), "P3C4 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "P3C4 existing changed")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C4 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "P3C4 existing unknown/moved")
        self.reject(lambda p: self.change(p, GUARD)["after"].update(name="another"), "P3C4 machine changed fields")

    def test_the_reviewed_definition_is_required(self):
        unreviewed = json.loads(RENDERED_LIVE["resources"][GUARD]["definition"])
        unreviewed["States"]["UnheldSpotPolicy"]["Comment"] = "unreviewed"
        self.reject(lambda p: self.change(p, GUARD)["after"].update(definition=json.dumps(unreviewed)), "P3C4 machine reviewed definition")

    def test_the_stored_definition_is_the_one_p3c3_left(self):
        def kept(states):
            states["UnheldSpot"] = {"Type": "Pass", "Next": "ReadUnheldReady"}
        self.reject(lambda p: None, "P3C4 added states", stored=p3c4_stored(kept))
        def extra(states):
            states["Retired"] = {"Type": "Succeed"}
        self.reject(lambda p: None, "P3C4 added states", stored=p3c4_stored(extra))
        def other_timeout(states):
            states["Release"]["TimeoutSeconds"] = 99
        self.reject(lambda p: None, "P3C4 changed states", stored=p3c4_stored(other_timeout))
        def other_branch(states):
            states["Reconcile"]["Choices"][0]["Condition"] = "{% false %}"
        self.reject(lambda p: None, "P3C4 definition changes beyond the reviewed states", stored=p3c4_stored(other_branch))
        def other_stable(states):
            states["StablePromotionPolicy"]["Default"] = "Release"
        self.reject(lambda p: None, "P3C4 definition changes beyond the reviewed states", stored=p3c4_stored(other_stable))
        # The origin_guard P3-c2 left (before #154) is not this transition's start.
        self.reject(lambda p: None, "P3C4 added states", stored=without_launch_breaker(GUARD, without_unheld_spot(GUARD, RENDERED_LIVE["resources"][GUARD]["definition"])))

    def test_the_new_content_is_read_by_the_gate(self):
        def edit(name, field, value):
            return lambda states: states[name].__setitem__(field, value)
        healthy = "$group.Instances[LifecycleState='InService' and HealthStatus='Healthy']"
        cases = [
            ("P3C4 pick", lambda st: st["UnheldSpot"]["Assign"].__setitem__("target", "{% " + healthy + "[1].InstanceId %}")),
            ("P3C4 added read ReadUnheldReady", edit("ReadUnheldReady", "Retry", [])),
            ("P3C4 added read ReadUnheldRecord", lambda st: st["ReadUnheldRecord"]["Catch"][0].__setitem__("Next", "BootstrapPrepare")),
            ("P3C4 added read ReadUnheldPromotion", lambda st: st["ReadUnheldPromotion"]["Arguments"].__setitem__("ConsistentRead", False)),
            ("P3C4 added read ReadUnheldReady", lambda st: st["ReadUnheldReady"]["Arguments"]["Key"]["pk"].__setitem__("S", "{% 'ready#' & $holder %}")),
            ("P3C4 policy", lambda st: st["UnheldSpotPolicy"]["Choices"][0].__setitem__("Condition", st["UnheldSpotPolicy"]["Choices"][0]["Condition"].replace("$count($promotion.times.L[$number(N)>$millis()-1800000])<2", "true"))),
            ("P3C4 policy", edit("UnheldSpotPolicy", "Default", "RecoverUnheld")),
            ("P3C4 recovery request", lambda st: st["RecoverUnheld"]["Assign"].__setitem__("dispatch", "prepare")),
            ("P3C4 recovery request", edit("RecoverUnheld", "Next", "BootstrapGate")),
            ("P3C4 reconcile branch", lambda st: next(c for c in st["Reconcile"]["Choices"] if c["Next"] == "UnheldSpot").__setitem__("Condition", next(c for c in st["Reconcile"]["Choices"] if c["Next"] == "UnheldSpot")["Condition"].replace(" and ($mode.scope.S='rehearsal' or", " or ($mode.scope.S='rehearsal' or"))),
            ("P3C4 reconcile branch", lambda st: next(c for c in st["Reconcile"]["Choices"] if c["Next"] == "UnheldSpot").__setitem__("Condition", next(c for c in st["Reconcile"]["Choices"] if c["Next"] == "UnheldSpot")["Condition"].replace("$count(" + healthy + ")=1 and ", ""))),
            ("P3C4 stable branch", lambda st: st["StablePromotionPolicy"]["Choices"].__setitem__(slice(0, 2), st["StablePromotionPolicy"]["Choices"][1::-1])),
            ("P3C4 stable branch", lambda st: st["StablePromotionPolicy"]["Choices"][1].__setitem__("Condition", "{% $request.recovery='unheld-spot' and $holder!='' %}")),
        ]
        for prefix, change in cases:
            self.reject(lambda p: None, prefix, rendered=p3c4_rendered(change))
        def moved(states):
            choices = states["Reconcile"]["Choices"]
            i = [c["Next"] for c in choices].index("UnheldSpot")
            choices.insert(i + 1, choices.pop(i))
        self.reject(lambda p: None, "P3C4 reconcile branch", rendered=p3c4_rendered(moved))

    def test_the_state_p3c3_left_is_required(self):
        for address, today in LEGACY_TODAY.items():
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "P3C4 legacy schedule " + address)
        for address in G.P3C_NEW:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3C4 schedule/rule not ENABLED " + address)
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(no_backstop, "P3C4 backstop missing")
        self.reject(lambda p: None, "P3C4 group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        for address in (OPEN, STANDBY, CLOSE):
            definition = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            definition["Comment"] = "another revision"
            self.reject(lambda p, a=address, d=json.dumps(definition): bind_definition(p, a, d), "P3C4 machine definition " + address)

    def test_machine_update_shape(self):
        self.reject(lambda p: self.change(p, GUARD).update(after_unknown={"definition": True}), "P3A3 update unknown " + GUARD)
        self.reject(lambda p: resource(p, GUARD).update(previous_address='aws_sfn_state_machine.runtime["old"]'), "P3A3 update import/move " + GUARD)
        self.reject(lambda p: self.change(p, GUARD).update(before={**self.change(p, GUARD)["before"], "name": "stale"}), "P3A3 update not bound to refreshed state " + GUARD)

    def test_planned_values_outputs_and_drift(self):
        def planned_missing(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(planned_missing, "P3C4 planned resource coverage", sync=False)
        def planned_other(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == GUARD)["values"] = {**after(plan, GUARD), "definition": "{}"}
        self.reject(planned_other, "P3C4 planned value inconsistency", sync=False)
        def output_changed(plan):
            plan["output_changes"]["aws_region"] = {"actions": ["update"], "before": "ap-northeast-1", "after": "us-east-1", "after_unknown": False}
        self.reject(output_changed, "P3C4 output changed")
        def output_snapshot(plan):
            plan["planned_values"].setdefault("outputs", {})["extra"] = {"sensitive": False, "value": "x"}
        self.reject(output_snapshot, "P3C4 output snapshot changed", sync=False)
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=P3C1_SHA + "@30")
        self.reject(lambda p: bind_refreshed(p, LAST_GOOD, {**after(p, LAST_GOOD), "value": "0" * 40}), "P3C1 desired image")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c4_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c4", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                             {"mode": "p3c4", "creates": 0, "changes": 1, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("p3c4", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            self.assertEqual(entry.call("p3c4", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            for other, refusal in (("p3c3", "REJECT P3C3 exact updates"), ("cognito", "REJECT COGNITO machine definition " + GUARD)):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
                self.assertEqual(code, 1, other)
                self.assertIn(refusal, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c3_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c4", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C4 machine definition " + STANDBY, err)

    def test_the_cli_takes_the_read_back(self):
        self.assertIn("cold-standby-plan-gate.sh p3c4 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


def p3c5_plan(rendered=None, stored=None):
    """#124 on the state P3-c4 left: origin_guard alone updates, from the definition P3-c4 applied (or `stored`) to the
    reviewed source (or `rendered`), in place and definition only; od_standby and everything else no-op. The image
    parameters and the running task definition are those of p3c1_plan."""
    plan = p3c1_plan()
    standby = {**after(plan, STANDBY), "definition": RENDERED_LIVE["resources"][STANDBY]["definition"]}
    bind_refreshed(plan, STANDBY, standby)
    resource(plan, STANDBY)["change"].update(actions=["no-op"], after_unknown={})
    live = RENDERED_LIVE["resources"][GUARD]["definition"]
    values = {**after(plan, GUARD), "definition": without_stable_skip(GUARD, live) if stored is None else stored}
    bind_refreshed(plan, GUARD, values)
    resource(plan, GUARD)["change"].update(actions=["update"], after={**values, "definition": (rendered or RENDERED_LIVE)["resources"][GUARD]["definition"]}, after_unknown={})
    p3a3_sync(plan)
    return plan


def p3c5_stored(edit):
    """The definition P3-c4 left, then an edit of its states."""
    document = json.loads(without_stable_skip(GUARD, RENDERED_LIVE["resources"][GUARD]["definition"]))
    edit(document["States"])
    return json.dumps(document)


class P3c5Tests(CutoverCase):
    """validate_p3c5 on the exact 0 / 1 / 0 plan over the state P3-c4 left (#124)."""

    def reject(self, mutate, prefix, rendered=None, stored=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = p3c5_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c5(plan, rendered or RENDERED_LIVE, GRANTS, read_back, ignores), prefix)

    def passes(self, plan, read_back=P3C1_READ_BACK):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return G.validate_p3c5(plan, RENDERED_LIVE, GRANTS, read_back)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = p3c5_plan()
        result = self.passes(plan)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "p3c5", "creates": 0, "changes": 1, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["update"]), sum(a not in (["update"], ["no-op"]) for a in actions)), (1, 0))
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(plan)

    def test_the_transition_is_from_p3c4_to_the_reviewed_source(self):
        """Before: the definition P3-c4 left. After: the reviewed one. The gate undoes exactly this change."""
        change = resource(p3c5_plan(), GUARD)["change"]
        # The source also carries #204 (origin_guard), the next transition of origin_guard: P3c7Tests.
        self.assertEqual(canonical_digest(without_health_failures(GUARD, change["before"]["definition"])), UNHELD_SPOT_REVIEWED[GUARD])
        self.assertEqual(canonical_digest(without_health_failures(GUARD, change["after"]["definition"])), STABLE_SKIP_REVIEWED[GUARD])
        live = RENDERED_LIVE["resources"][GUARD]["definition"]
        self.assertEqual(G.p3c5_previous(json.loads(live)), json.loads(without_stable_skip(GUARD, live)))
        # Written out, not read from the gate.
        self.assertEqual(G.P3C5_GUARD, GUARD)
        self.assertEqual(G.P3C5_ADDED, frozenset(STABLE_SKIP_STATES))
        self.assertEqual(G.P3C5_CHANGED, frozenset({"Init", "Dispatch", "ReadHolderRecord", "ClassifyAssociateError"}))
        self.assertEqual((G.P3C5_HOLDER_BEFORE, G.P3C5_HOLDER_AFTER), (STABLE_SKIP_HOLDER_BEFORE, STABLE_SKIP_HOLDER_AFTER))

    def test_every_mode_stays_exact(self):
        self.judge(lambda: G.validate_p3c5(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C5 exact updates")
        self.judge(lambda: G.validate_p3c5(p3c4_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C5 added states")
        self.judge(lambda: G.validate_p3c5(p3c3_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C5 machine definition " + STANDBY)
        self.judge(lambda: G.validate_p3c4(p3c5_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C4 added states")
        self.judge(lambda: G.validate_p3c3(p3c5_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C3 exact updates")
        self.judge(lambda: G.validate_p3c2(p3c5_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C2 machine definition " + GUARD)
        self.judge(lambda: G.validate_p3c1(p3c5_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 exact updates")

    def test_anything_else_changing_rejects(self):
        for other in (STANDBY, OPEN, CLOSE, "aws_iam_role_policy.runtime_orchestrator", GROUP, "aws_instance.demo", "aws_eip.ec2_origin", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3C5 exact updates")
        self.reject(lambda p: self.change(p, GUARD).update(actions=["no-op"]), "P3C5 exact updates")
        self.reject(lambda p: self.change(p, GUARD).update(actions=["delete", "create"]), "P3A3 update action " + GUARD)
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3C5 all prior resources represented")
        self.reject(lambda p: self.change(p, OPEN)["after"].update(definition="{}"), "P3C5 existing changed " + OPEN)
        self.reject(lambda p: self.change(p, OPEN).update(after_unknown={"definition": True}), "P3C5 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "P3C5 existing changed")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C5 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "P3C5 existing unknown/moved")
        self.reject(lambda p: self.change(p, GUARD)["after"].update(name="another"), "P3C5 machine changed fields")

    def test_the_reviewed_definition_is_required(self):
        unreviewed = json.loads(RENDERED_LIVE["resources"][GUARD]["definition"])
        unreviewed["States"]["StableSkipChoice"]["Comment"] = "unreviewed"
        self.reject(lambda p: self.change(p, GUARD)["after"].update(definition=json.dumps(unreviewed)), "P3C5 machine reviewed definition")

    def test_the_stored_definition_is_the_one_p3c4_left(self):
        def kept(states):
            states["SkipStable"] = {"Type": "Pass", "Next": "ReReadTarget"}
        self.reject(lambda p: None, "P3C5 added states", stored=p3c5_stored(kept))
        def extra(states):
            states["Retired"] = {"Type": "Succeed"}
        self.reject(lambda p: None, "P3C5 added states", stored=p3c5_stored(extra))
        def other_timeout(states):
            states["Release"]["TimeoutSeconds"] = 99
        self.reject(lambda p: None, "P3C5 changed states", stored=p3c5_stored(other_timeout))
        def retry_widened(states):
            choice = states["ClassifyAssociateError"]["Choices"][0]
            choice["Condition"] = choice["Condition"].replace(STABLE_SKIP_HOLDER_BEFORE, STABLE_SKIP_HOLDER_AFTER)
        self.reject(lambda p: None, "P3C5 changed states", stored=p3c5_stored(retry_widened))
        def other_init(states):
            states["Init"]["Assign"]["retired"] = ""
        self.reject(lambda p: None, "P3C5 definition changes beyond the reviewed states", stored=p3c5_stored(other_init))
        def other_dispatch(states):
            states["Dispatch"]["Choices"][0]["Next"] = "WaitStable"
        self.reject(lambda p: None, "P3C5 definition changes beyond the reviewed states", stored=p3c5_stored(other_dispatch))
        # The origin_guard P3-c3 left (before #141) is not this transition's start.
        self.reject(lambda p: None, "P3C5 added states", stored=without_unheld_spot(GUARD, without_stable_skip(GUARD, RENDERED_LIVE["resources"][GUARD]["definition"])))

    def test_the_new_content_is_read_by_the_gate(self):
        def condition(name, index, old, new):
            def edit(states):
                choice = states[name]["Choices"][index]
                assert choice["Condition"].count(old) == 1, (name, old)
                choice["Condition"] = choice["Condition"].replace(old, new)
            return edit
        def both(old, new):
            return lambda states: (condition("StableSkipChoice", 0, old, new)(states), condition("StableSkipConfirm", 1, old, new)(states))
        def mark(name, field, value):
            return lambda states: states[name].__setitem__(field, value)
        cases = [
            ("P3C5 skip choice", mark("StableSkipChoice", "Default", "SkipStable")),
            ("P3C5 skip choice", lambda st: st["StableSkipChoice"]["Choices"][0].__setitem__("Next", "ReReadTarget")),
            ("P3C5 skip choice", lambda st: st["StableSkipChoice"]["Choices"].append(dict(st["StableSkipChoice"]["Choices"][0]))),
            ("P3C5 skip condition", both("$millis()-$signalAt<600000", "$millis()-$signalAt<6000000")),
            ("P3C5 skip condition", both("$signalAt>0 and ", "")),
            ("P3C5 skip condition", both(" and $service.PendingCount=0", "")),
            ("P3C5 skip condition", both("$instances[InstanceId=$holder][0].InstanceLifecycle='spot'", "true")),
            ("P3C5 skip condition", both("$request.intent='promote-od' and ", "")),
            ("P3C5 skip condition", both("$number($ready.readyAt.N)>=$number($tickDay.odStartedAt.N)", "true")),
            ("P3C5 skip condition", both(" and $count($addresses)=1", " or $count($addresses)=1")),
            ("P3C5 skip condition", lambda st: [c.__setitem__("Condition", "{% true and " + c["Condition"][3:]) for c in (st["StableSkipChoice"]["Choices"][0], st["StableSkipConfirm"]["Choices"][1])]),
            # Each clause still once, the whole reviewed condition kept, but not where it must start.
            ("P3C5 skip condition", lambda st: [c.__setitem__("Condition", "{% true and " + c["Condition"]) for c in (st["StableSkipChoice"]["Choices"][0], st["StableSkipConfirm"]["Choices"][1])]),
            ("P3C5 skip condition", both(" and $number($ready.validUntil.N)>$millis()", "")),
            ("P3C5 confirm", condition("StableSkipConfirm", 1, " and $service.PendingCount=0", "")),
            ("P3C5 confirm", lambda st: st["StableSkipConfirm"]["Choices"][0].__setitem__("Condition", "{% true %}")),
            ("P3C5 confirm", mark("StableSkipConfirm", "Default", "StableSkipConfirmed")),
            ("P3C5 marks", lambda st: st["SkipStable"]["Assign"].__setitem__("stableSkip", "confirmed")),
            ("P3C5 marks", mark("SkipStable", "Next", "StablePromotionPolicy")),
            ("P3C5 marks", mark("StableSkipRevoked", "Next", "StablePromotionPolicy")),
            ("P3C5 marks", lambda st: st["StableSkipConfirmed"]["Assign"].__setitem__("stableSkip", "pending")),
            ("P3C5 edges", lambda st: st["Init"]["Assign"].__setitem__("stableSkip", "confirmed")),
            ("P3C5 associate retry", condition("ClassifyAssociateError", 0, "$stableSkip = 'confirmed'", "$stableSkip != ''")),
        ]
        for prefix, change in cases:
            self.reject(lambda p: None, prefix, rendered=p3c4_rendered(change))

    def test_the_state_p3c4_left_is_required(self):
        for address, today in LEGACY_TODAY.items():
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "P3C5 legacy schedule " + address)
        for address in G.P3C_NEW:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3C5 schedule/rule not ENABLED " + address)
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(no_backstop, "P3C5 backstop missing")
        self.reject(lambda p: None, "P3C5 group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        for address in (OPEN, STANDBY, CLOSE):
            definition = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            definition["Comment"] = "another revision"
            self.reject(lambda p, a=address, d=json.dumps(definition): bind_definition(p, a, d), "P3C5 machine definition " + address)

    def test_machine_update_shape(self):
        self.reject(lambda p: self.change(p, GUARD).update(after_unknown={"definition": True}), "P3A3 update unknown " + GUARD)
        self.reject(lambda p: resource(p, GUARD).update(previous_address='aws_sfn_state_machine.runtime["old"]'), "P3A3 update import/move " + GUARD)
        self.reject(lambda p: self.change(p, GUARD).update(before={**self.change(p, GUARD)["before"], "name": "stale"}), "P3A3 update not bound to refreshed state " + GUARD)

    def test_planned_values_outputs_and_drift(self):
        def planned_missing(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(planned_missing, "P3C5 planned resource coverage", sync=False)
        def planned_other(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == GUARD)["values"] = {**after(plan, GUARD), "definition": "{}"}
        self.reject(planned_other, "P3C5 planned value inconsistency", sync=False)
        def output_changed(plan):
            plan["output_changes"]["aws_region"] = {"actions": ["update"], "before": "ap-northeast-1", "after": "us-east-1", "after_unknown": False}
        self.reject(output_changed, "P3C5 output changed")
        def output_snapshot(plan):
            plan["planned_values"].setdefault("outputs", {})["extra"] = {"sensitive": False, "value": "x"}
        self.reject(output_snapshot, "P3C5 output snapshot changed", sync=False)
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=P3C1_SHA + "@30")
        self.reject(lambda p: bind_refreshed(p, LAST_GOOD, {**after(p, LAST_GOOD), "value": "0" * 40}), "P3C1 desired image")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c5_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c5", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                             {"mode": "p3c5", "creates": 0, "changes": 1, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("p3c5", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            self.assertEqual(entry.call("p3c5", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            for other, refusal in (("p3c4", "REJECT P3C4 added states"), ("cognito", "REJECT COGNITO machine definition " + GUARD)):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
                self.assertEqual(code, 1, other)
                self.assertIn(refusal, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c4_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c5", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C5 added states", err)

    def test_the_cli_takes_the_read_back(self):
        self.assertIn("cold-standby-plan-gate.sh p3c5 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


TEMPLATE = "aws_launch_template.ecs_spot"
SPOTMIX_SPOT = [{"market_type": "spot", "spot_options": []}]


# The group as the real saved plan of 2026-12-15 02:25 JST (main 629d617, Terraform 1.16.0, AWS provider 6.62.0)
# planned it, masked: the refreshed launch_template reference unchanged in after (the provider keeps it computed), the
# new policy with only its version unknown, on_demand_allocation_strategy and launch_template_name null.
SPOTMIX_REAL = json.loads((HERE / "fixtures/terraform116-provider662-spot-mixed-group.json").read_text())


def spot_mixed_policy():
    """The MixedInstancesPolicy the reviewed source plans, as AWS provider 6.62.0 wrote the new nested block in the
    real plan: the version left out (unknown), unset optional and computed leaves null, spot_instance_pools 0."""
    return copy.deepcopy(SPOTMIX_REAL["after"]["mixed_instances_policy"])


SPOTMIX_SERVICE = "aws_ecs_service.api"
SPOTMIX_AT_REST = {SPOTMIX_SERVICE: {"desired_count": 0, "scheduling_strategy": "DAEMON"}, "aws_instance.demo": {"instance_state": "stopped"},
                   "aws_db_instance.demo": {"status": "stopped"}}


def night_drift(plan, address, before=1):
    """The refresh after day-close against the daytime state P3-c3 left: one capacity the runtime owns, 1 then, now
    the refreshed value (as the real plan of 2026-12-07 22:38 JST showed both)."""
    field = {GROUP: "desired_capacity", SPOTMIX_SERVICE: "desired_count"}[address]
    refreshed = copy.deepcopy(prior_entry(plan, address)["values"])
    return {"address": address, "mode": "managed", "type": address.split(".")[0], "name": address.split(".")[1], "change": {
        "actions": ["update"], "before": {**refreshed, field: before}, "after": refreshed, "after_unknown": {}}}


def rds_night_drift(plan):
    """RDS stopped at 22:30 against the state that recorded it available (allowed by the shared list)."""
    refreshed = copy.deepcopy(prior_entry(plan, "aws_db_instance.demo")["values"])
    return {"address": "aws_db_instance.demo", "mode": "managed", "type": "aws_db_instance", "name": "demo", "change": {
        "actions": ["update"], "before": {**refreshed, "status": "available"}, "after": refreshed, "after_unknown": {}}}


def spot_mixed_plan():
    """#155 Stage 1 on the state P3-c3 left (every definition the reviewed source): the Spot template stops requesting
    Spot itself and the group's launch_template block becomes the MixedInstancesPolicy, both in place; everything else
    no-op. The template and group are as the 2026-12-11 saved plan of main 95ce286 refreshed them (template version 5,
    rebalance off, no instance refresh), with MOCK identifiers."""
    plan = p3c3_plan()
    for address in (GUARD, STANDBY):
        bind_refreshed(plan, address, after(plan, address))
        noop(plan, address)
    template = {"name": "ec-portfolio-demo-ecs-spot", "latest_version": 5, "default_version": 1, "instance_type": "t3a.medium",
                "instance_market_options": copy.deepcopy(SPOTMIX_SPOT), "user_data": "IyEvYmluL2Jhc2gK", "block_device_mappings": []}
    arn = after(plan, GROUP)["arn"]
    group = {**copy.deepcopy(SPOTMIX_REAL["before"]), "arn": arn}
    bind_refreshed(plan, TEMPLATE, template)
    bind_refreshed(plan, GROUP, group)
    # Made at rest, after day-close: the API service (DAEMON) at 0, the On-Demand host and RDS stopped.
    for address, values in SPOTMIX_AT_REST.items():
        bind_refreshed(plan, address, {**prior_entry(plan, address)["values"], **values})
    resource(plan, TEMPLATE)["change"].update(actions=["update"], after={**{k: v for k, v in template.items() if k != "latest_version"}, "instance_market_options": []},
                                              after_unknown={"latest_version": True, "block_device_mappings": [], "instance_market_options": []})
    resource(plan, GROUP)["change"].update(actions=SPOTMIX_REAL["actions"], after={**copy.deepcopy(SPOTMIX_REAL["after"]), "arn": arn},
                                           after_unknown=copy.deepcopy(SPOTMIX_REAL["after_unknown"]))
    # The source the plan was made from: the group's configuration as the real plan recorded it.
    plan["configuration"]["root_module"]["resources"] = [r for r in plan["configuration"]["root_module"]["resources"] if r["address"] != GROUP] + [
        {"address": GROUP, "mode": "managed", "type": "aws_autoscaling_group", "name": "ecs_spot", "provider_config_key": "aws",
         "expressions": copy.deepcopy(SPOTMIX_REAL["expressions"])}]
    plan["output_changes"]["ecs_spot_launch_template_version"] = {"actions": ["update"], "before": 5, "after_unknown": True}
    spotmix_sync(plan)
    return plan


def spotmix_sync(plan):
    """The planned values of the resources, and the planned outputs: the prior ones, the template version unknown."""
    p3a3_sync(plan)
    plan["planned_values"]["outputs"]["ecs_spot_launch_template_version"] = {"sensitive": False}


def drop_unknown(plan, *path):
    """Marks one leaf of the group's MixedInstancesPolicy known: its after_unknown entry removed."""
    node = resource(plan, GROUP)["change"]["after_unknown"]["mixed_instances_policy"][0]
    for step in path[:-1]:
        node = node[step][0]
    del node[path[-1]]


def mark_unknown(plan, *path):
    """Marks one leaf of the group's MixedInstancesPolicy unknown, as a provider may plan it: its after_unknown entry
    true and the value left out of after."""
    change = resource(plan, GROUP)["change"]
    unknown, value = change["after_unknown"]["mixed_instances_policy"][0], change["after"]["mixed_instances_policy"][0]
    for step in path[:-1]:
        unknown, value = unknown[step][0], value[step][0]
    unknown[path[-1]] = True
    value.pop(path[-1], None)


class SpotMixedTests(CutoverCase):
    """validate_spot_mixed on the exact 0 / 2 / 0 plan over the state P3-c3 left (#155 Stage 1)."""

    def reject(self, mutate, prefix, rendered=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = spot_mixed_plan()
        mutate(plan)
        if sync:
            spotmix_sync(plan)
        self.judge(lambda: G.validate_spot_mixed(plan, rendered or RENDERED_LIVE, GRANTS, read_back, ignores), prefix)

    def passes(self, plan, read_back=P3C1_READ_BACK):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return G.validate_spot_mixed(plan, RENDERED_LIVE, GRANTS, read_back)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    def policy(self, plan):
        return self.change(plan, GROUP)["after"]["mixed_instances_policy"][0]

    def distribution(self, plan):
        return self.policy(plan)["instances_distribution"][0]

    def launch(self, plan):
        return self.policy(plan)["launch_template"][0]

    def bound(self, plan, address, **values):
        """The refreshed value and the plan both carry the edit (a different state, not a different plan)."""
        before = {**self.change(plan, address)["before"], **values}
        planned, unknown, actions = {**self.change(plan, address)["after"], **values}, self.change(plan, address)["after_unknown"], self.change(plan, address)["actions"]
        bind_refreshed(plan, address, before)
        self.change(plan, address).update(after=planned, after_unknown=unknown, actions=actions)

    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = spot_mixed_plan()
        result = self.passes(plan)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "instance_types", "spot_allocation_strategy", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "spot-mixed", "creates": 0, "changes": 2, "destroys": 0, "instance_types": ["t3a.medium", "t3.medium"],
                          "spot_allocation_strategy": "price-capacity-optimized", "desired_image_sha": P3C1_SHA, "desired_version": 31})
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["update"]), sum(a not in (["update"], ["no-op"]) for a in actions)), (2, 0))
        self.assertEqual({r["address"] for r in plan["resource_changes"] if r["change"]["actions"] == ["update"]}, {TEMPLATE, GROUP})
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(plan)
        # The origin moved by the runtime (a Spot reclaim, an On-Demand failover): only the allow-listed EIP fields.
        plan = spot_mixed_plan()
        refreshed = {**after(plan, "aws_eip.ec2_origin"), "instance": "i-0fedcba9876543210", "network_interface": "eni-0fedcba9876543210", "public_ipv4_pool": "amazon"}
        bind_refreshed(plan, "aws_eip.ec2_origin", refreshed)
        plan["resource_drift"] = [{"address": "aws_eip.ec2_origin", "mode": "managed", "type": "aws_eip", "change": {
            "actions": ["update"], "before": {**refreshed, "instance": "i-0123456789abcdef0", "network_interface": "eni-0123456789abcdef0"}, "after": copy.deepcopy(refreshed), "after_unknown": {}}}]
        self.passes(plan)

    def test_the_contract_is_written_out(self):
        self.assertEqual((G.SPOTMIX_TEMPLATE, G.SPOTMIX_GROUP, G.SPOTMIX_OUTPUT, G.SPOTMIX_VERSION, G.SPOTMIX_NAME), (TEMPLATE, GROUP, "ecs_spot_launch_template_version", 5, "ec-portfolio-demo-ecs-spot"))
        self.assertEqual(G.SPOTMIX_TYPES, ["t3a.medium", "t3.medium"])
        self.assertEqual(G.SPOTMIX_DISTRIBUTION, {"on_demand_base_capacity": 0, "on_demand_percentage_above_base_capacity": 0, "spot_allocation_strategy": "price-capacity-optimized"})
        self.assertEqual(G.SPOTMIX_MARKET, SPOTMIX_SPOT)
        self.assertEqual(G.SPOTMIX_UNKNOWN, "/mixed_instances_policy/0/launch_template/0/launch_template_specification/0/version")
        self.assertEqual(G.SPOTMIX_COMPUTED, {"/mixed_instances_policy/0/instances_distribution/0/on_demand_allocation_strategy": "prioritized",
                                              "/mixed_instances_policy/0/instances_distribution/0/spot_instance_pools": 0,
                                              "/mixed_instances_policy/0/launch_template/0/launch_template_specification/0/launch_template_name": "ec-portfolio-demo-ecs-spot"})

    def test_the_source_is_the_contract(self):
        """compute_spot.tf as committed: the template requests no Spot itself, and the group's one MixedInstancesPolicy
        is the gate's contract, with no launch_template block, no instance refresh and rebalance off."""
        _, blocks = ORIGINAL.exporter.body((ORIGINAL.exporter.DEMO / "compute_spot.tf").read_text())
        def one(kind, name):
            found = [contents for block, labels, contents in blocks if block == "resource" and labels == [kind, name]]
            self.assertEqual(len(found), 1, name)
            return found[0]
        nested = lambda contents, name: [inner for block, labels, inner in contents[1] if block == name]
        template = one("aws_launch_template", "ecs_spot")
        self.assertEqual((template[0]["instance_type"], nested(template, "instance_market_options")), ('"t3a.medium"', []))
        group = one("aws_autoscaling_group", "ecs_spot")
        self.assertEqual((group[0]["capacity_rebalance"], group[0]["vpc_zone_identifier"]), ("false", "[aws_subnet.public_app.id]"))
        self.assertEqual((nested(group, "launch_template"), nested(group, "instance_refresh"), nested(group, "warm_pool")), ([], [], []))
        policies = nested(group, "mixed_instances_policy")
        self.assertEqual(len(policies), 1)
        self.assertEqual(policies[0][0], {})
        distribution, launch = nested(policies[0], "instances_distribution"), nested(policies[0], "launch_template")
        self.assertEqual([d[0] for d in distribution], [{"on_demand_base_capacity": "0", "on_demand_percentage_above_base_capacity": "0", "spot_allocation_strategy": '"price-capacity-optimized"'}])
        self.assertEqual(len(launch), 1)
        self.assertEqual([s[0] for s in nested(launch[0], "launch_template_specification")],
                         [{"launch_template_id": "aws_launch_template.ecs_spot.id", "version": "tostring(aws_launch_template.ecs_spot.latest_version)"}])
        self.assertEqual([o for o in nested(launch[0], "override")], [({"instance_type": '"t3a.medium"'}, []), ({"instance_type": '"t3.medium"'}, [])])
        self.assertEqual(sorted(block for block, _, _ in launch[0][1]), ["launch_template_specification", "override", "override"])

    def test_computed_settings_and_empty_values(self):
        """Each setting left to AWS may be null (as provider 6.62.0 planned it), unknown, or known with its one value;
        unset optional ones may be null, "" or []."""
        plan = spot_mixed_plan()
        computed = (("instances_distribution", "on_demand_allocation_strategy"), ("instances_distribution", "spot_instance_pools"),
                    ("launch_template", "launch_template_specification", "launch_template_name"))
        self.assertEqual((self.distribution(plan)["on_demand_allocation_strategy"], self.distribution(plan)["spot_instance_pools"],
                          self.launch(plan)["launch_template_specification"][0]["launch_template_name"]), (None, 0, None))
        self.passes(plan)
        self.distribution(plan).update(on_demand_allocation_strategy="prioritized", spot_max_price="")
        self.launch(plan)["launch_template_specification"][0]["launch_template_name"] = "ec-portfolio-demo-ecs-spot"
        for entry in self.launch(plan)["override"]:
            entry.update(weighted_capacity="", instance_requirements=None)
        self.change(plan, TEMPLATE)["after"]["instance_market_options"] = None
        spotmix_sync(plan)
        self.passes(plan)
        plan = spot_mixed_plan()
        for path in computed:
            mark_unknown(plan, *path)
        spotmix_sync(plan)
        self.passes(plan)
        for path, other in zip(computed, ("lowest-price", 2, "ec-portfolio-demo-other")):
            def known(p, path=path, other=other):
                node = self.policy(p)
                for step in path[:-1]:
                    node = node[step][0]
                node[path[-1]] = other
            self.reject(known, "SPOTMIX group computed /mixed_instances_policy/0/" + "/0/".join(path))

    def test_anything_else_changing_rejects(self):
        for other in (OPEN, CLOSE, GUARD, STANDBY, 'aws_sfn_state_machine.runtime["ready_check"]', "aws_iam_role_policy.runtime_orchestrator", BACKSTOP,
                      'aws_scheduler_schedule.runtime["ec2_start"]', "aws_instance.demo", "aws_eip.ec2_origin", "aws_db_instance.demo", "aws_ecs_service.api", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "SPOTMIX exact updates")
        for address in (TEMPLATE, GROUP):
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["no-op"]), "SPOTMIX exact updates")
        self.reject(lambda p: self.change(p, TEMPLATE).update(actions=["delete", "create"]), "SPOTMIX template update in place")
        self.reject(lambda p: self.change(p, GROUP).update(actions=["create", "delete"]), "SPOTMIX group update in place")
        self.reject(lambda p: self.change(p, TEMPLATE).update(importing={"id": "lt-MOCK"}), "SPOTMIX template update in place")
        self.reject(lambda p: resource(p, GROUP).update(previous_address="aws_autoscaling_group.old"), "SPOTMIX group update in place")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.new", "mode": "managed", "type": "aws_x", "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}}),
                    "SPOTMIX exact updates")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "SPOTMIX all prior resources represented")
        self.reject(lambda p: self.change(p, OPEN)["after"].update(definition="{}"), "SPOTMIX existing changed " + OPEN)
        self.reject(lambda p: self.change(p, OPEN).update(after_unknown={"definition": True}), "SPOTMIX existing unknown/moved")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "SPOTMIX existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "SPOTMIX existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "SPOTMIX existing changed")

    def test_the_state_p3c3_left_is_required(self):
        """Every definition the reviewed source (P3-c3 applied), the P3-c state, and the group's desired_capacity left to the runtime."""
        def p3c3_not_applied(plan):
            previous = without_launch_breaker(GUARD, RENDERED_LIVE["resources"][GUARD]["definition"])
            bind_refreshed(plan, GUARD, {**after(plan, GUARD), "definition": previous})
        self.reject(p3c3_not_applied, "SPOTMIX machine definition " + GUARD)
        for address, today in list(LEGACY_TODAY.items())[:1]:
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "SPOTMIX legacy schedule " + address)
        self.reject(lambda p: None, "SPOTMIX group desired owner", ignores=["[desired_capacity]", "[min_size]"])

    def test_template_update(self):
        t = TEMPLATE
        self.reject(lambda p: self.change(p, t)["after"].update(instance_type="t3.medium"), "SPOTMIX template changed fields")
        self.reject(lambda p: self.change(p, t)["after"].update(user_data="other"), "SPOTMIX template changed fields")
        self.reject(lambda p: self.change(p, t)["after"].update(instance_market_options=copy.deepcopy(SPOTMIX_SPOT)), "SPOTMIX template changed fields")
        self.reject(lambda p: self.bound(p, t, instance_market_options=[{"market_type": "capacity-block", "spot_options": []}]), "SPOTMIX template changed fields")
        self.reject(lambda p: self.change(p, t)["before"].update(instance_market_options=[{"market_type": "capacity-block", "spot_options": []}]) or
                    bind_refreshed_keep(p, t), "SPOTMIX template market")
        self.reject(lambda p: self.change(p, t)["after"].update(instance_market_options=[{"market_type": "spot", "spot_options": [{"max_price": "0.01"}]}]), "SPOTMIX template market")
        for version in (4, 6):
            self.reject(lambda p, v=version: self.change(p, t)["before"].update(latest_version=v) or bind_refreshed_keep(p, t), "SPOTMIX template version")
        self.reject(lambda p: self.change(p, t)["after"].update(latest_version=6), "SPOTMIX template version")
        self.reject(lambda p: self.change(p, t).update(after={**self.change(p, t)["after"], "latest_version": 6}, after_unknown={}), "SPOTMIX template unknown")
        self.reject(lambda p: self.change(p, t)["after_unknown"].update(user_data=True), "SPOTMIX template unknown")
        self.reject(lambda p: self.change(p, t)["before"].update(latest_version=4), "SPOTMIX template not bound to refreshed state")
        self.reject(lambda p: self.bound(p, t, name="ec-portfolio-demo-other"), "SPOTMIX template identity")

    def test_group_update(self):
        g = GROUP
        for key, value in (("capacity_rebalance", True), ("min_size", 1), ("max_size", 3), ("vpc_zone_identifier", ["subnet-MOCK", "subnet-OTHER"]),
                           ("instance_refresh", [{"strategy": "Rolling", "preferences": [], "triggers": []}]), ("health_check_type", "ELB")):
            self.reject(lambda p, k=key, v=value: self.change(p, g)["after"].update({k: v}), "SPOTMIX group changed fields")
        # The update setting a capacity is refused before the field comparison: the group stays at rest.
        self.reject(lambda p: self.change(p, g)["after"].update(desired_capacity=1), "SPOTMIX group desired")
        # The provider carries the refreshed reference unchanged; a plan that empties, drops or moves it is another update.
        plan = spot_mixed_plan()
        self.assertEqual(self.change(plan, g)["after"]["launch_template"], self.change(plan, g)["before"]["launch_template"])
        self.assertEqual(self.change(plan, g)["after"]["launch_template"], [{"id": "lt-MOCK", "name": "ec-portfolio-demo-ecs-spot", "version": "5"}])
        for reference in ([], None, [{"id": "lt-MOCK", "name": "ec-portfolio-demo-ecs-spot", "version": "6"}], [{"id": "lt-other", "name": "ec-portfolio-demo-ecs-spot", "version": "5"}],
                          [{"id": "lt-MOCK", "name": "other", "version": "5"}], [{"id": "lt-MOCK"}]):
            self.reject(lambda p, r=reference: self.change(p, g)["after"].update(launch_template=copy.deepcopy(r)), "SPOTMIX group changed fields")
        self.reject(lambda p: self.change(p, g)["after"].pop("launch_template"), "SPOTMIX group changed fields")
        for key, value in (("capacity_rebalance", True), ("max_size", 3), ("min_size", 1), ("instance_refresh", [{"strategy": "Rolling"}])):
            self.reject(lambda p, k=key, v=value: self.bound(p, g, **{k: v}), "SPOTMIX group settings")
        # Another refreshed reference, carried unchanged into after: not the version 5 of the template the group runs.
        for reference in ([{"id": "lt-MOCK", "name": "ec-portfolio-demo-ecs-spot", "version": "4"}], [{"id": "lt-MOCK", "name": "other", "version": "5"}],
                          [{"id": "", "name": "ec-portfolio-demo-ecs-spot", "version": "5"}], [{"id": "lt-MOCK", "name": "ec-portfolio-demo-ecs-spot", "version": "5", "x": 1}],
                          [{"id": "lt-MOCK", "name": "ec-portfolio-demo-ecs-spot", "version": "5"}] * 2, ["lt-MOCK"], []):
            self.reject(lambda p, r=reference: self.bound(p, g, launch_template=copy.deepcopy(r)), "SPOTMIX group template reference")
        def policy_before(plan):
            policy = spot_mixed_policy()
            policy[0]["launch_template"][0]["override"].pop()
            self.change(plan, g)["before"]["mixed_instances_policy"] = policy
            bind_refreshed_keep(plan, g)
        self.reject(policy_before, "SPOTMIX group template reference")
        self.reject(lambda p: self.change(p, g)["before"].update(desired_capacity=1), "SPOTMIX group not bound to refreshed state")

    def test_group_unknown(self):
        def known_version(plan):
            drop_unknown(plan, "launch_template", "launch_template_specification", "version")
            self.launch(plan)["launch_template_specification"][0]["version"] = "6"
        self.reject(known_version, "SPOTMIX group unknown")
        self.reject(lambda p: self.change(p, GROUP)["after_unknown"].update(min_size=True), "SPOTMIX group unknown")
        self.reject(lambda p: self.change(p, GROUP)["after_unknown"]["mixed_instances_policy"][0]["instances_distribution"][0].update(spot_max_price=True), "SPOTMIX group unknown")
        self.reject(lambda p: self.launch(p)["launch_template_specification"][0].update(version="5"), "SPOTMIX template specification")
        # The carried reference is known: none of it may be left to the apply.
        for unknown in ([{"version": True}], [{"id": True}], True):
            self.reject(lambda p, u=unknown: self.change(p, GROUP)["after_unknown"].update(launch_template=u), "SPOTMIX group unknown")

    def test_configuration(self):
        """The source the plan was made from: no top-level launch_template or launch configuration, and the policy on
        the template's id and latest version."""
        expressions = lambda p: configuration(p, GROUP)["expressions"]
        specification = lambda p: expressions(p)["mixed_instances_policy"][0]["launch_template"][0]["launch_template_specification"][0]
        self.assertNotIn("launch_template", SPOTMIX_REAL["expressions"])
        self.reject(lambda p: expressions(p).update(launch_template=[{"id": {"references": [TEMPLATE + ".id", TEMPLATE]}, "version": {"constant_value": "5"}}]),
                    "SPOTMIX configuration launch_template")
        self.reject(lambda p: expressions(p).update(launch_configuration={"constant_value": "ec-portfolio-demo-ecs-spot"}), "SPOTMIX configuration launch_template")
        self.reject(lambda p: configuration(p, GROUP).pop("expressions"), "SPOTMIX configuration launch_template")
        self.reject(lambda p: expressions(p).pop("mixed_instances_policy"), "SPOTMIX configuration template specification")
        self.reject(lambda p: expressions(p)["mixed_instances_policy"].append({}), "SPOTMIX configuration template specification")
        self.reject(lambda p: specification(p).update(version={"constant_value": "5"}), "SPOTMIX configuration template specification")
        self.reject(lambda p: specification(p).update(launch_template_id={"references": ["aws_launch_template.other.id", "aws_launch_template.other"]}),
                    "SPOTMIX configuration template specification")
        self.reject(lambda p: specification(p).update(launch_template_name={"constant_value": "ec-portfolio-demo-ecs-spot"}), "SPOTMIX configuration template specification")

    def test_after_the_apply_the_gate_refuses(self):
        """The refresh after the apply, as provider 6.62.0 reads it (resourceGroupRead sets launch_template to nil when
        AWS returns no top-level LaunchTemplate): the group on the policy, version "6", no top-level reference; the
        template at version 6 without market options. This step is done there: a second plan on it is refused, whether
        it plans nothing or still carries this update."""
        def applied(plan):
            policy = spot_mixed_policy()
            policy[0]["instances_distribution"][0]["on_demand_allocation_strategy"] = "prioritized"
            policy[0]["launch_template"][0]["launch_template_specification"][0].update(launch_template_name="ec-portfolio-demo-ecs-spot", version="6")
            return {**self.change(plan, GROUP)["before"], "launch_template": [], "mixed_instances_policy": policy}
        def converged(plan):
            group = applied(plan)
            template = {**self.change(plan, TEMPLATE)["before"], "latest_version": 6, "instance_market_options": []}
            for address, values in ((GROUP, group), (TEMPLATE, template)):
                bind_refreshed(plan, address, values)
                noop(plan, address)
            plan["output_changes"]["ecs_spot_launch_template_version"] = {"actions": ["no-op"], "before": 6, "after": 6, "after_unknown": False}
        self.reject(converged, "SPOTMIX exact updates")
        self.reject(lambda p: self.change(p, GROUP).update(before=applied(p)) or bind_refreshed_keep(p, GROUP), "SPOTMIX group")

    def test_policy(self):
        self.reject(lambda p: self.change(p, GROUP)["after"]["mixed_instances_policy"].append(copy.deepcopy(self.policy(p))), "SPOTMIX policy shape")
        self.reject(lambda p: self.policy(p).update(extra=[]), "SPOTMIX policy shape")
        self.reject(lambda p: self.change(p, GROUP)["after"].update(mixed_instances_policy=[]), "SPOTMIX group changed fields")
        for key, value in (("on_demand_base_capacity", 1), ("on_demand_percentage_above_base_capacity", 100), ("on_demand_percentage_above_base_capacity", 50),
                           ("spot_allocation_strategy", "capacity-optimized"), ("spot_allocation_strategy", "lowest-price"), ("spot_allocation_strategy", None)):
            self.reject(lambda p, k=key, v=value: self.distribution(p).update({k: v}), "SPOTMIX distribution")
        self.reject(lambda p: self.policy(p)["instances_distribution"].append({}), "SPOTMIX distribution")
        self.reject(lambda p: self.distribution(p).update(spot_max_price="0.05"), "SPOTMIX distribution extras")
        self.reject(lambda p: self.distribution(p).update(spot_max_price_percentage_over_lowest_price=10), "SPOTMIX distribution extras")
        self.reject(lambda p: self.launch(p).update(extra=[]), "SPOTMIX launch shape")
        self.reject(lambda p: self.policy(p)["launch_template"].append(copy.deepcopy(self.launch(p))), "SPOTMIX launch shape")
        for specification in ([{"launch_template_id": "lt-other"}], [{"launch_template_id": "lt-MOCK", "launch_template_x": "y"}], [{"launch_template_id": "lt-MOCK"}] * 2, []):
            self.reject(lambda p, s=specification: self.launch(p).update(launch_template_specification=copy.deepcopy(s)), "SPOTMIX template specification")
        for types in (["t3a.medium"], ["t3.medium", "t3a.medium"], ["t3a.medium", "t3.medium", "t3.large"], ["t3a.medium", "t3.large"], []):
            self.reject(lambda p, k=types: self.launch(p).update(override=[{"instance_type": kind, "weighted_capacity": None} for kind in k]), "SPOTMIX instance types")
        self.reject(lambda p: self.launch(p)["override"][1].update(weighted_capacity="2"), "SPOTMIX override extras")
        self.reject(lambda p: self.launch(p)["override"][0].update(launch_template_specification=[{"launch_template_id": "lt-other"}]), "SPOTMIX override extras")
        self.reject(lambda p: self.launch(p)["override"][0].update(instance_requirements=[{"vcpu_count": [{"min": 2}]}]), "SPOTMIX override extras")

    def test_outputs_planned_values_and_drift(self):
        version = "ecs_spot_launch_template_version"
        self.reject(lambda p: p["output_changes"].update({version: {"actions": ["no-op"], "before": 5, "after": 5, "after_unknown": False}}), "SPOTMIX version output")
        self.reject(lambda p: p["output_changes"][version].update(before=4), "SPOTMIX version output")
        self.reject(lambda p: p["output_changes"][version].update(after=6, after_unknown=False), "SPOTMIX version output")
        self.reject(lambda p: p["output_changes"].pop(version), "SPOTMIX version output")
        self.reject(lambda p: p["output_changes"]["ecs_spot_launch_template_id"].update(actions=["update"], after="lt-other"), "SPOTMIX output changed")
        self.reject(lambda p: p["output_changes"]["ecs_spot_launch_template_id"].update(after_unknown=True), "SPOTMIX output changed")
        def snapshot(plan):
            spotmix_sync(plan)
            plan["planned_values"]["outputs"]["ecs_spot_launch_template_id"] = {"sensitive": False, "value": "lt-other"}
        self.reject(snapshot, "SPOTMIX output snapshot changed", sync=False)
        def version_known(plan):
            spotmix_sync(plan)
            plan["planned_values"]["outputs"][version] = {"sensitive": False, "value": 6}
        self.reject(version_known, "SPOTMIX output snapshot changed", sync=False)
        def planned_missing(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != GROUP]
        self.reject(planned_missing, "SPOTMIX planned resource coverage", sync=False)
        def planned_other(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == GROUP)["values"] = {**after(plan, GROUP), "max_size": 3}
        self.reject(planned_other, "SPOTMIX planned value inconsistency", sync=False)
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=P3C1_SHA + "@30")

    def test_the_night_plan_at_rest(self):
        """Planned after day-close: the state already at rest (no drift), the two night drifts together with the shared
        ones, and each night drift alone (the state may have recorded the group launching before the service ran)."""
        self.passes(spot_mixed_plan())
        plan = spot_mixed_plan()
        plan["resource_drift"] = [night_drift(plan, GROUP), night_drift(plan, SPOTMIX_SERVICE), rds_night_drift(plan), backstop_drift(plan), desired_drift(plan)]
        result = self.passes(plan)
        self.assertEqual((result["changes"], result["desired_version"]), (2, 31))
        for address in (GROUP, SPOTMIX_SERVICE):
            plan = spot_mixed_plan()
            plan["resource_drift"] = [night_drift(plan, address)]
            self.passes(plan)

    def test_the_night_drift_is_exact(self):
        def drift(address, before=1, **edits):
            def mutate(p):
                item = night_drift(p, address, before)
                for key, value in edits.items():
                    if key == "change":
                        item["change"].update(value)
                    else:
                        item[key] = value
                p["resource_drift"].append(item)
            return mutate
        def refreshed(address, **values):
            return lambda p: bind_refreshed(p, address, {**prior_entry(p, address)["values"], **values})
        both = lambda *steps: lambda p: [step(p) for step in steps]
        # Another direction or value.
        self.reject(both(lambda p: self.bound(p, GROUP, desired_capacity=1), drift(GROUP, before=0)), "SPOTMIX group desired")
        self.reject(both(refreshed(SPOTMIX_SERVICE, desired_count=1), drift(SPOTMIX_SERVICE, before=0)), "SPOTMIX night drift desired_count")
        self.reject(drift(GROUP, before=2), "SPOTMIX night drift desired_capacity")
        self.reject(drift(SPOTMIX_SERVICE, before=2), "SPOTMIX night drift desired_count")
        self.reject(both(lambda p: self.bound(p, GROUP, desired_capacity=2), drift(GROUP)), "SPOTMIX group desired")
        self.reject(both(refreshed(SPOTMIX_SERVICE, desired_count=2), drift(SPOTMIX_SERVICE)), "SPOTMIX night drift desired_count")
        self.reject(drift(GROUP, before=0), "SPOTMIX night drift desired_capacity")
        # Another field with it, or another resource.
        def extra(address, key, value):
            def mutate(p):
                item = night_drift(p, address)
                item["change"]["before"][key] = value
                p["resource_drift"].append(item)
            return mutate
        self.reject(extra(GROUP, "max_size", 3), "SPOTMIX night drift desired_capacity")
        self.reject(extra(SPOTMIX_SERVICE, "task_definition", "ec-portfolio-demo-api:1"), "SPOTMIX night drift desired_count")
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(both(drift(GROUP), lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD))), "PG4 unexpected drift")
        # Not bound to the refreshed state, or not a plain update.
        def unbound(address):
            def mutate(p):
                item = night_drift(p, address)
                item["change"]["after"]["name"] = "other"
                item["change"]["before"]["name"] = "other"
                p["resource_drift"].append(item)
            return mutate
        self.reject(unbound(GROUP), "SPOTMIX night drift refreshed binding")
        self.reject(unbound(SPOTMIX_SERVICE), "SPOTMIX night drift refreshed binding")
        self.reject(drift(GROUP, change={"actions": ["delete", "create"]}), "SPOTMIX night drift action/unknown")
        self.reject(drift(GROUP, change={"after_unknown": {"desired_capacity": True}}), "SPOTMIX night drift action/unknown")
        self.reject(drift(SPOTMIX_SERVICE, change={"importing": {"id": "MOCK"}}), "SPOTMIX night drift action/unknown")
        self.reject(drift(SPOTMIX_SERVICE, previous_address="aws_ecs_service.old"), "SPOTMIX night drift action/unknown")
        self.reject(both(drift(GROUP), drift(GROUP)), "SPOTMIX night drift duplicate")
        self.reject(both(drift(SPOTMIX_SERVICE), drift(SPOTMIX_SERVICE)), "SPOTMIX night drift duplicate")
        # The update keeps the group at rest, the runtime keeps owning the capacity, and nothing else changes.
        self.reject(both(drift(GROUP), lambda p: self.change(p, GROUP)["after"].update(desired_capacity=1)), "SPOTMIX group desired")
        self.reject(drift(GROUP), "SPOTMIX group desired owner", ignores=["[]"])
        self.reject(both(drift(GROUP), lambda p: self.change(p, GROUP).update(actions=["delete", "create"])), "SPOTMIX group update in place")
        self.reject(both(drift(GROUP), lambda p: self.change(p, GROUP)["after"].update(max_size=3)), "SPOTMIX group changed fields")
        self.reject(both(drift(SPOTMIX_SERVICE), lambda p: self.change(p, SPOTMIX_SERVICE)["after"].update(desired_count=1)), "SPOTMIX existing changed")

    def test_the_plan_is_made_at_rest(self):
        """The daytime posture is refused, drift or not: the group or the service running, the hosts not stopped."""
        self.reject(lambda p: self.bound(p, GROUP, desired_capacity=1), "SPOTMIX group desired")
        refreshed = lambda address, **values: lambda p: bind_refreshed(p, address, {**prior_entry(p, address)["values"], **values})
        self.reject(refreshed(SPOTMIX_SERVICE, desired_count=1), "SPOTMIX at rest service")
        self.reject(refreshed(SPOTMIX_SERVICE, scheduling_strategy="REPLICA"), "SPOTMIX at rest service")
        self.reject(refreshed("aws_instance.demo", instance_state="running"), "SPOTMIX at rest hosts")
        self.reject(refreshed("aws_db_instance.demo", status="available"), "SPOTMIX at rest hosts")
        self.reject(refreshed("aws_db_instance.demo", status="stopping"), "SPOTMIX at rest hosts")

    def test_no_other_mode_takes_the_night_drift(self):
        """The shared allow-list has neither capacity, and the other modes refuse the night drift (cognito, p3c3)."""
        self.assertFalse({GROUP, SPOTMIX_SERVICE} & set(G.DRIFT))
        for address in (GROUP, SPOTMIX_SERVICE):
            plan = cognito_plan()
            plan["resource_drift"] = [night_drift(plan, address)]
            self.judge(lambda: G.validate_cognito(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS), "PG4 unexpected drift")
            plan = p3c3_plan()
            plan["resource_drift"] = [night_drift(plan, address)]
            self.judge(lambda: G.validate_p3c3(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "PG4 unexpected drift")

    def test_every_mode_stays_exact(self):
        self.judge(lambda: G.validate_spot_mixed(p3c3_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "SPOTMIX machine definition " + GUARD)
        self.judge(lambda: G.validate_spot_mixed(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "SPOTMIX exact updates")
        self.judge(lambda: G.validate_p3c3(spot_mixed_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C3 exact updates")
        self.judge(lambda: G.validate_p3c1(spot_mixed_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 exact updates")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = spot_mixed_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("spot-mixed", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "instance_types", "desired_image_sha", "desired_version")},
                             {"mode": "spot-mixed", "creates": 0, "changes": 2, "destroys": 0, "instance_types": ["t3a.medium", "t3.medium"], "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("spot-mixed", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            self.assertEqual(entry.call("spot-mixed", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            for other, refusal in (("p3c3", "REJECT P3C3 exact updates"), ("cognito", "REJECT COGNITO ")):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
                self.assertEqual(code, 1, other)
                self.assertIn(refusal, err)
            code, out, err = entry.call("p3c", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C ", err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c3_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("spot-mixed", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            # The plan of the P3-c3 apply: P3-c3 is not applied yet, so this mode refuses it before reading its changes.
            self.assertIn("REJECT SPOTMIX machine definition " + GUARD, err)
        self.assertIn("cold-standby-plan-gate.sh spot-mixed <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


BUNDLE = "aws_s3_object.spot_runtime_bundle"
BUNDLE_KEY = "runtime/spot-runtime.tar.gz"
BUNDLE_BUCKET = "ec-portfolio-demo-runtime-artifacts-MOCK"
BUNDLE_VERSION_ID = "MOCKversionIdBefore177"
BUNDLE_OLD = hashlib.sha256(b"spot runtime bundle before #177").hexdigest()
BUNDLE_NEW = hashlib.sha256(b"spot runtime bundle with #177").hexdigest()


MEASURE_TEMPLATE = "aws_launch_template.ecs_spot_measurement[0]"
MEASURE_GROUP = "aws_autoscaling_group.ecs_spot_measurement[0]"
MEASURE_NAME = "ec-portfolio-demo-ecs-spot-measure"
# The cluster, group and hook lines of the production loader and of the measurement one (ecs_measurement.tf).
PRODUCTION_TARGET = ("ec-portfolio-demo", "ec-portfolio-demo-ecs-spot", "ec-portfolio-demo-ecs-spot-launching")
MEASURE_TARGET = ("ec-portfolio-demo-measure", MEASURE_NAME, MEASURE_NAME + "-launching")


def bundle_loader_text(bucket=BUNDLE_BUCKET, key=BUNDLE_KEY, version=BUNDLE_VERSION_ID, digest=BUNDLE_OLD, extra="", target=PRODUCTION_TARGET, allocation=""):
    """The loader of the template before #177: its pin, target and Elastic IP lines as templates/ecs-spot-user-data.sh.tftpl
    renders them."""
    return ("#!/bin/bash\nset -euo pipefail\n"
            'readonly RUNTIME_BUCKET="%s"\nreadonly RUNTIME_OBJECT_KEY="%s"\nreadonly RUNTIME_OBJECT_VERSION_ID="%s"\nreadonly RUNTIME_ARCHIVE_SHA256="%s"\n'
            % (bucket, key, version, digest) +
            'readonly ECS_CLUSTER_NAME_VALUE="%s"\nreadonly AUTOSCALING_GROUP_NAME="%s"\nreadonly LIFECYCLE_HOOK_NAME="%s"\n' % target +
            'readonly EIP_ALLOCATION_ID_VALUE="%s"\n' % allocation + extra + 'readonly RUNTIME_DIRECTORY="/opt/ec-portfolio/runtime/demo"\n')


def bundle_loader(**values):
    return base64.b64encode(bundle_loader_text(**values).encode()).decode()


def bundle_group_values(arn):
    """The group as #155 Stage 1 leaves it: the MixedInstancesPolicy on template version 6, with the settings AWS fills."""
    policy = spot_mixed_policy()
    policy[0]["instances_distribution"][0].update(on_demand_allocation_strategy="prioritized", spot_instance_pools=0)
    policy[0]["launch_template"][0]["launch_template_specification"] = [{"launch_template_id": "lt-MOCK", "launch_template_name": "ec-portfolio-demo-ecs-spot", "version": "6"}]
    return {"name": "ec-portfolio-demo-ecs-spot", "arn": arn, "capacity_rebalance": False, "min_size": 0, "desired_capacity": 0, "max_size": 2,
            "launch_template": [], "mixed_instances_policy": policy, "instance_refresh": [], "vpc_zone_identifier": ["subnet-MOCK"], "health_check_type": "EC2", "tag": []}


def measure_values(template):
    """The measurement template and group as the measurement stack left them (template version 1, the group at 0 / 0 / 1):
    the production template's settings but its own (MOCK identifiers)."""
    measure = {**template, "id": "lt-MOCKmeasure", "name": MEASURE_NAME, "latest_version": 1, "default_version": 1,
               "instance_market_options": [{"market_type": "spot", "spot_options": []}], "iam_instance_profile": [{"arn": "", "name": MEASURE_NAME}],
               "user_data": bundle_loader(target=MEASURE_TARGET)}
    group = {"name": MEASURE_NAME, "arn": "arn:aws:autoscaling:ap-northeast-1:000000000000:autoScalingGroup:MOCK:autoScalingGroupName/" + MEASURE_NAME,
             "capacity_rebalance": False, "min_size": 0, "desired_capacity": 0, "max_size": 1, "launch_template": [{"id": "lt-MOCKmeasure", "name": MEASURE_NAME, "version": "1"}],
             "mixed_instances_policy": [], "instance_refresh": [], "vpc_zone_identifier": ["subnet-MOCK"], "health_check_type": "EC2", "tag": []}
    return measure, group


def spot_bundle_plan():
    """#177 on the state P3-c5 left, after #155 Stage 1 (template version 6, the MixedInstancesPolicy), with the measurement
    stack on: the bundle object, the template and the group update in place, in the shapes the real 6C-5c-2 bundle plan of
    2026-10-07 showed, and the measurement template and group with them, in the shapes of the first real #177 saved plan
    (2026-12-21) (MOCK identifiers); everything else no-op. Made at rest, as the state of the last apply recorded."""
    plan = p3c5_plan()
    bind_refreshed(plan, GUARD, after(plan, GUARD))
    noop(plan, GUARD)
    bundle = {"bucket": BUNDLE_BUCKET, "key": BUNDLE_KEY, "source": "./.terraform/ec-portfolio/spot-runtime.tar.gz", "content_type": "application/gzip",
              "source_hash": BUNDLE_OLD, "version_id": BUNDLE_VERSION_ID, "etag": "e72827d4cfe5a78f272bc97c910f782f", "server_side_encryption": "AES256",
              "storage_class": "STANDARD", "checksum_sha256": "", "metadata": {}, "tags": {"Name": "ec-portfolio-demo-spot-runtime-bundle"}}
    template = {"id": "lt-MOCK", "name": "ec-portfolio-demo-ecs-spot", "latest_version": 6, "default_version": 1, "instance_type": "t3a.medium",
                "instance_market_options": [], "iam_instance_profile": [{"arn": "", "name": "ec-portfolio-demo-ecs-spot"}], "user_data": bundle_loader(),
                "block_device_mappings": []}
    group = bundle_group_values(after(plan, GROUP)["arn"])
    measure, measure_group = measure_values(template)
    for address, values in ((BUNDLE, bundle), (TEMPLATE, template), (GROUP, group), (MEASURE_TEMPLATE, measure), (MEASURE_GROUP, measure_group)):
        bind_refreshed(plan, address, values)
    resource(plan, BUNDLE)["change"].update(actions=["update"], after={**{k: v for k, v in bundle.items() if k != "version_id"}, "source_hash": BUNDLE_NEW},
                                            after_unknown={"version_id": True, "metadata": {}, "tags": {}})
    resource(plan, TEMPLATE)["change"].update(actions=["update"], after={k: v for k, v in template.items() if k not in ("latest_version", "user_data")},
                                              after_unknown={"latest_version": True, "user_data": True, "block_device_mappings": []})
    planned = copy.deepcopy(group)
    del planned["mixed_instances_policy"][0]["launch_template"][0]["launch_template_specification"][0]["version"]
    resource(plan, GROUP)["change"].update(actions=["update"], after=planned, after_unknown={"launch_template": [], "tag": [], "mixed_instances_policy": [
        {"instances_distribution": [{}], "launch_template": [{"launch_template_specification": [{"version": True}], "override": [{}, {}]}]}]})
    resource(plan, MEASURE_TEMPLATE)["change"].update(actions=["update"], after={k: v for k, v in measure.items() if k not in ("latest_version", "user_data")},
                                                      after_unknown={"latest_version": True, "user_data": True, "instance_market_options": [{"spot_options": []}],
                                                                     "iam_instance_profile": [{}], "block_device_mappings": []})
    resource(plan, MEASURE_GROUP)["change"].update(actions=["update"], after={**measure_group, "launch_template": [{"id": "lt-MOCKmeasure", "name": MEASURE_NAME}]},
                                                   after_unknown={"launch_template": [{"version": True}], "mixed_instances_policy": [], "tag": [], "vpc_zone_identifier": [False]})
    sensitive = {"before_sensitive": False, "after_sensitive": False}
    plan["output_changes"].update({
        "ecs_spot_launch_template_version": {"actions": ["update"], "before": 6, "after_unknown": True, **sensitive},
        "spot_runtime_bundle_version_id": {"actions": ["update"], "before": BUNDLE_VERSION_ID, "after_unknown": True, **sensitive},
        "spot_runtime_bundle_sha256": {"actions": ["update"], "before": BUNDLE_OLD, "after": BUNDLE_NEW, "after_unknown": False, **sensitive},
        "spot_runtime_bundle_object_key": {"actions": ["no-op"], "before": BUNDLE_KEY, "after": BUNDLE_KEY, "after_unknown": False, **sensitive}})
    plan["prior_state"]["values"]["outputs"].update({
        "ecs_spot_launch_template_version": {"sensitive": False, "value": 6, "type": "number"},
        "spot_runtime_bundle_version_id": {"sensitive": False, "value": BUNDLE_VERSION_ID, "type": "string"},
        # Terraform evaluates this output from the archive it read for the plan: already the new digest (the real 6C-5c-2 plan).
        "spot_runtime_bundle_sha256": {"sensitive": False, "value": BUNDLE_NEW, "type": "string"},
        "spot_runtime_bundle_object_key": {"sensitive": False, "value": BUNDLE_KEY, "type": "string"}})
    bundle_sync(plan)
    return plan


def bundle_sync(plan):
    """The planned values and outputs: the prior ones, the template and bundle versions unknown, the new digest known."""
    p3a3_sync(plan)
    plan["planned_values"]["outputs"].update({"ecs_spot_launch_template_version": {"sensitive": False}, "spot_runtime_bundle_version_id": {"sensitive": False},
                                              "spot_runtime_bundle_sha256": {"sensitive": False, "type": "string", "value": BUNDLE_NEW}})


class SpotBundleTests(CutoverCase):
    """validate_spot_bundle on the exact 0 / 5 / 0 plan over the state P3-c5 left, after #155 Stage 1, with the measurement
    stack on (#177)."""

    def reject(self, mutate, prefix, rendered=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = spot_bundle_plan()
        mutate(plan)
        if sync:
            bundle_sync(plan)
        self.judge(lambda: G.validate_spot_bundle(plan, rendered or RENDERED_LIVE, GRANTS, read_back, ignores), prefix)

    def passes(self, plan, read_back=P3C1_READ_BACK):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return G.validate_spot_bundle(plan, RENDERED_LIVE, GRANTS, read_back)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    def bound(self, plan, address, **values):
        """The refreshed state carries the edit, and the plan too wherever the field is not one the update changes (a
        different state, not a different plan)."""
        change = self.change(plan, address)
        kept = {k: v for k, v in values.items() if k in change["after"] and change["before"].get(k) == change["after"][k]}
        planned, unknown, actions = {**change["after"], **kept}, change["after_unknown"], change["actions"]
        bind_refreshed(plan, address, {**change["before"], **values})
        self.change(plan, address).update(after=planned, after_unknown=unknown, actions=actions)

    def spec(self, plan, side):
        return self.change(plan, GROUP)[side]["mixed_instances_policy"][0]["launch_template"][0]["launch_template_specification"][0]

    def edit_group(self, plan, edit, sides=("before", "after")):
        """The same edit of the group's policy in the refreshed state and the plan."""
        values = copy.deepcopy(self.change(plan, GROUP)["before"])
        edit(values)
        planned, unknown = copy.deepcopy(self.change(plan, GROUP)["after"]), self.change(plan, GROUP)["after_unknown"]
        if "after" in sides:
            edit(planned)
        if "before" in sides:
            bind_refreshed(plan, GROUP, values)
        self.change(plan, GROUP).update(actions=["update"], after=planned, after_unknown=unknown)

    def test_exact_plan_passes_in_the_posture_the_state_recorded(self):
        plan = spot_bundle_plan()
        result = self.passes(plan)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "bundle_sha256_before", "bundle_sha256_after",
                                                 "template_version_before", "measurement_template_version_before", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "spot-bundle", "creates": 0, "changes": 5, "destroys": 0, "bundle_sha256_before": BUNDLE_OLD,
                          "bundle_sha256_after": BUNDLE_NEW, "template_version_before": 6, "measurement_template_version_before": 1,
                          "desired_image_sha": P3C1_SHA, "desired_version": 31})
        self.assertEqual({r["address"] for r in plan["resource_changes"] if r["change"]["actions"] == ["update"]}, {BUNDLE, TEMPLATE, GROUP, MEASURE_TEMPLATE, MEASURE_GROUP})
        self.assertFalse([r for r in plan["resource_changes"] if r["change"]["actions"] not in (["update"], ["no-op"])])
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(plan)
        # Made in daytime after a daytime apply: the group at 1 in the state and on both sides of the update.
        plan = spot_bundle_plan()
        posture_refreshed(plan, GROUP, 1)
        self.assertEqual(self.passes(plan)["mode"], "spot-bundle")
        # The API service's drift toward the posture is taken out by --runtime-posture (it is a no-op).
        plan = spot_bundle_plan()
        plan["resource_drift"] = [posture_drift(plan, SPOTMIX_SERVICE, 1, 0)]
        self.assertEqual(self.passes(G.runtime_posture(plan, "rest"))["mode"], "spot-bundle")

    def test_the_contract_is_written_out(self):
        self.assertEqual((G.BUNDLE_OBJECT, G.BUNDLE_TEMPLATE, G.BUNDLE_GROUP, G.BUNDLE_TEMPLATE_OUTPUT, G.BUNDLE_VERSION_OUTPUT, G.BUNDLE_DIGEST_OUTPUT),
                         (BUNDLE, TEMPLATE, GROUP, "ecs_spot_launch_template_version", "spot_runtime_bundle_version_id", "spot_runtime_bundle_sha256"))
        self.assertEqual(G.BUNDLE_OUTPUTS, {"ecs_spot_launch_template_version", "spot_runtime_bundle_version_id", "spot_runtime_bundle_sha256"})
        self.assertEqual(G.BUNDLE_TEMPLATE_VERSION, 6)
        self.assertEqual(G.BUNDLE_FIXED, {"key": BUNDLE_KEY, "source": "./.terraform/ec-portfolio/spot-runtime.tar.gz", "content_type": "application/gzip"})
        self.assertEqual(G.BUNDLE_PINS, {"bucket": "readonly RUNTIME_BUCKET=", "key": "readonly RUNTIME_OBJECT_KEY=",
                                         "version_id": "readonly RUNTIME_OBJECT_VERSION_ID=", "source_hash": "readonly RUNTIME_ARCHIVE_SHA256="})
        self.assertEqual(G.BUNDLE_SPEC, {"launch_template_id", "launch_template_name", "version"})
        self.assertEqual((G.BUNDLE_MEASURE_FILE, G.BUNDLE_MEASURE_SWITCH, G.BUNDLE_MEASURE_TEMPLATE, G.BUNDLE_MEASURE_GROUP, G.BUNDLE_MEASURE_NAME),
                         ("ecs_measurement.tf", "measurement_stack_enabled", MEASURE_TEMPLATE, MEASURE_GROUP, MEASURE_NAME))
        self.assertEqual(G.BUNDLE_MEASURED, {MEASURE_TEMPLATE, MEASURE_GROUP})
        self.assertEqual((G.BUNDLE_MEASURE_VERSION, G.BUNDLE_MEASURE_SIZES), (1, (0, 0, 1)))
        self.assertEqual(G.BUNDLE_MEASURE_OWN, {"arn", "description", "iam_instance_profile", "id", "instance_market_options", "latest_version", "name",
                                                "tag_specifications", "tags", "tags_all", "user_data"})
        self.assertEqual(G.BUNDLE_MEASURE_LINES, {"readonly ECS_CLUSTER_NAME_VALUE=": MEASURE_TARGET[0], "readonly AUTOSCALING_GROUP_NAME=": MEASURE_TARGET[1],
                                                  "readonly LIFECYCLE_HOOK_NAME=": MEASURE_TARGET[2]})

    def test_the_source_is_the_contract(self):
        """The committed source in the files the gate's scope reads: the object key and the group naming the template's
        latest version with a loader that pins the object's version and the archive digest. The object, the loader
        template and the outputs are not read here (the scope classes them independent); a source that left this
        contract there is refused by the gate on the real plan."""
        demo = ORIGINAL.exporter.DEMO
        text = lambda name: (demo / name).read_text()
        self.assertIn('spot_runtime_object_key   = "runtime/spot-runtime.tar.gz"', text("locals.tf"))
        spot = text("compute_spot.tf")
        self.assertIn("user_data = base64encode(local.spot_user_data)", spot)
        self.assertIn("version            = tostring(aws_launch_template.ecs_spot.latest_version)", spot)
        self.assertIn("runtime_object_version_id = aws_s3_object.spot_runtime_bundle.version_id", spot)
        self.assertIn("runtime_archive_sha256    = data.archive_file.spot_runtime_bundle.output_sha256", spot)
        # The measurement stack is on and runs the production loader (the same bundle pins) against its own cluster,
        # group and hook, and its group names its template's latest version.
        measure = text("ecs_measurement.tf")
        self.assertEqual(G.bundle_measurement_switch(), True)
        self.assertIn("measurement_user_data_variables = merge(local.spot_user_data_variables, {", measure)
        self.assertIn("measurement_user_data = templatefile(local.spot_user_data_template, local.measurement_user_data_variables)", measure)
        self.assertIn("user_data = base64encode(local.measurement_user_data)", measure)
        self.assertIn("version = tostring(aws_launch_template.ecs_spot_measurement[0].latest_version)", measure)

    def test_the_bundle_object(self):
        """A new digest and a new S3 version of the same object, nothing else."""
        update = "BUNDLE update in place " + BUNDLE
        self.reject(lambda p: self.change(p, BUNDLE).update(actions=["delete", "create"]), update)
        self.reject(lambda p: self.change(p, BUNDLE).update(importing={"id": "MOCK"}), update)
        self.reject(lambda p: resource(p, BUNDLE).update(previous_address="aws_s3_object.old"), update)
        self.reject(lambda p: self.change(p, BUNDLE)["before"].update(etag="0" * 32), "BUNDLE not bound to refreshed state " + BUNDLE)
        self.reject(lambda p: self.change(p, BUNDLE).update(after=None), "BUNDLE not bound to refreshed state " + BUNDLE)
        self.reject(lambda p: self.change(p, BUNDLE)["after_unknown"].update(etag=True), "BUNDLE unknown " + BUNDLE)
        self.reject(lambda p: self.change(p, BUNDLE)["after_unknown"].pop("version_id"), "BUNDLE unknown " + BUNDLE)
        self.reject(lambda p: self.change(p, BUNDLE)["after"].update(content_type="text/plain"), "BUNDLE object changed fields")
        self.reject(lambda p: self.change(p, BUNDLE)["after"].update(source_hash=BUNDLE_OLD), "BUNDLE object changed fields")
        self.reject(lambda p: self.change(p, BUNDLE)["after"].update(source_hash="not-a-digest"), "BUNDLE object digest")
        self.reject(lambda p: self.change(p, BUNDLE)["after"].update(source_hash=BUNDLE_NEW.upper()), "BUNDLE object digest")
        self.reject(lambda p: self.bound(p, BUNDLE, source_hash=BUNDLE_OLD[:63]), "BUNDLE object digest")
        for version in ("", "null"):
            self.reject(lambda p, v=version: self.bound(p, BUNDLE, version_id=v), "BUNDLE object version")
        # No S3 version at all: the plan then keeps none either, so it no longer changes one.
        self.reject(lambda p: self.bound(p, BUNDLE, version_id=None), "BUNDLE object changed fields")
        for field, value in (("key", "runtime/other.tar.gz"), ("source", "./other.tar.gz"), ("content_type", "application/x-tar"), ("bucket", ""), ("bucket", None)):
            self.reject(lambda p, f=field, v=value: self.bound(p, BUNDLE, **{f: v}), "BUNDLE object identity")

    def test_the_template_and_the_loader_it_replaces(self):
        """A new loader and the next version; the loader replaced pinned exactly the object being replaced."""
        update = "BUNDLE update in place " + TEMPLATE
        self.reject(lambda p: self.change(p, TEMPLATE).update(actions=["delete", "create"]), update)
        self.reject(lambda p: self.change(p, TEMPLATE)["before"].update(default_version=2), "BUNDLE not bound to refreshed state " + TEMPLATE)
        self.reject(lambda p: (self.change(p, TEMPLATE)["after_unknown"].pop("user_data"), self.change(p, TEMPLATE)["after"].update(user_data=bundle_loader(digest=BUNDLE_NEW))),
                    "BUNDLE unknown " + TEMPLATE)
        self.reject(lambda p: self.change(p, TEMPLATE)["after"].update(instance_type="t3.medium"), "BUNDLE template changed fields")
        for field, value in (("latest_version", 5), ("latest_version", 7), ("name", "other"), ("instance_market_options", copy.deepcopy(SPOTMIX_SPOT)),
                             ("id", ""), ("id", None), ("user_data", 1)):
            self.reject(lambda p, f=field, v=value: self.bound(p, TEMPLATE, **{f: v}), "BUNDLE template identity")
        self.reject(lambda p: self.bound(p, TEMPLATE, user_data=None), "BUNDLE template changed fields")
        loader = lambda **values: lambda p: self.bound(p, TEMPLATE, user_data=bundle_loader(**values))
        self.reject(loader(version="MOCKversionIdOther"), "BUNDLE loader pin version_id")
        self.reject(loader(digest=BUNDLE_NEW), "BUNDLE loader pin source_hash")
        self.reject(loader(bucket="other-bucket"), "BUNDLE loader pin bucket")
        self.reject(loader(key="runtime/other.tar.gz"), "BUNDLE loader pin key")
        self.reject(loader(extra='readonly RUNTIME_OBJECT_VERSION_ID="%s"\n' % BUNDLE_VERSION_ID), "BUNDLE loader pin version_id")
        self.reject(loader(extra='readonly RUNTIME_ARCHIVE_SHA256="%s" # again\n' % BUNDLE_OLD), "BUNDLE loader pin source_hash")
        without = lambda prefix: lambda p: self.bound(p, TEMPLATE, user_data=base64.b64encode("\n".join(
            line for line in bundle_loader_text().split("\n") if not line.startswith(prefix)).encode()).decode())
        self.reject(without("readonly RUNTIME_ARCHIVE_SHA256="), "BUNDLE loader pin source_hash")
        self.reject(lambda p: self.bound(p, TEMPLATE, user_data="%%not base64%%"), "BUNDLE loader encoding")
        self.reject(lambda p: self.bound(p, TEMPLATE, user_data="*" + bundle_loader()), "BUNDLE loader encoding")
        self.reject(lambda p: self.bound(p, TEMPLATE, user_data=base64.b64encode(b"\xff\xfe\xfd").decode()), "BUNDLE loader encoding")

    def test_the_group_names_the_next_version_and_nothing_else(self):
        update = "BUNDLE update in place " + GROUP
        self.reject(lambda p: self.change(p, GROUP).update(actions=["delete", "create"]), update)
        self.reject(lambda p: self.change(p, GROUP)["before"].update(max_size=3), "BUNDLE not bound to refreshed state " + GROUP)
        self.reject(lambda p: self.change(p, GROUP)["after_unknown"].update(max_size=True), "BUNDLE unknown " + GROUP)
        self.reject(lambda p: self.change(p, GROUP)["after"].update(max_size=3), "BUNDLE group changed fields")
        self.reject(lambda p: self.change(p, GROUP)["after"].update(desired_capacity=1), "BUNDLE group changed fields")
        self.reject(lambda p: self.bound(p, GROUP, desired_capacity=2), "BUNDLE group desired")
        self.reject(lambda p: self.bound(p, GROUP, desired_capacity=None), "BUNDLE group desired")
        for field, value in (("min_size", 1), ("max_size", 3), ("capacity_rebalance", True), ("instance_refresh", [{"strategy": "Rolling"}]),
                             ("launch_template", [{"id": "lt-MOCK", "name": "ec-portfolio-demo-ecs-spot", "version": "6"}])):
            self.reject(lambda p, f=field, v=value: self.bound(p, GROUP, **{f: v}), "BUNDLE group settings")
        distribution = lambda **values: lambda v: v["mixed_instances_policy"][0]["instances_distribution"][0].update(values)
        self.reject(lambda p: self.edit_group(p, distribution(spot_allocation_strategy="lowest-price")), "BUNDLE group policy")
        self.reject(lambda p: self.edit_group(p, distribution(on_demand_base_capacity=1)), "BUNDLE group policy")
        self.reject(lambda p: self.edit_group(p, lambda v: v["mixed_instances_policy"][0]["launch_template"][0]["override"].reverse()), "BUNDLE group policy")
        self.reject(lambda p: self.edit_group(p, lambda v: v["mixed_instances_policy"][0]["launch_template"][0]["override"].pop()), "BUNDLE group policy")
        spec = lambda **values: lambda v: v["mixed_instances_policy"][0]["launch_template"][0]["launch_template_specification"][0].update(values)
        self.reject(lambda p: self.edit_group(p, spec(version="5"), sides=("before",)), "BUNDLE group template reference")
        self.reject(lambda p: self.edit_group(p, spec(launch_template_id="lt-OTHER")), "BUNDLE group template reference")
        self.reject(lambda p: self.edit_group(p, spec(launch_template_name="other")), "BUNDLE group template reference")
        self.reject(lambda p: self.edit_group(p, spec(extra="MOCK")), "BUNDLE group template reference")
        self.reject(lambda p: self.edit_group(p, spec(version="7"), sides=("after",)), "BUNDLE group next version")
        self.reject(lambda p: self.edit_group(p, spec(version="6"), sides=("after",)), "BUNDLE group changed fields")
        self.reject(lambda p: self.spec(p, "after").update(launch_template_version="7"), "BUNDLE group next version")
        self.reject(lambda p: self.edit_group(p, lambda v: v["mixed_instances_policy"][0]["launch_template"][0]["override"][1].update(instance_type="t3.large"), sides=("after",)),
                    "BUNDLE group policy beyond the version")
        self.reject(lambda p: self.edit_group(p, distribution(spot_max_price="0.05"), sides=("after",)), "BUNDLE group policy beyond the version")

    def test_the_outputs_follow_the_bundle(self):
        outputs = lambda name, **values: lambda p: p["output_changes"][name].update(values)
        self.reject(outputs("ecs_spot_launch_template_version", before=5), "BUNDLE template version output")
        self.reject(outputs("ecs_spot_launch_template_version", actions=["no-op"]), "BUNDLE template version output")
        self.reject(outputs("ecs_spot_launch_template_version", after=7, after_unknown=False), "BUNDLE template version output")
        self.reject(outputs("spot_runtime_bundle_version_id", before="MOCKother"), "BUNDLE version output")
        self.reject(outputs("spot_runtime_bundle_version_id", actions=["no-op"]), "BUNDLE version output")
        self.reject(outputs("spot_runtime_bundle_version_id", after="MOCKnew", after_unknown=False), "BUNDLE version output")
        self.reject(outputs("spot_runtime_bundle_sha256", before=BUNDLE_NEW), "BUNDLE digest output")
        self.reject(outputs("spot_runtime_bundle_sha256", after=BUNDLE_OLD), "BUNDLE digest output")
        self.reject(outputs("spot_runtime_bundle_sha256", actions=["no-op"]), "BUNDLE digest output")
        self.reject(outputs("spot_runtime_bundle_sha256", after_unknown=True), "BUNDLE digest output")
        self.reject(lambda p: p["output_changes"].pop("spot_runtime_bundle_sha256"), "BUNDLE outputs")
        self.reject(lambda p: p.update(output_changes=None), "BUNDLE outputs")
        self.reject(outputs("spot_runtime_bundle_object_key", actions=["update"]), "BUNDLE output changed")
        self.reject(outputs("spot_runtime_bundle_object_key", after="runtime/other.tar.gz"), "BUNDLE output changed")
        self.reject(lambda p: p["planned_values"]["outputs"]["spot_runtime_bundle_object_key"].update(value="other"), "BUNDLE output snapshot changed", sync=False)
        self.reject(lambda p: p["planned_values"]["outputs"]["ecs_spot_launch_template_version"].update(value=7), "BUNDLE planned outputs", sync=False)
        self.reject(lambda p: p["planned_values"]["outputs"].pop("spot_runtime_bundle_version_id"), "BUNDLE planned outputs", sync=False)
        self.reject(lambda p: p["planned_values"]["outputs"]["spot_runtime_bundle_sha256"].update(value=BUNDLE_OLD), "BUNDLE planned outputs", sync=False)

    def test_exactly_the_three_on_the_state_p3c5_left(self):
        for other in (STANDBY, GUARD, SPOTMIX_SERVICE, "aws_instance.demo"):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "BUNDLE exact updates")
        for address in (BUNDLE, TEMPLATE, GROUP, MEASURE_TEMPLATE, MEASURE_GROUP):
            self.reject(lambda p, a=address: noop(p, a), "BUNDLE exact updates")
        for other in ("aws_iam_instance_profile.ecs_spot_measurement[0]", "aws_ecs_service.measurement[0]", "aws_autoscaling_lifecycle_hook.ecs_spot_measurement_launching[0]"):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "BUNDLE exact updates")
        self.reject(lambda p: self.change(p, SPOTMIX_SERVICE)["after"].update(MOCK="changed"), "BUNDLE existing changed " + SPOTMIX_SERVICE)
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "BUNDLE existing changed")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "BUNDLE all prior resources represented")
        self.reject(lambda p: self.change(p, SPOTMIX_SERVICE).update(after_unknown={"MOCK": True}), "BUNDLE existing unknown/moved")
        def planned_other(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == TEMPLATE)["values"] = {**after(plan, TEMPLATE), "instance_type": "t3.medium"}
        self.reject(planned_other, "BUNDLE planned value inconsistency", sync=False)
        self.reject(lambda p: None, "BUNDLE group desired owner", ignores=["[]"])
        self.reject(lambda p: None, "P3C1 desired read-back", read_back=P3C1_SHA + "@30")
        self.judge(lambda: G.validate_spot_bundle(p3c5_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "BUNDLE machine definition " + GUARD)
        self.judge(lambda: G.validate_spot_bundle(spot_mixed_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "BUNDLE exact updates")
        self.judge(lambda: G.validate_spot_bundle(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "BUNDLE exact updates")
        for validate, refusal in ((G.validate_spot_mixed, "SPOTMIX exact updates"), (G.validate_p3c5, "P3C5 exact updates"),
                                  (G.validate_p3c4, "P3C4 exact updates"), (G.validate_p3c3, "P3C3 exact updates")):
            self.judge(lambda v=validate: v(spot_bundle_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), refusal)

    def test_the_measurement_template_follows_the_bundle_and_nothing_else(self):
        """A new loader and its next version, nothing else. Its own settings as the measurement stack left them, every other
        one the production template's; its loader the production one, the same bundle pins and no Elastic IP, but the
        cluster, group and hook lines."""
        update = "BUNDLE update in place " + MEASURE_TEMPLATE
        self.reject(lambda p: self.change(p, MEASURE_TEMPLATE).update(actions=["delete", "create"]), update)
        self.reject(lambda p: self.change(p, MEASURE_TEMPLATE).update(importing={"id": "MOCK"}), update)
        self.reject(lambda p: resource(p, MEASURE_TEMPLATE).update(previous_address="aws_launch_template.old"), update)
        self.reject(lambda p: self.change(p, MEASURE_TEMPLATE)["before"].update(description="other"), "BUNDLE not bound to refreshed state " + MEASURE_TEMPLATE)
        self.reject(lambda p: self.change(p, MEASURE_TEMPLATE)["after_unknown"].update(name=True), "BUNDLE unknown " + MEASURE_TEMPLATE)
        self.reject(lambda p: self.change(p, MEASURE_TEMPLATE)["after_unknown"].pop("user_data"), "BUNDLE unknown " + MEASURE_TEMPLATE)
        self.reject(lambda p: self.change(p, MEASURE_TEMPLATE)["after"].update(instance_type="t3a.small"), "BUNDLE measurement template changed fields")
        self.reject(lambda p: self.change(p, MEASURE_TEMPLATE)["after"].update(instance_market_options=[]), "BUNDLE measurement template changed fields")
        identity = "BUNDLE measurement template identity"
        for field, value in (("latest_version", 2), ("default_version", 2), ("name", "ec-portfolio-demo-ecs-spot"), ("instance_market_options", []),
                             ("iam_instance_profile", [{"arn": "", "name": "ec-portfolio-demo-ecs-spot"}]), ("iam_instance_profile", None),
                             ("id", "lt-MOCK"), ("id", ""), ("user_data", 5)):
            self.reject(lambda p, f=field, v=value: self.bound(p, MEASURE_TEMPLATE, **{f: v}), identity)
        # Another version of the measurement template, its default too: not the one the stack left.
        self.reject(lambda p: self.bound(p, MEASURE_TEMPLATE, latest_version=2, default_version=2), identity)
        beyond = "BUNDLE measurement template beyond its own settings"
        self.reject(lambda p: self.bound(p, MEASURE_TEMPLATE, block_device_mappings=[{"MOCK": "other"}]), beyond)
        # A measurement on another instance type is its own reviewed change, never part of a bundle plan.
        self.reject(lambda p: self.bound(p, MEASURE_TEMPLATE, instance_type="t3a.small"), beyond)
        self.reject(lambda p: self.bound(p, TEMPLATE, instance_type="t3.medium"), beyond)
        target = "BUNDLE measurement loader target"
        self.reject(lambda p: self.bound(p, MEASURE_TEMPLATE, user_data=bundle_loader()), target)
        self.reject(lambda p: self.bound(p, MEASURE_TEMPLATE, user_data=bundle_loader(target=MEASURE_TARGET[:2] + ("other",))), target)
        self.reject(lambda p: self.bound(p, MEASURE_TEMPLATE, user_data=bundle_loader(target=MEASURE_TARGET, extra='readonly LIFECYCLE_HOOK_NAME="x"\n')), target)
        # The production loader pointed at the measurement cluster, group and hook too.
        self.reject(lambda p: self.bound(p, TEMPLATE, user_data=bundle_loader(target=MEASURE_TARGET)), target)
        loader = "BUNDLE measurement loader beyond its target"
        self.reject(lambda p: self.bound(p, MEASURE_TEMPLATE, user_data=bundle_loader(target=MEASURE_TARGET, extra="readonly EXTRA=1\n")), loader)
        def differ(plan):
            self.bound(plan, TEMPLATE, user_data=bundle_loader(extra="readonly EXTRA=1\n"))
            self.bound(plan, MEASURE_TEMPLATE, user_data=bundle_loader(target=MEASURE_TARGET, extra="readonly EXTRA=2\n"))
        self.reject(differ, loader)
        self.reject(lambda p: self.bound(p, MEASURE_TEMPLATE, user_data=bundle_loader(target=MEASURE_TARGET, allocation="eipalloc-MOCK")), loader)
        def allocated(plan):
            self.bound(plan, TEMPLATE, user_data=bundle_loader(allocation="eipalloc-MOCK"))
            self.bound(plan, MEASURE_TEMPLATE, user_data=bundle_loader(target=MEASURE_TARGET, allocation="eipalloc-MOCK"))
        self.reject(allocated, "BUNDLE measurement loader Elastic IP")
        for field, value in (("version", "MOCKversionIdOther"), ("digest", BUNDLE_NEW), ("bucket", "other-bucket"), ("key", "runtime/other.tar.gz")):
            self.reject(lambda p, f=field, v=value: self.bound(p, MEASURE_TEMPLATE, user_data=bundle_loader(target=MEASURE_TARGET, **{f: v})),
                        "BUNDLE loader pin " + {"version": "version_id", "digest": "source_hash"}.get(field, field))
        self.reject(lambda p: self.bound(p, MEASURE_TEMPLATE, user_data="not base64!"), "BUNDLE loader encoding")
        longer = base64.b64encode((bundle_loader_text(target=MEASURE_TARGET) + "\nreadonly EXTRA=1").encode()).decode()
        self.reject(lambda p: self.bound(p, MEASURE_TEMPLATE, user_data=longer), loader)

    def test_the_measurement_group_names_the_next_version_and_nothing_else(self):
        """The group of the measurement stack (a plain launch template reference) names its template's next version,
        nothing else, at the sizes the measurement runs leave."""
        update = "BUNDLE update in place " + MEASURE_GROUP
        self.reject(lambda p: self.change(p, MEASURE_GROUP).update(actions=["delete", "create"]), update)
        self.reject(lambda p: self.change(p, MEASURE_GROUP).update(importing={"id": "MOCK"}), update)
        self.reject(lambda p: self.change(p, MEASURE_GROUP)["before"].update(max_size=2), "BUNDLE not bound to refreshed state " + MEASURE_GROUP)
        self.reject(lambda p: self.change(p, MEASURE_GROUP)["after_unknown"].update(desired_capacity=True), "BUNDLE unknown " + MEASURE_GROUP)
        self.reject(lambda p: self.change(p, MEASURE_GROUP).update(after_unknown={"launch_template": [{}]}), "BUNDLE unknown " + MEASURE_GROUP)
        self.reject(lambda p: self.change(p, MEASURE_GROUP)["after"].update(max_size=2), "BUNDLE measurement group changed fields")
        self.reject(lambda p: self.change(p, MEASURE_GROUP)["after"].update(desired_capacity=1), "BUNDLE measurement group changed fields")
        settings = "BUNDLE measurement group settings"
        for field, value in (("min_size", 1), ("desired_capacity", 1), ("max_size", 2), ("name", "ec-portfolio-demo-ecs-spot"), ("capacity_rebalance", True),
                             ("capacity_rebalance", None), ("instance_refresh", [{"strategy": "Rolling"}]), ("mixed_instances_policy", [{"MOCK": "policy"}])):
            self.reject(lambda p, f=field, v=value: self.bound(p, MEASURE_GROUP, **{f: v}), settings)
        reference = "BUNDLE measurement group template reference"
        for value in ([{"id": "lt-MOCKmeasure", "name": MEASURE_NAME, "version": "2"}], [{"id": "lt-MOCK", "name": MEASURE_NAME, "version": "1"}],
                      [{"id": "lt-MOCKmeasure", "name": MEASURE_NAME, "version": "$Latest"}], []):
            self.reject(lambda p, v=value: self.bound(p, MEASURE_GROUP, launch_template=v), reference)
        following = "BUNDLE measurement group next version"
        for value in ([{"id": "lt-MOCKmeasure", "name": MEASURE_NAME, "version": "2"}], [{"id": "lt-MOCK", "name": MEASURE_NAME}],
                      [{"id": "lt-MOCKmeasure", "name": "other"}], [{"id": "lt-MOCKmeasure", "name": MEASURE_NAME, "MOCK": 1}],
                      [{"id": "lt-MOCKmeasure", "name": MEASURE_NAME}] * 2, []):
            self.reject(lambda p, v=value: self.change(p, MEASURE_GROUP)["after"].update(launch_template=v), following)

    def test_the_measurement_switch_decides_the_contract(self):
        """On (the reviewed source and the state agree), 0 / 5 / 0; the first contract's 0 / 3 / 0 with the stack on is
        refused. Off, the shared root contract still refuses a state without the stack. The switch is the literal of
        the reviewed source."""
        self.judge(lambda: G.validate_spot_bundle(spot_bundle_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK, measurement=False), "BUNDLE measurement switch vs state")
        first = spot_bundle_plan()
        noop(first, MEASURE_TEMPLATE)
        noop(first, MEASURE_GROUP)
        bundle_sync(first)
        self.judge(lambda: G.validate_spot_bundle(first, RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "BUNDLE exact updates")
        self.judge(lambda: G.validate_spot_bundle(copy.deepcopy(first), RENDERED_LIVE, GRANTS, P3C1_READ_BACK, measurement=False), "BUNDLE measurement switch vs state")
        off = copy.deepcopy(first)
        measured = {address for address in G.EXISTING if "measurement" in address}
        off["resource_changes"] = [r for r in off["resource_changes"] if r["address"] not in measured]
        off["prior_state"]["values"]["root_module"]["resources"] = [r for r in off["prior_state"]["values"]["root_module"]["resources"] if r["address"] not in measured]
        off["resource_drift"] = []
        bundle_sync(off)
        self.judge(lambda: G.validate_spot_bundle(off, RENDERED_LIVE, GRANTS, P3C1_READ_BACK, measurement=False), "BUNDLE wrong/incomplete root")
        with tempfile.TemporaryDirectory() as temporary:
            demo, saved = Path(temporary), G.exporter.DEMO
            try:
                G.exporter.DEMO = demo
                for text, expected in (("locals {\n  measurement_stack_enabled = false\n}\n", False), ("locals {\n  measurement_stack_enabled = true\n}\n", True)):
                    (demo / "ecs_measurement.tf").write_text(text)
                    self.assertEqual(G.bundle_measurement_switch(), expected)
                for text in ("locals {\n  measurement_stack_enabled = var.on\n}\n", "locals {\n  measurement_stack_enabled = \"true\"\n}\n", "locals {\n  other = true\n}\n",
                             "locals {\n  measurement_stack_enabled = true\n}\nlocals {\n  measurement_stack_enabled = true\n}\n"):
                    (demo / "ecs_measurement.tf").write_text(text)
                    self.judge(G.bundle_measurement_switch, "BUNDLE measurement switch")
                # validate reads the switch of the source it is given: off there refuses the plan of the stack on.
                (demo / "ecs_measurement.tf").write_text("locals {\n  measurement_stack_enabled = false\n}\n")
                self.judge(lambda: G.validate_spot_bundle(spot_bundle_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK, ["[desired_capacity]"]),
                           "BUNDLE measurement switch vs state")
                (demo / "ecs_measurement.tf").write_text("locals {\n  measurement_stack_enabled = true\n}\n")
                self.assertEqual(G.validate_spot_bundle(spot_bundle_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK, ["[desired_capacity]"])["changes"], 5)
            finally:
                G.exporter.DEMO = saved

    def test_the_group_capacity_cannot_drift_in_this_plan(self):
        """The group is updated, so its capacity drift is refused with or without a posture: the plan is made in the
        posture the last apply recorded. An unexpected drift elsewhere is refused as in every mode."""
        drifted = lambda: (lambda plan: (plan["resource_drift"].append(posture_drift(plan, GROUP, 1, 0)), plan)[1])(spot_bundle_plan())
        self.judge(lambda: G.validate_spot_bundle(drifted(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "PG4 unexpected drift")
        self.judge(lambda: G.validate_spot_bundle(G.runtime_posture(drifted(), "rest"), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "POSTURE drift refreshed no-op binding")
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, "aws_iam_role.ecs_spot")), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = spot_bundle_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("spot-bundle", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "bundle_sha256_after", "desired_version")},
                             {"mode": "spot-bundle", "creates": 0, "changes": 5, "destroys": 0, "bundle_sha256_after": BUNDLE_NEW, "desired_version": 31})
            code, out, err = entry.call("spot-bundle", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            self.assertEqual(entry.call("spot-bundle", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            code, out, err = entry.call("spot-bundle", "--runtime-posture", "rest", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual((code, json.loads(out)["runtime_posture"]), (0, "rest"), err)
            for other, refusal in (("spot-mixed", "REJECT SPOTMIX exact updates"), ("p3c5", "REJECT P3C5 exact updates"), ("cognito", "REJECT COGNITO ")):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
                self.assertEqual(code, 1, other)
                self.assertIn(refusal, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = spot_mixed_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("spot-bundle", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT BUNDLE exact updates", err)
        self.assertIn("cold-standby-plan-gate.sh spot-bundle <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


BUNDLE_VERSION_AFTER = "MOCKversionIdAfter177"


def p3c6_bundled():
    """The state the runtime bundle (#177) left, its 0 / 5 / 0 apply converged: the object at the new digest and a new S3
    version, the production template at version 7 and the measurement template at version 2, each loader pinning that
    object, and the groups naming those versions (MOCK identifiers); everything no-op, the three outputs that followed the
    bundle at their new values."""
    plan = spot_bundle_plan()
    bundle = {**after(plan, BUNDLE), "version_id": BUNDLE_VERSION_AFTER}
    template = {**resource(plan, TEMPLATE)["change"]["before"], "latest_version": 7, "user_data": bundle_loader(version=BUNDLE_VERSION_AFTER, digest=BUNDLE_NEW)}
    group = copy.deepcopy(resource(plan, GROUP)["change"]["before"])
    group["mixed_instances_policy"][0]["launch_template"][0]["launch_template_specification"][0]["version"] = "7"
    measure = {**resource(plan, MEASURE_TEMPLATE)["change"]["before"], "latest_version": 2,
               "user_data": bundle_loader(version=BUNDLE_VERSION_AFTER, digest=BUNDLE_NEW, target=MEASURE_TARGET)}
    measure_group = {**resource(plan, MEASURE_GROUP)["change"]["before"], "launch_template": [{"id": "lt-MOCKmeasure", "name": MEASURE_NAME, "version": "2"}]}
    for address, values in ((BUNDLE, bundle), (TEMPLATE, template), (GROUP, group), (MEASURE_TEMPLATE, measure), (MEASURE_GROUP, measure_group)):
        bind_refreshed(plan, address, values)
        noop(plan, address)
    for name, value in (("ecs_spot_launch_template_version", 7), ("spot_runtime_bundle_version_id", BUNDLE_VERSION_AFTER), ("spot_runtime_bundle_sha256", BUNDLE_NEW)):
        plan["output_changes"][name] = {"actions": ["no-op"], "before": value, "after": value, "after_unknown": False, "before_sensitive": False, "after_sensitive": False}
        plan["prior_state"]["values"]["outputs"][name]["value"] = value
    p3a3_sync(plan)
    return plan


def p3c6_plan(rendered=None, stored=None):
    """#203 on the state the runtime bundle left: od_standby alone updates, from the definition P3-c3 applied (or `stored`)
    to the reviewed source (or `rendered`), in place and definition only; everything else no-op. The image parameters and
    the running task definition are those of p3c1_plan."""
    plan = p3c6_bundled()
    live = RENDERED_LIVE["resources"][STANDBY]["definition"]
    values = {**after(plan, STANDBY), "definition": without_holder_loss(STANDBY, live) if stored is None else stored}
    bind_refreshed(plan, STANDBY, values)
    resource(plan, STANDBY)["change"].update(actions=["update"], after={**values, "definition": (rendered or RENDERED_LIVE)["resources"][STANDBY]["definition"]}, after_unknown={})
    p3a3_sync(plan)
    return plan


def p3c6_stored(edit):
    """The definition P3-c3 applied, then an edit of its states."""
    document = json.loads(without_holder_loss(STANDBY, RENDERED_LIVE["resources"][STANDBY]["definition"]))
    edit(document["States"])
    return json.dumps(document)


def p3c6_rendered(edit):
    """The reviewed source with an edit of the new od_standby."""
    rendered = copy.deepcopy(RENDERED_LIVE)
    document = json.loads(rendered["resources"][STANDBY]["definition"])
    edit(document["States"])
    rendered["resources"][STANDBY]["definition"] = json.dumps(document)
    return rendered


class P3c6Tests(CutoverCase):
    """validate_p3c6 on the exact 0 / 1 / 0 plan over the state the runtime bundle left (#203)."""

    def reject(self, mutate, prefix, rendered=None, stored=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = p3c6_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c6(plan, rendered or RENDERED_LIVE, GRANTS, read_back, ignores), prefix)

    def passes(self, plan, read_back=P3C1_READ_BACK):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return G.validate_p3c6(plan, RENDERED_LIVE, GRANTS, read_back)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = p3c6_plan()
        result = self.passes(plan)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "bundle_sha256", "bundle_version_id", "template_version",
                                                 "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "p3c6", "creates": 0, "changes": 1, "destroys": 0, "bundle_sha256": BUNDLE_NEW,
                          "bundle_version_id": BUNDLE_VERSION_AFTER, "template_version": 7, "desired_image_sha": P3C1_SHA, "desired_version": 31})
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["update"]), sum(a not in (["update"], ["no-op"]) for a in actions)), (1, 0))
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(plan)

    def test_the_transition_is_from_p3c3_to_the_reviewed_source(self):
        """Before: the definition P3-c3 applied, which P3-c4, P3-c5 and the runtime bundle kept. After: the reviewed one.
        The gate undoes exactly this change."""
        change = resource(p3c6_plan(), STANDBY)["change"]
        # The source also carries P3-c9 and P3-c8, the next transitions of od_standby: P3c9Tests and P3c8Tests.
        self.assertEqual(canonical_digest(without_operator_prepare(STANDBY, without_runtime_recovery(STANDBY, change["before"]["definition"]))), LAUNCH_BREAKER_REVIEWED[STANDBY])
        self.assertEqual(canonical_digest(without_operator_prepare(STANDBY, without_runtime_recovery(STANDBY, change["after"]["definition"]))), HOLDER_LOSS_REVIEWED[STANDBY])
        live = RENDERED_LIVE["resources"][STANDBY]["definition"]
        self.assertEqual(G.p3c6_previous(json.loads(live)), json.loads(without_holder_loss(STANDBY, live)))
        # Written out, not read from the gate.
        self.assertEqual((G.P3C6_STANDBY, G.P3C6_ADDED, G.P3C6_CHANGED), (STANDBY, frozenset({"RecordHolderLoss"}), frozenset({"PathChoice"})))
        self.assertEqual((G.P3C6_BRANCH, G.P3C6_GATE_EVENT), (HOLDER_LOSS_BRANCH, " and ($request.trigger!='event' or "))
        self.assertEqual(G.P3C6_RECORD, HOLDER_LOSS_RECORD)
        self.assertEqual((G.P3C6_TEMPLATE_VERSION, G.P3C6_MEASURE_VERSION), (7, 2))

    def test_every_mode_stays_exact(self):
        self.judge(lambda: G.validate_p3c6(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C6 exact updates")
        self.judge(lambda: G.validate_p3c6(spot_bundle_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C6 exact updates")
        self.judge(lambda: G.validate_p3c6(p3c5_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C6 machine definition " + GUARD)
        self.judge(lambda: G.validate_spot_bundle(p3c6_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "BUNDLE machine definition " + STANDBY)
        self.judge(lambda: G.validate_p3c5(p3c6_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C5 machine definition " + STANDBY)
        self.judge(lambda: G.validate_p3c4(p3c6_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C4 machine definition " + STANDBY)
        self.judge(lambda: G.validate_p3c3(p3c6_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C3 exact updates")
        self.judge(lambda: G.validate_p3c2(p3c6_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C2 added states")
        self.judge(lambda: G.validate_p3c1(p3c6_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 exact updates")

    def test_anything_else_changing_rejects(self):
        for other in (GUARD, OPEN, CLOSE, "aws_iam_role_policy.runtime_orchestrator", GROUP, TEMPLATE, BUNDLE, MEASURE_TEMPLATE, "aws_instance.demo",
                      "aws_eip.ec2_origin", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3C6 exact updates")
        self.reject(lambda p: self.change(p, STANDBY).update(actions=["no-op"]), "P3C6 exact updates")
        self.reject(lambda p: self.change(p, STANDBY).update(actions=["delete", "create"]), "P3A3 update action " + STANDBY)
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3C6 all prior resources represented")
        self.reject(lambda p: self.change(p, OPEN)["after"].update(definition="{}"), "P3C6 existing changed " + OPEN)
        self.reject(lambda p: self.change(p, OPEN).update(after_unknown={"definition": True}), "P3C6 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "P3C6 existing changed")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C6 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "P3C6 existing unknown/moved")
        self.reject(lambda p: self.change(p, STANDBY)["after"].update(name="another"), "P3C6 machine changed fields")

    def test_the_reviewed_definition_is_required(self):
        unreviewed = json.loads(RENDERED_LIVE["resources"][STANDBY]["definition"])
        unreviewed["States"]["RecordHolderLoss"]["Comment"] = "unreviewed"
        self.reject(lambda p: self.change(p, STANDBY)["after"].update(definition=json.dumps(unreviewed)), "P3C6 machine reviewed definition")

    def test_the_stored_definition_is_the_one_p3c3_applied(self):
        def kept(states):
            states["RecordHolderLoss"] = {"Type": "Pass", "Next": "FailoverMode"}
        self.reject(lambda p: None, "P3C6 added states", stored=p3c6_stored(kept))
        def extra(states):
            states["Retired"] = {"Type": "Succeed"}
        self.reject(lambda p: None, "P3C6 added states", stored=p3c6_stored(extra))
        def other_timeout(states):
            states["FailoverMode"]["TimeoutSeconds"] = 99
        self.reject(lambda p: None, "P3C6 changed states", stored=p3c6_stored(other_timeout))
        def branch_stored(states):
            live = json.loads(RENDERED_LIVE["resources"][STANDBY]["definition"])["States"]
            states["PathChoice"] = live["PathChoice"]
        self.reject(lambda p: None, "P3C6 changed states", stored=p3c6_stored(branch_stored))
        def other_default(states):
            states["PathChoice"]["Default"] = "Failure"
        self.reject(lambda p: None, "P3C6 definition changes beyond the reviewed states", stored=p3c6_stored(other_default))
        # The od_standby P3-c2 left (before #154) is not this transition's start.
        before_p3c3 = without_launch_breaker(STANDBY, without_holder_loss(STANDBY, RENDERED_LIVE["resources"][STANDBY]["definition"]))
        self.reject(lambda p: None, "P3C6 added states", stored=before_p3c3)
        # Already applied: nothing to change.
        self.reject(lambda p: None, "P3C6 machine changed fields", stored=RENDERED_LIVE["resources"][STANDBY]["definition"])

    def test_the_new_content_is_read_by_the_gate(self):
        def branch(edit):
            return lambda states: edit(next(choice for choice in states["PathChoice"]["Choices"] if choice["Next"] == "RecordHolderLoss"))
        def condition(old, new):
            def edit(choice):
                assert choice["Condition"].count(old) == 1, old
                choice["Condition"] = choice["Condition"].replace(old, new)
            return branch(edit)
        def record(edit):
            return lambda states: edit(states["RecordHolderLoss"])
        def item(index, edit):
            return record(lambda state: edit(state["Arguments"]["TransactItems"][index]))
        cases = [
            ("P3C6 branch", condition("$request.trigger='event' and ", "")),
            ("P3C6 branch", condition("'EC2 Spot Instance Interruption Warning'", "'EC2 Instance Rebalance Recommendation'")),
            ("P3C6 branch", condition('$event.detail."instance-id"=$holder and ', "")),
            ("P3C6 branch", branch(lambda choice: choice.__setitem__("Condition", "{% $path='prepare' %}"))),
            ("P3C6 branch", lambda states: states["PathChoice"]["Choices"].insert(0, dict(states["PathChoice"]["Choices"][-1]))),
            ("P3C6 record task", record(lambda state: state.__setitem__("Retry", []))),
            ("P3C6 record task", record(lambda state: state.__setitem__("Catch", [{"ErrorEquals": ["States.ALL"], "Next": "Failure"}]))),
            ("P3C6 record task", record(lambda state: state.__setitem__("Next", "RecordStart"))),
            ("P3C6 record task", record(lambda state: state.__setitem__("Assign", {"ownsMode": True}))),
            ("P3C6 record items", record(lambda state: state["Arguments"]["TransactItems"].pop(0))),
            ("P3C6 record items", record(lambda state: state["Arguments"]["TransactItems"].append(copy.deepcopy(state["Arguments"]["TransactItems"][3])))),
            ("P3C6 record items", record(lambda state: state["Arguments"].__setitem__("ClientRequestToken", "MOCK"))),
            ("P3C6 record fence", item(0, lambda entry: entry["ConditionCheck"].__setitem__("ConditionExpression", "attribute_exists(pk)"))),
            ("P3C6 record fence", item(1, lambda entry: entry["ConditionCheck"].__setitem__("ConditionExpression", "attribute_exists(enabled)"))),
            ("P3C6 record fence", item(1, lambda entry: entry["ConditionCheck"]["ExpressionAttributeValues"].__setitem__(":s1", {"S": "failover-prep"}))),
            ("P3C6 record fence", item(2, lambda entry: entry["Update"]["ExpressionAttributeValues"].__setitem__(":label", {"S": "FailoverMode"}))),
            ("P3C6 record fence", item(2, lambda entry: entry["Update"].__setitem__("ConditionExpression", "#owner = :owner"))),
            ("P3C6 record write", item(3, lambda entry: entry["Update"].__setitem__("UpdateExpression", "SET #signal = :now"))),
            ("P3C6 record write", item(3, lambda entry: entry["Update"]["ExpressionAttributeNames"].__setitem__("#signal", "interruptionAt"))),
            ("P3C6 record write", item(3, lambda entry: entry["Update"]["Key"]["pk"].__setitem__("S", "{% 'instance#' & $target %}"))),
            ("P3C6 record write", item(3, lambda entry: entry["Update"].__setitem__("ConditionExpression", "attribute_exists(pk)"))),
        ]
        for prefix, change in cases:
            self.reject(lambda p: None, prefix, rendered=p3c6_rendered(change))
        # PrepareGate is a state this change leaves as it was, so its test of an event is edited on both sides.
        def gate(edit):
            def change(states):
                choice = states["PrepareGate"]["Choices"][0]
                choice["Condition"] = edit(choice["Condition"])
            rendered = p3c6_rendered(change)
            return rendered, without_holder_loss(STANDBY, rendered["resources"][STANDBY]["definition"])
        for edit in (lambda value: value.replace("{% ", "{% true and ($request.trigger!='event' or false) and ", 1), lambda value: value[:-3] + " and true %}"):
            rendered, stored = gate(edit)
            self.reject(lambda p: None, "P3C6 prepare gate event", rendered=rendered, stored=stored)

    def test_the_bundle_state_is_required(self):
        def group_version(plan, version):
            values = copy.deepcopy(after(plan, GROUP))
            values["mixed_instances_policy"][0]["launch_template"][0]["launch_template_specification"][0]["version"] = version
            bind_refreshed(plan, GROUP, values)
        self.reject(lambda p: bind_refreshed(p, TEMPLATE, {**after(p, TEMPLATE), "latest_version": 6}), "P3C6 bundle template version")
        self.reject(lambda p: bind_refreshed(p, TEMPLATE, {**after(p, TEMPLATE), "user_data": None}), "P3C6 bundle template version")
        self.reject(lambda p: group_version(p, "6"), "P3C6 bundle template version")
        self.reject(lambda p: bind_refreshed(p, TEMPLATE, {**after(p, TEMPLATE), "user_data": bundle_loader(version=BUNDLE_VERSION_ID, digest=BUNDLE_NEW)}),
                    "BUNDLE loader pin version_id")
        self.reject(lambda p: bind_refreshed(p, TEMPLATE, {**after(p, TEMPLATE), "user_data": bundle_loader(version=BUNDLE_VERSION_AFTER)}), "BUNDLE loader pin source_hash")
        self.reject(lambda p: bind_refreshed(p, MEASURE_TEMPLATE, {**after(p, MEASURE_TEMPLATE), "latest_version": 1}), "P3C6 bundle measurement version")
        self.reject(lambda p: bind_refreshed(p, MEASURE_TEMPLATE, {**after(p, MEASURE_TEMPLATE), "user_data": None}), "P3C6 bundle measurement version")
        self.reject(lambda p: bind_refreshed(p, MEASURE_GROUP, {**after(p, MEASURE_GROUP), "launch_template": [{"id": "lt-MOCKmeasure", "name": MEASURE_NAME, "version": "1"}]}),
                    "P3C6 bundle measurement version")
        self.reject(lambda p: bind_refreshed(p, MEASURE_TEMPLATE, {**after(p, MEASURE_TEMPLATE), "user_data": bundle_loader(version=BUNDLE_VERSION_AFTER, target=MEASURE_TARGET)}),
                    "BUNDLE loader pin source_hash")

    def test_the_state_p3c_left_is_required(self):
        for address, today in LEGACY_TODAY.items():
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "P3C6 legacy schedule " + address)
        for address in G.P3C_NEW:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3C6 schedule/rule not ENABLED " + address)
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(no_backstop, "P3C6 backstop missing")
        self.reject(lambda p: None, "P3C6 group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        for address in (OPEN, GUARD, CLOSE):
            definition = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            definition["Comment"] = "another revision"
            self.reject(lambda p, a=address, d=json.dumps(definition): bind_definition(p, a, d), "P3C6 machine definition " + address)

    def test_machine_update_shape(self):
        self.reject(lambda p: self.change(p, STANDBY).update(after_unknown={"definition": True}), "P3A3 update unknown " + STANDBY)
        self.reject(lambda p: resource(p, STANDBY).update(previous_address='aws_sfn_state_machine.runtime["old"]'), "P3A3 update import/move " + STANDBY)
        self.reject(lambda p: self.change(p, STANDBY).update(before={**self.change(p, STANDBY)["before"], "name": "stale"}), "P3A3 update not bound to refreshed state " + STANDBY)

    def test_planned_values_outputs_and_drift(self):
        def planned_missing(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(planned_missing, "P3C6 planned resource coverage", sync=False)
        def planned_other(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == STANDBY)["values"] = {**after(plan, STANDBY), "definition": "{}"}
        self.reject(planned_other, "P3C6 planned value inconsistency", sync=False)
        def output_changed(plan):
            plan["output_changes"]["aws_region"] = {"actions": ["update"], "before": "ap-northeast-1", "after": "us-east-1", "after_unknown": False}
        self.reject(output_changed, "P3C6 output changed")
        def output_snapshot(plan):
            plan["planned_values"].setdefault("outputs", {})["extra"] = {"sensitive": False, "value": "x"}
        self.reject(output_snapshot, "P3C6 output snapshot changed", sync=False)
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=P3C1_SHA + "@30")
        self.reject(lambda p: bind_refreshed(p, LAST_GOOD, {**after(p, LAST_GOOD), "value": "0" * 40}), "P3C1 desired image")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c6_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c6", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "bundle_sha256", "desired_image_sha", "desired_version")},
                             {"mode": "p3c6", "creates": 0, "changes": 1, "destroys": 0, "bundle_sha256": BUNDLE_NEW, "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("p3c6", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            self.assertEqual(entry.call("p3c6", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            for other, refusal in (("spot-bundle", "REJECT BUNDLE machine definition " + STANDBY), ("p3c5", "REJECT P3C5 machine definition " + STANDBY),
                                   ("cognito", "REJECT COGNITO machine definition " + STANDBY)):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
                self.assertEqual(code, 1, other)
                self.assertIn(refusal, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = spot_bundle_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c6", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C6 exact updates", err)

    def test_the_cli_takes_the_read_back(self):
        self.assertIn("cold-standby-plan-gate.sh p3c6 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


def p3c7_plan(rendered=None, stored=None):
    """#204 on the state P3-c6 left (the runtime bundle's state, od_standby at the definition P3-c6 applied): origin_guard
    alone updates, from the definition P3-c5 applied (or `stored`) to the reviewed source (or `rendered`), in place and
    definition only; everything else no-op. The image parameters and the running task definition are those of p3c1_plan."""
    plan = p3c6_bundled()
    live = RENDERED_LIVE["resources"][GUARD]["definition"]
    values = {**after(plan, GUARD), "definition": without_health_failures(GUARD, live) if stored is None else stored}
    bind_refreshed(plan, GUARD, values)
    resource(plan, GUARD)["change"].update(actions=["update"], after={**values, "definition": (rendered or RENDERED_LIVE)["resources"][GUARD]["definition"]}, after_unknown={})
    p3a3_sync(plan)
    return plan


def p3c7_stored(edit):
    """The definition P3-c5 applied, then an edit of its states."""
    document = json.loads(without_health_failures(GUARD, RENDERED_LIVE["resources"][GUARD]["definition"]))
    edit(document["States"])
    return json.dumps(document)


def p3c7_rendered(edit):
    """The reviewed source with an edit of the new origin_guard."""
    rendered = copy.deepcopy(RENDERED_LIVE)
    document = json.loads(rendered["resources"][GUARD]["definition"])
    edit(document["States"])
    rendered["resources"][GUARD]["definition"] = json.dumps(document)
    return rendered


class P3c7Tests(CutoverCase):
    """validate_p3c7 on the exact 0 / 1 / 0 plan over the state P3-c6 left (#204)."""

    def reject(self, mutate, prefix, rendered=None, stored=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = p3c7_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c7(plan, rendered or RENDERED_LIVE, GRANTS, read_back, ignores), prefix)

    def passes(self, plan, read_back=P3C1_READ_BACK):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return G.validate_p3c7(plan, RENDERED_LIVE, GRANTS, read_back)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = p3c7_plan()
        result = self.passes(plan)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "p3c7", "creates": 0, "changes": 1, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["update"]), sum(a not in (["update"], ["no-op"]) for a in actions)), (1, 0))
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(plan)

    def test_the_transition_is_from_p3c6_to_the_reviewed_source(self):
        """Before: the definition P3-c5 applied, which the runtime bundle and P3-c6 kept. After: the reviewed one. The gate
        undoes exactly this change."""
        change = resource(p3c7_plan(), GUARD)["change"]
        self.assertEqual(canonical_digest(change["before"]["definition"]), STABLE_SKIP_REVIEWED[GUARD])
        self.assertEqual(canonical_digest(change["after"]["definition"]), HEALTH_FAILURES_REVIEWED[GUARD])
        live = RENDERED_LIVE["resources"][GUARD]["definition"]
        self.assertEqual(G.p3c7_previous(json.loads(live)), json.loads(without_health_failures(GUARD, live)))
        # Written out, not read from the gate.
        self.assertEqual((G.P3C7_GUARD, G.P3C7_CHANGED), (GUARD, frozenset({"Reconcile", "StablePromotionPolicy", "PrepareOwnsFailover", "ReadHolderReady"})))
        self.assertEqual(G.P3C7_ADDED, frozenset(HEALTH_FAILURES_STABLE))
        self.assertEqual(G.P3C7_HEALTH, HEALTH_FAILURES)
        self.assertEqual(G.P3C7_LEAVING, (HEALTH_FAILURES_NOTICE + ")", HEALTH_FAILURES_NOTICE + " or " + HEALTH_FAILURES + ")"))
        self.assertEqual(G.P3C7_RECOVERED, " and $not(" + HEALTH_FAILURES + ") %}")
        self.assertEqual(G.P3C7_COMMENT, HEALTH_FAILURES_COMMENT)
        # The count is the one od_standby prepares on (its HealthFailureChoice, which this change leaves as it was).
        prepare = json.loads(RENDERED_LIVE["resources"][STANDBY]["definition"])["States"]["HealthFailureChoice"]["Choices"][0]
        self.assertEqual(prepare, {"Condition": "{% $number($healthRecord.healthFailures.N)>=2 %}", "Next": "FenceRequestHealthFailover"})

    def test_every_mode_stays_exact(self):
        self.judge(lambda: G.validate_p3c7(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C7 exact updates")
        self.judge(lambda: G.validate_p3c7(spot_bundle_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C7 exact updates")
        self.judge(lambda: G.validate_p3c7(p3c6_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C7 machine definition " + STANDBY)
        self.judge(lambda: G.validate_p3c7(p3c5_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C7 added states")
        self.judge(lambda: G.validate_p3c6(p3c7_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C6 machine definition " + GUARD)
        self.judge(lambda: G.validate_spot_bundle(p3c7_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "BUNDLE machine definition " + GUARD)
        self.judge(lambda: G.validate_p3c5(p3c7_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C5 added states")
        self.judge(lambda: G.validate_p3c4(p3c7_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C4 added states")
        self.judge(lambda: G.validate_p3c3(p3c7_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C3 exact updates")
        self.judge(lambda: G.validate_p3c2(p3c7_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C2 machine definition " + GUARD)
        self.judge(lambda: G.validate_p3c1(p3c7_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 exact updates")

    def test_anything_else_changing_rejects(self):
        for other in (STANDBY, OPEN, CLOSE, "aws_iam_role_policy.runtime_orchestrator", GROUP, TEMPLATE, BUNDLE, MEASURE_TEMPLATE, "aws_instance.demo",
                      "aws_eip.ec2_origin", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3C7 exact updates")
        self.reject(lambda p: self.change(p, GUARD).update(actions=["no-op"]), "P3C7 exact updates")
        self.reject(lambda p: self.change(p, GUARD).update(actions=["delete", "create"]), "P3A3 update action " + GUARD)
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3C7 all prior resources represented")
        self.reject(lambda p: self.change(p, OPEN)["after"].update(definition="{}"), "P3C7 existing changed " + OPEN)
        self.reject(lambda p: self.change(p, OPEN).update(after_unknown={"definition": True}), "P3C7 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "P3C7 existing changed")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C7 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "P3C7 existing unknown/moved")
        self.reject(lambda p: self.change(p, GUARD)["after"].update(name="another"), "P3C7 machine changed fields")

    def test_the_reviewed_definition_is_required(self):
        unreviewed = json.loads(RENDERED_LIVE["resources"][GUARD]["definition"])
        unreviewed["States"]["PrepareOwnsFailover"]["Comment"] = "unreviewed"
        self.reject(lambda p: self.change(p, GUARD)["after"].update(definition=json.dumps(unreviewed)), "P3C7 machine reviewed definition")

    def test_the_stored_definition_is_the_one_p3c5_applied(self):
        live = json.loads(RENDERED_LIVE["resources"][GUARD]["definition"])["States"]
        def kept(states):
            states["Reconcile"] = live["Reconcile"]
        self.reject(lambda p: None, "P3C7 changed states", stored=p3c7_stored(kept))
        def extra(states):
            states["Retired"] = {"Type": "Succeed"}
        self.reject(lambda p: None, "P3C7 added states", stored=p3c7_stored(extra))
        def other_timeout(states):
            states["Release"]["TimeoutSeconds"] = 99
        self.reject(lambda p: None, "P3C7 changed states", stored=p3c7_stored(other_timeout))
        def other_default(states):
            states["Reconcile"]["Default"] = "Failure"
        self.reject(lambda p: None, "P3C7 definition changes beyond the reviewed states", stored=p3c7_stored(other_default))
        def other_output(states):
            states["PrepareOwnsFailover"]["Output"] = {"outcome": "retired"}
        self.reject(lambda p: None, "P3C7 definition changes beyond the reviewed states", stored=p3c7_stored(other_output))
        def already_read(states):
            states["ReadStableMode"] = live["ReadStableMode"]
        self.reject(lambda p: None, "P3C7 added states", stored=p3c7_stored(already_read))
        # The origin_guard P3-c4 left (before #124) is not this transition's start.
        before_p3c5 = without_stable_skip(GUARD, without_health_failures(GUARD, RENDERED_LIVE["resources"][GUARD]["definition"]))
        self.reject(lambda p: None, "P3C7 added states", stored=before_p3c5)
        # Already applied: nothing to change.
        self.reject(lambda p: None, "P3C7 machine changed fields", stored=RENDERED_LIVE["resources"][GUARD]["definition"])

    def test_the_new_content_is_read_by_the_gate(self):
        def branch(name, target, edit):
            return lambda states: edit(next(choice for choice in states[name]["Choices"] if choice["Next"] == target))
        def condition(name, target, old, new):
            def edit(choice):
                assert choice["Condition"].count(old) == 1, old
                choice["Condition"] = choice["Condition"].replace(old, new)
            return branch(name, target, edit)
        def owns(old, new):
            return condition("Reconcile", "PrepareOwnsFailover", old, new)
        def recovered(old, new):
            return condition("StablePromotionPolicy", "AbortOdMode", old, new)
        def duplicated(name, target):
            return lambda states: states[name]["Choices"].insert(0, copy.deepcopy(next(choice for choice in states[name]["Choices"] if choice["Next"] == target)))
        lower = "$number($holderRecord.healthFailures.N)>=2)"
        cases = [
            ("P3C7 owns failover", owns(lower + ")", "$number($holderRecord.healthFailures.N)>=3))")),
            ("P3C7 owns failover", owns(" or ($exists($holderRecord.healthFailures.N)", " and ($exists($holderRecord.healthFailures.N)")),
            ("P3C7 owns failover", owns("$exists($tickDay.odStartedAt.N)", "$exists($tickDay.odStartedAt.N) and " + HEALTH_FAILURES)),
            ("P3C7 owns failover", duplicated("Reconcile", "PrepareOwnsFailover")),
            ("P3C7 recovered", recovered(lower + ") %}", "$number($holderRecord.healthFailures.N)>=3) %}")),
            ("P3C7 recovered", recovered(" and $not(($exists($holderRecord.healthFailures.N)", " or $not(($exists($holderRecord.healthFailures.N)")),
            ("P3C7 recovered", recovered("{% $request.intent='promote-od' and ", "{% $request.intent='promote-od' and $not(" + HEALTH_FAILURES + ") and ")),
            ("P3C7 recovered", duplicated("StablePromotionPolicy", "AbortOdMode")),
            ("P3C7 added states", lambda states: states.__setitem__("Retired", {"Type": "Succeed"})),
            ("P3C7 added states", lambda states: states.pop("ReadStableDay")),
        ]
        # The re-read under the lease: the Choice before it (the edge to it, a promote-spot alone, every other intent on to
        # ReadHolderRecord), each read (its key, its variable, its consistency, its failure), the choice (on the variables
        # read under the lease, its bound, its default, no intent of its own) and its end.
        def read(name, edit):
            return lambda states: edit(states[name])
        def stable(old, new):
            return condition("StablePrepareChoice", "StablePrepareOwns", old, new)
        cases += [
            ("P3C7 stable intent", read("ReadHolderReady", lambda state: state.update(Next="ReadStableMode"))),
            ("P3C7 stable intent", read("StableIntentChoice", lambda state: state["Choices"][0].update(Condition="{% $request.intent='promote-od' %}"))),
            ("P3C7 stable intent", read("StableIntentChoice", lambda state: state.update(Default="ReadStableMode"))),
            ("P3C7 stable intent", read("StableIntentChoice", lambda state: state["Choices"][0].update(Next="ReadHolderRecord"))),
            ("P3C7 stable reads", read("ReadStableMode", lambda state: state["Arguments"].update(ConsistentRead=False))),
            ("P3C7 stable reads", read("ReadStableMode", lambda state: state["Assign"].update(stableMode="{% $mode %}"))),
            ("P3C7 stable reads", read("ReadStableDay", lambda state: state["Arguments"].update(Key={"pk": {"S": "mode"}}))),
            ("P3C7 stable reads", read("ReadStableDay", lambda state: state.pop("Catch"))),
            ("P3C7 stable reads", read("ReadStableDay", lambda state: state.update(Next="ReadHolderRecord"))),
            ("P3C7 stable owns", stable("$stableMode.state.S='failover-prep'", "$mode.state.S='failover-prep'")),
            ("P3C7 stable owns", stable("$exists($stableDay.odStartedAt.N)", "$exists($tickDay.odStartedAt.N)")),
            ("P3C7 stable owns", stable("$stableMode.state.S='failover-prep'", "$request.intent='promote-spot' and $stableMode.state.S='failover-prep'")),
            ("P3C7 stable owns", stable("+4800000", "+9600000")),
            ("P3C7 stable owns", read("StablePrepareChoice", lambda state: state.update(Default="StableSkipConfirm"))),
            ("P3C7 stable released", read("StablePrepareOwns", lambda state: state.update(Next="StableSkipConfirm"))),
            ("P3C7 stable released", read("StablePrepareOwns", lambda state: state.update(Assign={"stableSkip": "skip"}))),
        ]
        for prefix, change in cases:
            self.reject(lambda p: None, prefix, rendered=p3c7_rendered(change))

    def test_the_state_p3c6_left_is_required(self):
        # od_standby is the one P3-c6 applied: before it, this transition is not the next one.
        self.reject(lambda p: bind_definition(p, STANDBY, without_holder_loss(STANDBY, RENDERED_LIVE["resources"][STANDBY]["definition"])),
                    "P3C7 machine definition " + STANDBY)
        for address, today in LEGACY_TODAY.items():
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "P3C7 legacy schedule " + address)
        for address in G.P3C_NEW:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3C7 schedule/rule not ENABLED " + address)
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(no_backstop, "P3C7 backstop missing")
        self.reject(lambda p: None, "P3C7 group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        for address in (OPEN, STANDBY, CLOSE):
            definition = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            definition["Comment"] = "another revision"
            self.reject(lambda p, a=address, d=json.dumps(definition): bind_definition(p, a, d), "P3C7 machine definition " + address)

    def test_machine_update_shape(self):
        self.reject(lambda p: self.change(p, GUARD).update(after_unknown={"definition": True}), "P3A3 update unknown " + GUARD)
        self.reject(lambda p: resource(p, GUARD).update(previous_address='aws_sfn_state_machine.runtime["old"]'), "P3A3 update import/move " + GUARD)
        self.reject(lambda p: self.change(p, GUARD).update(before={**self.change(p, GUARD)["before"], "name": "stale"}), "P3A3 update not bound to refreshed state " + GUARD)

    def test_planned_values_outputs_and_drift(self):
        def planned_missing(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(planned_missing, "P3C7 planned resource coverage", sync=False)
        def planned_other(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == GUARD)["values"] = {**after(plan, GUARD), "definition": "{}"}
        self.reject(planned_other, "P3C7 planned value inconsistency", sync=False)
        def output_changed(plan):
            plan["output_changes"]["aws_region"] = {"actions": ["update"], "before": "ap-northeast-1", "after": "us-east-1", "after_unknown": False}
        self.reject(output_changed, "P3C7 output changed")
        def output_snapshot(plan):
            plan["planned_values"].setdefault("outputs", {})["extra"] = {"sensitive": False, "value": "x"}
        self.reject(output_snapshot, "P3C7 output snapshot changed", sync=False)
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=P3C1_SHA + "@30")
        self.reject(lambda p: bind_refreshed(p, LAST_GOOD, {**after(p, LAST_GOOD), "value": "0" * 40}), "P3C1 desired image")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c7_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c7", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                             {"mode": "p3c7", "creates": 0, "changes": 1, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("p3c7", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            self.assertEqual(entry.call("p3c7", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            for other, refusal in (("p3c6", "REJECT P3C6 machine definition " + GUARD), ("p3c5", "REJECT P3C5 added states")):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
                self.assertEqual(code, 1, other)
                self.assertIn(refusal, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c6_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c7", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C7 machine definition " + STANDBY, err)

    def test_the_cli_takes_the_read_back(self):
        self.assertIn("cold-standby-plan-gate.sh p3c7 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


def p3c9_plan(rendered=None, stored=None):
    """P3-c9 on the state P3-c7 left (the runtime bundle's state, od_standby as P3-c6 applied it, origin_guard as P3-c7
    applied it), from the source before P3-c8: od_standby alone updates, from the definition P3-c7 kept (or `stored`) to the reviewed source (or
    `rendered`), in place and definition only; everything else no-op. The image parameters and the running task definition
    are those of p3c1_plan."""
    plan = p3c6_bundled()
    source = before_runtime_recovery(RENDERED_LIVE)
    bind_definition(plan, OPEN, source["resources"][OPEN]["definition"])
    live = source["resources"][STANDBY]["definition"]
    values = {**after(plan, STANDBY), "definition": without_operator_prepare(STANDBY, live) if stored is None else stored}
    bind_refreshed(plan, STANDBY, values)
    resource(plan, STANDBY)["change"].update(actions=["update"], after={**values, "definition": (rendered or source)["resources"][STANDBY]["definition"]}, after_unknown={})
    p3a3_sync(plan)
    return plan


def p3c9_stored(edit):
    """The definition P3-c7 kept, then an edit of its states."""
    document = json.loads(without_operator_prepare(STANDBY, before_runtime_recovery(RENDERED_LIVE)["resources"][STANDBY]["definition"]))
    edit(document["States"])
    return json.dumps(document)


def p3c9_rendered(edit):
    """The source before P3-c8 with an edit of the new od_standby."""
    rendered = copy.deepcopy(before_runtime_recovery(RENDERED_LIVE))
    document = json.loads(rendered["resources"][STANDBY]["definition"])
    edit(document["States"])
    rendered["resources"][STANDBY]["definition"] = json.dumps(document)
    return rendered


class P3c9Tests(CutoverCase):
    """validate_p3c9 on the exact 0 / 1 / 0 plan over the state P3-c7 left."""

    def reject(self, mutate, prefix, rendered=None, stored=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = p3c9_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c9(plan, rendered or before_runtime_recovery(RENDERED_LIVE), GRANTS, read_back, ignores), prefix)

    def passes(self, plan, read_back=P3C1_READ_BACK):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return G.validate_p3c9(plan, before_runtime_recovery(RENDERED_LIVE), GRANTS, read_back)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = p3c9_plan()
        result = self.passes(plan)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "p3c9", "creates": 0, "changes": 1, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["update"]), sum(a not in (["update"], ["no-op"]) for a in actions)), (1, 0))
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(plan)

    def test_the_transition_is_from_p3c7_to_the_reviewed_source(self):
        """Before: the definition P3-c6 applied and P3-c7 kept. After: the reviewed one. The gate undoes exactly this change."""
        change = resource(p3c9_plan(), STANDBY)["change"]
        self.assertEqual(canonical_digest(change["before"]["definition"]), HOLDER_LOSS_REVIEWED[STANDBY])
        self.assertEqual(canonical_digest(change["after"]["definition"]), OPERATOR_PREPARE_REVIEWED[STANDBY])
        source = before_runtime_recovery(RENDERED_LIVE)
        live = source["resources"][STANDBY]["definition"]
        self.assertEqual(G.p3c9_previous(json.loads(live)), json.loads(without_operator_prepare(STANDBY, live)))
        # Written out, not read from the gate.
        self.assertEqual((G.P3C9_STANDBY, G.P3C9_ADDED), (STANDBY, frozenset(OPERATOR_PREPARE_STATES)))
        self.assertEqual(G.P3C9_CHANGED, frozenset({"ActionChoice", "FenceRefreshSpotSmoke", "PathChoice", "RefreshSpotAttest"}))
        self.assertEqual(G.P3C9_FENCED, OPERATOR_PREPARE_FENCED)
        self.assertEqual(G.P3C9_PROOF["ConditionExpression"], "instanceId = :expected AND validUntil < :now")
        # The three automatic prepares of the input are the ones the reviewed machines start, by reason and state.
        starts = set()
        for address in (OPEN, GUARD, STANDBY, CLOSE):
            for name, state in json.loads(source["resources"][address]["definition"])["States"].items():
                if state.get("Resource", "").endswith(":startExecution") and '"action":"prepare"' in state["Arguments"]["Input"]:
                    starts.add((re.search('"reason":"([^"]+)"', state["Arguments"]["Input"])[1], name))
        self.assertEqual(starts, {("guard-signal", "Prepare"), ("health-failed-twice", "RequestHealthFailover"), ("open-missed", "OpenMissed")})
        self.assertEqual(set(re.findall(r"\$request\.reason='([^']+)' and \$contains\(\$request\.scheduledTime, /\^manual-arn:[^/]*-([A-Za-z]+)\$/\)", G.P3C9_PREPARE)), starts)

    def test_every_mode_stays_exact(self):
        self.judge(lambda: G.validate_p3c9(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C9 exact updates")
        self.judge(lambda: G.validate_p3c9(spot_bundle_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C9 exact updates")
        self.judge(lambda: G.validate_p3c9(p3c7_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C9 machine definition " + GUARD)
        self.judge(lambda: G.validate_p3c9(p3c6_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C9 added states")
        self.judge(lambda: G.validate_p3c7(p3c9_plan(), before_runtime_recovery(RENDERED_LIVE), GRANTS, P3C1_READ_BACK), "P3C7 machine definition " + STANDBY)
        self.judge(lambda: G.validate_p3c6(p3c9_plan(), before_runtime_recovery(RENDERED_LIVE), GRANTS, P3C1_READ_BACK), "P3C6 added states")
        self.judge(lambda: G.validate_spot_bundle(p3c9_plan(), before_runtime_recovery(RENDERED_LIVE), GRANTS, P3C1_READ_BACK), "BUNDLE machine definition " + STANDBY)

    def test_anything_else_changing_rejects(self):
        for other in (OPEN, GUARD, CLOSE, "aws_iam_role_policy.runtime_orchestrator", GROUP, TEMPLATE, BUNDLE, MEASURE_TEMPLATE, "aws_instance.demo",
                      "aws_eip.ec2_origin", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3C9 exact updates")
        self.reject(lambda p: self.change(p, STANDBY).update(actions=["no-op"]), "P3C9 exact updates")
        self.reject(lambda p: self.change(p, STANDBY).update(actions=["delete", "create"]), "P3A3 update action " + STANDBY)
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3C9 all prior resources represented")
        self.reject(lambda p: self.change(p, OPEN)["after"].update(definition="{}"), "P3C9 existing changed " + OPEN)
        self.reject(lambda p: self.change(p, OPEN).update(after_unknown={"definition": True}), "P3C9 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "P3C9 existing changed")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C9 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "P3C9 existing unknown/moved")
        self.reject(lambda p: self.change(p, STANDBY)["after"].update(name="another"), "P3C9 machine changed fields")

    def test_the_reviewed_definition_is_required(self):
        unreviewed = json.loads(before_runtime_recovery(RENDERED_LIVE)["resources"][STANDBY]["definition"])
        unreviewed["States"]["Release"]["Comment"] = "unreviewed"
        self.reject(lambda p: self.change(p, STANDBY)["after"].update(definition=json.dumps(unreviewed)), "P3C9 machine reviewed definition")

    def test_the_stored_definition_is_the_one_p3c7_kept(self):
        live = json.loads(before_runtime_recovery(RENDERED_LIVE)["resources"][STANDBY]["definition"])["States"]
        def kept(states):
            states["RefreshSpotAttest"] = live["RefreshSpotAttest"]
        self.reject(lambda p: None, "P3C9 changed states", stored=p3c9_stored(kept))
        def extra(states):
            states["Retired"] = {"Type": "Succeed"}
        self.reject(lambda p: None, "P3C9 added states", stored=p3c9_stored(extra))
        def other_timeout(states):
            states["Release"]["TimeoutSeconds"] = 99
        self.reject(lambda p: None, "P3C9 changed states", stored=p3c9_stored(other_timeout))
        def other_modes(states):
            transaction_mode(states["RefreshSpotAttest"])["ExpressionAttributeValues"][":s6"] = {"S": "retired"}
        self.reject(lambda p: None, "P3C9 definition changes beyond the reviewed states", stored=p3c9_stored(other_modes))
        def other_default(states):
            states["PathChoice"]["Default"] = "Failure"
        self.reject(lambda p: None, "P3C9 definition changes beyond the reviewed states", stored=p3c9_stored(other_default))
        def already_read(states):
            states["ReadPlannedHolder"] = live["ReadPlannedHolder"]
        self.reject(lambda p: None, "P3C9 added states", stored=p3c9_stored(already_read))
        # The od_standby the runtime bundle left (before #203) is not this transition's start.
        self.reject(lambda p: None, "P3C9 added states", stored=without_holder_loss(STANDBY, p3c9_stored(lambda states: None)))
        # Already applied: nothing to change.
        self.reject(lambda p: None, "P3C9 machine changed fields", stored=before_runtime_recovery(RENDERED_LIVE)["resources"][STANDBY]["definition"])

    def test_the_new_content_is_read_by_the_gate(self):
        def state(name, edit):
            return lambda states: edit(states[name])
        def fence(name, edit):
            return lambda states: edit(transaction_mode(states[name]))
        def two_modes(check):
            check["ConditionExpression"] = check["ConditionExpression"].replace("(:s0)", "(:s0, :s1)")
            check["ExpressionAttributeValues"][":s1"] = {"S": "failover-prep"}
        def swap(name, old, new, index=0):
            def edit(states):
                choice = states[name]["Choices"][index]
                assert choice["Condition"].count(old) == 1, old
                choice["Condition"] = choice["Condition"].replace(old, new)
            return edit
        def planned(edit):
            return lambda states: edit(next(choice for choice in states["PathChoice"]["Choices"] if choice["Next"] == "ReadPlannedHolder"))
        def proof(edit):
            return lambda states: edit(states["PlannedFailoverMode"]["Arguments"]["TransactItems"])
        def every_fence(edit):
            def change(states):
                for name in (*OPERATOR_PREPARE_FENCED, "ResetHealthFailures"):
                    edit(transaction_mode(states[name]))
            return change
        cases = [
            ("P3C9 refresh fence", fence("FenceRefreshSpotSmoke", two_modes)),
            ("P3C9 refresh fence", fence("RefreshSpotAttest", two_modes)),
            ("P3C9 refresh fence", fence("RefreshSpotAttest", lambda check: check["ExpressionAttributeValues"].update({":s0": {"S": "failover-prep"}}))),
            ("P3C9 changed states", every_fence(two_modes)),
            ("P3C9 mode check RefreshSpotAttest", state("RefreshSpotAttest", lambda s: s["Arguments"]["TransactItems"].remove(next(i for i in s["Arguments"]["TransactItems"] if i.get("ConditionCheck", {}).get("Key") == {"pk": {"S": "mode"}})))),
            ("P3C9 refresh fence catch", state("FenceRefreshSpotSmoke", lambda s: s["Catch"].pop(0))),
            ("P3C9 refresh fence catch", state("FenceRefreshSpotSmoke", lambda s: s["Catch"][0].update(ErrorEquals=["States.ALL"]))),
            ("P3C9 refresh fence catch", state("FenceRefreshSpotSmoke", lambda s: s["Catch"][0].update(Next="ClassifyRefreshConflict"))),
            ("P3C9 refresh fence classified", state("ClassifyRefreshFence", lambda s: s["Choices"][0].update(Condition="{% true %}"))),
            ("P3C9 refresh fence classified", swap("ClassifyRefreshFence", "[None, ConditionalCheckFailed, None\\]", "[None, ConditionalCheckFailed, None, None\\]")),
            ("P3C9 refresh fence classified", state("ClassifyRefreshFence", lambda s: s.update(Default="ReadSupersedeMode"))),
            ("P3C9 prepare input", state("ActionChoice", lambda s: s.update(Default="PrepareGate"))),
            ("P3C9 prepare input", state("ActionChoice", lambda s: s.update(Default="Failed"))),
            ("P3C9 prepare input", swap("ActionChoice", " and $count($keys($request))=4", "", 2)),
            ("P3C9 prepare input", swap("ActionChoice", "($holder='' ? 'none' : $holder)", "$request.expectedHolder", 2)),
            ("P3C9 prepare input", swap("ActionChoice", " and $not($exists($request.expectedHolder))", "", 2)),
            ("P3C9 prepare input", swap("ActionChoice", "-OpenMissed$/", "$/", 2)),
            ("P3C9 planned branch", planned(lambda choice: choice.update(Condition="{% false %}"))),
            ("P3C9 planned branch", planned(lambda choice: choice.update(Condition=choice["Condition"].replace("['none',", "['none','i-0123456789abcdef0',")))),
            ("P3C9 planned branch", planned(lambda choice: choice.update(Next="PlannedFailoverMode"))),
            ("P3C9 planned holder", state("ReadPlannedHolder", lambda s: s.update(Assign={"plannedHolder": "{% $holder %}"}))),
            ("P3C9 planned holder", state("ReadPlannedHolder", lambda s: s.update(Next="PlannedFailoverMode"))),
            ("P3C9 planned holder", state("ReadPlannedHolder", lambda s: s["Catch"][0].update(Next="PlannedFailoverMode"))),
            ("P3C9 planned holder", state("PlannedHolderChoice", lambda s: s["Choices"][0].update(Condition="{% true %}"))),
            ("P3C9 planned holder", state("PlannedHolderChoice", lambda s: s.update(Default="PlannedFailoverMode"))),
            ("P3C9 planned failover", proof(lambda items: items.pop())),
            ("P3C9 planned failover", proof(lambda items: items[-1]["ConditionCheck"].update(ConditionExpression="instanceId = :expected AND validUntil <= :now"))),
            ("P3C9 planned failover", proof(lambda items: items[-1]["ConditionCheck"].update(ConditionExpression="attribute_not_exists(pk) OR validUntil < :now"))),
            ("P3C9 planned failover", proof(lambda items: items[-1]["ConditionCheck"]["Key"]["pk"].update(S="{% 'ready#' & $target %}"))),
            ("P3C9 planned failover", proof(lambda items: items[1]["Update"]["ExpressionAttributeValues"].update({":s0": {"S": "failback"}}))),
            ("P3C9 planned failover", state("PlannedFailoverMode", lambda s: s.pop("Assign"))),
            ("P3C9 planned failover", state("PlannedFailoverMode", lambda s: s["Catch"][0].update(Next="RecordStart"))),
            ("P3C9 added states", lambda states: states.__setitem__("Retired", {"Type": "Succeed"})),
            ("P3C9 added states", lambda states: states.pop("PlannedHolderChoice")),
            ("P3C9 added states", lambda states: states.pop("BadInput")),
        ]
        for prefix, change in cases:
            self.reject(lambda p: None, prefix, rendered=p3c9_rendered(change))
        # A count that already accepted another mode before this change is no reference for the two fences.
        self.reject(lambda p: None, "P3C9 refresh fence", rendered=p3c9_rendered(every_fence(two_modes)), stored=p3c9_stored(fence("ResetHealthFailures", two_modes)))

    def test_the_state_p3c7_left_is_required(self):
        # origin_guard is the one P3-c7 applied: before it, this transition is not the next one.
        self.reject(lambda p: bind_definition(p, GUARD, without_health_failures(GUARD, RENDERED_LIVE["resources"][GUARD]["definition"])),
                    "P3C9 machine definition " + GUARD)
        for address, today in LEGACY_TODAY.items():
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "P3C9 legacy schedule " + address)
        for address in G.P3C_NEW:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3C9 schedule/rule not ENABLED " + address)
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(no_backstop, "P3C9 backstop missing")
        self.reject(lambda p: None, "P3C9 group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        for address in (OPEN, GUARD, CLOSE):
            definition = json.loads(before_runtime_recovery(RENDERED_LIVE)["resources"][address]["definition"])
            definition["Comment"] = "another revision"
            self.reject(lambda p, a=address, d=json.dumps(definition): bind_definition(p, a, d), "P3C9 machine definition " + address)

    def test_machine_update_shape(self):
        self.reject(lambda p: self.change(p, STANDBY).update(after_unknown={"definition": True}), "P3A3 update unknown " + STANDBY)
        self.reject(lambda p: resource(p, STANDBY).update(previous_address='aws_sfn_state_machine.runtime["old"]'), "P3A3 update import/move " + STANDBY)
        self.reject(lambda p: self.change(p, STANDBY).update(before={**self.change(p, STANDBY)["before"], "name": "stale"}), "P3A3 update not bound to refreshed state " + STANDBY)

    def test_planned_values_outputs_and_drift(self):
        def planned_missing(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(planned_missing, "P3C9 planned resource coverage", sync=False)
        def planned_other(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == STANDBY)["values"] = {**after(plan, STANDBY), "definition": "{}"}
        self.reject(planned_other, "P3C9 planned value inconsistency", sync=False)
        def output_changed(plan):
            plan["output_changes"]["aws_region"] = {"actions": ["update"], "before": "ap-northeast-1", "after": "us-east-1", "after_unknown": False}
        self.reject(output_changed, "P3C9 output changed")
        def output_snapshot(plan):
            plan["planned_values"].setdefault("outputs", {})["extra"] = {"sensitive": False, "value": "x"}
        self.reject(output_snapshot, "P3C9 output snapshot changed", sync=False)
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=P3C1_SHA + "@30")
        self.reject(lambda p: bind_refreshed(p, LAST_GOOD, {**after(p, LAST_GOOD), "value": "0" * 40}), "P3C1 desired image")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        # The gate on the source P3-c9 was applied from; today's source has P3-c8 and refuses the plan.
        export = G.exporter.export
        source = mock.patch.object(G.exporter, "export", side_effect=lambda *a, **k: before_runtime_recovery(export(*a, **k)))
        with tempfile.TemporaryDirectory() as temporary, source:
            plan = p3c9_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c9", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                             {"mode": "p3c9", "creates": 0, "changes": 1, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("p3c9", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            self.assertEqual(entry.call("p3c9", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            for other, refusal in (("p3c7", "REJECT P3C7 machine definition " + STANDBY), ("p3c6", "REJECT P3C6 added states")):
                code, out, err = entry.call(other, str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
                self.assertEqual(code, 1, other)
                self.assertIn(refusal, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c9_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c9", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C9 machine definition " + OPEN, err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c7_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c9", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C9 machine definition " + GUARD, err)

    def test_the_cli_takes_the_read_back(self):
        self.assertIn("cold-standby-plan-gate.sh p3c9 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


P3C8_MACHINES = (OPEN, STANDBY)


def p3c8_plan(rendered=None, stored=None):
    """P3-c8 on the state P3-c9 left (the runtime bundle's state, od_standby as P3-c9 applied it, origin_guard as P3-c7
    applied it): day_open and od_standby alone update, from the definitions P3-c9 left (or `stored`, by address) to the
    reviewed source (or `rendered`), in place and definition only; everything else no-op. The image parameters and the
    running task definition are those of p3c1_plan."""
    plan = p3c6_bundled()
    for address in P3C8_MACHINES:
        kept = without_runtime_recovery(address, RENDERED_LIVE["resources"][address]["definition"])
        values = {**after(plan, address), "definition": (stored or {}).get(address, kept)}
        bind_refreshed(plan, address, values)
        resource(plan, address)["change"].update(actions=["update"], after={**values, "definition": (rendered or RENDERED_LIVE)["resources"][address]["definition"]}, after_unknown={})
    p3a3_sync(plan)
    return plan


def p3c8_stored(address, edit):
    """The definition P3-c9 left, then an edit of its states, for one machine."""
    document = json.loads(without_runtime_recovery(address, RENDERED_LIVE["resources"][address]["definition"]))
    edit(document["States"])
    return {address: json.dumps(document)}


def p3c8_rendered(address, edit):
    """The reviewed source with an edit of one new definition."""
    rendered = copy.deepcopy(RENDERED_LIVE)
    document = json.loads(rendered["resources"][address]["definition"])
    edit(document["States"])
    rendered["resources"][address]["definition"] = json.dumps(document)
    return rendered


class P3c8Tests(CutoverCase):
    """validate_p3c8 on the exact 0 / 2 / 0 plan over the state P3-c9 left."""

    def reject(self, mutate, prefix, rendered=None, stored=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = p3c8_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_p3c8(plan, rendered or RENDERED_LIVE, GRANTS, read_back, ignores), prefix)

    def passes(self, plan, read_back=P3C1_READ_BACK):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return G.validate_p3c8(plan, RENDERED_LIVE, GRANTS, read_back)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = p3c8_plan()
        result = self.passes(plan)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "p3c8", "creates": 0, "changes": 2, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["update"]), sum(a not in (["update"], ["no-op"]) for a in actions)), (2, 0))
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(plan)

    def test_the_transition_is_from_p3c9_to_the_reviewed_source(self):
        """Before: the definitions P3-c9 left. After: the reviewed ones. The gate undoes exactly this change."""
        plan = p3c8_plan()
        for address, kept in ((OPEN, RUNTIME_RECOVERY_BEFORE[OPEN]), (STANDBY, OPERATOR_PREPARE_REVIEWED[STANDBY])):
            change = resource(plan, address)["change"]
            self.assertEqual(canonical_digest(change["before"]["definition"]), kept, address)
            self.assertEqual(canonical_digest(change["after"]["definition"]), RUNTIME_RECOVERY_REVIEWED[address], address)
            live = RENDERED_LIVE["resources"][address]["definition"]
            self.assertEqual(G.p3c8_previous(address, json.loads(live)), json.loads(without_runtime_recovery(address, live)), address)
        # Written out, not read from the gate.
        self.assertEqual((G.P3C8_OPEN, G.P3C8_STANDBY), P3C8_MACHINES)
        self.assertEqual(G.P3C8_ADDED, {OPEN: frozenset(), STANDBY: frozenset(RUNTIME_RECOVERY_STATES)})
        self.assertEqual(G.P3C8_CHANGED, {OPEN: frozenset({"AttestSpot", "RdsAvailable", "RefreshReadyAttest"}),
                                          STANDBY: frozenset({"ActionChoice", "AttestFailback", "PathChoice", "PlannedHolderChoice", "PrepareGate"})})
        self.assertEqual((G.P3C8_ATTESTED, G.P3C8_RESET), (RUNTIME_RECOVERY_ATTESTED, RUNTIME_RECOVERY_RESET))
        # The two automatic stops of the input are the ones the reviewed machines start, by reason and state.
        starts = set()
        for address in (OPEN, GUARD, STANDBY, CLOSE):
            for name, state in json.loads(RENDERED_LIVE["resources"][address]["definition"])["States"].items():
                if state.get("Resource", "").endswith(":startExecution") and '"action":"stop"' in state["Arguments"]["Input"]:
                    starts.add((re.search('"reason":"([^"]+)"', state["Arguments"]["Input"])[1], name))
        self.assertEqual(starts, {("guard-signal", "StopStray"), ("spot-recovered", "StopPreparedOd")})
        self.assertEqual(set(re.findall(r"\$request\.reason='([^']+)' and \$contains\(\$request\.scheduledTime, /\^manual-arn:[^/]*-([A-Za-z]+)\$/\)", G.P3C8_STOP)), starts)

    def test_a_requested_stop_is_decided_in_every_mode(self):
        """The stop modes are the seven modes, once each: the ones a failover or a failback uses the host in never lead to a stop."""
        choices = G.P3C8_STOP_MODES["Choices"]
        modes = [re.findall(r"'([a-z-]+)'", re.search(r"\$stopMode\.state\.S in \[([^\]]+)\]", choice["Condition"])[1]) for choice in choices]
        self.assertEqual(modes[0], modes[1])
        self.assertEqual((sorted(modes[0]), sorted(modes[2])), (["day-close", "degraded", "off", "spot-active"], ["failback", "failover-prep", "od-active"]))
        self.assertEqual([choice["Next"] for choice in choices], ["FenceStopOd", "ReadPlannedHolder", "Release"])
        self.assertEqual(G.P3C8_MODE_READS, {"ReadGateMode": ("gateMode", "GatePeerChoice"), "ReadStopMode": ("stopMode", "StopModeChoice")})

    def test_only_a_spot_attestation_resets_the_count(self):
        """Every proof of a Spot in the two definitions carries the reset, but the refresh of od_standby, which has its own
        state for it; no proof of the On-Demand host does."""
        proofs = {}
        for address in P3C8_MACHINES:
            for name, state in json.loads(RENDERED_LIVE["resources"][address]["definition"])["States"].items():
                items = (state.get("Arguments") or {}).get("TransactItems") or []
                if any(item.get("Put", {}).get("Item", {}).get("pk") == {"S": "{% 'ready#' & $target %}"} for item in items):
                    proofs[(address, name)] = any("healthFailures" in item.get("Update", {}).get("UpdateExpression", "") for item in items)
        attested = {(address, name) for address, names in RUNTIME_RECOVERY_ATTESTED.items() for name in names}
        self.assertEqual({key for key, reset in proofs.items() if reset}, attested)
        self.assertEqual({key for key, reset in proofs.items() if not reset},
                         {(OPEN, "MorningOdAttestation"), *((STANDBY, name) for name in ("AttestOd", "RefreshOdAttestation", "RefreshSpotAttest", "SuperviseOdAttestation"))})

    def test_every_mode_stays_exact(self):
        self.judge(lambda: G.validate_p3c8(p3c_converged(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C8 exact updates")
        self.judge(lambda: G.validate_p3c8(spot_bundle_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C8 exact updates")
        self.judge(lambda: G.validate_p3c8(p3c7_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C8 machine definition " + GUARD)
        self.judge(lambda: G.validate_p3c8(p3c6_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C8 exact updates")
        self.judge(lambda: G.validate_p3c8(p3c9_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C8 exact updates")
        self.judge(lambda: G.validate_p3c9(p3c8_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C9 machine definition " + OPEN)
        self.judge(lambda: G.validate_p3c7(p3c8_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C7 machine definition " + OPEN)
        self.judge(lambda: G.validate_p3c6(p3c8_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C6 machine definition " + OPEN)
        self.judge(lambda: G.validate_spot_bundle(p3c8_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "BUNDLE machine definition " + OPEN)
        # Without P3-c9 applied, this change and P3-c9 would go in one apply: refused.
        early = {STANDBY: without_operator_prepare(STANDBY, without_runtime_recovery(STANDBY, RENDERED_LIVE["resources"][STANDBY]["definition"]))}
        self.reject(lambda p: None, "P3C8 added states " + STANDBY, stored=early)

    def test_anything_else_changing_rejects(self):
        for other in (GUARD, CLOSE, 'aws_sfn_state_machine.runtime["ready_check"]', "aws_iam_role_policy.runtime_orchestrator", GROUP, TEMPLATE, BUNDLE,
                      MEASURE_TEMPLATE, "aws_instance.demo", "aws_eip.ec2_origin", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "P3C8 exact updates")
        for address in P3C8_MACHINES:
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["no-op"]), "P3C8 exact updates")
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["delete", "create"]), "P3A3 update action " + address)
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(name="another"), "P3C8 machine changed fields " + address)
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "P3C8 all prior resources represented")
        self.reject(lambda p: self.change(p, CLOSE)["after"].update(definition="{}"), "P3C8 existing changed " + CLOSE)
        self.reject(lambda p: self.change(p, CLOSE).update(after_unknown={"definition": True}), "P3C8 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "P3C8 existing changed")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "P3C8 existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "P3C8 existing unknown/moved")

    def test_the_reviewed_definitions_are_required(self):
        for address in P3C8_MACHINES:
            unreviewed = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            unreviewed["States"]["Release"]["Comment"] = "unreviewed"
            self.reject(lambda p, a=address, d=json.dumps(unreviewed): self.change(p, a)["after"].update(definition=d), "P3C8 machine reviewed definition " + address)

    def test_the_stored_definitions_are_the_ones_p3c9_left(self):
        for address, kept in ((OPEN, "AttestSpot"), (STANDBY, "AttestFailback")):
            live = json.loads(RENDERED_LIVE["resources"][address]["definition"])["States"]
            def already(states):
                states[kept] = live[kept]
            self.reject(lambda p: None, "P3C8 changed states " + address, stored=p3c8_stored(address, already))
            def extra(states):
                states["Retired"] = {"Type": "Succeed"}
            self.reject(lambda p: None, "P3C8 added states " + address, stored=p3c8_stored(address, extra))
            def other_timeout(states):
                states["Release"]["TimeoutSeconds"] = 99
            self.reject(lambda p: None, "P3C8 changed states " + address, stored=p3c8_stored(address, other_timeout))
            def other_proof(states):
                states[kept]["TimeoutSeconds"] = 99
            self.reject(lambda p: None, "P3C8 definition changes beyond the reviewed states " + address, stored=p3c8_stored(address, other_proof))
            # Already applied: nothing to change in this one.
            self.reject(lambda p: None, "P3C8 machine changed fields " + address, stored={address: RENDERED_LIVE["resources"][address]["definition"]})
        def edited(name, edit):
            return lambda states: edit(states[name])
        beyond = [
            (OPEN, edited("RdsAvailable", lambda s: s["Choices"][1].update(Condition=s["Choices"][1]["Condition"].replace("$polls<40", "$polls<41")))),
            (OPEN, edited("RdsAvailable", lambda s: s.update(Default="Failed"))),
            (STANDBY, edited("PrepareGate", lambda s: s.update(Default="Failure"))),
            (STANDBY, edited("PathChoice", lambda s: s.update(Default="Failure"))),
            (STANDBY, edited("ActionChoice", lambda s: s.update(Default="Failed"))),
            (STANDBY, edited("ActionChoice", lambda s: s["Choices"][0].update(Condition="{% false %}"))),
            (STANDBY, edited("PlannedHolderChoice", lambda s: s.update(Default="PlannedFailoverMode"))),
            (STANDBY, edited("PlannedHolderChoice", lambda s: s["Choices"][0].update(Condition="{% true %}"))),
        ]
        for address, edit in beyond:
            self.reject(lambda p: None, "P3C8 definition changes beyond the reviewed states " + address, stored=p3c8_stored(address, edit))
        def order(states):
            states["PathChoice"]["Choices"].reverse()
        self.reject(lambda p: None, "P3C8 definition changes beyond the reviewed states " + STANDBY, stored=p3c8_stored(STANDBY, order))
        gate = json.loads(RENDERED_LIVE["resources"][STANDBY]["definition"])["States"]["ReadGateMode"]
        self.reject(lambda p: None, "P3C8 added states " + STANDBY, stored=p3c8_stored(STANDBY, lambda states: states.update(ReadGateMode=gate)))

    def test_the_new_content_is_read_by_the_gate(self):
        def state(name, edit):
            return lambda states: edit(states[name])
        def items(name, edit):
            return lambda states: edit(states[name]["Arguments"]["TransactItems"])
        def swap(name, old, new, index=-1):
            def edit(states):
                choice = states[name]["Choices"][index]
                assert choice["Condition"].count(old) == 1, (name, old)
                choice["Condition"] = choice["Condition"].replace(old, new)
            return edit
        def branch(target, edit):
            return lambda states: edit(next(choice for choice in states["PathChoice"]["Choices"] if choice["Next"] == target))
        def reworded(old, new):
            def edit(choice):
                assert choice["Condition"].count(old) == 1, old
                choice["Condition"] = choice["Condition"].replace(old, new)
            return edit
        paths = json.loads(RENDERED_LIVE["resources"][STANDBY]["definition"])["States"]["PathChoice"]["Choices"]
        host = re.search(r"\['none','([^']+)'\]", next(c for c in paths if c["Next"] == "ReadPlannedHolder")["Condition"])[1]
        requested = [c["Next"] for c in paths].index("ReadStopMode")
        resets = []
        for address, name in ((OPEN, "AttestSpot"), (OPEN, "RefreshReadyAttest"), (STANDBY, "AttestFailback")):
            resets += [(address, "P3C8 count reset " + name, items(name, edit)) for edit in (
                lambda i: i[4]["Update"].update(ExpressionAttributeValues={":none": {"N": "1"}}),
                lambda i: i[4]["Update"]["Key"]["pk"].update(S="{% 'instance#' & $holder %}"),
                lambda i: i[4]["Update"].update(TableName="another"),
                lambda i: i[4]["Update"].update(ConditionExpression="attribute_exists(pk)"),
                lambda i: i[3]["Put"]["Item"]["pk"].update(S="{% 'ready#' & $holder %}"),
                lambda i: i.append(copy.deepcopy(i[4])),
                lambda i: i.reverse())]
        cases = resets + [
            (OPEN, "P3C8 changed states", items("AttestSpot", lambda i: i.pop())),
            (OPEN, "P3C8 database statuses", swap("RdsAvailable", ",'upgrading']", ",'upgrading','maintenance']")),
            (OPEN, "P3C8 database statuses", swap("RdsAvailable", ",'upgrading']", ",'modifying']")),
            (OPEN, "P3C8 database statuses", swap("RdsAvailable", "$polls<40", "$polls<80")),
            (OPEN, "P3C8 database statuses", swap("RdsAvailable", " and $millis()<$rdsWaitUntil", "")),
            (OPEN, "P3C8 database statuses", state("RdsAvailable", lambda s: s["Choices"][1].update(Next="OpenMode"))),
            (OPEN, "P3C8 database statuses", state("RdsAvailable", lambda s: s["Choices"].append({"Condition": "{% $dbStatus='maintenance' %}", "Next": "WaitRds"}))),
            (OPEN, "P3C8 added states", lambda states: states.update(Retired={"Type": "Succeed"})),
            (STANDBY, "P3C8 peer branch", state("PrepareGate", lambda s: s["Choices"].pop(2))),
            (STANDBY, "P3C8 peer branch", swap("PrepareGate", "$mode.state.S='failover-prep'", "$mode.state.S!='off'", 2)),
            (STANDBY, "P3C8 gate branch", swap("PrepareGate", "['spot-active','degraded']", "['spot-active','degraded','off']")),
            (STANDBY, "P3C8 gate branch", swap("PrepareGate", " and $exists($day.odStartedAt.N)", "")),
            (STANDBY, "P3C8 gate branch", state("PrepareGate", lambda s: s["Choices"][-1].update(Next="PreparePath"))),
            (STANDBY, "P3C8 gate branch", state("PrepareGate", lambda s: s["Choices"].insert(0, s["Choices"].pop()))),
            (STANDBY, "P3C8 gate branch", state("PrepareGate", lambda s: s.update(Default="PreparePath"))),
            (STANDBY, "P3C8 mode read ReadGateMode", state("ReadGateMode", lambda s: s["Arguments"].update(ConsistentRead=False))),
            (STANDBY, "P3C8 mode read ReadGateMode", state("ReadGateMode", lambda s: s.update(Assign={"gateMode": "{% $mode %}"}))),
            (STANDBY, "P3C8 mode read ReadGateMode", state("ReadGateMode", lambda s: s["Catch"][0].update(Next="PreparePath"))),
            (STANDBY, "P3C8 mode read ReadGateMode", state("ReadGateMode", lambda s: s.update(Next="PreparePath"))),
            (STANDBY, "P3C8 gate peer", state("GatePeerChoice", lambda s: s["Choices"][0].update(Next="PreparePath"))),
            (STANDBY, "P3C8 gate peer", state("GatePeerChoice", lambda s: s.update(Default="PreparePath"))),
            (STANDBY, "P3C8 gate peer", state("GatePeerChoice", lambda s: s["Choices"].append({"Condition": "{% true %}", "Next": "PreparePath"}))),
            (STANDBY, "P3C8 gate peer", swap("GatePeerChoice", "$gateMode.state.S='failover-prep'", "$mode.state.S='failover-prep'")),
            (STANDBY, "P3C8 gate peer", swap("GatePeerChoice", " and $gateMode.enabled.BOOL=true", "")),
            (STANDBY, "P3C8 host", swap("PrepareGate", "$instances[InstanceId='" + host + "'][0].State.Name='stopped'", "true", 0)),
            (STANDBY, "P3C8 stop input", swap("ActionChoice", " and $request.expectedHolder!='" + host + "'", "", 0)),
            (STANDBY, "P3C8 stop input", swap("ActionChoice", "$request.expectedHolder!='" + host + "'", "$request.expectedHolder!='i-0123456789abcdef0'", 0)),
            (STANDBY, "P3C8 stop input", swap("ActionChoice", " and $count($keys($request))=4", "", 0)),
            (STANDBY, "P3C8 stop input", swap("ActionChoice", "($holder='' ? 'none' : $holder)", "$request.expectedHolder", 0)),
            (STANDBY, "P3C8 stop input", swap("ActionChoice", " and $not($exists($request.expectedHolder))", "", 0)),
            (STANDBY, "P3C8 stop input", swap("ActionChoice", "-StopStray$/", "$/", 0)),
            (STANDBY, "P3C8 changed states", state("ActionChoice", lambda s: s["Choices"][0].update(Condition="{% $request.action='stop' %}"))),
            (STANDBY, "P3C8 stop input", state("ActionChoice", lambda s: s.update(Default="BootstrapStop"))),
            (STANDBY, "P3C8 stop input", swap("ActionChoice", " and $count($keys($request))=4", "", 2)),
            (STANDBY, "P3C8 stop paths", branch("FenceStopOd", reworded(" and $request.action='supervise'", ""))),
            (STANDBY, "P3C8 stop paths", branch("FenceStopOd", reworded("$request.action='supervise'", "$not($exists($request.expectedHolder))"))),
            (STANDBY, "P3C8 stop paths", branch("ReadStopMode", reworded("$path='stop'", "$path='stop' and $exists($request.expectedHolder)"))),
            (STANDBY, "P3C8 stop paths", branch("ReadStopMode", lambda choice: choice.update(Next="FenceStopOd"))),
            (STANDBY, "P3C8 stop paths", state("PathChoice", lambda s: s["Choices"].append({"Condition": "{% $path='stop' %}", "Next": "FenceStopOd"}))),
            (STANDBY, "P3C8 stop paths", state("PathChoice", lambda s: s["Choices"].insert(0, s["Choices"].pop(requested)))),
            (STANDBY, "P3C8 stop paths", branch("ReadPlannedHolder", reworded("$path='prepare' and ", ""))),
            (STANDBY, "P3C8 stop paths", branch("ReadPlannedHolder", reworded("['none',", "['none','i-0123456789abcdef0',"))),
            (STANDBY, "P3C8 stop paths", branch("ReadPlannedHolder", lambda choice: choice.update(Next="FailoverMode"))),
            (STANDBY, "P3C8 mode read ReadStopMode", state("ReadStopMode", lambda s: s["Arguments"].update(ConsistentRead=False))),
            (STANDBY, "P3C8 mode read ReadStopMode", state("ReadStopMode", lambda s: s.update(Assign={"stopMode": "{% $mode %}"}))),
            (STANDBY, "P3C8 mode read ReadStopMode", state("ReadStopMode", lambda s: s["Catch"][0].update(Next="FenceStopOd"))),
            (STANDBY, "P3C8 mode read ReadStopMode", state("ReadStopMode", lambda s: s.update(Next="FenceStopOd"))),
            (STANDBY, "P3C8 stop modes", swap("StopModeChoice", "'off',", "'off','failover-prep',", 0)),
            (STANDBY, "P3C8 stop modes", swap("StopModeChoice", "'off',", "'off','od-active',", 1)),
            (STANDBY, "P3C8 stop modes", swap("StopModeChoice", ",'failback'", "", 2)),
            (STANDBY, "P3C8 stop modes", swap("StopModeChoice", "$stopMode.state.S", "$mode.state.S", 0)),
            (STANDBY, "P3C8 stop modes", swap("StopModeChoice", " and $not($exists($request.expectedHolder))", "", 0)),
            (STANDBY, "P3C8 stop modes", swap("StopModeChoice", " and $not($exists($request.expectedHolder))", "", 2)),
            (STANDBY, "P3C8 stop modes", state("StopModeChoice", lambda s: s["Choices"][1].update(Next="FenceStopOd"))),
            (STANDBY, "P3C8 stop modes", state("StopModeChoice", lambda s: s["Choices"][2].update(Next="FenceStopOd"))),
            (STANDBY, "P3C8 stop modes", state("StopModeChoice", lambda s: s["Choices"].reverse())),
            (STANDBY, "P3C8 stop modes", state("StopModeChoice", lambda s: s.update(Default="Release"))),
            (STANDBY, "P3C8 planned holder", swap("PlannedHolderChoice", "($plannedHolder='' ? 'none' : $plannedHolder)=$request.expectedHolder", "true")),
            (STANDBY, "P3C8 planned holder", swap("PlannedHolderChoice", "$path='prepare' and ", "", 0)),
            (STANDBY, "P3C8 planned holder", state("PlannedHolderChoice", lambda s: s.update(Default="FenceStopOd"))),
            (STANDBY, "P3C8 added states", lambda states: states.update(Retired={"Type": "Succeed"})),
            (STANDBY, "P3C8 added states", lambda states: states.pop("GatePeerChoice")),
            (STANDBY, "P3C8 added states", lambda states: states.pop("ReadStopMode")),
            (STANDBY, "P3C8 added states", lambda states: states.pop("BadInput")),
        ]
        for address, prefix, change in cases:
            self.reject(lambda p: None, prefix, rendered=p3c8_rendered(address, change))

    def test_the_state_p3c9_left_is_required(self):
        self.reject(lambda p: bind_definition(p, GUARD, without_health_failures(GUARD, RENDERED_LIVE["resources"][GUARD]["definition"])),
                    "P3C8 machine definition " + GUARD)
        for address, today in LEGACY_TODAY.items():
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "P3C8 legacy schedule " + address)
        for address in G.P3C_NEW:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "P3C8 schedule/rule not ENABLED " + address)
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(no_backstop, "P3C8 backstop missing")
        self.reject(lambda p: None, "P3C8 group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        for address in (GUARD, CLOSE, 'aws_sfn_state_machine.runtime["ready_check"]'):
            definition = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            definition["Comment"] = "another revision"
            self.reject(lambda p, a=address, d=json.dumps(definition): bind_definition(p, a, d), "P3C8 machine definition " + address)

    def test_machine_update_shape(self):
        for address in P3C8_MACHINES:
            self.reject(lambda p, a=address: self.change(p, a).update(after_unknown={"definition": True}), "P3A3 update unknown " + address)
            self.reject(lambda p, a=address: resource(p, a).update(previous_address='aws_sfn_state_machine.runtime["old"]'), "P3A3 update import/move " + address)
            self.reject(lambda p, a=address: self.change(p, a).update(before={**self.change(p, a)["before"], "name": "stale"}), "P3A3 update not bound to refreshed state " + address)

    def test_planned_values_outputs_and_drift(self):
        def planned_missing(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(planned_missing, "P3C8 planned resource coverage", sync=False)
        def planned_other(plan):
            next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == OPEN)["values"] = {**after(plan, OPEN), "definition": "{}"}
        self.reject(planned_other, "P3C8 planned value inconsistency", sync=False)
        def output_changed(plan):
            plan["output_changes"]["aws_region"] = {"actions": ["update"], "before": "ap-northeast-1", "after": "us-east-1", "after_unknown": False}
        self.reject(output_changed, "P3C8 output changed")
        def output_snapshot(plan):
            plan["planned_values"].setdefault("outputs", {})["extra"] = {"sensitive": False, "value": "x"}
        self.reject(output_snapshot, "P3C8 output snapshot changed", sync=False)
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=P3C1_SHA + "@30")
        self.reject(lambda p: bind_refreshed(p, LAST_GOOD, {**after(p, LAST_GOOD), "value": "0" * 40}), "P3C1 desired image")

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c8_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("p3c8", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                             {"mode": "p3c8", "creates": 0, "changes": 2, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("p3c8", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            self.assertEqual(entry.call("p3c8", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            code, out, err = entry.call("p3c9", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C9 machine definition " + OPEN, err)

    def test_the_cli_takes_the_read_back(self):
        self.assertIn("cold-standby-plan-gate.sh p3c8 <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)



def spot_alerts_plan(rendered=None, stored=None):
    """#184 on the state P3-c8 left, the runtime bundle's with the five definitions of the source before it: origin_guard and
    od_standby update from those (or `stored`, by address) to the reviewed source (or `rendered`), definition only, and the
    rule and the target of the Spot mails as the provider planned them; everything else no-op."""
    plan = p3c6_bundled()
    source = rendered or SOURCE_LIVE
    for address in SPOT_ALERTS_STATES:
        values = {**after(plan, address), "definition": (stored or {}).get(address, RENDERED_LIVE["resources"][address]["definition"])}
        bind_refreshed(plan, address, values)
        resource(plan, address)["change"].update(actions=["update"], after={**values, "definition": source["resources"][address]["definition"]}, after_unknown={})
    for address, real in SPOT_ALERTS_REAL.items():
        bind_refreshed(plan, address, {**copy.deepcopy(real["before"]), **copy.deepcopy((stored or {}).get(address, {}))})
        resource(plan, address)["change"].update(actions=["update"], after=copy.deepcopy(real["after"]), after_unknown={})
    p3a3_sync(plan)
    return plan


class SpotAlertsTests(CutoverCase):
    """validate_spot_alerts on the exact 0 / 4 / 0 plan over the state P3-c8 left."""
    CHANGED = (GUARD, STANDBY, SPOT_RULE, SPOT_TARGET)

    def reject(self, mutate, prefix, rendered=None, stored=None, ignores=None, sync=True, read_back=P3C1_READ_BACK):
        plan = spot_alerts_plan(rendered, stored)
        mutate(plan)
        if sync:
            p3a3_sync(plan)
        self.judge(lambda: G.validate_spot_alerts(plan, rendered or SOURCE_LIVE, GRANTS, read_back, ignores), prefix)

    def passes(self, call):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return call()
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    @staticmethod
    def stored(address, edit):
        document = json.loads(RENDERED_LIVE["resources"][address]["definition"])
        edit(document["States"])
        return {address: json.dumps(document)}

    @staticmethod
    def rendered(address, edit):
        rendered = copy.deepcopy(SOURCE_LIVE)
        document = json.loads(rendered["resources"][address]["definition"])
        edit(document["States"])
        rendered["resources"][address]["definition"] = json.dumps(document)
        return rendered

    def test_exact_plan_passes_with_and_without_allowed_drift(self):
        plan = spot_alerts_plan()
        judge = lambda: G.validate_spot_alerts(plan, SOURCE_LIVE, GRANTS, P3C1_READ_BACK)
        result = self.passes(judge)
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "spot-alerts", "creates": 0, "changes": 4, "destroys": 0, "desired_image_sha": P3C1_SHA, "desired_version": 31})
        self.assertEqual({r["address"] for r in plan["resource_changes"] if r["change"]["actions"] != ["no-op"]}, set(self.CHANGED))
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(judge)

    def test_the_transition_is_from_p3c8_to_the_reviewed_source(self):
        """Before: the definitions P3-c7 (origin_guard) and P3-c8 (od_standby) left. After: the reviewed ones. The other three
        machines, and every other rendered value, are the same in both sources."""
        kept = {GUARD: HEALTH_FAILURES_REVIEWED[GUARD], STANDBY: RUNTIME_RECOVERY_REVIEWED[STANDBY]}
        for address, digest in kept.items():
            before, live = (source["resources"][address]["definition"] for source in (RENDERED_LIVE, SOURCE_LIVE))
            self.assertEqual((canonical_digest(before), canonical_digest(live)), (digest, SPOT_ALERTS_REVIEWED[address]), address)
            self.assertEqual(G.spot_alerts_previous(address, json.loads(live)), json.loads(before), address)
        moved = {address for address, values in SOURCE_LIVE["resources"].items() if values != RENDERED_LIVE["resources"][address]}
        self.assertEqual(moved - {GUARD, STANDBY, SPOT_RULE, SPOT_TARGET}, set())
        self.assertEqual({k: v for k, v in SOURCE_LIVE["expressions"].items() if k not in (SPOT_RULE, SPOT_TARGET)},
                         {k: v for k, v in RENDERED_LIVE["expressions"].items() if k not in (SPOT_RULE, SPOT_TARGET)})
        # Written out, not read from the gate.
        self.assertEqual(G.SPOT_ALERTS_STEPS, {GUARD: (("RecordLaunchDay", "ReleaseLaunchTally", "LaunchNoticeChoice"),),
                                               STANDBY: (("CoolSpot", "ReleaseCooldown", "SpotCooldownStarted"), ("ResetCooldown", "ReleaseResume", "SpotResumed"))})
        self.assertEqual({address: G.spot_alerts_added(address) for address in G.SPOT_ALERTS_STEPS},
                         {address: {name for added in steps.values() for name in added} for address, steps in SPOT_ALERTS_STATES.items()})

    def test_the_provider_s_values_are_the_reviewed_ones(self):
        """The real update, field by field; the source renders to exactly its new values."""
        for address, fields in ((SPOT_RULE, {"description", "event_pattern"}), (SPOT_TARGET, {"input_path", "input_transformer"})):
            real = SPOT_ALERTS_REAL[address]
            self.assertEqual({key for key in real["before"] if real["before"][key] != real["after"][key]}, fields)
            rendered = SOURCE_LIVE["resources"][address]
            self.assertEqual({key: real["after"][key] for key in fields & set(rendered)}, {key: rendered[key] for key in fields & set(rendered)})
        self.assertEqual((SPOT_ALERTS_REAL[SPOT_TARGET]["after"]["input_path"], SPOT_ALERTS_REAL[SPOT_TARGET]["after"]["input_transformer"]), ("$.detail.output", []))

    def test_every_mode_stays_exact(self):
        judge = lambda plan: lambda: G.validate_spot_alerts(plan, SOURCE_LIVE, GRANTS, P3C1_READ_BACK)
        self.judge(judge(p3c_converged()), "SPOTALERTS exact updates")
        self.judge(judge(p3c8_plan()), "SPOTALERTS machine definition " + OPEN)
        self.judge(lambda: G.validate_p3c8(spot_alerts_plan(), SOURCE_LIVE, GRANTS, P3C1_READ_BACK), "P3C8 machine definition " + GUARD)
        self.judge(lambda: G.validate_p3c7(spot_alerts_plan(), SOURCE_LIVE, GRANTS, P3C1_READ_BACK), "P3C7 machine definition " + STANDBY)

    def test_the_other_modes_once_this_is_merged_and_once_it_is_applied(self):
        """Merged and not applied, the modes still ahead refuse the state; applied, they take it."""
        def applied(plan):
            for address in SPOT_ALERTS_STATES:
                bind_definition(plan, address, SOURCE_LIVE["resources"][address]["definition"])
            for address, real in SPOT_ALERTS_REAL.items():
                bind_refreshed(plan, address, copy.deepcopy(real["after"]))
                noop(plan, address)
            cognito_sync(plan)
            return plan
        judge = lambda plan: G.validate_cognito(plan, SOURCE_LIVE, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS)
        self.judge(lambda: judge(cognito_plan()), "COGNITO machine definition " + GUARD)
        self.assertEqual(self.passes(lambda: judge(applied(cognito_plan())))["result"], "PASS")

    def test_anything_else_changing_rejects(self):
        for other in (OPEN, CLOSE, 'aws_sfn_state_machine.runtime["ready_check"]', "aws_iam_role_policy.runtime_orchestrator", "aws_sns_topic_policy.alerts",
                      "aws_cloudwatch_event_rule.runtime_orchestration_failed", "aws_cloudwatch_event_target.runtime_orchestration_failed",
                      "aws_cloudwatch_event_rule.origin_guard_signals", GROUP, "aws_instance.demo", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "SPOTALERTS exact updates")
        for address in self.CHANGED:
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["no-op"]), "SPOTALERTS exact updates")
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["delete", "create"]), "P3A3 update action " + address)
            self.reject(lambda p, a=address: self.change(p, a).update(after_unknown={"arn": True}), "P3A3 update unknown " + address)
            self.reject(lambda p, a=address: resource(p, a).update(previous_address="aws_instance.old"), "P3A3 update import/move " + address)
            self.reject(lambda p, a=address: self.change(p, a).update(before={**self.change(p, a)["before"], "arn": "stale"}), "P3A3 update not bound to refreshed state " + address)
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "SPOTALERTS all prior resources represented")
        self.reject(lambda p: self.change(p, CLOSE)["after"].update(definition="{}"), "SPOTALERTS existing changed " + CLOSE)
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "SPOTALERTS existing changed")
        self.reject(lambda p: self.change(p, CLOSE).update(after_unknown={"definition": True}), "SPOTALERTS existing unknown/moved")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "SPOTALERTS existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "SPOTALERTS existing unknown/moved")

    def test_the_definitions_are_the_reviewed_ones(self):
        for address in SPOT_ALERTS_STATES:
            unreviewed = json.loads(SOURCE_LIVE["resources"][address]["definition"])
            unreviewed["States"]["Release"]["Comment"] = "unreviewed"
            self.reject(lambda p, a=address, d=json.dumps(unreviewed): self.change(p, a)["after"].update(definition=d), "SPOTALERTS machine reviewed definition " + address)
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(name="another"), "SPOTALERTS machine changed fields " + address)
            # What the state holds: not yet P3-c8's, edited by hand, or already the new one.
            self.reject(lambda p: None, "SPOTALERTS definition changes beyond the reviewed states " + address, stored=self.stored(address, lambda s: s["Release"].update(TimeoutSeconds=99)))
            self.reject(lambda p: None, "SPOTALERTS added states " + address, stored=self.stored(address, lambda s: s.update(Retired={"Type": "Succeed"})))
            self.reject(lambda p: None, "SPOTALERTS machine changed fields " + address, stored={address: SOURCE_LIVE["resources"][address]["definition"]})
        self.reject(lambda p: None, "SPOTALERTS added states " + STANDBY,
                    stored={STANDBY: without_runtime_recovery(STANDBY, RENDERED_LIVE["resources"][STANDBY]["definition"])})

    def test_the_new_states_are_read_by_the_gate(self):
        def state(name, edit):
            return lambda states: edit(states[name])
        cases = [
            (GUARD, "SPOTALERTS added states", lambda states: states.pop("SpotLaunchFailing")),
            (GUARD, "SPOTALERTS added states", lambda states: states.update(Extra={"Type": "Succeed"})),
            (STANDBY, "SPOTALERTS added states", lambda states: states.pop("HolderLeaving")),
            (GUARD, "SPOTALERTS definition changes beyond", state("ReadLaunchDay", lambda s: s.update(TimeoutSeconds=99))),
            (STANDBY, "SPOTALERTS definition changes beyond", state("RecordCooldown", lambda s: s.update(Next="ResumeSpot"))),
            (GUARD, "SPOTALERTS launch choice", state("LaunchNoticeChoice", lambda s: s.update(Default="Failed"))),
            (GUARD, "SPOTALERTS launch choice", state("LaunchNoticeChoice", lambda s: s["Choices"][0].update(Next="Reconcile"))),
            (GUARD, "SPOTALERTS launch choice", state("LaunchNoticeChoice", lambda s: s["Choices"].append({"Condition": "{% true %}", "Next": "Failed"}))),
        ]
        for address, steps in G.SPOT_ALERTS_STEPS.items():
            for work, release, follow in steps:
                cases += [(address, "SPOTALERTS release " + release, state(work, lambda s: s.update(Next="Release"))),
                          (address, "SPOTALERTS release " + release, state(release, lambda s: s.update(Next="Done"))),
                          (address, "SPOTALERTS release " + release, state(release, lambda s: s["Arguments"]["TransactItems"].pop())),
                          (address, "SPOTALERTS release " + release, state(release, lambda s, f=follow: s["Catch"][0].update(Next=f)))]
            for name in G.SPOT_ALERTS_ENDS[address]:
                cases += [(address, "SPOTALERTS end " + name, state(name, lambda s: s["Output"].update(outcome="other"))),
                          (address, "SPOTALERTS end " + name, state(name, lambda s: s.update(Type="Pass"))),
                          (address, "SPOTALERTS end " + name, state(name, lambda s: s.update(Assign={"x": 1})))]
        for address, prefix, edit in cases:
            self.reject(lambda p: None, prefix, rendered=self.rendered(address, edit))

    def test_the_rule_and_its_target(self):
        pattern = json.loads(SPOT_ALERTS_REAL[SPOT_RULE]["after"]["event_pattern"])
        def ruled(edit):
            """The same change of the pattern in the source and in the plan."""
            changed = copy.deepcopy(pattern)
            edit(changed)
            rendered = copy.deepcopy(SOURCE_LIVE)
            rendered["resources"][SPOT_RULE]["event_pattern"] = json.dumps(changed)
            return rendered, lambda p: self.change(p, SPOT_RULE)["after"].update(event_pattern=json.dumps(changed))
        for edit in (lambda e: e["detail"]["output"].pop(), lambda e: e["detail"].pop("output"), lambda e: e["detail"].update(status=["SUCCEEDED", "FAILED"]),
                     lambda e: e.update(source=["aws.autoscaling"]), lambda e: e["detail"]["stateMachineArn"].pop(),
                     lambda e: e["detail"]["output"].append({"wildcard": "*"})):
            rendered, planned = ruled(edit)
            self.reject(planned, "SPOTALERTS rule outcomes", rendered=rendered)
        for address, field, value in ((SPOT_RULE, "event_pattern", "{}"), (SPOT_RULE, "description", "other"), (SPOT_TARGET, "input_path", "$.detail"),
                                      (SPOT_TARGET, "input_transformer", [{"input_paths": {}, "input_template": "\"x\""}])):
            self.reject(lambda p: self.change(p, address)["after"].update({field: value}), "SPOTALERTS reviewed values " + address)
        for address, field, value in ((SPOT_RULE, "state", "DISABLED"), (SPOT_RULE, "name", "another"), (SPOT_TARGET, "arn", "another"), (SPOT_TARGET, "target_id", "another")):
            self.reject(lambda p: self.change(p, address)["after"].update({field: value}), "SPOTALERTS changed fields " + address)
        for address, field, value in ((SPOT_RULE, "description", "edited by hand"), (SPOT_RULE, "event_pattern", json.dumps({"source": ["aws.ec2"]})),
                                      (SPOT_TARGET, "input_path", "$.time"), (SPOT_TARGET, "input_transformer", [{"input_paths": {}, "input_template": "\"x\""}])):
            self.reject(lambda p: None, "SPOTALERTS previous values " + address, stored={address: {field: value}})

    def test_the_state_p3c8_left_is_required(self):
        self.reject(lambda p: bind_definition(p, OPEN, without_runtime_recovery(OPEN, RENDERED_LIVE["resources"][OPEN]["definition"])), "SPOTALERTS machine definition " + OPEN)
        self.reject(lambda p: bind_refreshed(p, "aws_cloudwatch_event_rule.runtime_orchestration_failed",
                                             {**after(p, "aws_cloudwatch_event_rule.runtime_orchestration_failed"), "state": "DISABLED"}), "SPOTALERTS schedule/rule not ENABLED")
        self.reject(lambda p: None, "SPOTALERTS group desired owner", ignores=["[desired_capacity]", "[min_size]"])

    def test_planned_values_outputs_and_drift(self):
        def planned_missing(plan):
            plan["planned_values"]["root_module"]["resources"] = [r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] != "aws_instance.demo"]
        self.reject(planned_missing, "SPOTALERTS planned resource coverage", sync=False)
        def output_changed(plan):
            plan["output_changes"]["aws_region"] = {"actions": ["update"], "before": "ap-northeast-1", "after": "us-east-1", "after_unknown": False}
        self.reject(output_changed, "SPOTALERTS output changed")
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=P3C1_SHA + "@30")

    def test_entry_point_and_mode_separation(self):
        self.assertIn("cold-standby-plan-gate.sh spot-alerts <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = spot_alerts_plan()
            plan["resource_drift"] = [desired_drift(plan)]
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("spot-alerts", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys")}, {"mode": "spot-alerts", "creates": 0, "changes": 4, "destroys": 0})
            self.assertEqual(entry.call("spot-alerts", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            code, out, err = entry.call("p3c8", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C8 exact updates", err)


def bind_refreshed_keep(plan, address):
    """The refreshed state takes the plan's before value, as if AWS had refreshed it so; the plan itself is kept."""
    for r in plan["prior_state"]["values"]["root_module"]["resources"]:
        if r["address"] == address:
            r["values"] = copy.deepcopy(resource(plan, address)["change"]["before"])


def vars_profile():
    """The Spot instance profile ARN as fixture_context() renders it into the definitions."""
    found = set(re.findall(r"IamInstanceProfile\.Arn='([^']*)'", json.loads(RENDERED_LIVE["resources"][STANDBY]["definition"])["States"]["FailbackIdentity"]["Choices"][0]["Condition"]))
    assert len(found) == 1, found
    return found.pop()


class CutoverDriftTests(CutoverCase):
    """After P3-c the backstop's start_time moves every night hour; any later plan accepts exactly that."""

    def plan(self, edit=None, last=BACKSTOP_LAST):
        plan = p3c_converged()
        item = backstop_drift(plan, last)
        if edit:
            edit(plan, item["change"])
            bind_refreshed(plan, BACKSTOP, item["change"]["after"])
        plan["resource_drift"] = [item]
        return plan

    def test_rules_are_separate_and_exact(self):
        self.assertEqual(G.ADDRESSES["CUTOVER_DRIFT_RULES"], {BACKSTOP: {"next_occurrence": "/start_time", "recurrence": "15 0-6,22-23 * * *", "time_zone": "Asia/Tokyo", "sizes": [0, 2, 0]}})
        self.assertEqual(G.DRIFT[BACKSTOP], ["start_time"])
        self.assertEqual(G.ADDRESSES["MEASUREMENT_DRIFT_RULES"]["aws_autoscaling_schedule.ecs_spot_measurement_backstop[0]"]["sizes"], [0, 1, 0])
        self.assertNotIn(BACKSTOP, G.NEW)

    def test_hourly_observation_passes(self):
        G.drift_check(self.plan(), {})
        G.drift_check(self.plan(last="2026-10-20T14:15:00Z"), {})

    def test_anything_else_is_refused(self):
        for last in ("2026-10-21T00:15:00Z", "2026-10-20T21:30:00Z", "2026-10-20T12:15:00Z"):
            self.judge(lambda l=last: G.drift_check(self.plan(last=l), {}), "PG4 backstop next occurrence")
        for value in ("2026-10-21T14:15:00Z", "2026-10-21T12:15:00Z"):
            self.judge(lambda v=value: G.drift_check(self.plan(lambda p, c: c["after"].update(start_time=v)), {}), "PG4 backstop next occurrence")
        for key, value in (("desired_capacity", 1), ("max_size", 1), ("recurrence", "15 * * * *"), ("time_zone", "UTC")):
            def both(plan, change, k=key, v=value):
                change["before"][k] = v
                change["after"][k] = v
            self.judge(lambda b=both: G.drift_check(self.plan(b), {}), "PG4 backstop schedule contract")
        self.judge(lambda: G.drift_check(self.plan(lambda p, c: c["before"].update(max_size=1)), {}), "PG4 unexpected drift fields")
        def configured(plan, change):
            configuration(plan, BACKSTOP)["expressions"]["start_time"] = {"constant_value": BACKSTOP_NEXT}
        self.judge(lambda: G.drift_check(self.plan(configured), {}), "PG4 backstop unconfigured time")


DATABASE = "aws_db_instance.demo"


class DatabasePatchTests(CutoverCase):
    """AWS raises the database's patch version by itself (#213): every later plan accepts exactly that, a higher patch of
    10.11, and no other version, field or address."""

    @staticmethod
    def drifted(plan, old, new, before=None, fields=None):
        """The refresh saw the version go from old to new. `before` holds what else the state had recorded otherwise,
        `fields` what both sides hold."""
        refreshed = {**after(plan, DATABASE), "engine_version": "10.11", "instance_class": "db.t4g.micro", "status": "stopped",
                     "latest_restorable_time": "2026-12-26T03:05:00Z", **(fields or {}), "engine_version_actual": new}
        bind_refreshed(plan, DATABASE, refreshed)
        plan["resource_drift"].append({"address": DATABASE, "mode": "managed", "type": "aws_db_instance", "name": "demo", "change": {
            "actions": ["update"], "before": {**refreshed, "engine_version_actual": old, **(before or {})}, "after": copy.deepcopy(refreshed), "after_unknown": {}}})
        return plan

    def passes(self, call):
        """A valid plan refused is an assertion failure here, so a mutant that refuses too much is killed too."""
        try:
            return call()
        except G.Rejected as error:
            self.fail("valid plan rejected: %s" % error)

    def refused(self, plan, prefix="PG4 database patch upgrade"):
        self.judge(lambda: G.drift_check(plan), prefix)

    def test_the_rule_is_one_field_of_one_address(self):
        self.assertEqual(G.ADDRESSES["DATABASE_DRIFT_RULES"], {DATABASE: {"patch_upgrade": "engine_version_actual", "family": "10.11"}})
        self.assertEqual(G.DRIFT[DATABASE], ["engine_version_actual", "latest_restorable_time", "status"])
        self.assertEqual([address for address, fields in G.DRIFT.items() if any("engine" in field for field in fields)], [DATABASE])

    def test_a_higher_patch_passes_alone_and_with_the_other_listed_fields(self):
        moved = {"status": "available", "latest_restorable_time": "2026-12-25T13:20:00Z"}
        # 10.11.9 to 10.11.10 is higher as a number, not as text.
        for old, new in (("10.11.18", "10.11.19"), ("10.11.18", "10.11.20"), ("10.11.9", "10.11.10"), ("10.11.0", "10.11.1")):
            for before in ({}, moved):
                self.passes(lambda: G.drift_check(self.drifted(p3c_converged(), old, new, before)))
        # As before: the other two fields without a new version.
        for before in (moved, {"status": "available"}):
            self.passes(lambda: G.drift_check(self.drifted(p3c_converged(), "10.11.19", "10.11.19", before)))

    def test_the_modes_still_ahead_accept_it(self):
        plan = self.drifted(p3c9_plan(), "10.11.18", "10.11.19", {"status": "available"})
        p3a3_sync(plan)
        self.assertEqual(self.passes(lambda: G.validate_p3c9(plan, before_runtime_recovery(RENDERED_LIVE), GRANTS, P3C1_READ_BACK))["changes"], 1)
        plan = self.drifted(p3c8_plan(), "10.11.18", "10.11.19", {"status": "available"})
        p3a3_sync(plan)
        self.assertEqual(self.passes(lambda: G.validate_p3c8(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK))["changes"], 2)
        plan = self.drifted(cognito_plan(), "10.11.18", "10.11.19", {"status": "available"})
        cognito_sync(plan)
        self.assertEqual(self.passes(lambda: G.validate_cognito(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS))["creates"], 7)

    def test_any_other_version_is_refused(self):
        for old, new in (("10.11.19", "10.11.18"), ("10.11.10", "10.11.9"), ("10.11.19", "10.6.20"), ("10.11.18", "10.12.19"), ("10.11.18", "11.4.19"),
                         ("10.6.18", "10.11.19"), ("11.4.3", "10.11.19"), ("10.11.18", "10.11"), ("10.11", "10.11.19"), ("10.11.18", "10.11.19.1"),
                         ("10.11.18", "10.11.19-log"), ("10.11.18.1", "10.11.19"), ("10.11.18", "10.11.019"), ("10.11.018", "10.11.19"), ("10.11.18", "10111.19"),
                         ("10.11.18", "10.11.19\n"), ("10.11.18", "110.11.19"), ("10.11.18", ""), ("", "10.11.19"), ("10.11.18", None), (None, "10.11.19")):
            with self.subTest(old=old, new=new):
                self.refused(self.drifted(p3c_converged(), old, new))
                # Not hidden by the fields that may move with it.
                self.refused(self.drifted(p3c_converged(), old, new, {"status": "available"}))

    def test_any_other_field_is_refused(self):
        for field, old, new in (("engine_version", "10.6", "10.11"), ("engine", "mysql", "mariadb"), ("instance_class", "db.t4g.small", "db.t4g.micro"),
                                ("allocated_storage", 20, 30), ("parameter_group_name", "default.mariadb10.6", "default.mariadb10.11"), ("publicly_accessible", False, True),
                                ("deletion_protection", True, False), ("auto_minor_version_upgrade", True, False), ("backup_retention_period", 1, 0)):
            with self.subTest(field=field):
                for actual in ("10.11.18", "10.11.19"):
                    self.refused(self.drifted(p3c_converged(), actual, "10.11.19", {field: old}, {field: new}), "PG4 unexpected drift fields")

    def test_only_an_observation_of_the_unchanged_database(self):
        def edited(edit):
            plan = self.drifted(p3c_converged(), "10.11.18", "10.11.19")
            edit(plan, plan["resource_drift"][0])
            return plan
        self.refused(edited(lambda p, d: resource(p, DATABASE)["change"].update(actions=["update"])), "PG4 drift refreshed no-op binding")
        self.refused(edited(lambda p, d: resource(p, DATABASE)["change"]["after"].update(engine_version_actual="10.11.20")), "PG4 drift refreshed no-op binding")
        self.refused(edited(lambda p, d: d["change"]["after"].update(engine_version_actual="10.11.20")), "PG4 drift refreshed no-op binding")
        self.refused(edited(lambda p, d: d["change"].update(actions=["delete"])), "PG4 drift action/unknown")
        self.refused(edited(lambda p, d: d["change"].update(after_unknown={"engine_version_actual": True})), "PG4 drift action/unknown")
        self.refused(edited(lambda p, d: p["resource_drift"].append(copy.deepcopy(d))), "PG4 duplicate drift")
        self.refused(edited(lambda p, d: d["change"]["before"].pop("engine_version_actual")), "PG4 drift object keys")
        # The same value on another address.
        plan = p3c_converged()
        refreshed = {**after(plan, "aws_instance.demo"), "engine_version_actual": "10.11.19"}
        bind_refreshed(plan, "aws_instance.demo", refreshed)
        plan["resource_drift"] = [{"address": "aws_instance.demo", "mode": "managed", "type": "aws_instance", "change": {
            "actions": ["update"], "before": {**refreshed, "engine_version_actual": "10.11.18"}, "after": copy.deepcopy(refreshed), "after_unknown": {}}}]
        self.refused(plan, "PG4 unexpected drift fields")


# The seven Cognito creates and four outputs as AWS provider 6.62.0 plans them for the reviewed cognito.tf: an offline
# scratch plan of that file and its outputs (fake keys, no backend or state, the network blocked). Written out here,
# not taken from the gate, so the gate's contract is compared with what the provider plans.
COGNITO_SHAPE = json.loads((HERE / "fixtures/provider662-cognito-create.json").read_text())
COGNITO_OWNER = "OFFLINE-OWNER"
POOL, DOMAIN, ADMIN_GROUP = "aws_cognito_user_pool.demo", "aws_cognito_user_pool_domain.demo", "aws_cognito_user_group.admin"
STORE_CLIENT, ADMIN_CLIENT = 'aws_cognito_user_pool_client.app["store"]', 'aws_cognito_user_pool_client.app["admin"]'
STORE_BRANDING, ADMIN_BRANDING = 'aws_cognito_managed_login_branding.app["store"]', 'aws_cognito_managed_login_branding.app["admin"]'
COGNITO_ADDRESSES = (POOL, DOMAIN, STORE_CLIENT, ADMIN_CLIENT, STORE_BRANDING, ADMIN_BRANDING, ADMIN_GROUP)


def cognito_sync(plan):
    p3a3_sync(plan)
    plan["planned_values"]["outputs"].update(copy.deepcopy(COGNITO_SHAPE["planned_outputs"]))


def cognito_plan():
    """The Cognito saved plan on the converged runtime state: the seven creates and four outputs of the fixture, every
    other resource no-op, and the desired and last-known-good image parameters and the running task on one SHA."""
    plan = p3c_converged()
    bind_refreshed(plan, DESIRED, ssm_values("/ec-portfolio/demo/deploy/desired-image-sha", P3C1_SHA, 31))
    bind_refreshed(plan, LAST_GOOD, ssm_values("/ec-portfolio/demo/deploy/last-known-good-image-sha", P3C1_SHA, 12))
    bind_refreshed(plan, "aws_ssm_parameter.deploy_pending_migration_image_sha", ssm_values("/ec-portfolio/demo/deploy/pending-migration-image-sha", "none", 3))
    running(plan, [{"name": "api", "image": "000000000000.dkr.ecr.ap-northeast-1.amazonaws.com/ec-portfolio-demo-api:" + P3C1_SHA}, {"name": "valkey", "image": "valkey/valkey:8"}])
    plan["resource_changes"] += copy.deepcopy(COGNITO_SHAPE["resource_changes"])
    plan["configuration"]["root_module"]["resources"] += copy.deepcopy(COGNITO_SHAPE["configuration"]["resources"])
    plan["configuration"]["root_module"]["outputs"] = {**plan["configuration"]["root_module"].get("outputs", {}), **copy.deepcopy(COGNITO_SHAPE["configuration"]["outputs"])}
    plan["output_changes"] = {**plan.get("output_changes", {}), **copy.deepcopy(COGNITO_SHAPE["output_changes"])}
    plan["variables"] = {"owner": {"value": COGNITO_OWNER}}
    cognito_sync(plan)
    return plan


def with_existing_output(plan):
    """An output that exists already, unchanged by the plan."""
    value = {"sensitive": False, "type": "string", "value": "https://demo.yoonec.dev"}
    plan["prior_state"]["values"]["outputs"]["store_url"] = copy.deepcopy(value)
    plan["output_changes"]["store_url"] = {"actions": ["no-op"], "before": value["value"], "after": value["value"], "after_unknown": False,
                                           "before_sensitive": False, "after_sensitive": False}


class RolePoliciesTests(CutoverCase):
    """A role's own copy of its separate policies, after an apply that changed some of them (PAY.JP's stages, #179): it may
    move only for a caller that names what that apply changed, and only between exactly those documents and the state's."""
    ROLE, NAME = "aws_iam_role.ec2", "MOCK-ec2"
    STATE, DEPLOY, TLS = ("aws_iam_role_policy." + name for name in ("ec2_deployment_state", "ec2_runtime_deployment", "ec2_origin_tls_backup"))

    @staticmethod
    def document(*resources):
        return {"Version": "2012-10-17", "Statement": [{"Sid": "Read", "Effect": "Allow", "Action": "ssm:GetParameter", "Resource": list(resources)}]}

    @classmethod
    def now(cls):
        return {cls.STATE: cls.document("host", "provider"), cls.DEPLOY: cls.document("db", "secret"), cls.TLS: cls.document("tls")}

    @classmethod
    def steps(cls):
        """Two applies that can have been the last: one changed one policy, the other two."""
        return [{cls.STATE: cls.document("host")}, {cls.STATE: cls.document("host", "provider", "key"), cls.DEPLOY: cls.document("db")}]

    @staticmethod
    def role_copy(documents):
        return [{"name": address.split(".")[1], "policy": json.dumps(document)} for address, document in documents.items()]

    def plan(self, step=0, before=None, now=None, policies=None):
        """The refresh after the apply steps()[step]. before, now: the copy on either side; policies: the separate ones."""
        separate = {address: {"id": self.NAME + ":" + address, "name": address.split(".")[1], "role": self.NAME, "policy": json.dumps(document)}
                    for address, document in (self.now() if policies is None else policies).items()}
        # Neither is a policy of this role: one of another role under a name of this one's, and an attachment.
        separate["aws_iam_role_policy.other"] = {"id": "MOCK-other:x", "name": "ec2_deployment_state", "role": "MOCK-other", "policy": json.dumps(self.document("other"))}
        separate["aws_iam_role_policy_attachment.ec2"] = {"id": "MOCK", "role": self.NAME, "policy_arn": "MOCK"}
        role = {"id": self.NAME, "name": self.NAME, "tags": {"Name": "MOCK"}, "inline_policy": self.role_copy(self.now()) if now is None else now}
        stored = {self.ROLE: role, **separate}
        old = {**role, "inline_policy": self.role_copy({**self.now(), **self.steps()[step]}) if before is None else before}
        entry = lambda address: {"address": address, "mode": "managed", "type": address.split(".")[0], "name": address.split(".")[1]}
        return {"prior_state": {"values": {"root_module": {"resources": [{**entry(a), "values": copy.deepcopy(v)} for a, v in stored.items()]}}},
                "resource_changes": [{**entry(a), "change": {"actions": ["no-op"], "before": copy.deepcopy(v), "after": copy.deepcopy(v), "after_unknown": {}}} for a, v in stored.items()],
                "resource_drift": [{**entry(self.ROLE), "change": {"actions": ["update"], "before": old, "after": copy.deepcopy(role), "after_unknown": {}}}],
                "configuration": {"root_module": {"resources": [{**entry(self.ROLE), "expressions": {"name": {"constant_value": self.NAME}}}]}}}

    def rules(self, steps=None, **more):
        return {self.ROLE: {"fields": ["inline_policy"], "previous_inline_policies": self.steps() if steps is None else steps, **more}}

    def passes(self, plan, rules=None):
        try:
            G.drift_check(plan, rules or self.rules())
        except G.Rejected as error:
            self.fail("valid plan rejected: %s" % error)

    def refused(self, plan, prefix, rules=None):
        self.judge(lambda: G.drift_check(plan, rules or self.rules()), prefix)

    def test_each_apply_that_can_have_been_the_last(self):
        for step in (0, 1):
            with self.subTest(step=step):
                self.passes(self.plan(step))
                plan = self.plan(step)
                before = plan["resource_drift"][0]["change"]["before"]
                before["inline_policy"] = [{**item, "policy": json.dumps(json.loads(item["policy"]), indent=1)} for item in reversed(before["inline_policy"])]
                self.passes(plan)
        # The plan may change one of the policies again, from the refreshed state.
        plan = self.plan()
        change = resource(plan, self.STATE)["change"]
        change.update(actions=["update"], after={**change["after"], "policy": json.dumps(self.document("host"))})
        self.passes(plan)

    def test_only_for_a_caller_that_names_it(self):
        self.judge(lambda: G.drift_check(self.plan()), "PG4 unexpected drift")
        self.judge(lambda: G.drift_check(self.plan(), {}), "PG4 unexpected drift")
        self.refused(self.plan(), "PG4 role policies previous value", self.rules([]))
        self.assertFalse([address for address in G.DRIFT if address in (self.ROLE, "aws_iam_role.ecs_task_execution")])

    def test_the_copy_now_is_the_policies_of_the_state(self):
        now = self.now()
        for name, value in {"one more": {**now, "aws_iam_role_policy.added": self.document("x")}, "one less": {self.STATE: now[self.STATE], self.DEPLOY: now[self.DEPLOY]},
                            "another document": {**now, self.TLS: self.document("*")}, "a changed one as it was": {**now, **self.steps()[0]}, "none": {}}.items():
            with self.subTest(name):
                self.refused(self.plan(1, now=self.role_copy(value)), "PG4 role policies refreshed value")

    def test_the_copy_before_is_exactly_what_the_apply_found(self):
        now, (one, two) = self.now(), self.steps()
        cases = {"another document of the changed one": {**now, self.STATE: self.document("host", "x")}, "one that no apply changed": {**now, **one, self.TLS: self.document("*")},
                 "that one alone": {**now, self.TLS: self.document("*")}, "one more": {**now, **one, "aws_iam_role_policy.added": self.document("x")},
                 "one less": {self.STATE: one[self.STATE], self.DEPLOY: now[self.DEPLOY]}, "none": {}, "half of the second apply": {**now, self.DEPLOY: two[self.DEPLOY]},
                 "one of each apply": {**now, **one, self.DEPLOY: two[self.DEPLOY]}}
        for name, value in cases.items():
            with self.subTest(name):
                self.refused(self.plan(before=self.role_copy(value)), "PG4 role policies previous value")
        # An apply that changed nothing explains no move, and one that names a policy the state does not hold is not this role's.
        self.refused(self.plan(before=list(reversed(self.role_copy(now)))), "PG4 role policies previous value", self.rules([{}]))
        self.refused(self.plan(), "PG4 role policies previous value", self.rules([{**one, "aws_iam_role_policy.gone": self.document("x")}]))
        self.refused(self.plan(), "PG4 role policies previous value", self.rules([{**one, "aws_iam_role_policy.other": self.document("host")}]))

    def test_the_binding(self):
        plan = self.plan()
        resource(plan, self.TLS)["change"]["before"]["policy"] = json.dumps(self.document("*"))
        self.refused(plan, "PG4 role policies binding")
        plan = self.plan()
        plan["resource_changes"] = [entry for entry in plan["resource_changes"] if entry["address"] != self.TLS]
        self.refused(plan, "PG4 role policies binding")
        self.refused(self.plan(now=[], policies={}), "PG4 role policies binding")
        plan = self.plan()
        plan["resource_drift"][0]["change"]["before"]["tags"] = {"Name": "other"}
        self.refused(plan, "PG4 role policies binding", self.rules(fields=["inline_policy", "tags"]))
        self.refused(plan, "PG4 unexpected drift fields")
        plan = self.plan()
        plan["configuration"]["root_module"]["resources"][0]["expressions"]["inline_policy"] = [{}]
        self.refused(plan, "PG4 configured role policies")
        plan = self.plan()
        resource(plan, self.ROLE)["change"]["actions"] = ["update"]
        self.refused(plan, "PG4 drift refreshed no-op binding")

    def test_the_shape(self):
        now = self.role_copy(self.now())
        old = self.role_copy({**self.now(), **self.steps()[0]})
        self.refused(self.plan(before=[{**item, "extra": "x"} for item in old], now=[{**item, "extra": "x"} for item in now]), "PG4 role policies shape")
        # A key only one side has does not even compare.
        self.refused(self.plan(before=[{**old[0], "extra": "x"}, *old[1:]]), "PG4 drift object keys")
        self.refused(self.plan(now=now + [now[0]]), "PG4 role policies duplicate name")
        # Two policies of the state under one name: the last one would hide the other.
        plan = self.plan()
        for values in (prior_entry(plan, self.TLS)["values"], resource(plan, self.TLS)["change"]["before"], resource(plan, self.TLS)["change"]["after"]):
            values["name"] = "ec2_runtime_deployment"
        self.refused(plan, "PG4 role policies duplicate name")
        for value in ("x", {}, [None], [{"name": "x"}], [{"name": "x", "policy": None}], [{"name": None, "policy": "{}"}]):
            with self.subTest(value=value):
                self.refused(self.plan(before=value), "PG4 role policies shape")


class CognitoTests(CutoverCase):
    """validate_cognito on the exact 7 / 0 / 0 plan over the converged runtime state, and on one violation at a time."""

    def reject(self, mutate, prefix, source=None, ignores=None, sync=True, read_back=P3C1_READ_BACK, base=None):
        plan = base() if base else cognito_plan()
        mutate(plan)
        if sync:
            cognito_sync(plan)
        self.judge(lambda: G.validate_cognito(plan, RENDERED_LIVE, GRANTS, read_back, source or COGNITO_INPUTS, ignores), prefix)

    def passes(self, plan):
        """A valid plan refused is an assertion failure here, so a mutant that refuses too much is killed too."""
        try:
            return G.validate_cognito(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS)
        except G.Rejected as error:
            self.fail("valid plan rejected: %s" % error)

    def edit(self, address, **values):
        """The plan with these planned values of one create, everything else as the provider plans it."""
        return lambda plan: self.change(plan, address)["after"].update(copy.deepcopy(values))

    def test_exact_plan_passes(self):
        plan = cognito_plan()
        result = self.passes(plan)
        self.assertEqual({key: result[key] for key in ("result", "mode", "creates", "changes", "destroys", "output_creates", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "cognito", "creates": 7, "changes": 0, "destroys": 0, "output_creates": 4,
                          "desired_image_sha": P3C1_SHA, "desired_version": 31})
        actions = [r["change"]["actions"] for r in plan["resource_changes"]]
        self.assertEqual((actions.count(["create"]), sum(a not in (["create"], ["no-op"]) for a in actions)), (7, 0))
        # The drift the runtime leaves: the night backstop, the desired image written again, the origin moved.
        plan["resource_drift"] = [backstop_drift(plan)]
        self.assertEqual(self.passes(plan)["result"], "PASS")
        plan = cognito_plan()
        plan["resource_drift"] = [desired_drift(plan)]
        self.assertEqual(self.passes(plan)["result"], "PASS")
        plan = cognito_plan()
        refreshed = {**after(plan, "aws_eip.ec2_origin"), "instance": "i-0fedcba9876543210", "network_interface": "eni-0fedcba9876543210", "public_ipv4_pool": "amazon"}
        bind_refreshed(plan, "aws_eip.ec2_origin", refreshed)
        plan["resource_drift"] = [{"address": "aws_eip.ec2_origin", "mode": "managed", "type": "aws_eip", "change": {
            "actions": ["update"], "before": {**refreshed, "instance": "i-0123456789abcdef0", "network_interface": "eni-0123456789abcdef0"},
            "after": copy.deepcopy(refreshed), "after_unknown": {}}}]
        cognito_sync(plan)
        self.assertEqual(self.passes(plan)["result"], "PASS")
        # An output that exists already and stays as it is.
        plan = cognito_plan()
        with_existing_output(plan)
        cognito_sync(plan)
        self.assertEqual(self.passes(plan)["result"], "PASS")

    def test_the_contract_is_what_the_provider_plans_for_the_source(self):
        source, _, _ = COGNITO_INPUTS
        self.assertEqual({kind + "." + name for kind, name in ORIGINAL.cognito_contract.resources(source)},
                         {"aws_cognito_user_pool.demo", "aws_cognito_user_pool_domain.demo", "aws_cognito_user_pool_client.app",
                          "aws_cognito_managed_login_branding.app", "aws_cognito_user_group.admin"})
        self.assertEqual(source.count("prevent_destroy = true"), 5)
        self.assertEqual(sorted(r["address"] for r in COGNITO_SHAPE["resource_changes"]), sorted(COGNITO_ADDRESSES))
        self.assertEqual(sorted(G.COGNITO_CREATES), sorted(COGNITO_ADDRESSES))
        self.assertEqual(set(G.COGNITO_CLIENTS), ORIGINAL.cognito_contract.CLIENTS)
        # Written out, not read from the gate: what the reviews of #120 named.
        pool = after(cognito_plan(), POOL)
        self.assertEqual((pool["user_pool_tier"], pool["deletion_protection"], pool["mfa_configuration"], pool["software_token_mfa_configuration"],
                          pool["admin_create_user_config"][0]["allow_admin_create_user_only"], pool["username_attributes"], pool["lambda_config"],
                          pool["sign_in_policy"], pool["email_configuration"][0]["email_sending_account"]),
                         ("ESSENTIALS", "ACTIVE", "ON", [{"enabled": True}], True, ["email"], [], [{"allowed_first_auth_factors": ["PASSWORD"]}], "COGNITO_DEFAULT"))
        self.assertEqual(pool["tags_all"], {"Project": "ec-portfolio", "Environment": "demo", "Owner": COGNITO_OWNER, "Name": "ec-portfolio-demo-users"})
        for address, host, tokens in ((STORE_CLIENT, "demo.yoonec.dev", (60, 60, 480)), (ADMIN_CLIENT, "admin.yoonec.dev", (30, 30, 60))):
            client = after(cognito_plan(), address)
            self.assertEqual((client["callback_urls"], client["logout_urls"], client["explicit_auth_flows"], client["allowed_oauth_flows"], client["generate_secret"],
                              (client["access_token_validity"], client["id_token_validity"], client["refresh_token_validity"]), client["refresh_token_rotation"]),
                             (["https://" + host + "/auth/callback"], ["https://" + host + "/"], ["ALLOW_USER_AUTH"], ["code"], False, tokens,
                              [{"feature": "ENABLED", "retry_grace_period_seconds": 0}]))
        # Every unknown is a whole attribute.
        for entry in COGNITO_SHAPE["resource_changes"]:
            self.assertTrue(all(leaf.count("/") == 1 for leaf in G.unknown_leaves(entry["change"]["after_unknown"])), entry["address"])

    def test_every_mode_stays_exact(self):
        def no_creates(plan):
            plan["resource_changes"] = [r for r in plan["resource_changes"] if r["address"] not in COGNITO_ADDRESSES]
        self.reject(no_creates, "COGNITO exact creates")
        self.judge(lambda: G.validate_cognito(p3c1_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS), "COGNITO machine definition " + GUARD)
        self.judge(lambda: G.validate_p3c1(cognito_plan(), RENDERED_LIVE, GRANTS, P3C1_READ_BACK), "P3C1 exact updates")
        self.judge(lambda: G.validate_p3c(cognito_plan(), RENDERED_LIVE, GRANTS, CUTOVER), "P3C ")
        self.judge(lambda: G.validate_p3a8(cognito_plan(), RENDERED, GRANTS), "P3A8 ")
        self.judge(lambda: G.validate(cognito_plan(), RENDERED), "PG1 exact 25 creates")

    def test_a_create_added_or_missing_rejects(self):
        for address in COGNITO_ADDRESSES:
            self.reject(lambda p, a=address: p["resource_changes"].remove(resource(p, a)), "COGNITO exact creates")
        def third_client(plan):
            extra = copy.deepcopy(resource(plan, STORE_CLIENT))
            extra.update(address='aws_cognito_user_pool_client.app["mobile"]', index="mobile")
            plan["resource_changes"].append(extra)
        self.reject(third_client, "COGNITO exact creates")
        def resource_server(plan):
            plan["resource_changes"].append({"address": "aws_cognito_resource_server.api", "mode": "managed", "type": "aws_cognito_resource_server",
                                             "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}})
        self.reject(resource_server, "COGNITO exact creates")
        self.reject(lambda p: self.change(p, POOL).update(actions=["no-op"]), "COGNITO exact creates")

    def test_existing_resources_stay_as_they_are(self):
        for other in (OPEN, GUARD, "aws_iam_role_policy.runtime_orchestrator", "aws_iam_role_policy.scheduler_runtime_control", BACKSTOP, GROUP,
                      'aws_scheduler_schedule.runtime["ec2_start"]', "aws_instance.demo", "aws_eip.ec2_origin", "aws_db_instance.demo",
                      "aws_ecs_service.api", DESIRED, LAST_GOOD):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "COGNITO exact creates")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(actions=["delete"], after=None), "COGNITO exact creates")
        self.reject(lambda p: self.change(p, "aws_db_instance.demo").update(actions=["delete", "create"]), "COGNITO exact creates")
        self.reject(lambda p: self.change(p, "aws_db_instance.demo").update(actions=["create", "delete"]), "COGNITO exact creates")
        self.reject(lambda p: self.change(p, OPEN)["after"].update(definition="{}"), "COGNITO existing changed")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "COGNITO existing changed")
        self.reject(lambda p: self.change(p, OPEN).update(after_unknown={"definition": True}), "COGNITO existing unknown/moved")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "COGNITO existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "COGNITO existing unknown/moved")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "COGNITO all prior resources represented")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_x.unknown", "mode": "managed", "type": "aws_x", "change": {"actions": ["no-op"], "before": {}, "after": {}, "after_unknown": {}}}),
                    "COGNITO all prior resources represented")
        def pool_in_the_state(plan):
            values = {"name": "ec-portfolio-demo-old"}
            plan["prior_state"]["values"]["root_module"]["resources"].append({"address": "aws_cognito_user_pool.old", "mode": "managed", "type": "aws_cognito_user_pool", "values": values})
            plan["resource_changes"].append({"address": "aws_cognito_user_pool.old", "mode": "managed", "type": "aws_cognito_user_pool",
                                             "change": {"actions": ["no-op"], "before": values, "after": values, "after_unknown": {}}})
        self.reject(pool_in_the_state, "COGNITO resource already in the state")
        def data_source(plan):
            plan["prior_state"]["values"]["root_module"]["resources"].append({"address": "data.aws_cognito_user_pools.demo", "mode": "data", "type": "aws_cognito_user_pools", "values": {}})
        self.reject(data_source, "COGNITO resource already in the state")
        self.reject(lambda p: arming_item(p), "COGNITO arming item in Terraform")

    def test_the_converged_runtime_state_is_required(self):
        for address, today in LEGACY_TODAY.items():
            self.reject(lambda p, a=address, t=today: bind_refreshed(p, a, {**after(p, a), "state": t[0], "schedule_expression": t[1]}), "COGNITO legacy schedule " + address)
        for address in G.P3C_NEW:
            self.reject(lambda p, a=address: bind_refreshed(p, a, {**after(p, a), "state": "DISABLED"}), "COGNITO schedule/rule not ENABLED " + address)
        def no_backstop(plan):
            plan["resource_changes"].remove(resource(plan, BACKSTOP))
            plan["prior_state"]["values"]["root_module"]["resources"].remove(prior_entry(plan, BACKSTOP))
        self.reject(no_backstop, "COGNITO backstop missing")
        self.reject(lambda p: None, "COGNITO group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        for address in (OPEN, GUARD, STANDBY):
            definition = json.loads(RENDERED_LIVE["resources"][address]["definition"])
            definition["Comment"] = "another revision"
            self.reject(lambda p, a=address, d=json.dumps(definition): bind_definition(p, a, d), "COGNITO machine definition " + address)
        for address in G.P3C0_POLICIES:
            def narrower(plan, a=address):
                document = json.loads(after(plan, a)["policy"])
                document["Statement"] = document["Statement"][:-1]
                bind_refreshed(plan, a, {**after(plan, a), "policy": json.dumps(document)})
            self.reject(narrower, "COGNITO P3-c0 grant not applied " + address)

    def test_a_create_must_be_new(self):
        for actions in (["delete", "create"], ["create", "delete"], ["update"]):
            self.reject(lambda p, a=actions: self.change(p, POOL).update(actions=a), "COGNITO create " + POOL)
        self.reject(lambda p: self.change(p, STORE_CLIENT).update(before={}), "COGNITO create " + STORE_CLIENT)
        self.reject(lambda p: self.change(p, DOMAIN).update(importing={"id": "ec-portfolio-demo"}), "COGNITO create " + DOMAIN)
        self.reject(lambda p: resource(p, ADMIN_GROUP).update(previous_address="aws_cognito_user_group.old"), "COGNITO create " + ADMIN_GROUP)

    def test_the_security_contract_is_exact(self):
        edits = {
            POOL: [("mfa_configuration", "OPTIONAL"), ("mfa_configuration", "OFF"), ("deletion_protection", "INACTIVE"), ("user_pool_tier", "PLUS"),
                   ("admin_create_user_config", [{"allow_admin_create_user_only": False, "invite_message_template": []}]),
                   ("lambda_config", [{"pre_sign_up": "arn:aws:lambda:ap-northeast-1:000000000000:function:x"}]), ("username_attributes", ["phone_number"]),
                   ("alias_attributes", ["email"]), ("auto_verified_attributes", []), ("software_token_mfa_configuration", [{"enabled": False}]),
                   ("sign_in_policy", [{"allowed_first_auth_factors": ["EMAIL_OTP", "PASSWORD"]}]), ("user_pool_add_ons", [{"advanced_security_mode": "AUDIT"}]),
                   ("email_configuration", [{"configuration_set": None, "email_sending_account": "DEVELOPER", "from_email_address": None, "reply_to_email_address": None, "source_arn": "arn:x"}]),
                   ("password_policy", [{**after(cognito_plan(), POOL)["password_policy"][0], "minimum_length": 8}]),
                   ("schema", [{"name": "role", "attribute_data_type": "String"}]), ("username_configuration", [{"case_sensitive": True}]),
                   ("tags", {"Name": "ec-portfolio-demo-users", "Extra": "x"}), ("tags_all", {"Environment": "demo", "Name": "ec-portfolio-demo-users", "Owner": COGNITO_OWNER, "Project": "other"}),
                   ("name", "ec-portfolio-prod-users"), ("region", "us-east-1")],
            STORE_CLIENT: [("explicit_auth_flows", ["ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_USER_AUTH"]), ("explicit_auth_flows", ["ALLOW_USER_SRP_AUTH"]), ("generate_secret", True),
                           ("allowed_oauth_flows", ["code", "implicit"]), ("allowed_oauth_scopes", ["aws.cognito.signin.user.admin", "email", "openid"]),
                           ("allowed_oauth_flows_user_pool_client", False), ("supported_identity_providers", ["COGNITO", "Google"]), ("enable_token_revocation", False),
                           ("refresh_token_rotation", [{"feature": "ENABLED", "retry_grace_period_seconds": 60}]), ("refresh_token_rotation", [{"feature": "DISABLED", "retry_grace_period_seconds": 0}]),
                           ("prevent_user_existence_errors", "LEGACY"), ("read_attributes", ["email", "email_verified", "phone_number"]), ("write_attributes", ["email", "name"]),
                           ("analytics_configuration", [{"application_id": "x"}])],
            ADMIN_CLIENT: [("generate_secret", True), ("explicit_auth_flows", ["ALLOW_ADMIN_USER_PASSWORD_AUTH"])],
            DOMAIN: [("domain", "ec-portfolio-demo-2"), ("managed_login_version", 1), ("certificate_arn", "arn:aws:acm:us-east-1:000000000000:certificate/x")],
            ADMIN_GROUP: [("name", "admins"), ("role_arn", "arn:aws:iam::000000000000:role/x"), ("precedence", 1)],
            STORE_BRANDING: [("use_cognito_provided_values", False), ("settings", "{}"), ("asset", [{"category": "PAGE_BACKGROUND"}])],
        }
        for address, changes in edits.items():
            for key, value in changes:
                with self.subTest(address=address, key=key, value=value):
                    self.reject(self.edit(address, **{key: value}), "COGNITO planned values " + address)
        for address, key in ((POOL, "mfa_configuration"), (POOL, "deletion_protection"), (STORE_CLIENT, "callback_urls"), (ADMIN_CLIENT, "explicit_auth_flows"), (DOMAIN, "domain")):
            with self.subTest(missing=key):
                self.reject(lambda p, a=address, k=key: self.change(p, a)["after"].pop(k), "COGNITO planned values " + address)
        self.reject(lambda p: self.change(p, POOL)["after"].update(extra_setting=True), "COGNITO planned values " + POOL)

    def test_urls_and_token_lifetimes_are_exact(self):
        cases = [(STORE_CLIENT, "callback_urls", ["http://localhost:5173/auth/callback"]), (STORE_CLIENT, "callback_urls", ["https://*.yoonec.dev/auth/callback"]),
                 (STORE_CLIENT, "callback_urls", ["https://demo.yoonec.dev/auth/callback", "https://evil.example/"]), (STORE_CLIENT, "logout_urls", ["https://admin.yoonec.dev/"]),
                 (ADMIN_CLIENT, "callback_urls", ["https://demo.yoonec.dev/auth/callback"]), (ADMIN_CLIENT, "logout_urls", ["http://admin.yoonec.dev/"]),
                 (STORE_CLIENT, "access_token_validity", 1440), (STORE_CLIENT, "refresh_token_validity", 1440), (ADMIN_CLIENT, "id_token_validity", 60),
                 (ADMIN_CLIENT, "refresh_token_validity", 480), (ADMIN_CLIENT, "access_token_validity", 60),
                 (STORE_CLIENT, "token_validity_units", [{"access_token": "hours", "id_token": "minutes", "refresh_token": "minutes"}]),
                 (ADMIN_CLIENT, "name", "ec-portfolio-demo-store")]
        for address, key, value in cases:
            with self.subTest(address=address, key=key, value=value):
                self.reject(self.edit(address, **{key: value}), "COGNITO planned values " + address)
        self.reject(lambda p: p["variables"]["owner"].update(value="someone-else"), "COGNITO planned values " + POOL)
        for variables in ({}, {"owner": {}}, {"owner": {"value": ""}}, {"owner": {"value": "  "}}, {"owner": {"value": 1}}):
            self.reject(lambda p, v=variables: p.update(variables=copy.deepcopy(v)), "COGNITO owner variable")

    def test_the_unknown_values_are_exactly_the_reviewed_ones(self):
        def unknown(address, key):
            def mutate(plan):
                change = self.change(plan, address)
                change["after"].pop(key, None)
                change["after_unknown"][key] = True
            return mutate
        for address, key in ((POOL, "mfa_configuration"), (POOL, "deletion_protection"), (POOL, "lambda_config"), (POOL, "tags_all"), (STORE_CLIENT, "explicit_auth_flows"),
                             (STORE_CLIENT, "callback_urls"), (ADMIN_CLIENT, "generate_secret"), (DOMAIN, "managed_login_version"), (ADMIN_GROUP, "role_arn"),
                             (STORE_BRANDING, "use_cognito_provided_values")):
            with self.subTest(unknown=key):
                self.reject(unknown(address, key), "COGNITO unknown " + address)
        def partial(plan):
            change = self.change(plan, POOL)
            change["after"]["password_policy"][0].pop("minimum_length")
            change["after_unknown"]["password_policy"] = [{"minimum_length": True}]
        self.reject(partial, "COGNITO unknown " + POOL)
        def known(address, key, value):
            def mutate(plan):
                change = self.change(plan, address)
                change["after_unknown"].pop(key)
                change["after"][key] = value
            return mutate
        for address, key, value in ((POOL, "arn", "arn:aws:cognito-idp:ap-northeast-1:000000000000:userpool/x"), (POOL, "sms_configuration", []),
                                    (STORE_CLIENT, "client_secret", "MOCK"), (STORE_CLIENT, "user_pool_id", "ap-northeast-1_MOCK"), (ADMIN_BRANDING, "client_id", "MOCK")):
            with self.subTest(known=key):
                self.reject(known(address, key, value), "COGNITO unknown " + address)
        self.reject(lambda p: self.change(p, POOL)["after"].update(id="ap-northeast-1_MOCK"), "PG2 unknown leaf has concrete value")
        # An unknown comes from the reviewed reference, and a computed setting is not configured.
        def expression(base, key, value):
            return lambda plan: configuration(plan, base)["expressions"].update({key: value})
        for base, address, key, value in (("aws_cognito_user_pool_domain.demo", DOMAIN, "user_pool_id", {"constant_value": "ap-northeast-1_MOCK"}),
                                          ("aws_cognito_user_pool_client.app", STORE_CLIENT, "user_pool_id", {"references": ["aws_cognito_user_pool.other.id", "aws_cognito_user_pool.other"]}),
                                          ("aws_cognito_managed_login_branding.app", STORE_BRANDING, "client_id", {"references": ['aws_cognito_user_pool_client.app["store"].id']}),
                                          ("aws_cognito_user_group.admin", ADMIN_GROUP, "user_pool_id", {"references": ["aws_cognito_user_pool.demo.id"], "constant_value": "x"})):
            with self.subTest(reference=base):
                self.reject(expression(base, key, value), "COGNITO reference " + address + "/" + key)
        self.reject(lambda p: configuration(p, "aws_cognito_user_group.admin")["expressions"].pop("user_pool_id"), "COGNITO reference " + ADMIN_GROUP + "/user_pool_id")
        for base, address, key in (("aws_cognito_user_pool_client.app", STORE_CLIENT, "auth_session_validity"), ("aws_cognito_user_pool.demo", POOL, "sms_configuration"),
                                   ("aws_cognito_user_pool_domain.demo", DOMAIN, "version")):
            with self.subTest(configured=key):
                self.reject(expression(base, key, {"constant_value": 3}), "COGNITO computed setting configured " + address)

    def test_the_configuration_is_the_reviewed_one(self):
        def block(base, **values):
            return lambda plan: configuration(plan, base).update(copy.deepcopy(values))
        cases = [("aws_cognito_user_pool.demo", block("aws_cognito_user_pool.demo", provider_config_key="aws.us_east_1")),
                 ("aws_cognito_user_pool.demo", block("aws_cognito_user_pool.demo", mode="data")),
                 ("aws_cognito_user_pool.demo", block("aws_cognito_user_pool.demo", count_expression={"constant_value": 1})),
                 ("aws_cognito_user_group.admin", block("aws_cognito_user_group.admin", for_each_expression={"references": ["local.cognito_app_clients"]})),
                 ("aws_cognito_user_group.admin", block("aws_cognito_user_group.admin", for_each_expression={"constant_value": {"admin": "admin"}})),
                 ("aws_cognito_user_pool_client.app", block("aws_cognito_user_pool_client.app", for_each_expression={"references": ["local.custom_domain_hostnames"]})),
                 ("aws_cognito_managed_login_branding.app", lambda p: configuration(p, "aws_cognito_managed_login_branding.app").pop("for_each_expression")),
                 ("aws_cognito_user_pool_domain.demo", lambda p: p["configuration"]["root_module"]["resources"].remove(configuration(p, "aws_cognito_user_pool_domain.demo")))]
        for base, mutate in cases:
            with self.subTest(base=base):
                self.reject(mutate, "COGNITO configuration " + base)

    def test_outputs(self):
        for name, key, value in (("cognito_managed_login_url", "after", "https://evil.auth.ap-northeast-1.amazoncognito.com"), ("cognito_issuer", "after_sensitive", True),
                                 ("cognito_app_client_ids", "after_unknown", True), ("cognito_user_pool_id", "actions", ["update"]), ("cognito_user_pool_id", "before", "x")):
            with self.subTest(output=name, key=key):
                self.reject(lambda p, n=name, k=key, v=value: p["output_changes"][n].update({k: v}), "COGNITO output " + name)
        def fifth(plan):
            plan["output_changes"]["cognito_client_secret"] = copy.deepcopy(plan["output_changes"]["cognito_user_pool_id"])
        self.reject(fifth, "COGNITO output set")
        self.reject(lambda p: p["output_changes"].pop("cognito_issuer"), "COGNITO output set")
        def already(plan):
            plan["prior_state"]["values"]["outputs"]["cognito_issuer"] = {"sensitive": False, "type": "string", "value": "https://old"}
        self.reject(already, "COGNITO output set")
        def existing(mutate):
            def edit(plan):
                with_existing_output(plan)
                mutate(plan)
            return edit
        self.reject(existing(lambda p: p["output_changes"]["store_url"].update(actions=["update"], after="https://other")), "COGNITO existing output changed store_url")
        self.reject(existing(lambda p: p["output_changes"]["store_url"].update(after="https://other")), "COGNITO existing output changed store_url")
        self.reject(existing(lambda p: p["output_changes"]["store_url"].update(after_unknown=True)), "COGNITO existing output changed store_url")
        def snapshot(mutate):
            def edit(plan):
                with_existing_output(plan)
                cognito_sync(plan)
                mutate(plan)
            return edit
        self.reject(snapshot(lambda p: p["planned_values"]["outputs"]["store_url"].update(value="https://other")), "COGNITO output snapshot", sync=False)
        self.reject(snapshot(lambda p: p["planned_values"]["outputs"]["cognito_managed_login_url"].pop("type")), "COGNITO output snapshot", sync=False)
        self.reject(snapshot(lambda p: p["planned_values"]["outputs"].pop("cognito_user_pool_id")), "COGNITO output snapshot", sync=False)
        for name, expression in (("cognito_issuer", {"references": ["aws_cognito_user_pool.demo.id", "aws_cognito_user_pool.demo"]}),
                                 ("cognito_user_pool_id", {"constant_value": "ap-northeast-1_MOCK"}),
                                 ("cognito_app_client_ids", {"references": ["aws_cognito_user_pool_client.app"], "constant_value": {}}),
                                 ("cognito_managed_login_url", {"references": ["aws_cognito_user_pool_domain.demo.domain", "aws_cognito_user_pool_domain.demo"]})):
            with self.subTest(reference=name):
                self.reject(lambda p, n=name, e=expression: p["configuration"]["root_module"]["outputs"][n].update(expression=e), "COGNITO output reference " + name)
        self.reject(lambda p: p["configuration"]["root_module"]["outputs"].pop("cognito_issuer"), "COGNITO output reference cognito_issuer")

    def test_planned_values_follow_the_creates(self):
        def planned(mutate):
            def edit(plan):
                cognito_sync(plan)
                mutate(next(r for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == POOL))
            return edit
        self.reject(planned(lambda r: r.update(values={**r["values"], "mfa_configuration": "OFF"})), "COGNITO planned value inconsistency", sync=False)
        self.reject(lambda p: (cognito_sync(p), p["planned_values"]["root_module"]["resources"].remove(
            next(r for r in p["planned_values"]["root_module"]["resources"] if r["address"] == ADMIN_GROUP))), "COGNITO planned resource coverage", sync=False)

    def test_no_drift_beyond_the_allow_list(self):
        def drift(address):
            def mutate(plan):
                plan["resource_drift"] = [{"address": address, "mode": "managed", "type": address.split(".")[0], "change": {
                    "actions": ["update"], "before": {"name": "x"}, "after": {"name": "y"}, "after_unknown": {}}}]
            return mutate
        self.reject(drift(POOL), "PG4 unexpected drift")
        self.reject(lambda p: p3a7_mirrors(p, (P3A7_ROLE,)), "PG4 unexpected drift")
        self.reject(lambda p: p.update(resource_drift=[other_drift(p, LAST_GOOD)]), "PG4 unexpected drift")
        self.reject(lambda p: p.update(resource_drift=[desired_drift(p, before={"value": "f" * 40})]), "P3C1 desired drift")
        self.reject(lambda p: None, "P3C1 desired read-back", read_back=P3C1_SHA + "@30")
        self.reject(lambda p: None, "P3C1 desired read-back format", read_back=P3C1_SHA)

    def test_the_source_keeps_its_contract(self):
        source, others, tags = COGNITO_INPUTS
        broken = {
            "the pool without prevent_destroy": source.replace("prevent_destroy = true", "prevent_destroy = false", 1),
            "no client precondition": re.sub(r"(?s)\n    precondition \{.*?\n    \}\n", "\n", source, count=1),
        }
        for label, text in broken.items():
            with self.subTest(label):
                self.assertNotEqual(text, source)
                self.reject(lambda p: None, "COGNITO source contract", source=(text, others, tags))
        self.reject(lambda p: None, "COGNITO source contract", source=(source, {**others, "extra.tf": 'resource "aws_cognito_resource_server" "api" {\n}\n'}, tags))

    def test_entry_point_and_mode_separation(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = cognito_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "output_creates", "desired_image_sha", "desired_version")},
                             {"mode": "cognito", "creates": 7, "changes": 0, "destroys": 0, "output_creates": 4, "desired_image_sha": P3C1_SHA, "desired_version": 31})
            code, out, err = entry.call("cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_SHA + "@30")
            self.assertEqual(code, 1)
            self.assertIn("REJECT P3C1 desired read-back", err)
            # The gate reads the source the contract names, not a copy of it.
            source, others, tags = COGNITO_INPUTS
            with mock.patch.object(G.cognito_contract, "real_inputs", return_value=(source.replace("prevent_destroy = true", "prevent_destroy = false", 1), others, tags)):
                code, out, err = entry.call("cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT COGNITO source contract", err)
            self.assertEqual(entry.call("cognito", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            # PG0 holds the mode to the committed source it reviews.
            entry.status = "?? infra/terraform/demo/cognito.tf\n"
            self.assertIn("REJECT PG0 uncommitted Demo source", entry.call("cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)[2])
            entry.status, entry.commits = "", [entry.COMMIT, "b" * 40]
            self.assertIn("REJECT PG0 source changed during the gate", entry.call("cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)[2])
            entry.commits = [entry.COMMIT]
            for other, refusal in (("p3c1", "REJECT P3C1 exact updates"), ("p3c", "REJECT P3C "), ("p3a", "REJECT PG1 exact 25 creates")):
                code, out, err = entry.call(other, *((str(saved), str(path), ACCOUNT_SHA) + ((P3C1_READ_BACK,) if other == "p3c1" else ())))
                self.assertEqual(code, 1, other)
                self.assertIn(refusal, err)
        with tempfile.TemporaryDirectory() as temporary:
            # A Cognito resource block on the us-east-1 alias fails PG0 before the mode.
            plan = cognito_plan()
            configuration(plan, "aws_cognito_user_pool.demo")["provider_config_key"] = "aws.us_east_1"
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT PG0 us-east-1 provider scope", err)
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c1_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT COGNITO machine definition", err)
        self.assertIn("cold-standby-plan-gate.sh cognito <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)


# -- Backend release modes (api-release / api-converged / api-rollback / api-settle) --------------------------------
API_TD, API_TD_MEASURE = "aws_ecs_task_definition.api", "aws_ecs_task_definition.measurement[0]"
API_SERVICE, API_SERVICE_MEASURE = "aws_ecs_service.api", "aws_ecs_service.measurement[0]"
API_PENDING = "aws_ssm_parameter.deploy_pending_migration_image_sha"
API_OLD = P3C1_SHA
# The source has no API image pin since api_release.tf, and the entry point refuses these modes on it. Their tests give
# the entry point this pin (pinned_source); any SHA other than API_OLD works.
API_NEW = "fedcba9876543210fedcba9876543210fedcba98"


def pinned_source(sha=None):
    return mock.patch.object(G, "api_source_pin", return_value=sha or API_NEW)
API_OTHER = "abcdef0123456789abcdef0123456789abcdef01"
API_REPO = "000000000000.dkr.ecr.ap-northeast-1.amazonaws.com/ec-portfolio-demo-api"
API_ARN = "arn:aws:ecs:ap-northeast-1:000000000000:"


def api_container(sha, java=None):
    """The api container in the key set of the real 2026-12-07 plan, MOCK values."""
    env = [{"name": "SPRING_PROFILES_ACTIVE", "value": "demo"}, {"name": "APP_CORS_ALLOWED_ORIGINS", "value": "https://demo.example"},
           {"name": "DB_HOST", "value": "db.example.internal"}]
    if java:
        env.append({"name": "JAVA_TOOL_OPTIONS", "value": java})
    return {"name": "api", "image": API_REPO + ":" + sha, "essential": True, "environment": env,
            "secrets": [{"name": "DB_PASSWORD", "valueFrom": "arn:aws:ssm:ap-northeast-1:000000000000:parameter/MOCK/db"},
                        {"name": "APP_AUTH_JWT_SECRET", "valueFrom": "arn:aws:ssm:ap-northeast-1:000000000000:parameter/MOCK/jwt"}],
            "dependsOn": [{"condition": "HEALTHY", "containerName": "valkey"}], "dockerSecurityOptions": ["no-new-privileges"],
            "logConfiguration": {"logDriver": "awslogs", "options": {"awslogs-group": "/MOCK", "awslogs-region": "ap-northeast-1", "awslogs-stream-prefix": "api"}},
            "memoryReservation": 768, "portMappings": [{"containerPort": 8080, "hostPort": 8080, "protocol": "tcp"}], "privileged": False,
            "stopTimeout": 30, "user": "10001"}


def api_helper(name):
    return {"name": name, "image": "public.ecr.aws/MOCK/" + name + "@sha256:" + "1" * 64, "essential": name == "valkey", "command": ["MOCK"],
            "dockerSecurityOptions": ["no-new-privileges"], "logConfiguration": {"logDriver": "awslogs", "options": {"awslogs-group": "/MOCK"}},
            "memoryReservation": 64, "portMappings": [], "privileged": False, "user": "999"}


def api_configured(address, sha):
    if address == API_TD:
        return [api_container(sha), api_helper("valkey")]
    return [api_container(sha, "-XX:MaxRAMPercentage=60 -Xlog:gc*"), api_helper("load-driver"), api_helper("memory-probe"), api_helper("valkey")]


def api_described(containers):
    """As AWS describes them: the empty defaults filled, the environment in another order."""
    result = []
    for container in copy.deepcopy(containers):
        container.update(mountPoints=[], systemControls=[], volumesFrom=[])
        container.setdefault("environment", [])
        container["environment"] = list(reversed(container["environment"]))
        result.append(container)
    return result


def api_td_values(address, sha, revision):
    name = "ec-portfolio-demo-api" if address == API_TD else "ec-portfolio-demo-api-measure"
    return {"arn": API_ARN + "task-definition/" + name + ":" + str(revision), "arn_without_revision": API_ARN + "task-definition/" + name,
            "container_definitions": json.dumps(api_described(api_configured(address, sha))), "cpu": "", "enable_fault_injection": False,
            "ephemeral_storage": [], "execution_role_arn": "arn:aws:iam::000000000000:role/MOCK-execution", "family": name, "id": name,
            "ipc_mode": "", "memory": "", "network_mode": "host", "pid_mode": "", "placement_constraints": [], "proxy_configuration": [],
            "region": "ap-northeast-1", "requires_compatibilities": ["EC2"], "revision": revision, "runtime_platform": [], "skip_destroy": False,
            "tags": {"Name": name}, "tags_all": {"Name": name, "Project": "ec-portfolio"}, "task_role_arn": "", "track_latest": False, "volume": []}


def api_service_values(address, task_arn, desired):
    name = "ec-portfolio-demo-api" if address == API_SERVICE else "ec-portfolio-demo-api-measure"
    cluster = API_ARN + "cluster/" + ("ec-portfolio-demo" if address == API_SERVICE else "ec-portfolio-demo-measure")
    return {"alarms": [], "arn": API_ARN + "service/MOCK/" + name, "availability_zone_rebalancing": "DISABLED", "capacity_provider_strategy": [],
            "cluster": cluster, "deployment_circuit_breaker": [{"enable": False, "rollback": False}],
            "deployment_configuration": [{"bake_time_in_minutes": "", "canary_configuration": [], "lifecycle_hook": [], "linear_configuration": [], "strategy": "ROLLING"}],
            "deployment_controller": [{"type": "ECS"}], "deployment_maximum_percent": 100, "deployment_minimum_healthy_percent": 0,
            "desired_count": desired, "enable_ecs_managed_tags": False, "enable_execute_command": False, "force_delete": None,
            "force_new_deployment": None, "health_check_grace_period_seconds": 0, "iam_role": "/aws-service-role/ecs.amazonaws.com/MOCK",
            "id": API_ARN + "service/MOCK/" + name, "launch_type": "EC2", "load_balancer": [], "name": name, "network_configuration": [],
            "ordered_placement_strategy": [], "placement_constraints": [], "platform_version": "", "propagate_tags": "NONE", "region": "ap-northeast-1",
            "scheduling_strategy": "DAEMON", "service_connect_configuration": [], "service_registries": [], "sigint_rollback": None,
            "tags": {"Name": name}, "tags_all": {"Name": name}, "task_definition": task_arn, "timeouts": None, "triggers": {},
            "volume_configuration": [], "vpc_lattice_configurations": [], "wait_for_steady_state": False}


def api_parameter_values(address, value, version):
    names = {DESIRED: "desired-image-sha", LAST_GOOD: "last-known-good-image-sha", API_PENDING: "pending-migration-image-sha"}
    values = ssm_values("/ec-portfolio/demo/deploy/" + names[address], value, version)
    if address == API_PENDING:
        values["allowed_pattern"] = "^([0-9a-f]{40}|none)$"
    return values


def api_parameter_drift(plan, address, before_value, before_version):
    stored = prior_entry(plan, address)["values"]
    return {"address": address, "mode": "managed", "type": "aws_ssm_parameter", "change": {
        "actions": ["update"], "before": {**copy.deepcopy(stored), "value": before_value, "version": before_version}, "after": copy.deepcopy(stored), "after_unknown": {}}}


def api_state(plan, sha, revision=2, desired=(API_OLD, 31), last_good=(API_OLD, 12), pending=("none", 3)):
    """The refreshed state: both task definitions on `sha` at `revision`, the services on them, the three parameters."""
    for address, service in ((API_TD, API_SERVICE), (API_TD_MEASURE, API_SERVICE_MEASURE)):
        values = api_td_values(address, sha, revision)
        bind_refreshed(plan, address, values)
        identity = {k: v for k, v in after(plan, service).items() if k in ("arn", "cluster", "id", "name")}
        bind_refreshed(plan, service, {**api_service_values(service, values["arn"], 0), **identity})
    for address, (value, version) in ((DESIRED, desired), (LAST_GOOD, last_good), (API_PENDING, pending)):
        bind_refreshed(plan, address, api_parameter_values(address, value, version))
    return plan


def api_base():
    """The state P3-c8 leaves (day_open and od_standby applied, every resource no-op), before any release."""
    plan = p3c8_plan()
    for address in P3C8_MACHINES:
        bind_refreshed(plan, address, after(plan, address))
        noop(plan, address)
    return plan


def api_replace(plan, sha):
    """Both task definitions replaced to `sha` (container_definitions alone), both services updated (task_definition alone)."""
    for address, service in ((API_TD, API_SERVICE), (API_TD_MEASURE, API_SERVICE_MEASURE)):
        before = after(plan, address)
        planned = {k: copy.deepcopy(v) for k, v in before.items() if k in G.API_TASK_AFTER}
        planned.update({k: None for k in G.API_TASK_EMPTY_TO_NULL}, container_definitions=json.dumps(api_configured(address, sha)))
        entry = resource(plan, address)
        entry["action_reason"] = "replace_because_cannot_update"
        entry["change"].update(actions=["delete", "create"], after=planned, after_unknown=copy.deepcopy(G.API_TASK_UNKNOWN), replace_paths=[["container_definitions"]])
        before = after(plan, service)
        resource(plan, service)["change"].update(actions=["update"], after={k: copy.deepcopy(v) for k, v in before.items() if k != "task_definition"},
                                                 after_unknown=copy.deepcopy(G.API_SERVICE_UNKNOWN))
    return plan


def api_release_plan():
    """The pin PR's saved plan at rest: OLD -> NEW, the marker none@3 -> NEW@4 written by the Publish of NEW."""
    plan = api_replace(api_state(api_base(), API_OLD, pending=(API_NEW, 4)), API_NEW)
    plan["resource_drift"].append(api_parameter_drift(plan, API_PENDING, "none", 3))
    p3a3_sync(plan)
    return plan


def api_converged_plan():
    """Right after the release apply: revision 3 on NEW, the services on it; desired / last-known-good OLD, marker NEW."""
    plan = api_state(api_base(), API_NEW, revision=3, pending=(API_NEW, 4))
    p3a3_sync(plan)
    return plan


def api_rollback_plan(desired_rewrite=False):
    """The pin reverted to NEW after a release of OTHER failed at R6/R7: OTHER -> NEW; desired / last-known-good NEW, the
    marker OTHER (no drift). With desired_rewrite, desired NEW@31 -> NEW@33 (an od-standby run wrote OTHER, its own
    approved step wrote NEW again)."""
    plan = api_state(api_base(), API_OTHER, revision=3, desired=(API_NEW, 33 if desired_rewrite else 31), last_good=(API_NEW, 12), pending=(API_OTHER, 4))
    api_replace(plan, API_NEW)
    if desired_rewrite:
        plan["resource_drift"].append(api_parameter_drift(plan, DESIRED, API_NEW, 31))
    p3a3_sync(plan)
    return plan


def api_rolled_back_plan():
    """Right after the rollback apply: revision 4 on NEW; desired / last-known-good NEW, the marker OTHER."""
    plan = api_state(api_base(), API_NEW, revision=4, desired=(API_NEW, 33), last_good=(API_NEW, 12), pending=(API_OTHER, 4))
    p3a3_sync(plan)
    return plan


def api_settle_plan(clear=True, edit=None):
    """The refresh-only plan after R7 and R8: the state recorded at the release apply (desired OLD@31, last-known-good
    OLD@12, marker NEW@4), refreshed as desired NEW@32, last-known-good NEW@13, marker none@5 (NEW@4 without R8)."""
    plan = api_state(api_base(), API_NEW, revision=3, desired=(API_NEW, 32), last_good=(API_NEW, 13), pending=("none", 5) if clear else (API_NEW, 4))
    plan["resource_drift"] = [api_parameter_drift(plan, DESIRED, API_OLD, 31), api_parameter_drift(plan, LAST_GOOD, API_OLD, 12)]
    if clear:
        plan["resource_drift"].append(api_parameter_drift(plan, API_PENDING, API_NEW, 4))
    if edit:
        edit(plan)
    p3a3_sync(plan)
    return api_refresh_only(plan)


def api_refresh_only(plan):
    """A plan as Terraform writes a refresh-only one (the real plan of 2026-12-04): no resource_changes, no planned
    resource, every output no-op."""
    del plan["resource_changes"]
    plan["planned_values"]["root_module"] = {}
    plan["output_changes"] = {name: {"actions": ["no-op"], "before": value.get("value"), "after": value.get("value"), "after_unknown": False,
                                     "before_sensitive": False, "after_sensitive": False}
                              for name, value in plan["prior_state"]["values"]["outputs"].items()}
    return plan


API_VALIDATORS = {"api-release": lambda: G.validate_api_release, "api-converged": lambda: G.validate_api_converged,
                  "api-rollback": lambda: G.validate_api_rollback, "api-settle": lambda: G.validate_api_settle}
API_READ_BACKS = {"api-release": (API_OLD + "@31", API_NEW + "@4"), "api-converged": (API_OLD + "@31", API_NEW + "@4"),
                  "api-rollback": (API_NEW + "@31", API_OTHER + "@4"), "api-settle": (API_OLD, API_NEW + "@32", API_NEW + "@13", "none@5")}


def api_judge(mode, plan, read_back=None, sha=API_NEW, posture=None, ignores=None):
    """A backend release mode as gate() runs it: the posture view, the posture, then the mode."""
    view = G.runtime_posture(G.api_posture_view(plan, mode, posture), posture)
    return API_VALIDATORS[mode]()(view, RENDERED_LIVE, GRANTS, API_READ_BACKS[mode] if read_back is None else read_back, sha, ignores)


def api_restate(plan, address, edit):
    """Edits the refreshed state of one resource (prior state and the planned change's before), not its planned after."""
    values = copy.deepcopy(prior_entry(plan, address)["values"])
    edit(values)
    prior_entry(plan, address)["values"] = values
    resource(plan, address)["change"]["before"] = copy.deepcopy(values)


def api_rebind(plan, address, edit):
    """Edits the refreshed state of one unchanged resource: prior state, and its no-op change's before and after."""
    values = copy.deepcopy(prior_entry(plan, address)["values"])
    edit(values)
    bind_refreshed(plan, address, values)


def api_both_containers(address, edit):
    """The same container edit in the refreshed state and in the planned replacement."""
    def apply(plan):
        def state(values):
            containers = json.loads(values["container_definitions"])
            edit(containers)
            values["container_definitions"] = json.dumps(containers)
        api_restate(plan, address, state)
        change = resource(plan, address)["change"]
        containers = json.loads(change["after"]["container_definitions"])
        edit(containers)
        change["after"]["container_definitions"] = json.dumps(containers)
    return apply


def api_planned_containers(address, edit):
    def apply(plan):
        change = resource(plan, address)["change"]
        containers = json.loads(change["after"]["container_definitions"])
        edit(containers)
        change["after"]["container_definitions"] = json.dumps(containers)
    return apply


class ApiCase(CutoverCase):
    MODE = None
    PLAN = None

    def passes(self, plan, **keywords):
        """A positive case: a refusal fails the test, so a mutant that refuses the exact plan is killed too."""
        try:
            return api_judge(self.MODE, plan, **keywords)
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    def reject(self, mutate, prefix, sync=True, **keywords):
        plan = type(self).PLAN()
        mutate(plan)
        if sync and "resource_changes" in plan:
            p3a3_sync(plan)
        self.judge(lambda: api_judge(self.MODE, plan, **keywords), prefix)


class ApiReleaseTests(ApiCase):
    """validate_api_release on the exact 2 / 2 / 2 plan of a pin PR (#179 and every later API image release)."""
    MODE, PLAN = "api-release", staticmethod(api_release_plan)

    def test_the_exact_plan(self):
        result = self.passes(api_release_plan())
        self.assertEqual({k: result[k] for k in ("mode", "creates", "changes", "destroys", "image_sha_before", "image_sha_after", "task_revisions_before")},
                         {"mode": "api-release", "creates": 2, "changes": 2, "destroys": 2, "image_sha_before": API_OLD, "image_sha_after": API_NEW,
                          "task_revisions_before": {API_TD: 2, API_TD_MEASURE: 2}})
        plan = api_release_plan()
        plan["resource_drift"].append(api_parameter_drift(plan, DESIRED, API_OLD, 30))
        self.passes(plan)

    def test_after_the_database_upgrade(self):
        """The upgrade comes before the first release (#213), so its plan is the one that shows the new version."""
        def upgraded(old, new):
            plan = DatabasePatchTests.drifted(api_release_plan(), old, new, {"status": "available"})
            p3a3_sync(plan)
            return plan
        self.assertEqual(self.passes(upgraded("10.11.18", "10.11.19"))["changes"], 2)
        self.judge(lambda: api_judge("api-release", upgraded("10.11.19", "10.11.18")), "PG4 database patch upgrade")
        self.judge(lambda: api_judge("api-release", upgraded("10.11.18", "11.4.3")), "PG4 database patch upgrade")

    def test_the_source_pin(self):
        line = '  ecs_api_image_sha = "%s"\n'
        self.assertEqual(G.api_source_pin("locals {\n" + line % API_NEW + "}\n"), API_NEW)
        for text in ("locals {\n}\n", line % API_NEW + line % API_OTHER, line % API_NEW.upper(), ' ' + line % API_NEW, (line % API_NEW).replace('"', "'"),
                     line % API_NEW[:39]):
            self.judge(lambda: G.api_source_pin(text), "API source pin")
        self.judge(lambda: api_judge("api-release", api_release_plan(), sha="NEW"), "API release SHA format")

    def test_rest_posture(self):
        """Made at rest after a daytime apply: both runtime-owned capacities drift, and the service is the one updated."""
        def drifted():
            plan = api_release_plan()
            plan["resource_drift"].append(posture_drift(plan, POSTURE_GROUP, 1, 0))
            plan["resource_drift"].append(posture_drift(plan, POSTURE_SERVICE, 1, 0))
            p3a3_sync(plan)
            return plan
        self.passes(drifted(), posture="rest")
        self.judge(lambda: G.validate_api_release(G.runtime_posture(drifted(), "rest"), RENDERED_LIVE, GRANTS, API_READ_BACKS[self.MODE], API_NEW),
                   "POSTURE drift refreshed no-op binding")
        self.judge(lambda: api_judge(self.MODE, drifted()), "PG4 unexpected drift")
        self.judge(lambda: api_judge(self.MODE, drifted(), posture="day"), "POSTURE release service drift")
        self.judge(lambda: api_judge(self.MODE, drifted(), posture="night"), "POSTURE release unknown")
        for edit, prefix in ((lambda d: d["change"]["before"].update(force_new_deployment=True), "POSTURE release service drift"),
                             (lambda d: d["change"]["after"].update(desired_count=5), "POSTURE release service binding"),
                             (lambda d: d["change"].update(actions=["delete"]), "POSTURE release service binding"),
                             (lambda d: d["change"].update(after_unknown={"desired_count": True}), "POSTURE release service binding"),
                             (lambda d: d["change"].update(importing={"id": "MOCK"}), "POSTURE release service binding"),
                             (lambda d: d.update(previous_address="aws_ecs_service.old"), "POSTURE release service binding")):
            plan = drifted()
            edit(plan["resource_drift"][-1])
            self.judge(lambda: api_judge(self.MODE, plan, posture="rest"), prefix)
        plan = drifted()
        plan["resource_drift"].append(copy.deepcopy(plan["resource_drift"][-1]))
        self.judge(lambda: api_judge(self.MODE, plan, posture="rest"), "POSTURE release service duplicate")
        plan = drifted()
        resource(plan, POSTURE_SERVICE)["change"]["before"]["desired_count"] = 1
        self.judge(lambda: api_judge(self.MODE, plan, posture="rest"), "POSTURE release service binding")
        plan = drifted()
        prior_entry(plan, POSTURE_SERVICE)["values"]["desired_count"] = 1
        self.judge(lambda: api_judge(self.MODE, plan, posture="rest"), "POSTURE release service binding")
        plan = drifted()
        plan["prior_state"]["values"]["root_module"]["resources"].append(copy.deepcopy(prior_entry(plan, POSTURE_SERVICE)))
        self.judge(lambda: api_judge(self.MODE, plan, posture="rest"), "POSTURE prior")
        plan = drifted()
        plan["resource_changes"].append(copy.deepcopy(resource(plan, POSTURE_SERVICE)))
        self.judge(lambda: api_judge(self.MODE, plan, posture="rest"), "POSTURE changes")
        # No posture: the plan itself, untouched.
        plan = api_release_plan()
        self.assertIs(G.api_release_posture(plan, None), plan)

    def test_scope(self):
        self.reject(lambda p: resource(p, GUARD)["change"].update(actions=["update"]), "API release exact replacements and updates")
        self.reject(lambda p: resource(p, API_SERVICE_MEASURE)["change"].update(actions=["no-op"]), "API release exact replacements and updates")
        self.reject(lambda p: resource(p, API_TD)["change"].update(actions=["create", "delete"]), "API release exact replacements and updates")
        self.reject(lambda p: p["resource_changes"].append({"address": "aws_ssm_parameter.extra", "mode": "managed", "type": "aws_ssm_parameter",
                                                            "change": {"actions": ["create"], "before": None, "after": {}, "after_unknown": {}}}),
                    "API release exact replacements and updates")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_db_instance.demo")), "API release all prior resources represented")
        self.reject(lambda p: resource(p, "aws_db_instance.demo")["change"].update(after={**after(p, "aws_db_instance.demo"), "MOCK": "changed"}),
                    "API release existing changed aws_db_instance.demo")
        self.reject(lambda p: resource(p, "aws_db_instance.demo")["change"].update(before={**after(p, "aws_db_instance.demo"), "MOCK": "changed"},
                                                                                 after={**after(p, "aws_db_instance.demo"), "MOCK": "changed"}),
                    "API release existing changed aws_db_instance.demo")
        for edit in (lambda p: resource(p, "aws_db_instance.demo").update(deposed="00000001"),
                     lambda p: resource(p, "aws_db_instance.demo").update(previous_address="aws_db_instance.old"),
                     lambda p: resource(p, "aws_db_instance.demo")["change"].update(importing={"id": "MOCK"}),
                     lambda p: resource(p, "aws_db_instance.demo")["change"].update(after_unknown={"MOCK": True})):
            self.reject(edit, "API release existing unknown/moved")
        self.judge(lambda: api_judge(self.MODE, api_release_plan(), ignores=["[desired_capacity]", "[min_size]"]), "API release group desired owner")
        # The common cutover checks run on this mode too.
        self.reject(lambda p: prior_entry(p, GUARD)["values"].update(definition=without_stable_skip(GUARD, RENDERED_LIVE["resources"][GUARD]["definition"])),
                    "API release machine definition " + GUARD, sync=False)

    def test_the_task_definitions_change_the_api_image_alone(self):
        td, measure = "API release task " + API_TD, "API release task " + API_TD_MEASURE
        self.reject(api_planned_containers(API_TD, lambda c: c[0]["environment"].append({"name": "APP_PAYMENT_PROVIDER", "value": "payjp"})), td + " container api")
        self.reject(api_planned_containers(API_TD, lambda c: c[0]["secrets"].pop()), td + " container api")
        self.reject(api_planned_containers(API_TD, lambda c: c[0].update(memoryReservation=1024)), td + " container api")
        self.reject(api_planned_containers(API_TD, lambda c: c[1].update(image="public.ecr.aws/MOCK/valkey@sha256:" + "2" * 64)), td + " container valkey")
        self.reject(api_planned_containers(API_TD_MEASURE, lambda c: c[2].update(command=["other"])), measure + " container memory-probe")
        self.reject(api_planned_containers(API_TD, lambda c: c[0].update(image="000000000000.dkr.ecr.ap-northeast-1.amazonaws.com/other:" + API_NEW)), td + " image tag")
        self.reject(api_planned_containers(API_TD, lambda c: c[0].update(image=API_REPO + ":" + API_OLD)), td + " image tag")
        self.reject(api_planned_containers(API_TD_MEASURE, lambda c: c[0].update(image=API_REPO + ":" + "f" * 40)), measure + " image tag")
        self.reject(api_planned_containers(API_TD, lambda c: c.pop()), td + " containers")
        self.reject(api_planned_containers(API_TD, lambda c: c.reverse()), td + " containers")
        self.reject(api_planned_containers(API_TD, lambda c: c[0].update(volumesFrom=[{"sourceContainer": "valkey"}])), td + " container api")
        self.reject(api_planned_containers(API_TD, lambda c: c[1].update(links=["api"])), td + " container keys valkey")
        self.reject(api_planned_containers(API_TD, lambda c: c[1].pop("command")), td + " container keys valkey")
        self.reject(lambda p: after(p, API_TD).update(memory="512"), td + " normalization memory")
        self.reject(lambda p: api_restate(p, API_TD, lambda v: v.update(cpu=None)), td + " normalization cpu")
        self.reject(lambda p: after(p, API_TD).update(execution_role_arn="arn:aws:iam::000000000000:role/other"), td + " attribute execution_role_arn")
        self.reject(lambda p: after(p, API_TD_MEASURE).update(network_mode="bridge"), measure + " attribute network_mode")
        self.reject(lambda p: after(p, API_TD).update(skip_destroy=True), td + " attribute skip_destroy")
        self.reject(lambda p: resource(p, API_TD)["change"]["after_unknown"].update(container_definitions=True), td + " unknown shape")
        self.reject(lambda p: resource(p, API_TD)["change"].update(replace_paths=[["container_definitions"], ["family"]]), td + " replace reason")
        self.reject(lambda p: resource(p, API_TD).update(action_reason="replace_by_triggers"), td + " replace reason")
        self.reject(lambda p: after(p, API_TD).pop("volume"), td + " keys")
        self.reject(lambda p: api_restate(p, API_TD, lambda v: v.pop("revision")), td + " keys")

    def test_the_task_definition_shapes_and_bindings(self):
        td, measure = "API release task " + API_TD, "API release task " + API_TD_MEASURE
        self.reject(lambda p: after(p, API_TD).update(container_definitions="{}"), td + " container shape")
        self.reject(lambda p: after(p, API_TD).update(container_definitions="[]"), td + " container shape")
        self.reject(api_planned_containers(API_TD, lambda c: c[1].pop("name")), td + " container shape")
        self.reject(api_both_containers(API_TD, lambda c: c.append(copy.deepcopy(c[1]))), td + " container names")
        self.reject(api_both_containers(API_TD_MEASURE, lambda c: c[0].update(image=API_REPO + "@sha256:" + "3" * 64)), measure + " before api image")
        self.reject(api_both_containers(API_TD_MEASURE, lambda c: c.append({**copy.deepcopy(c[0]), "name": "api"})), measure + " container names")
        self.reject(api_planned_containers(API_TD, lambda c: c[0].update(image=API_REPO + ":" + API_NEW + "@sha256:" + "3" * 64)), td + " after api image")
        self.reject(api_both_containers(API_TD, lambda c: c[0].update(name="app")), "P3C1 running image")

        def state_only_links(plan):  # an empty "links" in the AWS state that the configuration leaves out: not one of the four defaults
            def state(values):
                containers = json.loads(values["container_definitions"])
                containers[1]["links"] = []
                values["container_definitions"] = json.dumps(containers)
            api_restate(plan, API_TD, state)
        self.reject(state_only_links, td + " container keys valkey")
        self.reject(lambda p: resource(p, API_TD).update(previous_address="aws_ecs_task_definition.old"), td + " moved/imported/deposed")
        self.reject(lambda p: resource(p, API_TD)["change"].update(importing={"id": "MOCK"}), td + " moved/imported/deposed")
        self.reject(lambda p: resource(p, API_TD).update(deposed="00000001"), td + " moved/imported/deposed")
        self.reject(lambda p: resource(p, API_TD)["change"]["before"].update(revision=1), td + " before is the refreshed state")
        self.reject(lambda p: resource(p, API_TD)["change"].update(after=None), td + " before is the refreshed state")

        def skip_destroy(plan):  # an old revision kept registered (skip_destroy) in the state and the plan alike
            api_restate(plan, API_TD, lambda v: v.update(skip_destroy=True))
            after(plan, API_TD)["skip_destroy"] = True
        self.reject(skip_destroy, td + " revision handling")

        def track_latest(plan):
            api_restate(plan, API_TD_MEASURE, lambda v: v.update(track_latest=True))
            after(plan, API_TD_MEASURE)["track_latest"] = True
        self.reject(track_latest, measure + " revision handling")
        self.reject(lambda p: api_restate(p, API_TD, lambda v: v.update(revision="2")), td + " revision handling")

    def test_the_services_change_the_task_definition_alone(self):
        service, measure = "API release service " + API_SERVICE, "API release service " + API_SERVICE_MEASURE
        self.reject(lambda p: after(p, API_SERVICE).update(force_new_deployment=True), service + " only task_definition")
        self.reject(lambda p: after(p, API_SERVICE).update(desired_count=1), service + " only task_definition")
        self.reject(lambda p: after(p, API_SERVICE_MEASURE).update(wait_for_steady_state=True), measure + " only task_definition")
        self.reject(lambda p: after(p, API_SERVICE).update(task_definition=API_ARN + "task-definition/x:9"), service + " only task_definition")
        self.reject(lambda p: after(p, API_SERVICE).pop("cluster"), service + " only task_definition")
        self.reject(lambda p: resource(p, API_SERVICE)["change"]["after_unknown"].update(desired_count=True), service + " unknown shape")
        self.reject(lambda p: resource(p, API_SERVICE).update(previous_address="aws_ecs_service.old"), service + " moved/imported/deposed")
        self.reject(lambda p: resource(p, API_SERVICE_MEASURE)["change"].update(importing={"id": "MOCK"}), measure + " moved/imported/deposed")
        self.reject(lambda p: resource(p, API_SERVICE).update(deposed="00000001"), service + " moved/imported/deposed")
        self.reject(lambda p: resource(p, API_SERVICE_MEASURE)["change"]["before"].update(desired_count=7), measure + " before is the refreshed state")
        self.reject(lambda p: resource(p, API_SERVICE)["change"].update(after=None), service + " before is the refreshed state")

        def other_task(plan):  # the service runs another revision than the one replaced
            api_restate(plan, API_SERVICE, lambda v: v.update(task_definition=API_ARN + "task-definition/ec-portfolio-demo-api:1"))
        self.reject(other_task, service + " runs the replaced task definition")

        def replica(plan):
            api_restate(plan, API_SERVICE_MEASURE, lambda v: v.update(scheduling_strategy="REPLICA"))
            after(plan, API_SERVICE_MEASURE)["scheduling_strategy"] = "REPLICA"
        self.reject(replica, measure + " runs the replaced task definition")

        def waits(plan):
            api_restate(plan, API_SERVICE, lambda v: v.update(wait_for_steady_state=True))
            after(plan, API_SERVICE)["wait_for_steady_state"] = True
        self.reject(waits, service + " runs the replaced task definition")

    def test_the_parameters(self):
        self.judge(lambda: api_judge(self.MODE, api_release_plan(), read_back=(API_OLD + "@31", API_NEW + "@5")), "API release pending read-back")
        self.judge(lambda: api_judge(self.MODE, api_release_plan(), read_back=(API_OLD + "@31", "none@3")), "API release pending read-back")
        self.judge(lambda: api_judge(self.MODE, api_release_plan(), read_back=(API_OLD + "@31", API_NEW)), "API release pending read-back format")
        self.judge(lambda: api_judge(self.MODE, api_release_plan(), read_back=(API_OLD + "@31", None)), "API release pending read-back format")
        self.judge(lambda: api_judge(self.MODE, api_release_plan(), sha="f" * 40), "API release task " + API_TD + " image tag")
        self.judge(lambda: api_judge(self.MODE, api_release_plan(), read_back=(API_OLD + "@30", API_NEW + "@4")), "P3C1 desired read-back")
        self.reject(lambda p: bind_refreshed(p, API_PENDING, {**prior_entry(p, API_PENDING)["values"], "version": "4"}), "API release pending read-back")

        def no_publish(plan):  # the Publish of NEW never ran: the marker still none, nothing proves the image was pushed
            bind_refreshed(plan, API_PENDING, api_parameter_values(API_PENDING, "none", 3))
            plan["resource_drift"] = [d for d in plan["resource_drift"] if d["address"] != API_PENDING]
        self.reject(no_publish, "API release pending drift missing", read_back=(API_OLD + "@31", "none@3"))

        def other_pending(plan):  # a later Publish wrote another SHA
            bind_refreshed(plan, API_PENDING, api_parameter_values(API_PENDING, API_OTHER, 5))
            plan["resource_drift"] = [d for d in plan["resource_drift"] if d["address"] != API_PENDING] + [api_parameter_drift(plan, API_PENDING, "none", 3)]
        self.reject(other_pending, "API release pending drift values", read_back=(API_OLD + "@31", API_OTHER + "@5"))
        self.reject(lambda p: p["resource_drift"][-1]["change"]["before"].update(value=API_OTHER), "API release pending drift values")
        self.reject(lambda p: p["resource_drift"][-1]["change"]["before"].update(version=5), "API release pending drift values")
        self.reject(lambda p: p["resource_drift"][-1]["change"]["before"].update(version="3"), "API release pending drift values")
        self.reject(lambda p: [p["resource_drift"][-1]["change"][side].update(description="other") for side in ("before", "after")], "API release pending drift values")
        self.reject(lambda p: p["resource_drift"][-1]["change"]["before"].update(description="other"), "API release pending drift fields")
        self.reject(lambda p: p["resource_drift"][-1]["change"]["before"].update(version=4, value="none"), "API release pending drift fields")
        for edit in (lambda d: d["change"].update(actions=["delete", "create"]), lambda d: d["change"].update(after_unknown={"value": True}),
                     lambda d: d["change"].update(importing={"id": "MOCK"}), lambda d: d.update(previous_address="aws_ssm_parameter.old"),
                     lambda d: d["change"]["before"].pop("tier"), lambda d: d["change"].update(before=None)):
            self.reject(lambda p: edit(p["resource_drift"][-1]), "API release pending drift action")
        self.reject(lambda p: p["resource_drift"].append(copy.deepcopy(p["resource_drift"][-1])), "API release pending drift duplicate")

        def desired_moved(plan):  # desired already NEW: not the previous SHA of the running task
            bind_refreshed(plan, DESIRED, api_parameter_values(DESIRED, API_NEW, 32))
        self.reject(desired_moved, "P3C1 desired image", read_back=(API_NEW + "@32", API_NEW + "@4"))
        self.reject(lambda p: p["resource_drift"].append(api_parameter_drift(p, LAST_GOOD, API_OTHER, 11)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(api_parameter_drift(p, DESIRED, API_OTHER, 30)), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, "aws_iam_role.ecs_spot")), "PG4 unexpected drift")

    def test_the_outputs_and_planned_values(self):
        def output_change(plan):
            plan["output_changes"]["deploy_pending_migration_image_sha_parameter_name"] = {"actions": ["update"], "before": "a", "after": "b", "after_unknown": False}
        self.reject(output_change, "API release output changed")
        self.reject(lambda p: p["prior_state"]["values"]["outputs"].update(MOCK={"value": 1}), "API release output snapshot changed", sync=False)
        self.reject(lambda p: p["planned_values"]["root_module"]["resources"].pop(), "API release planned resource coverage", sync=False)


class ApiConvergedTests(ApiCase):
    """validate_api_converged: the convergence plan right after a release or a rollback apply."""
    MODE, PLAN = "api-converged", staticmethod(api_converged_plan)

    def test_after_the_release(self):
        result = self.passes(api_converged_plan())
        self.assertEqual((result["direction"], result["image_sha"], result["task_revisions"]), ("release", API_NEW, {API_TD: 3, API_TD_MEASURE: 3}))
        plan = api_converged_plan()
        plan["resource_drift"].append(posture_drift(plan, POSTURE_SERVICE, 0, 1))
        p3a3_sync(plan)
        self.passes(plan, posture="day")

    def test_after_the_rollback(self):
        result = self.passes(api_rolled_back_plan(), read_back=(API_NEW + "@33", API_OTHER + "@4"))
        self.assertEqual(result["direction"], "rollback")
        plan = api_rolled_back_plan()
        api_rebind(plan, LAST_GOOD, lambda v: v.update(value=API_OTHER))
        self.judge(lambda: api_judge(self.MODE, plan, read_back=(API_NEW + "@33", API_OTHER + "@4")), "API converged rollback parameters")
        plan = api_rolled_back_plan()
        bind_refreshed(plan, API_PENDING, api_parameter_values(API_PENDING, "none", 5))
        self.judge(lambda: api_judge(self.MODE, plan, read_back=(API_NEW + "@33", "none@5")), "API converged rollback parameters")
        plan = api_rolled_back_plan()
        bind_refreshed(plan, API_PENDING, api_parameter_values(API_PENDING, API_NEW, 5))
        self.judge(lambda: api_judge(self.MODE, plan, read_back=(API_NEW + "@33", API_NEW + "@5")), "API converged rollback parameters")
        # The release's states are not the rollback's: after R7 desired == last-known-good == NEW but the marker is NEW.
        plan = api_state(api_base(), API_NEW, revision=3, desired=(API_NEW, 32), last_good=(API_NEW, 13), pending=(API_NEW, 4))
        p3a3_sync(plan)
        self.judge(lambda: api_judge(self.MODE, plan, read_back=(API_NEW + "@32", API_NEW + "@4")), "API converged rollback parameters")

    def test_the_rejections(self):
        self.reject(lambda p: resource(p, API_TD)["change"].update(actions=["update"]), "API converged changes")
        self.reject(lambda p: resource(p, API_TD).update(deposed="00000001"), "API converged existing changed " + API_TD)
        self.reject(lambda p: resource(p, API_TD).update(previous_address="aws_ecs_task_definition.old"), "API converged existing changed " + API_TD)
        self.reject(lambda p: resource(p, API_TD)["change"].update(after_unknown={"arn": True}), "API converged existing changed " + API_TD)
        self.reject(lambda p: resource(p, API_SERVICE)["change"].update(before={**after(p, API_SERVICE), "desired_count": 1},
                                                                         after={**after(p, API_SERVICE), "desired_count": 1}), "API converged existing changed " + API_SERVICE)
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_db_instance.demo")), "API converged all prior resources represented")
        self.reject(lambda p: p["prior_state"]["values"]["outputs"].update(MOCK={"value": 1}), "API converged output snapshot changed", sync=False)
        self.judge(lambda: api_judge(self.MODE, api_converged_plan(), ignores=["[min_size]"]), "API converged group desired owner")
        self.reject(lambda p: api_state(p, API_OLD, revision=3, pending=(API_NEW, 4)), "API converged image " + API_TD)
        self.reject(lambda p: api_rebind(p, API_TD_MEASURE, lambda v: v.update(container_definitions=json.dumps(api_described(api_configured(API_TD_MEASURE, API_OLD))))),
                    "API converged image " + API_TD_MEASURE)
        self.reject(lambda p: api_rebind(p, API_TD, lambda v: v.update(container_definitions="[]")), "API converged " + API_TD + " container shape")
        self.reject(lambda p: api_rebind(p, API_SERVICE_MEASURE, lambda v: v.update(task_definition=API_ARN + "task-definition/ec-portfolio-demo-api-measure:2")),
                    "API converged service " + API_SERVICE_MEASURE)
        self.judge(lambda: api_judge(self.MODE, api_converged_plan(), read_back=(API_OLD + "@31", "none@3")), "API converged pending read-back")
        self.judge(lambda: api_judge(self.MODE, api_converged_plan(), read_back=(API_OLD + "@32", API_NEW + "@4")), "API converged desired read-back")
        self.judge(lambda: api_judge(self.MODE, api_converged_plan(), read_back=("x", API_NEW + "@4")), "API converged desired read-back format")
        self.reject(lambda p: api_rebind(p, LAST_GOOD, lambda v: v.update(value=API_OTHER)), "API converged release parameters")
        self.reject(lambda p: bind_refreshed(p, API_PENDING, api_parameter_values(API_PENDING, API_OTHER, 4)), "API converged release parameters",
                    read_back=(API_OLD + "@31", API_OTHER + "@4"))
        # Nothing may drift: a same-SHA rewrite of desired, the marker or last-known-good are all refused.
        self.reject(lambda p: p["resource_drift"].append(api_parameter_drift(p, DESIRED, API_OLD, 30)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(api_parameter_drift(p, API_PENDING, "none", 3)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(api_parameter_drift(p, LAST_GOOD, API_OLD, 11)), "PG4 unexpected drift")


class ApiRollbackTests(ApiCase):
    """validate_api_rollback: the pin reverted after a release that did not finish."""
    MODE, PLAN = "api-rollback", staticmethod(api_rollback_plan)

    def test_the_exact_plan(self):
        result = self.passes(api_rollback_plan())
        self.assertEqual((result["mode"], result["image_sha_before"], result["image_sha_after"]), ("api-rollback", API_OTHER, API_NEW))
        self.passes(api_rollback_plan(desired_rewrite=True), read_back=(API_NEW + "@33", API_OTHER + "@4"))
        plan = api_rollback_plan()
        plan["resource_drift"].append(posture_drift(plan, POSTURE_SERVICE, 0, 1))
        p3a3_sync(plan)
        self.passes(plan, posture="day")

    def test_the_parameters(self):
        self.judge(lambda: api_judge(self.MODE, api_rollback_plan(), sha="NEW"), "API rollback SHA format")
        self.judge(lambda: api_judge(self.MODE, api_rollback_plan(), read_back=(API_NEW + "@30", API_OTHER + "@4")), "API rollback desired read-back")
        self.judge(lambda: api_judge(self.MODE, api_rollback_plan(), read_back=(API_NEW + "@31", API_OTHER + "@5")), "API rollback pending read-back")
        self.judge(lambda: api_judge(self.MODE, api_rollback_plan(), read_back=(API_NEW, API_OTHER + "@4")), "API rollback desired read-back format")
        # desired still the release SHA an od-standby run wrote: its own approved step must write the pin again first.
        self.reject(lambda p: bind_refreshed(p, DESIRED, api_parameter_values(DESIRED, API_OTHER, 32)), "API rollback parameters",
                    read_back=(API_OTHER + "@32", API_OTHER + "@4"))
        self.reject(lambda p: api_rebind(p, LAST_GOOD, lambda v: v.update(value=API_OTHER)), "API rollback parameters")
        self.reject(lambda p: bind_refreshed(p, API_PENDING, api_parameter_values(API_PENDING, "none", 5)), "API rollback parameters",
                    read_back=(API_NEW + "@31", "none@5"))
        self.reject(lambda p: bind_refreshed(p, API_PENDING, api_parameter_values(API_PENDING, API_NEW, 5)), "API rollback parameters",
                    read_back=(API_NEW + "@31", API_NEW + "@5"))
        self.judge(lambda: api_judge(self.MODE, api_rollback_plan(), sha=API_OTHER), "API rollback parameters")
        # The task definitions run the release SHA the marker holds.
        plan = api_state(api_base(), API_OLD, revision=3, desired=(API_NEW, 31), last_good=(API_NEW, 12), pending=(API_OTHER, 4))
        api_replace(plan, API_NEW)
        p3a3_sync(plan)
        self.judge(lambda: api_judge(self.MODE, plan), "API rollback task " + API_TD + " image tag")
        self.reject(lambda p: after(p, API_SERVICE).update(force_new_deployment=True), "API rollback service " + API_SERVICE + " only task_definition")
        self.reject(lambda p: resource(p, GUARD)["change"].update(actions=["update"]), "API rollback exact replacements and updates")

    def test_the_drift(self):
        rewritten = (API_NEW + "@33", API_OTHER + "@4")
        plan = api_rollback_plan(desired_rewrite=True)
        plan["resource_drift"][-1]["change"]["before"]["value"] = API_OTHER
        self.judge(lambda: api_judge(self.MODE, plan, read_back=rewritten), "API rollback desired drift fields")
        plan = api_rollback_plan(desired_rewrite=True)
        plan["resource_drift"].append(copy.deepcopy(plan["resource_drift"][-1]))
        self.judge(lambda: api_judge(self.MODE, plan, read_back=rewritten), "API rollback desired drift duplicate")
        self.reject(lambda p: p["resource_drift"].append(api_parameter_drift(p, API_PENDING, "none", 3)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(api_parameter_drift(p, LAST_GOOD, API_OTHER, 11)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, "aws_iam_role.ecs_spot")), "PG4 unexpected drift")
        self.reject(lambda p: p["output_changes"].update(MOCK={"actions": ["update"], "before": 1, "after": 2, "after_unknown": False}), "API rollback output changed")


class ApiSettleTests(ApiCase):
    """validate_api_settle: the refresh-only plan after R7 and R8. The marker must be cleared."""
    MODE, PLAN = "api-settle", staticmethod(api_settle_plan)

    def test_the_settled_plan(self):
        result = self.passes(api_settle_plan())
        self.assertEqual((result["mode"], result["image_sha_before"], result["image_sha"], result["pending"]), ("api-settle", API_OLD, API_NEW, "none@5"))
        plan = api_settle_plan(edit=lambda p: p["resource_drift"].append(posture_drift(p, POSTURE_SERVICE, 0, 1)))
        self.passes(plan, posture="day")
        self.judge(lambda: api_judge(self.MODE, plan), "PG4 unexpected drift")
        self.judge(lambda: api_judge(self.MODE, plan, posture="rest"), "POSTURE drift desired_count")
        def restorable(plan):  # an allow-listed drift beside the three transitions
            api_rebind(plan, "aws_db_instance.demo", lambda v: v.update(latest_restorable_time="2026-12-21T13:05:00Z"))
            plan["resource_drift"].append(other_drift(plan, "aws_db_instance.demo"))
            plan["resource_drift"][-1]["change"]["before"]["latest_restorable_time"] = "2026-12-21T12:05:00Z"
        self.passes(api_settle_plan(edit=restorable))

    def test_an_open_marker_is_not_settled(self):
        """R8 did not clear the marker (or another Publish wrote one): never a final PASS."""
        self.judge(lambda: api_judge(self.MODE, api_settle_plan(clear=False), read_back=(API_OLD, API_NEW + "@32", API_NEW + "@13", API_NEW + "@4")),
                   "API settle pending marker open")
        plan = api_state(api_base(), API_NEW, revision=3, desired=(API_NEW, 32), last_good=(API_NEW, 13), pending=(API_OTHER, 6))
        plan["resource_drift"] = [api_parameter_drift(plan, DESIRED, API_OLD, 31), api_parameter_drift(plan, LAST_GOOD, API_OLD, 12),
                                  api_parameter_drift(plan, API_PENDING, API_NEW, 4)]
        p3a3_sync(plan)
        api_refresh_only(plan)
        self.judge(lambda: api_judge(self.MODE, plan, read_back=(API_OLD, API_NEW + "@32", API_NEW + "@13", API_OTHER + "@6")), "API settle pending marker open")
        self.reject(lambda p: p.update(resource_drift=[d for d in p["resource_drift"] if d["address"] != API_PENDING]), "API settle drift missing " + API_PENDING)

    def test_only_a_refresh_only_plan(self):
        plan = api_settle_plan()
        plan["resource_changes"] = []
        self.judge(lambda: api_judge(self.MODE, plan), "API settle not a refresh-only plan")
        plan = api_settle_plan()
        plan["planned_values"]["root_module"] = {"resources": []}
        self.judge(lambda: api_judge(self.MODE, plan), "API settle not a refresh-only plan")
        plan = api_settle_plan()
        del plan["planned_values"]
        self.judge(lambda: api_judge(self.MODE, plan), "API settle not a refresh-only plan")
        # A normal plan of the same states, every change no-op, is not one either.
        plan = api_state(api_base(), API_NEW, revision=3, desired=(API_NEW, 32), last_good=(API_NEW, 13), pending=("none", 5))
        plan["resource_drift"] = [api_parameter_drift(plan, DESIRED, API_OLD, 31), api_parameter_drift(plan, LAST_GOOD, API_OLD, 12),
                                  api_parameter_drift(plan, API_PENDING, API_NEW, 4)]
        p3a3_sync(plan)
        self.judge(lambda: api_judge(self.MODE, plan), "API settle not a refresh-only plan")
        plan = api_settle_plan()
        plan["prior_state"]["values"]["root_module"]["resources"].append(copy.deepcopy(prior_entry(plan, API_TD)))
        self.judge(lambda: api_judge(self.MODE, plan), "API settle prior")

    def test_the_images_and_parameters(self):
        self.judge(lambda: api_judge(self.MODE, api_settle_plan(), sha="NEW"), "API settle SHA format")
        for previous in (API_NEW, "x", None, API_OLD.upper()):
            self.judge(lambda: api_judge(self.MODE, api_settle_plan(), read_back=(previous, API_NEW + "@32", API_NEW + "@13", "none@5")), "API settle previous SHA")
        self.judge(lambda: api_judge(self.MODE, api_settle_plan(), read_back=(API_OTHER, API_NEW + "@32", API_NEW + "@13", "none@5")),
                   "API settle " + DESIRED + " drift values")
        self.judge(lambda: api_judge(self.MODE, api_settle_plan(), read_back=(API_OLD, API_NEW + "@31", API_NEW + "@13", "none@5")), "API settle desired read-back")
        self.judge(lambda: api_judge(self.MODE, api_settle_plan(), read_back=(API_OLD, API_NEW + "@32", API_NEW + "@12", "none@5")), "API settle last-known-good read-back")
        self.judge(lambda: api_judge(self.MODE, api_settle_plan(), read_back=(API_OLD, API_NEW + "@32", API_NEW + "@13", "none@4")), "API settle pending read-back")
        self.judge(lambda: api_judge(self.MODE, api_settle_plan(), read_back=(API_OLD, API_NEW + "@32", API_NEW + "@13", "none")), "API settle pending read-back format")
        # R7 incomplete: the On-Demand standby did not converge (last-known-good still the previous SHA).
        plan = api_state(api_base(), API_NEW, revision=3, desired=(API_NEW, 32), last_good=(API_OLD, 12), pending=("none", 5))
        plan["resource_drift"] = [api_parameter_drift(plan, DESIRED, API_OLD, 31), api_parameter_drift(plan, API_PENDING, API_NEW, 4)]
        p3a3_sync(plan)
        api_refresh_only(plan)
        self.judge(lambda: api_judge(self.MODE, plan, read_back=(API_OLD, API_NEW + "@32", API_OLD + "@12", "none@5")), "API settle image parameters")
        # The running task definitions are not the release image, or the services do not run them.
        self.reject(lambda p: api_restate_settle(p, API_TD_MEASURE, container_definitions=json.dumps(api_described(api_configured(API_TD_MEASURE, API_OLD))),
                                                 ), "API settle image " + API_TD_MEASURE)
        self.reject(lambda p: api_restate_settle(p, API_TD, container_definitions="[]"), "API settle " + API_TD + " container shape")
        self.reject(lambda p: api_restate_settle(p, API_SERVICE, task_definition=API_ARN + "task-definition/ec-portfolio-demo-api:2"), "API settle service " + API_SERVICE)

    def test_the_drift_is_exactly_the_three_transitions(self):
        for address in (DESIRED, LAST_GOOD):
            self.reject(lambda p: p.update(resource_drift=[d for d in p["resource_drift"] if d["address"] != address]), "API settle drift missing " + address)
        self.reject(lambda p: p["resource_drift"][0]["change"]["before"].update(value=API_OTHER), "API settle " + DESIRED + " drift values")
        self.reject(lambda p: p["resource_drift"][1]["change"]["before"].update(version=14), "API settle " + LAST_GOOD + " drift values")
        self.reject(lambda p: p["resource_drift"][2]["change"]["before"].update(value=API_OTHER), "API settle " + API_PENDING + " drift values")
        self.reject(lambda p: p["resource_drift"][2]["change"]["before"].update(description="other"), "API settle " + API_PENDING + " drift fields")
        self.reject(lambda p: p["resource_drift"][0]["change"].update(actions=["create"]), "API settle " + DESIRED + " drift action")
        self.reject(lambda p: p["resource_drift"].append(copy.deepcopy(p["resource_drift"][1])), "API settle " + LAST_GOOD + " drift duplicate")
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, "aws_iam_role.ecs_spot")), "PG4 unexpected drift")

    def test_no_resource_or_output_changes(self):
        self.reject(lambda p: p["output_changes"].update(MOCK={"actions": ["update"], "before": 1, "after": 2, "after_unknown": False}), "API settle output changed")
        self.reject(lambda p: p["output_changes"].update(MOCK={"actions": ["no-op"], "before": 1, "after": 1, "after_unknown": True}), "API settle output changed")
        self.reject(lambda p: p["output_changes"].update(MOCK="no-op"), "API settle output changed")
        self.reject(lambda p: p.pop("output_changes"), "API settle output changed")
        self.reject(lambda p: p["planned_values"]["outputs"].update(MOCK={"value": 1}), "API settle output snapshot changed")
        self.judge(lambda: api_judge(self.MODE, api_settle_plan(), ignores=["[min_size]"]), "API settle group desired owner")
        plan = api_settle_plan()
        guard = prior_entry(plan, GUARD)["values"]
        guard["definition"] = without_stable_skip(GUARD, guard["definition"])
        self.judge(lambda: api_judge(self.MODE, plan), "API settle machine definition " + GUARD)


def api_restate_settle(plan, address, **values):
    """Edits the refreshed state of one resource of a refresh-only plan."""
    prior_entry(plan, address)["values"].update(values)


class ApiEntryTests(CutoverCase):
    """The four modes through the command line: arguments, the source pin, the posture, and mode separation."""

    def entry(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        return entry

    def run_mode(self, entry, temporary, plan, *argv):
        entry.show_plan = plan
        saved, path = entry.files(temporary, plan)
        mode, options = argv[0], [a for a in argv[1:] if a.startswith("--") or a in ("day", "rest")]
        rest = [a for a in argv[1:] if a not in options]
        with pinned_source():
            return entry.call(mode, *options, str(saved), str(path), ACCOUNT_SHA, *rest)

    def usage_code(self, *arguments):
        """The exit code of a call that must be refused as usage: anything raised instead is a failure here."""
        try:
            return self.run_mode(*arguments)[0]
        except Exception as error:  # noqa: BLE001 - see the docstring
            self.fail("not a usage refusal: %r" % (error,))

    def test_each_mode(self):
        entry = self.entry()
        cases = (("api-release", api_release_plan, API_READ_BACKS["api-release"], {"mode": "api-release", "image_sha_after": API_NEW}),
                 ("api-converged", api_converged_plan, API_READ_BACKS["api-converged"], {"mode": "api-converged", "direction": "release"}),
                 ("api-rollback", api_rollback_plan, API_READ_BACKS["api-rollback"], {"mode": "api-rollback", "image_sha_after": API_NEW}),
                 ("api-settle", api_settle_plan, API_READ_BACKS["api-settle"], {"mode": "api-settle", "image_sha": API_NEW}))
        for mode, factory, read_back, expected in cases:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                code, out, err = self.run_mode(entry, temporary, factory(), mode, *read_back)
                self.assertEqual(code, 0, err)
                self.assertEqual({k: json.loads(out)[k] for k in expected}, expected)
                self.assertEqual(self.usage_code(entry, temporary, factory(), mode, *read_back[:-1]), 2)
                self.assertEqual(self.usage_code(entry, temporary, factory(), mode, *read_back, "x"), 2)
                for other, _, other_read_back, _ in cases:
                    if other != mode:
                        code, out, err = self.run_mode(entry, temporary, factory(), other, *other_read_back)
                        self.assertEqual((code, out), (1, ""), (mode, other))
                        self.assertIn("REJECT ", err)
                # The cold-standby modes refuse every backend release plan.
                code, out, err = self.run_mode(entry, temporary, factory(), "p3c5", read_back[0] if "@" in read_back[0] else read_back[1])
                self.assertEqual(code, 1, mode)
        for mode in G.API_ARGUMENTS:
            self.assertIn("cold-standby-plan-gate.sh " + mode + " <saved", G.USAGE)

    def test_the_source_pin_is_the_release_sha(self):
        """The gate reads the pin of the checked-out source: a plan to another SHA is refused."""
        entry = self.entry()
        with tempfile.TemporaryDirectory() as temporary:
            plan = api_replace(api_state(api_base(), API_OLD, pending=(API_OTHER, 4)), API_OTHER)
            plan["resource_drift"].append(api_parameter_drift(plan, API_PENDING, "none", 3))
            p3a3_sync(plan)
            code, out, err = self.run_mode(entry, temporary, plan, "api-release", API_OLD + "@31", API_OTHER + "@4")
            self.assertEqual(code, 1)
            self.assertIn("REJECT API release task " + API_TD + " image tag", err)
            saved, path = entry.files(temporary, plan)
            arguments = ("api-release", str(saved), str(path), ACCOUNT_SHA, API_OLD + "@31", API_OTHER + "@4")
            source = (G.exporter.DEMO / "ecs_application.tf").read_text()
            with mock.patch.object(G, "api_source_pin", side_effect=lambda text: self.assertEqual(text, source) or API_OTHER):
                code, out, err = entry.call(*arguments)
            self.assertEqual(code, 0, err)
            # The source as it is has no pin any more (api_release.tf): the mode refuses instead of guessing one.
            code, out, err = entry.call(*arguments)
            self.assertEqual((code, "REJECT API source pin" in err), (1, True))

    def test_the_posture(self):
        entry = self.entry()
        with tempfile.TemporaryDirectory() as temporary:
            plan = api_release_plan()
            plan["resource_drift"].append(posture_drift(plan, POSTURE_GROUP, 1, 0))
            plan["resource_drift"].append(posture_drift(plan, POSTURE_SERVICE, 1, 0))
            p3a3_sync(plan)
            code, out, err = self.run_mode(entry, temporary, plan, "api-release", "--runtime-posture", "rest", *API_READ_BACKS["api-release"])
            self.assertEqual((code, json.loads(out or "{}").get("runtime_posture")), (0, "rest"), err)
            code, out, err = self.run_mode(entry, temporary, plan, "api-release", *API_READ_BACKS["api-release"])
            self.assertIn("REJECT PG4 unexpected drift", err)
            plan = api_settle_plan(edit=lambda p: p["resource_drift"].append(posture_drift(p, POSTURE_SERVICE, 0, 1)))
            code, out, err = self.run_mode(entry, temporary, plan, "api-settle", "--runtime-posture", "day", *API_READ_BACKS["api-settle"])
            self.assertEqual((code, json.loads(out or "{}").get("runtime_posture")), (0, "day"), err)
            code, out, err = self.run_mode(entry, temporary, plan, "api-settle", *API_READ_BACKS["api-settle"])
            self.assertIn("REJECT PG4 unexpected drift", err)


SCOPE_MUTATIONS = [
    ('release: the running image required after the adoption', '    if release_adopted(prior_managed):  # The running image',
     '    if False:  # The running image'),
    ('release: the running image not required before the adoption', '    if release_adopted(prior_managed):  # The running image',
     '    if True:  # The running image'),
    ('release: a state with both the revision and the template counts as adopted', 'return RELEASE_TEMPLATE in addresses and P3C1_TASK not in addresses',
     'return RELEASE_TEMPLATE in addresses'),
    ('release: a state with neither counts as adopted', 'return RELEASE_TEMPLATE in addresses and P3C1_TASK not in addresses',
     'return P3C1_TASK not in addresses'),
    ('release: the adopted root may lack a release resource', 'return (required - {P3C1_TASK}) | RELEASE_CREATES if',
     'return required - {P3C1_TASK} if'),
    ('release: a forgotten resource stays planned', 'not in (["delete"], ["forget"])}',
     'not in (["delete"],)}'),
    ('release: origin_guard judged as an unchanged machine', 'grants, "RELEASE", updating={RELEASE_GUARD})',
     'grants, "RELEASE")'),
    ('release: the state P3-c left not read', '    p3c_state(prior_managed, rendered, ignores, "RELEASE")\n',
     ''),
    ('release: more than the ten resources change', 'actions.items() if action != ["no-op"]} ==\n',
     'actions.items() if action != ["no-op"] and action != ["update"]} ==\n'),
    ('release: an existing value other than the state', 'check(change.get("before") == change.get("after") == resource.get("values"), "RELEASE existing',
     'check(change.get("before") == change.get("after"), "RELEASE existing'),
    ('release: an existing resource turned unknown', 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "RELEASE existing',
     'check(not managed[address].get("previous_address") and not change.get("importing"), "RELEASE existing'),
    ('release: an existing resource moved', 'and not managed[address].get("previous_address") and not change.get("importing"), "RELEASE existing',
     'and not change.get("importing"), "RELEASE existing'),
    ('release: an existing resource imported', ' and not change.get("importing"), "RELEASE existing unknown/moved"',
     ', "RELEASE existing unknown/moved"'),
    ('release: a blank owner', 'check(isinstance(owner, str) and owner.strip() != "", "RELEASE owner variable")',
     'check(isinstance(owner, str), "RELEASE owner variable")'),
    ('release: a create with a prior value', 'check(create.get("actions") == ["create"] and create.get("before") is None and not create.get("importing") and not managed[address].get("previous_address"),\n          "RELEASE create',
     'check(create.get("actions") == ["create"] and not create.get("importing") and not managed[address].get("previous_address"),\n          "RELEASE create'),
    ('release: a create imported', 'create.get("before") is None and not create.get("importing") and not managed[address].get("previous_address"),\n          "RELEASE create',
     'create.get("before") is None and not managed[address].get("previous_address"),\n          "RELEASE create'),
    ('release: a create moved', ' and not create.get("importing") and not managed[address].get("previous_address"),\n          "RELEASE create',
     ' and not create.get("importing"),\n          "RELEASE create'),
    ('release: a create in another region', 'configured.get("provider_config_key") == "aws" and "count_expression" not in configured and "for_each_expression" not in configured,\n          "RELEASE',
     '"count_expression" not in configured and "for_each_expression" not in configured,\n          "RELEASE'),
    ('release: a create with a count', 'and "count_expression" not in configured and "for_each_expression" not in configured,\n          "RELEASE',
     'and "for_each_expression" not in configured,\n          "RELEASE'),
    ('release: a create for each of a list', ' and "for_each_expression" not in configured,\n          "RELEASE',
     ',\n          "RELEASE'),
    ('release: a create as data', 'check(configured.get("mode") == "managed" and configured.get("provider_config_key") == "aws" and "count_expression" not in configured and "for_each_expression" not in configured,\n          "RELEASE',
     'check(configured.get("provider_config_key") == "aws" and "count_expression" not in configured and "for_each_expression" not in configured,\n          "RELEASE'),
    ('release: the configuration of the creates not read', '    config_check(rendered["expressions"][address], configured.get("expressions"), expected, address)\n    unknown = set(RELEASE_COMPUTED',
     '    unknown = set(RELEASE_COMPUTED'),
    ("release: an unknown value in the template's attributes", '    check(create.get("after_unknown") == API_TASK_UNKNOWN, "RELEASE template unknown")',
     '    check(set(create.get("after_unknown")) >= set(API_TASK_UNKNOWN), "RELEASE template unknown")'),
    ('release: a template with a prior value', 'check(create.get("actions") == ["create"] and create.get("before") is None and not create.get("importing") and not entry.get("previous_address"), "RELEASE template',
     'check(create.get("actions") == ["create"] and not create.get("importing") and not entry.get("previous_address"), "RELEASE template'),
    ('release: a template imported', 'create.get("before") is None and not create.get("importing") and not entry.get("previous_address"), "RELEASE template',
     'create.get("before") is None and not entry.get("previous_address"), "RELEASE template'),
    ('release: a template moved', ' and not entry.get("previous_address"), "RELEASE template create"',
     ', "RELEASE template create"'),
    ('release: template keys of the plan alone', 'check(isinstance(after, dict) and set(after) == API_TASK_AFTER and set(stored) == API_TASK_AFTER | API_TASK_COMPUTED, "RELEASE template keys")',
     'check(isinstance(after, dict) and set(after) == API_TASK_AFTER, "RELEASE template keys")'),
    ('release: template keys of the state alone', 'check(isinstance(after, dict) and set(after) == API_TASK_AFTER and set(stored) == API_TASK_AFTER | API_TASK_COMPUTED, "RELEASE template keys")',
     'check(isinstance(after, dict) and set(stored) == API_TASK_AFTER | API_TASK_COMPUTED, "RELEASE template keys")'),
    ('release: a container setting left out of the template', 'check(set(running) - set(planned) <= API_AWS_DEFAULTS and set(planned) <= set(running), "RELEASE',
     'check(set(planned) <= set(running), "RELEASE'),
    ('release: a container setting added to the template', 'check(set(running) - set(planned) <= API_AWS_DEFAULTS and set(planned) <= set(running), "RELEASE',
     'check(set(running) - set(planned) <= API_AWS_DEFAULTS, "RELEASE'),
    ('release: the tag in any repository', 'check(planned["image"] == repository + ":" + RELEASE_TAG, "RELEASE template image")',
     'check(planned["image"].endswith(":" + RELEASE_TAG), "RELEASE template image")'),
    ('release: any tag in the repository', 'check(planned["image"] == repository + ":" + RELEASE_TAG, "RELEASE template image")',
     'check(planned["image"].startswith(repository + ":"), "RELEASE template image")'),
    ("release: every container's image left out of the comparison", '        if planned["name"] == "api":\n            check(planned["image"] ==',
     '        if planned["name"] != "api":\n            running, planned = {**running, "image": None}, {**planned, "image": None}\n        else:\n            check(planned["image"] =='),
    ('release: forgotten for any reason', 'check(forgotten.get("action_reason") == "delete_because_no_resource_config" and ',
     'check('),
    ('release: a forgotten value other than the state', 'forgotten["change"].get("before") == running and forgotten',
     'forgotten'),
    ('release: a forgotten resource with a planned value', ' and forgotten["change"].get("after") is None\n',
     '\n'),
    ('release: a forgotten resource with an unknown', '          and not forgotten["change"].get("after_unknown") and not forgotten.get("previous_address")',
     '          and not forgotten.get("previous_address")'),
    ('release: a forgotten resource moved', ' and not forgotten.get("previous_address") and "deposed"',
     ' and "deposed"'),
    ('release: a deposed revision forgotten', ' and "deposed" not in forgotten, "RELEASE',
     ', "RELEASE'),
    ('release: an origin_guard state left out', 'check(set(new_states) - set(old_states) == RELEASE_GUARD_ADDED and set(old_states) <= set(new_states), "RELEASE',
     'check(set(new_states) - set(old_states) <= RELEASE_GUARD_ADDED and set(old_states) <= set(new_states), "RELEASE'),
    ('release: the workflow of the failure mail not the new one', 'check(pattern["detail"]["stateMachineArn"].pop().endswith(":stateMachine:" + release["resources"][RELEASE_MACHINE]["name"]) and pattern ==',
     'check(pattern["detail"]["stateMachineArn"].pop() and pattern =='),
    ('release: the previous pattern of the failure mail not compared', '["name"]) and pattern == strict_json(before["event_pattern"]),\n',
     '["name"]),\n'),
    ('release: outputs and planned values not read', '    cutover_tail(plan, managed, "RELEASE")\n',
     ''),
    ('release: the read-back not compared', '    cutover_tail(plan, managed, "RELEASE")\n    remaining = p3c1_desired(plan, prior_managed, read_back)\n',
     '    cutover_tail(plan, managed, "RELEASE")\n    remaining = plan.get("resource_drift", [])\n'),
    ('release: the drift not read', '    rules, copies = role_policy_copies(remaining, prior_managed)\n    drift_check(remaining, rules)\n    desired = prior_managed[P3C1_DESIRED]["values"]\n    return {"result": "PASS", "mode": "release-workflow"',
     '    copies = {}\n    desired = prior_managed[P3C1_DESIRED]["values"]\n    return {"result": "PASS", "mode": "release-workflow"'),
    ('release: the release-workflow entry runs the spot-alerts check', 'result = validate_release_workflow(plan, exporter.export(context), exporter.export_grants(context), exporter.export_release(context), read_back)',
     'result = validate_spot_alerts(plan, exporter.export(context), exporter.export_grants(context), read_back)'),
    ('released: a revision taken before the adoption', '    if not release_adopted(prior) or not entries:\n        return plan',
     '    if not entries:\n        return plan'),
    ('released: any action', 'check(change.get("actions") == ["update"] and not change.get("after_unknown") and not change.get("importing") and not entries[0].get("previous_address"), "RELEASED',
     'check(not change.get("after_unknown") and not change.get("importing") and not entries[0].get("previous_address"), "RELEASED'),
    ('released: an unknown', 'change.get("actions") == ["update"] and not change.get("after_unknown") and not change.get("importing") and not entries[0]',
     'change.get("actions") == ["update"] and not change.get("importing") and not entries[0]'),
    ('released: an import', ' and not change.get("importing") and not entries[0].get("previous_address"), "RELEASED',
     ' and not entries[0].get("previous_address"), "RELEASED'),
    ('released: a move', ' and not entries[0].get("previous_address"), "RELEASED service drift action"',
     ', "RELEASED service drift action"'),
    ('released: not the refreshed state', 'check(prior[RELEASE_SERVICE].get("values") == after and planned',
     'check(planned'),
    ('released: a service the plan updates', '== after and planned.get("actions") == ["no-op"] and planned.get("before") == planned.get("after") == after, "RELEASED',
     '== after and planned.get("before") == planned.get("after") == after, "RELEASED'),
    ('released: another planned value', 'planned.get("actions") == ["no-op"] and planned.get("before") == planned.get("after") == after, "RELEASED',
     'planned.get("actions") == ["no-op"] and planned.get("before") == after, "RELEASED'),
    ('released: another value before the plan', 'planned.get("actions") == ["no-op"] and planned.get("before") == planned.get("after") == after, "RELEASED',
     'planned.get("actions") == ["no-op"] and planned.get("after") == after, "RELEASED'),
    ('released: any family', ':task-definition/ec-portfolio-demo-api:[1-9][0-9]*", str(values.get("task_definition")))',
     ':task-definition/ec-portfolio-demo-api[a-z-]*:[1-9][0-9]*", str(values.get("task_definition")))'),
    ('released: any account', 'check(all(revisions) and [match[1] for match in revisions] == account * 2, "RELEASED',
     'check(all(revisions), "RELEASED'),
    ('released: the whole service drift dropped', '    rest = [] if left == after else [{**entries[0], "change": {**change, "before": left}}]\n',
     '    rest = []\n'),
    ('released: the drift read after the posture', 'plan = runtime_posture(api_posture_view(released_service(shown), mode, posture), posture)',
     'plan = released_service(runtime_posture(api_posture_view(shown, mode, posture), posture))'),
    ("role copies: api-release does not read them", 'rules, copies = role_policy_copies(settled, prior_managed)\n    drift_check(settled, rules)\n    return {"result": "PASS", "mode": "api-release"', 'rules, copies = {}, {}\n    drift_check(settled, rules)\n    return {"result": "PASS", "mode": "api-release"'),
    ('released: the parameters of a release refused', '        plan = released_parameters(plan, prior_managed)\n    else:\n', '        pass\n    else:\n'),
    ('released: the standby has no parameter of its own', '    for address in (P3C1_DESIRED, P3C1_LAST_GOOD):\n        drift, plan = api_take_drift', '    for address in (P3C1_DESIRED,):\n        drift, plan = api_take_drift'),
    ('released: the marker taken with them', '    for address in (P3C1_DESIRED, P3C1_LAST_GOOD):\n        drift, plan = api_take_drift',
     '    for address in (P3C1_DESIRED, P3C1_LAST_GOOD, API_PENDING):\n        drift, plan = api_take_drift'),
    ('released: the value before not read', 'for side in ("before", "after")]\n        check(all(isinstance(value, str) and API_SHA', 'for side in ("after", "after")]\n        check(all(isinstance(value, str) and API_SHA'),
    ('released: a value that only starts as a SHA', 'isinstance(value, str) and API_SHA.fullmatch(value) for value in values)', 'isinstance(value, str) and API_SHA.match(value) for value in values)'),
    ('released: the drift of a parameter not judged', '        api_parameter_drift(drift, prior_managed[address].get("values", {}), *values, "RELEASED " + address)\n', ''),
    ('released: the refreshed parameter not compared', 'api_parameter_drift(drift, prior_managed[address].get("values", {}), *values, "RELEASED " + address)',
     'api_parameter_drift(drift, drift["change"]["after"], *values, "RELEASED " + address)'),
    ("role copies: cognito does not read them", 'rules, copies = role_policy_copies(rest, prior_managed)\n    drift_check(rest, rules)\n    desired =', 'rules, copies = {}, {}\n    drift_check(rest, rules)\n    desired ='),
    ("role copies: read without a moved role", '    if not roles:\n        return {}, {}\n', ''),
    ("role copies: any policy name", 'check({address: values.get("name") for address, values in separate.items()} == reviewed[role],', 'check(set(separate) == set(reviewed[role]),'),
    ("role copies: the policies of the release roles not listed", 'reviewed = {**PAYJP_ROLES, **RELEASE_ROLES}', 'reviewed = PAYJP_ROLES'),
    ("role copies: a release role compared with nothing", '[{RELEASE_ROLE_CREATED[role]: None}]} for role in released}', '[{address: None} for address in RELEASE_ROLES[role]]} for role in released}'),
    ("role copies: a policy the plan changes", 'check(change.get("actions") == ["no-op"] and change.get("before") == change.get("after") == values and not change.get("after_unknown"),\n                  "ROLECOPY',
     'check(change.get("before") == change.get("after") == values and not change.get("after_unknown"),\n                  "ROLECOPY'),
    ("role copies: a policy planned with another document", 'check(change.get("actions") == ["no-op"] and change.get("before") == change.get("after") == values and not change.get("after_unknown"),\n                  "ROLECOPY',
     'check(change.get("actions") == ["no-op"] and not change.get("after_unknown"),\n                  "ROLECOPY'),
    ("role copies: a policy planned unknown", 'check(change.get("actions") == ["no-op"] and change.get("before") == change.get("after") == values and not change.get("after_unknown"),\n                  "ROLECOPY',
     'check(change.get("actions") == ["no-op"] and change.get("before") == change.get("after") == values,\n                  "ROLECOPY'),
    ("role copies: a state of no stage read as off", '    raise Rejected("PJ prior state")\n', '    return "off"\n'),
    ("role copies: a step from any stage", '\n             if abs(PAYJP_STAGES.index(previous) - PAYJP_STAGES.index(stage)) == 1]', ']'),
    ("role copies: the policies of the other role", ' for address, document in step.items() if address in PAYJP_ROLES[role]}', ' for address, document in step.items()}'),
    ("role copies: the secrets at stage off too", '([] if stage == "off" else list(arns.values()))', 'list(arns.values())'),
    ("role copies: a template with a provider read as off", 'if not present and provider is None:', 'if not present:'),
    ("role copies: any provider read as on", 'if present == set(PAYJP_PARAMETERS) and provider in (None, "payjp"):', 'if present == set(PAYJP_PARAMETERS):'),
    ("role copies: one secret read as both", 'if present == set(PAYJP_PARAMETERS) and provider in (None, "payjp"):', 'if present and provider in (None, "payjp"):'),
    ("role copies: the provider of any container", ' if container.get("name") == "api"\n                 for item', '\n                 for item'),
    ("role copies: every statement of a policy", 'if statement.get("Sid") == sid else statement for statement', 'if True else statement for statement'),
    ("role policies: more than the copy may move", 'check(changed == {"inline_policy"} and bool(separate) and', 'check(bool(separate) and'),
    ("role policies: a role without policies", '{"inline_policy"} and bool(separate) and', '{"inline_policy"} and'),
    ("role policies: the policies as the plan sees them", 'get("before") == values for name, values in separate.items()', 'get("before") is not None for name, values in separate.items()'),
    ("role policies: the policies of every role", ' and item.get("values", {}).get("role") == after.get("name")}', '}'),
    ("role policies: an attachment as a policy", 'name.startswith("aws_iam_role_policy.")', 'name.startswith("aws_iam_role_policy")'),
    ("role policies: an apply that changed nothing", 'check(any(bool(last) and set(last)', 'check(any(set(last)'),
    ("role policies: any apply's policies", 'old == {name: document for name, document in {**stored, **{separate[name]["name"]: document for name, document in last.items()}}.items()\n                              if document is not None}',
     'all(old.get(separate[name]["name"]) == document for name, document in last.items())'),
    ("role policies: any document of the changed ones", '{separate[name]["name"]: document for name, document in last.items()}', '{separate[name]["name"]: old.get(separate[name]["name"]) for name in last}'),
    ("role policies: a policy the apply created kept as none", '\n                              if document is not None}\n', '}\n'),
    ("role policies: only the first apply", 'for last in rule["previous_inline_policies"])', 'for last in rule["previous_inline_policies"][:1])'),
    ("role policies: documents compared as text", '{item["name"]: strict_json(item["policy"]) for item in policies}', '{item["name"]: item["policy"] for item in policies}'),
    ("role policies: more keys in an entry", 'set(item) == {"name", "policy"} and\n                                             all(', '{"name", "policy"} <= set(item) and\n                                             all('),
    ("database: the patch rule not read", '**ADDRESSES["DATABASE_DRIFT_RULES"], ', ''),
    ("database: a version required to move", 'check(field not in changed or patch_raised(', 'check(patch_raised('),
    ("database: a lower patch", 'int(patches[0][1]) < int(patches[1][1])', 'int(patches[0][1]) != int(patches[1][1])'),
    ("database: patches compared as text", 'int(patches[0][1]) < int(patches[1][1])', 'patches[0][1] < patches[1][1]'),
    ("database: from any version", 'return all(patches) and int(patches[0][1])', 'return bool(patches[1]) and int((patches[0] or [0, 0])[1])'),
    ("database: to any version", 'return all(patches) and int(patches[0][1]) < int(patches[1][1])', 'return bool(patches[0]) and int(patches[0][1]) < int((patches[1] or [0, 10**9])[1])'),
    ("database: any family", 're.fullmatch(re.escape(family) + r"', 're.fullmatch(r"[0-9]+\\.[0-9]+'),
    ("database: the family's dot as any character", 're.escape(family)', 'family'),
    ("database: text after the patch", 're.fullmatch(re.escape(family)', 're.match(re.escape(family)'),
    ("database: a patch with a leading zero", '(0|[1-9][0-9]*)", version)', '([0-9]+)", version)'),
    ("posture: the modes judge the plan as shown", 'plan = runtime_posture(api_posture_view(released_service(shown), mode, posture), posture)', 'plan = shown'),
    ("posture: the result without the posture", '        result.update(runtime_posture=posture)\n', '        pass\n'),
    ("posture: day and rest swapped", 'RUNTIME_POSTURES = {"day": (0, 1), "rest": (1, 0)}', 'RUNTIME_POSTURES = {"day": (1, 0), "rest": (0, 1)}'),
    ("posture: either direction", '(before.get(field), after.get(field)) == RUNTIME_POSTURES[posture]', '(before.get(field), after.get(field)) in RUNTIME_POSTURES.values()'),
    ("posture: any value toward the posture", '(before.get(field), after.get(field)) == RUNTIME_POSTURES[posture]', 'after.get(field) == RUNTIME_POSTURES[posture][1]'),
    ("posture: other fields with it", 'check(changed == {field} and (before.get(field)', 'check(field in changed and (before.get(field)'),
    ("posture: the other address's field", 'for address, field in RUNTIME_OWNED.items():', 'for address, field in zip(RUNTIME_OWNED, ("desired_capacity", "desired_capacity")):'),
    ("posture: two entries of an address", '        check(len(entries) <= 1, "POSTURE drift duplicate")\n', ''),
    ("posture: the planned change not bound", ' and\n                  planned.get("actions") == ["no-op"] and planned.get("before") == planned.get("after") == after, "POSTURE drift refreshed no-op binding")',
     ', "POSTURE drift refreshed no-op binding")'),
    ("posture: the refreshed state not bound", 'isinstance(after, dict) and prior.get(address, {}).get("values") == after and\n', 'isinstance(after, dict) and\n'),
    ("posture: the CLI takes any posture", ' or posture not in (None, *RUNTIME_POSTURES):', ':'),
    ("posture: verify takes a posture", 'argv[1] != "verify" and argv[2] == "--runtime-posture"', 'argv[2] == "--runtime-posture"'),
    ("p3c2: the mode has no entry", 'elif mode == "p3c2":', 'elif mode == "never":'),
    ("p3c2: od_standby judged as an unchanged machine", 'grants, "P3C2", updating={P3C2_STANDBY})', 'grants, "P3C2")'),
    ("p3c2: the drift check skipped", '    drift_check(undrifted)\n', ''),
    ("p3c2: the mode accepts the mirrors", 'drift_check(undrifted)', 'drift_check(undrifted, P3A7_DRIFT_RULES)'),
    ("p3c2: the desired drift not taken out", 'undrifted = p3c1_desired(plan, prior_managed, read_back)', 'undrifted = plan'),
    ("p3c2: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "P3C2")\n', ''),
    ("p3c2: the tail not checked", '    cutover_tail(plan, managed, "P3C2")\n', ''),
    ("p3c2: the new content not read", '    p3c2_reviewed(new_states)\n', ''),
    ("p3c2: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "P3C2 existing changed "', 'check(change.get("before") == change.get("after"), "P3C2 existing changed "'),
    ("p3c2: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C2 existing',
     'check(not managed[address].get("previous_address") and not change.get("importing"), "P3C2 existing'),
    ("p3c2: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "P3C2 existing', 'and not change.get("importing"), "P3C2 existing'),
    ("p3c2: an existing resource imported", ' and not change.get("importing"), "P3C2 existing unknown/moved"', ', "P3C2 existing unknown/moved"'),
    ("p3c2: the previous keeps the new catch", '    states[P3C2_RECORD]["Catch"] = states[P3C2_RECORD]["Catch"][1:]\n', ''),
    ("p3c2: the release compared on its own", 'states[P3C2_RELEASE], states.get("Release")', 'states[P3C2_RELEASE], states[P3C2_RELEASE]'),
    ("p3c5: the mode has no entry", 'elif mode == "p3c5":', 'elif mode == "never":'),
    ("p3c5: origin_guard judged as an unchanged machine", 'grants, "P3C5", updating={P3C5_GUARD})', 'grants, "P3C5")'),
    ("p3c5: more than origin_guard changes", 'check(changed == {P3C5_GUARD}, "P3C5 exact updates")', 'check(P3C5_GUARD in changed, "P3C5 exact updates")'),
    ("p3c5: a prior resource left out", 'check(set(managed) == set(prior_managed), "P3C5 all prior resources represented")', 'check(set(managed) <= set(prior_managed), "P3C5 all prior resources represented")'),
    ("p3c5: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "P3C5 existing changed "', 'check(change.get("before") == change.get("after"), "P3C5 existing changed "'),
    ("p3c5: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C5 existing', 'check(not managed[address].get("previous_address") and not change.get("importing"), "P3C5 existing'),
    ("p3c5: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "P3C5 existing', 'and not change.get("importing"), "P3C5 existing'),
    ("p3c5: an existing resource imported", ' and not change.get("importing"), "P3C5 existing unknown/moved"', ', "P3C5 existing unknown/moved"'),
    ("p3c5: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "P3C5")\n', ''),
    ("p3c5: fields beside the definition", 'check(p3a2_changed_keys(before, after) == {"definition"}, "P3C5 machine changed fields")', 'check("definition" in p3a2_changed_keys(before, after), "P3C5 machine changed fields")'),
    ("p3c5: the source not compared", 'check(new == strict_json(rendered["resources"][P3C5_GUARD]["definition"]), "P3C5 machine reviewed definition")', 'check(True, "P3C5 machine reviewed definition")'),
    ("p3c5: states removed allowed", 'check(set(new_states) - set(old_states) == P3C5_ADDED and set(old_states) <= set(new_states), "P3C5 added states")', 'check(set(new_states) - set(old_states) == P3C5_ADDED, "P3C5 added states")'),
    ("p3c5: other states added", 'check(set(new_states) - set(old_states) == P3C5_ADDED and set(old_states)', 'check(set(new_states) - set(old_states) >= P3C5_ADDED and set(old_states)'),
    ("p3c5: other states changed", 'if old_states[name] != new_states[name]} == P3C5_CHANGED, "P3C5 changed states")', 'if old_states[name] != new_states[name]} <= P3C5_CHANGED, "P3C5 changed states")'),
    ("p3c5: the new content not read", '    p3c5_reviewed(new_states)\n', ''),
    ("p3c5: the previous not compared", 'check(p3c5_previous(new) == old, "P3C5 definition changes beyond the reviewed states")', 'check(True, "P3C5 definition changes beyond the reviewed states")'),
    ("p3c5: the tail not checked", '    cutover_tail(plan, managed, "P3C5")\n', ''),
    ("p3c5: the desired drift not taken out", '    cutover_tail(plan, managed, "P3C5")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n', '    cutover_tail(plan, managed, "P3C5")\n    settled = plan\n'),
    ("p3c5: the drift check skipped", '    cutover_tail(plan, managed, "P3C5")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)\n',
     '    cutover_tail(plan, managed, "P3C5")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n'),
    ("p3c5: the mode accepts the mirrors", '    cutover_tail(plan, managed, "P3C5")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)',
     '    cutover_tail(plan, managed, "P3C5")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled, P3A7_DRIFT_RULES)'),
    ("p3c5: the skip choice may skip by default", 'and choice["Type"] == "Choice" and choice["Default"] == "WaitStable" and choice["Choices"][0].get("Next") == "SkipStable", "P3C5 skip choice")', 'and choice["Type"] == "Choice" and choice["Choices"][0].get("Next") == "SkipStable", "P3C5 skip choice")'),
    ("p3c5: the skip choice may lead anywhere", 'and choice["Default"] == "WaitStable" and choice["Choices"][0].get("Next") == "SkipStable", "P3C5 skip choice")', 'and choice["Default"] == "WaitStable", "P3C5 skip choice")'),
    ("p3c5: the skip choice may have more branches", 'check(isinstance(choice.get("Choices"), list) and len(choice["Choices"]) == 1 and set(choice)', 'check(isinstance(choice.get("Choices"), list) and set(choice)'),
    ("p3c5: the skip condition clauses not read", ' and all(condition.count(clause) == 1 for clause in P3C5_SKIP_CLAUSES) and " or "', ' and " or "'),
    ("p3c5: the skip condition may widen", ' and " or " not in condition, "P3C5 skip condition")', ', "P3C5 skip condition")'),
    ("p3c5: the skip condition may start elsewhere", 'condition.startswith(P3C5_SKIP_CLAUSES[0]) and condition.endswith(P3C5_SKIP_CLAUSES[-1])', 'condition.endswith(P3C5_SKIP_CLAUSES[-1])'),
    ("p3c5: the recent signal not required", '                     "; $signalAt>0 and $signalAt<=$millis() and $millis()-$signalAt<600000) and ",\n', ''),
    ("p3c5: the API stop not required", '                     " and $service.DesiredCount=0 and $service.RunningCount=0 and $service.PendingCount=0 and ",\n', ''),
    ("p3c5: the Spot holder not required", '                     " and $instances[InstanceId=$holder][0].InstanceLifecycle=\'spot\' and ",\n', ''),
    ("p3c5: the confirm not compared", '"Default": "StableSkipRevoked"}, "P3C5 confirm")', '"Default": "StableSkipRevoked"} or True, "P3C5 confirm")'),
    ("p3c5: the marks not compared", 'and states["StableSkipRevoked"] == p3c5_mark("revoked", "WaitStable"), "P3C5 marks")', ', "P3C5 marks")'),
    ("p3c5: the edges not compared", 'and states["Init"]["Assign"].get("stableSkip") == "", "P3C5 edges")', ', "P3C5 edges")'),
    ("p3c5: the retry clause not read", 'check(states["ClassifyAssociateError"]["Choices"][0]["Condition"].count(P3C5_HOLDER_AFTER) == 1, "P3C5 associate retry")', 'check(True, "P3C5 associate retry")'),
    ("p3c5: the previous keeps the retry clause", '    choice["Condition"] = choice["Condition"].replace(P3C5_HOLDER_AFTER, P3C5_HOLDER_BEFORE)\n', ''),
    ("p3c5: the previous keeps the dispatch edge", '    states["Dispatch"]["Default"] = "WaitStable"\n    states["ReadHolderRecord"]', '    states["ReadHolderRecord"]'),
    ("p3c5: the previous keeps the variable", '    del states["Init"]["Assign"]["stableSkip"]\n', ''),
    ("p3c6: the mode has no entry", 'elif mode == "p3c6":', 'elif mode == "never":'),
    ("p3c6: no read-back taken", '"spot-bundle", "p3c6", "p3c7", "p3c9", "p3c8", "spot-alerts", "release-workflow", "cognito")', '"spot-bundle", "p3c7", "p3c9", "p3c8", "spot-alerts", "release-workflow", "cognito")'),
    ("p3c6: od_standby judged as an unchanged machine", 'grants, "P3C6", updating={P3C6_STANDBY})', 'grants, "P3C6")'),
    ("p3c6: more than od_standby changes", 'check(changed == {P3C6_STANDBY}, "P3C6 exact updates")', 'check(P3C6_STANDBY in changed, "P3C6 exact updates")'),
    ("p3c6: a prior resource left out", 'check(set(managed) == set(prior_managed), "P3C6 all prior resources represented")', 'check(set(managed) <= set(prior_managed), "P3C6 all prior resources represented")'),
    ("p3c6: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "P3C6 existing changed "', 'check(change.get("before") == change.get("after"), "P3C6 existing changed "'),
    ("p3c6: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C6 existing', 'check(not managed[address].get("previous_address") and not change.get("importing"), "P3C6 existing'),
    ("p3c6: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "P3C6 existing', 'and not change.get("importing"), "P3C6 existing'),
    ("p3c6: an existing resource imported", ' and not change.get("importing"), "P3C6 existing unknown/moved"', ', "P3C6 existing unknown/moved"'),
    ("p3c6: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "P3C6")\n', ''),
    ("p3c6: the state the bundle left not read", '    bundle = p3c6_bundle_state(prior_managed)\n', '    bundle = prior_managed[BUNDLE_OBJECT]["values"]\n'),
    ("p3c6: fields beside the definition", 'check(p3a2_changed_keys(before, after) == {"definition"}, "P3C6 machine changed fields")', 'check("definition" in p3a2_changed_keys(before, after), "P3C6 machine changed fields")'),
    ("p3c6: the source not compared", 'check(new == strict_json(rendered["resources"][P3C6_STANDBY]["definition"]), "P3C6 machine reviewed definition")', 'check(True, "P3C6 machine reviewed definition")'),
    ("p3c6: states removed allowed", 'check(set(new_states) - set(old_states) == P3C6_ADDED and set(old_states) <= set(new_states), "P3C6 added states")', 'check(set(new_states) - set(old_states) == P3C6_ADDED, "P3C6 added states")'),
    ("p3c6: other states added", 'check(set(new_states) - set(old_states) == P3C6_ADDED and set(old_states)', 'check(set(new_states) - set(old_states) >= P3C6_ADDED and set(old_states)'),
    ("p3c6: other states changed", 'if old_states[name] != new_states[name]} == P3C6_CHANGED, "P3C6 changed states")', 'if old_states[name] != new_states[name]} <= P3C6_CHANGED, "P3C6 changed states")'),
    ("p3c6: the new content not read", '    p3c6_reviewed(new_states)\n', ''),
    ("p3c6: the previous not compared", 'check(p3c6_previous(new) == old, "P3C6 definition changes beyond the reviewed states")', 'check(True, "P3C6 definition changes beyond the reviewed states")'),
    ("p3c6: the tail not checked", '    cutover_tail(plan, managed, "P3C6")\n', ''),
    ("p3c6: the desired drift not taken out", '    cutover_tail(plan, managed, "P3C6")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n', '    cutover_tail(plan, managed, "P3C6")\n    settled = plan\n'),
    ("p3c6: the drift check skipped", '    cutover_tail(plan, managed, "P3C6")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)\n',
     '    cutover_tail(plan, managed, "P3C6")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n'),
    ("p3c6: the mode accepts the mirrors", '    cutover_tail(plan, managed, "P3C6")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)',
     '    cutover_tail(plan, managed, "P3C6")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled, P3A7_DRIFT_RULES)'),
    ("p3c6: the gate event read anywhere", 'condition.count(P3C6_GATE_EVENT) == 1 and condition.endswith(") %}")', 'condition.count(P3C6_GATE_EVENT) >= 1 and condition.endswith(") %}")'),
    ("p3c6: the gate event may not end the condition", ' and condition.endswith(") %}"), "P3C6 prepare gate event")', ', "P3C6 prepare gate event")'),
    ("p3c6: the branch on any condition", 'check(branches == [{"Condition": P3C6_BRANCH + p3c6_loss_event(states) + ") %}", "Next": "RecordHolderLoss"}], "P3C6 branch")', 'check(len(branches) == 1, "P3C6 branch")'),
    ("p3c6: the record may assign", 'check(set(record) == set(failover) - {"Assign"} and record["Next"] == "FailoverMode"', 'check(record["Next"] == "FailoverMode"'),
    ("p3c6: the record may lead elsewhere", ' and record["Next"] == "FailoverMode"\n', '\n'),
    ("p3c6: the record retry and catch not compared", 'for key in ("Type", "Comment", "Resource", "Retry", "Catch", "TimeoutSeconds")', 'for key in ("Type", "Comment", "Resource", "TimeoutSeconds")'),
    ("p3c6: the record may take other arguments", 'check(set(record["Arguments"]) == {"TransactItems"} and isinstance(items, list)', 'check(isinstance(items, list)'),
    ("p3c6: the record may have more items", ' and len(items) == len(fence) + 1 == 4, "P3C6 record items")', ' and len(items) >= len(fence) + 1, "P3C6 record items")'),
    ("p3c6: the maintenance check not compared", 'check(items[0] == fence[0] and items[1]', 'check(items[1]'),
    ("p3c6: the mode check not compared", ' and items[1] == p3c6_mode(fence[1]["Update"]) and ', ' and '),
    ("p3c6: the lease not compared", ' and items[2] == p3c6_lease(fence[2]), "P3C6 record fence")', ', "P3C6 record fence")'),
    ("p3c6: the mode check keeps the new state", 'if key not in (":newState", ":updated")}', 'if key != ":updated"}'),
    ("p3c6: the lease keeps FailoverMode's label", '    lease["Update"]["ExpressionAttributeValues"][":label"] = {"S": "RecordHolderLoss"}\n', ''),
    ("p3c6: the record may overwrite", '"UpdateExpression": "SET #signal = if_not_exists(#signal, :now)"', '"UpdateExpression": "SET #signal = :now"'),
    ("p3c6: one notice field for both events", 'P3C6_SIGNAL = "{% $event.source=\'aws.ec2\' ? \'interruptionAt\' : \'terminatingAt\' %}"', 'P3C6_SIGNAL = "interruptionAt"'),
    ("p3c6: the previous keeps the record", '    del states["RecordHolderLoss"]\n    states["PathChoice"]', '    states["PathChoice"]'),
    ("p3c6: the previous keeps the branch", '    states["PathChoice"]["Choices"] = [choice for choice in states["PathChoice"]["Choices"] if choice.get("Next") != "RecordHolderLoss"]\n', ''),
    ("p3c6: any production template version", 'check(template.get("latest_version") == P3C6_TEMPLATE_VERSION and ', 'check('),
    ("p3c6: the group's template version not read", ' and spotmix_leaf(prior_managed[BUNDLE_GROUP].get("values", {}), SPOTMIX_SPEC + "version") == str(P3C6_TEMPLATE_VERSION), "P3C6 bundle template version")', ', "P3C6 bundle template version")'),
    ("p3c6: the production loader not read", '    bundle_loader(template["user_data"], bundle)\n    if bundle', '    if bundle'),
    ("p3c6: the measurement stack not read", '    if bundle_measurement_switch():\n        measure', '    if False:\n        measure'),
    ("p3c6: any measurement template version", 'check(measure.get("latest_version") == P3C6_MEASURE_VERSION and ', 'check('),
    ("p3c6: the measurement group not read", '\n              and prior_managed[BUNDLE_MEASURE_GROUP].get("values", {}).get("launch_template")\n              == [{"id": measure.get("id"), "name": BUNDLE_MEASURE_NAME, "version": str(P3C6_MEASURE_VERSION)}]', ''),
    ("p3c6: the measurement loader not read", '        bundle_loader(measure["user_data"], bundle)\n', ''),
    ("p3c7: the mode has no entry", 'elif mode == "p3c7":', 'elif mode == "never":'),
    ("p3c7: no read-back taken", '"p3c6", "p3c7", "p3c9", "p3c8", "spot-alerts", "release-workflow", "cognito")', '"p3c6", "p3c9", "p3c8", "spot-alerts", "release-workflow", "cognito")'),
    ("p3c7: origin_guard judged as an unchanged machine", 'grants, "P3C7", updating={P3C7_GUARD})', 'grants, "P3C7")'),
    ("p3c7: more than origin_guard changes", 'check(changed == {P3C7_GUARD}, "P3C7 exact updates")', 'check(P3C7_GUARD in changed, "P3C7 exact updates")'),
    ("p3c7: a prior resource left out", 'check(set(managed) == set(prior_managed), "P3C7 all prior resources represented")', 'check(set(managed) <= set(prior_managed), "P3C7 all prior resources represented")'),
    ("p3c7: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "P3C7 existing changed "', 'check(change.get("before") == change.get("after"), "P3C7 existing changed "'),
    ("p3c7: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C7 existing', 'check(not managed[address].get("previous_address") and not change.get("importing"), "P3C7 existing'),
    ("p3c7: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "P3C7 existing', 'and not change.get("importing"), "P3C7 existing'),
    ("p3c7: an existing resource imported", ' and not change.get("importing"), "P3C7 existing unknown/moved"', ', "P3C7 existing unknown/moved"'),
    ("p3c7: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "P3C7")\n', ''),
    ("p3c7: fields beside the definition", 'check(p3a2_changed_keys(before, after) == {"definition"}, "P3C7 machine changed fields")', 'check("definition" in p3a2_changed_keys(before, after), "P3C7 machine changed fields")'),
    ("p3c7: the source not compared", 'check(new == strict_json(rendered["resources"][P3C7_GUARD]["definition"]), "P3C7 machine reviewed definition")', 'check(True, "P3C7 machine reviewed definition")'),
    ("p3c7: states added allowed", 'set(new_states) - set(old_states) == P3C7_ADDED, "P3C7 added states")', 'set(new_states) - set(old_states) >= P3C7_ADDED, "P3C7 added states")'),
    ("p3c7: states removed allowed", 'check(set(old_states) <= set(new_states) and set(new_states)', 'check(set(new_states)'),
    ("p3c7: the new states not required", 'set(new_states) - set(old_states) == P3C7_ADDED, "P3C7 added states")', 'set(new_states) - set(old_states) <= P3C7_ADDED, "P3C7 added states")'),
    ("p3c7: other states changed", 'if old_states[name] != new_states[name]} == P3C7_CHANGED, "P3C7 changed states")', 'if old_states[name] != new_states[name]} <= P3C7_CHANGED, "P3C7 changed states")'),
    ("p3c7: the new content not read", '    p3c7_reviewed(new_states)\n', ''),
    ("p3c7: the previous not compared", 'check(p3c7_previous(new) == old, "P3C7 definition changes beyond the reviewed states")', 'check(True, "P3C7 definition changes beyond the reviewed states")'),
    ("p3c7: the tail not checked", '    cutover_tail(plan, managed, "P3C7")\n', ''),
    ("p3c7: the desired drift not taken out", '    cutover_tail(plan, managed, "P3C7")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n', '    cutover_tail(plan, managed, "P3C7")\n    settled = plan\n'),
    ("p3c7: the drift check skipped", '    cutover_tail(plan, managed, "P3C7")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)\n',
     '    cutover_tail(plan, managed, "P3C7")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n'),
    ("p3c7: the mode accepts the mirrors", '    cutover_tail(plan, managed, "P3C7")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)',
     '    cutover_tail(plan, managed, "P3C7")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled, P3A7_DRIFT_RULES)'),
    ("p3c7: the branch picked by any state", 'if isinstance(choice, dict) and choice.get("Next") == target]', 'if isinstance(choice, dict)]'),
    ("p3c7: more than one branch to the failover", 'check(len(leaving) == 1 and isinstance(leaving[0].get("Condition"), str)', 'check(len(leaving) >= 1 and isinstance(leaving[0].get("Condition"), str)'),
    ("p3c7: the count anywhere in the failover branch", ' and leaving[0]["Condition"].count(P3C7_LEAVING[1]) == 1', ''),
    ("p3c7: the count read twice in the failover branch", '\n          and leaving[0]["Condition"].count(P3C7_HEALTH) == 1, "P3C7 owns failover")', ', "P3C7 owns failover")'),
    ("p3c7: more than one recovered branch", 'check(len(recovered) == 1 and isinstance(recovered[0].get("Condition"), str)', 'check(len(recovered) >= 1 and isinstance(recovered[0].get("Condition"), str)'),
    ("p3c7: the negated count anywhere in the recovered branch", ' and recovered[0]["Condition"].endswith(P3C7_RECOVERED)', ' and P3C7_HEALTH in recovered[0]["Condition"]'),
    ("p3c7: the count read twice in the recovered branch", '\n          and recovered[0]["Condition"].count(P3C7_HEALTH) == 1, "P3C7 recovered")', ', "P3C7 recovered")'),
    ("p3c7: the previous keeps the failover clause", '    leaving["Condition"] = leaving["Condition"].replace(P3C7_LEAVING[1], P3C7_LEAVING[0])\n', ''),
    ("p3c7: the previous keeps the recovered clause", '    recovered["Condition"] = recovered["Condition"].replace(P3C7_RECOVERED, " %}")\n', ''),
    ("p3c7: the edge to the intent choice not compared", 'check(states["ReadHolderReady"].get("Next") == "StableIntentChoice" and states["StableIntentChoice"] == P3C7_STABLE_INTENT, "P3C7 stable intent")', 'check(states["StableIntentChoice"] == P3C7_STABLE_INTENT, "P3C7 stable intent")'),
    ("p3c7: the intent choice not compared", 'check(states["ReadHolderReady"].get("Next") == "StableIntentChoice" and states["StableIntentChoice"] == P3C7_STABLE_INTENT, "P3C7 stable intent")', 'check(states["ReadHolderReady"].get("Next") == "StableIntentChoice", "P3C7 stable intent")'),
    ("p3c7: the stable reads not compared", 'check(all(reads), "P3C7 stable reads")', 'check(True, "P3C7 stable reads")'),
    ("p3c7: the stable read key kept", '        expected["Arguments"] = {**expected.get("Arguments", {}), "Key": {"pk": {"S": key}}}\n', '        expected["Arguments"] = {**expected.get("Arguments", {}), "Key": states[name].get("Arguments", {}).get("Key")}\n'),
    ("p3c7: the stable choice on the snapshot", '    for old, new in P3C7_STABLE:\n        fresh = fresh.replace(old, new)\n', ''),
    ("p3c7: the stable choice not compared", '    check(states["StablePrepareChoice"] == {"Type": "Choice"', '    check(True or states["StablePrepareChoice"] == {"Type": "Choice"'),
    ("p3c7: the stable release not compared", 'check(states["StablePrepareOwns"] == P3C7_STABLE_OWNS, "P3C7 stable released")', 'check(states["StablePrepareOwns"].get("Next") == "Release", "P3C7 stable released")'),
    ("p3c7: the previous keeps the stable states", '    for name in P3C7_ADDED:\n        del states[name]\n', ''),
    ("p3c7: the previous keeps the edge", '    states["ReadHolderReady"]["Next"] = "ReadHolderRecord"\n', ''),
    ("p3c7: the previous keeps the comment", '    states["PrepareOwnsFailover"]["Comment"] = states["PrepareOwnsFailover"]["Comment"].replace(P3C7_COMMENT[1], P3C7_COMMENT[0])\n', ''),
    ("p3c7: a lower count accepted", 'P3C7_HEALTH = "($exists($holderRecord.healthFailures.N) and $number($holderRecord.healthFailures.N)>=2)"',
     'P3C7_HEALTH = "($exists($holderRecord.healthFailures.N) and $number($holderRecord.healthFailures.N)>=1)"'),
    ("p3c9: the mode has no entry", 'elif mode == "p3c9":', 'elif mode == "never":'),
    ("p3c9: no read-back taken", '"p3c7", "p3c9", "p3c8", "spot-alerts", "release-workflow", "cognito")', '"p3c7", "p3c8", "spot-alerts", "release-workflow", "cognito")'),
    ("p3c9: od_standby judged as an unchanged machine", 'grants, "P3C9", updating={P3C9_STANDBY})', 'grants, "P3C9")'),
    ("p3c9: more than od_standby changes", 'check(changed == {P3C9_STANDBY}, "P3C9 exact updates")', 'check(P3C9_STANDBY in changed, "P3C9 exact updates")'),
    ("p3c9: a prior resource left out", 'check(set(managed) == set(prior_managed), "P3C9 all prior resources represented")', 'check(set(managed) <= set(prior_managed), "P3C9 all prior resources represented")'),
    ("p3c9: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "P3C9 existing changed "', 'check(change.get("before") == change.get("after"), "P3C9 existing changed "'),
    ("p3c9: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C9 existing', 'check(not managed[address].get("previous_address") and not change.get("importing"), "P3C9 existing'),
    ("p3c9: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "P3C9 existing', 'and not change.get("importing"), "P3C9 existing'),
    ("p3c9: an existing resource imported", ' and not change.get("importing"), "P3C9 existing unknown/moved"', ', "P3C9 existing unknown/moved"'),
    ("p3c9: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "P3C9")\n', ''),
    ("p3c9: fields beside the definition", 'check(p3a2_changed_keys(before, after) == {"definition"}, "P3C9 machine changed fields")', 'check("definition" in p3a2_changed_keys(before, after), "P3C9 machine changed fields")'),
    ("p3c9: the source not compared", 'check(new == strict_json(rendered["resources"][P3C9_STANDBY]["definition"]), "P3C9 machine reviewed definition")', 'check(True, "P3C9 machine reviewed definition")'),
    ("p3c9: states added allowed", 'set(new_states) - set(old_states) == P3C9_ADDED and', 'set(new_states) - set(old_states) >= P3C9_ADDED and'),
    ("p3c9: the new states not required", 'set(new_states) - set(old_states) == P3C9_ADDED and', 'set(new_states) - set(old_states) <= P3C9_ADDED and'),
    ("p3c9: states removed allowed", '== P3C9_ADDED and set(old_states) <= set(new_states), "P3C9 added states")', '== P3C9_ADDED, "P3C9 added states")'),
    ("p3c9: other states changed", 'if old_states[name] != new_states[name]} == P3C9_CHANGED, "P3C9 changed states")', 'if old_states[name] != new_states[name]} <= P3C9_CHANGED, "P3C9 changed states")'),
    ("p3c9: the new content not read", '    p3c9_reviewed(new_states)\n', ''),
    ("p3c9: the previous not compared", 'check(p3c9_previous(new) == old, "P3C9 definition changes beyond the reviewed states")', 'check(True, "P3C9 definition changes beyond the reviewed states")'),
    ("p3c9: the tail not checked", '    cutover_tail(plan, managed, "P3C9")\n', ''),
    ("p3c9: the desired drift not taken out", '    cutover_tail(plan, managed, "P3C9")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n', '    cutover_tail(plan, managed, "P3C9")\n    settled = plan\n'),
    ("p3c9: the drift check skipped", '    cutover_tail(plan, managed, "P3C9")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)\n',
     '    cutover_tail(plan, managed, "P3C9")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n'),
    ("p3c9: the fence on any mode", 'check("#state IN (:s0)" in fence.get("ConditionExpression", "") and fence.get("ExpressionAttributeValues", {}).get(":s0") == {"S": "spot-active"}\n          and all(', 'check(all('),
    ("p3c9: one fence compared", 'P3C9_FENCED = ("FenceRefreshSpotSmoke", "RefreshSpotAttest")', 'P3C9_FENCED = ("FenceRefreshSpotSmoke",)'),
    ("p3c9: the fences not compared", ' == {"S": "spot-active"}\n          and all(p3c9_mode(states, name) == fence for name in P3C9_FENCED), "P3C9 refresh fence")', ' == {"S": "spot-active"}, "P3C9 refresh fence")'),
    ("p3c9: the fence catch not compared", 'check(states["FenceRefreshSpotSmoke"].get("Catch") == caught, "P3C9 refresh fence catch")', 'check(True, "P3C9 refresh fence catch")'),
    ("p3c9: the classifier not compared", 'check(states["ClassifyRefreshFence"] == {"Type": "Choice"', 'check(True or states["ClassifyRefreshFence"] == {"Type": "Choice"'),
    ("p3c9: the classifier takes four items", '    classified = P3C2_CLASSIFIED.replace("[None, ConditionalCheckFailed, None, None\\\\]", "[None, ConditionalCheckFailed, None\\\\]")\n', '    classified = P3C2_CLASSIFIED\n'),
    ("p3c9: the prepare input not compared", 'check(states["ActionChoice"] == P3C9_ACTION, "P3C9 prepare input")', 'check(True, "P3C9 prepare input")'),
    ("p3c9: another default of the input", '"Next": "PrepareGate"}], "Default": "BadInput"}', '"Next": "PrepareGate"}], "Default": "Failed"}'),
    ("p3c9: the planned branch not compared", 'check(len(host) == 1 and p3c9_planned(states) == [{**P3C9_PLANNED, "Condition": P3C9_PLANNED["Condition"].replace("<host>", host[0])}], "P3C9 planned branch")', 'check(len(host) == 1, "P3C9 planned branch")'),
    ("p3c9: the planned read not compared", 'check(states["ReadPlannedHolder"] == read and states["PlannedHolderChoice"] == P3C9_HOLDER, "P3C9 planned holder")', 'check(states["PlannedHolderChoice"] == P3C9_HOLDER, "P3C9 planned holder")'),
    ("p3c9: the planned choice not compared", 'check(states["ReadPlannedHolder"] == read and states["PlannedHolderChoice"] == P3C9_HOLDER, "P3C9 planned holder")', 'check(states["ReadPlannedHolder"] == read, "P3C9 planned holder")'),
    ("p3c9: the planned failover not compared", 'check(states["PlannedFailoverMode"] == failover, "P3C9 planned failover")', 'check(True, "P3C9 planned failover")'),
    ("p3c9: the proof on this millisecond", '"instanceId = :expected AND validUntil < :now"', '"instanceId = :expected AND validUntil <= :now"'),
    ("p3c9: the previous keeps the fences", '        fence.clear()\n        fence.update(json.loads(json.dumps(every)))\n', ''),
    ("p3c9: the previous keeps the fence catch", '    states["FenceRefreshSpotSmoke"]["Catch"] = states["FenceRefreshSpotSmoke"]["Catch"][1:]\n', ''),
    ("p3c9: the previous keeps the input", '    states["ActionChoice"] = json.loads(json.dumps(P3C9_ACTION_BEFORE))\n', ''),
    ("p3c9: the previous keeps the branch", '    states["PathChoice"]["Choices"] = [choice for choice in states["PathChoice"]["Choices"] if choice.get("Next") != "ReadPlannedHolder"]\n', ''),
    ("p3c9: the previous keeps the states", '    for name in P3C9_ADDED:\n        del states[name]\n', ''),
    ("p3c8: the mode has no entry", 'elif mode == "p3c8":', 'elif mode == "never":'),
    ("p3c8: no read-back taken", '"p3c7", "p3c9", "p3c8", "spot-alerts", "release-workflow", "cognito")', '"p3c7", "p3c9", "spot-alerts", "release-workflow", "cognito")'),
    ("p3c8: the two machines judged as unchanged ones", 'grants, "P3C8", updating=machines)', 'grants, "P3C8")'),
    ("p3c8: more than the two machines change", 'check(changed == machines, "P3C8 exact updates")', 'check(machines <= changed, "P3C8 exact updates")'),
    ("p3c8: one of the two machines alone", 'check(changed == machines, "P3C8 exact updates")', 'check(changed <= machines, "P3C8 exact updates")'),
    ("p3c8: a prior resource left out", 'check(set(managed) == set(prior_managed), "P3C8 all prior resources represented")', 'check(set(managed) <= set(prior_managed), "P3C8 all prior resources represented")'),
    ("p3c8: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "P3C8 existing changed "', 'check(change.get("before") == change.get("after"), "P3C8 existing changed "'),
    ("p3c8: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C8 existing', 'check(not managed[address].get("previous_address") and not change.get("importing"), "P3C8 existing'),
    ("p3c8: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "P3C8 existing', 'and not change.get("importing"), "P3C8 existing'),
    ("p3c8: an existing resource imported", ' and not change.get("importing"), "P3C8 existing unknown/moved"', ', "P3C8 existing unknown/moved"'),
    ("p3c8: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "P3C8")\n', ''),
    ("p3c8: one machine read", '    for address in sorted(machines):\n        before, after = p3a3_update', '    for address in [P3C8_STANDBY]:\n        before, after = p3a3_update'),
    ("p3c8: fields beside the definition", 'check(p3a2_changed_keys(before, after) == {"definition"}, "P3C8 machine changed fields "', 'check("definition" in p3a2_changed_keys(before, after), "P3C8 machine changed fields "'),
    ("p3c8: the source not compared", 'check(new == strict_json(rendered["resources"][address]["definition"]), "P3C8 machine reviewed definition "', 'check(True, "P3C8 machine reviewed definition "'),
    ("p3c8: states added allowed", 'set(new_states) - set(old_states) == P3C8_ADDED[address] and', 'set(new_states) - set(old_states) >= P3C8_ADDED[address] and'),
    ("p3c8: the new states not required", 'set(new_states) - set(old_states) == P3C8_ADDED[address] and', 'set(new_states) - set(old_states) <= P3C8_ADDED[address] and'),
    ("p3c8: states removed allowed", '== P3C8_ADDED[address] and set(old_states) <= set(new_states), "P3C8 added states "', '== P3C8_ADDED[address], "P3C8 added states "'),
    ("p3c8: other states changed", 'if old_states[name] != new_states[name]} == P3C8_CHANGED[address], "P3C8 changed states "', 'if old_states[name] != new_states[name]} >= P3C8_CHANGED[address], "P3C8 changed states "'),
    ("p3c8: fewer states changed", 'if old_states[name] != new_states[name]} == P3C8_CHANGED[address], "P3C8 changed states "', 'if old_states[name] != new_states[name]} <= P3C8_CHANGED[address], "P3C8 changed states "'),
    ("p3c8: the new content not read", '    p3c8_reviewed(address, new_states)\n', ''),
    ("p3c8: the previous not compared", 'check(p3c8_previous(address, new) == old, "P3C8 definition changes beyond the reviewed states "', 'check(True, "P3C8 definition changes beyond the reviewed states "'),
    ("p3c8: the tail not checked", '    cutover_tail(plan, managed, "P3C8")\n', ''),
    ("p3c8: the desired drift not taken out", '    cutover_tail(plan, managed, "P3C8")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n', '    cutover_tail(plan, managed, "P3C8")\n    settled = plan\n'),
    ("p3c8: the drift check skipped", '    cutover_tail(plan, managed, "P3C8")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)\n',
     '    cutover_tail(plan, managed, "P3C8")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n'),
    ("p3c8: one attestation of day_open read", 'P3C8_ATTESTED = {P3C8_OPEN: ("AttestSpot", "RefreshReadyAttest"),', 'P3C8_ATTESTED = {P3C8_OPEN: ("AttestSpot",),'),
    ("p3c8: the reset beside other items", 'check(isinstance(items, list) and len(items) == 5 and items[3]', 'check(isinstance(items, list) and items[3]'),
    ("p3c8: the reset of another proof", 'len(items) == 5 and items[3].get("Put", {}).get("Item", {}).get("pk") == P3C8_PROVED\n', 'len(items) == 5\n'),
    ("p3c8: the reset not compared", '\n              and items[4] == {"Update": {"TableName": items[3]["Put"].get("TableName"), **P3C8_RESET}}, "P3C8 count reset "', ', "P3C8 count reset "'),
    ("p3c8: the reset in another table", 'items[4] == {"Update": {"TableName": items[3]["Put"].get("TableName"), **P3C8_RESET}}', 'items[4] == {"Update": {"TableName": items[4].get("Update", {}).get("TableName"), **P3C8_RESET}}'),
    ("p3c8: the statuses not compared", 'check(p3c7_branches(states, "RdsAvailable", "WaitRds") == [', 'check(True or p3c7_branches(states, "RdsAvailable", "WaitRds") == ['),
    ("p3c8: the bounds of the wait not compared", 'P3C8_POLLS = "{% $dbStatus in <pending> and $polls<40 and', 'P3C8_POLLS = "{% $dbStatus in <pending> and $polls<80 and'),
    ("p3c8: the peer branch not required", 'check(len(peer) == 1 and isinstance(peer[0].get("Condition"), str) and peer[0]["Condition"].count(P3C8_PEER_MODES[0]) == 1, "P3C8 peer branch")', 'check(len(peer) == 1, "P3C8 peer branch")'),
    ("p3c8: the gate branch anywhere", 'check(states["PrepareGate"]["Choices"][-1] == {', 'check(p3c7_branches(states, "PrepareGate", "ReadGateMode")[:1] == [states["PrepareGate"]["Choices"][-1]] or p3c7_branches(states, "PrepareGate", "ReadGateMode")[0] == {'),
    ("p3c8: the gate default not compared", '"Next": "ReadGateMode"}\n          and states["PrepareGate"].get("Default") == "Failed", "P3C8 gate branch")', '"Next": "ReadGateMode"}, "P3C8 gate branch")'),
    ("p3c8: the second mode reads not compared", 'check(states[name] == read, "P3C8 mode read " + name)', 'check(True, "P3C8 mode read " + name)'),
    ("p3c8: the read before a stop not compared", 'check(states[name] == read, "P3C8 mode read " + name)', 'check(states[name] == read or name == "ReadStopMode", "P3C8 mode read " + name)'),
    ("p3c8: the gate peer not compared", 'check(states["GatePeerChoice"] == {"Type": "Choice"', 'check(True or states["GatePeerChoice"] == {"Type": "Choice"'),
    ("p3c8: the gate peer on the first mode read", 'P3C8_READ = (("$peerMode", "$gateMode"), ("$peerDay", "$day"))', 'P3C8_READ = (("$peerMode", "$mode"), ("$peerDay", "$day"))'),
    ("p3c8: the host from any branch", 'for choice in p3c7_branches(states, "PrepareGate", "PreparePath") for found', 'for choice in states["PrepareGate"]["Choices"] + [{"Condition": "$instances[InstanceId=\'i-0\'][0].State.Name=\'stopped\'"}] for found'),
    ("p3c8: the stop input not compared", 'check(states["ActionChoice"] == {**P3C9_ACTION, "Choices": [stop, *P3C9_ACTION["Choices"][1:]]}, "P3C8 stop input")', 'check(states["ActionChoice"]["Choices"][1:] == P3C9_ACTION["Choices"][1:], "P3C8 stop input")'),
    ("p3c8: the other inputs not compared", 'check(states["ActionChoice"] == {**P3C9_ACTION, "Choices": [stop, *P3C9_ACTION["Choices"][1:]]}, "P3C8 stop input")', 'check(states["ActionChoice"]["Choices"][0] == stop, "P3C8 stop input")'),
    ("p3c8: the stop of the serving host", '''"\n             " and $request.expectedHolder!='<host>') %}")''', ''') %}")'''),
    ("p3c8: the stop paths not compared", 'check([choice for choice in states["PathChoice"]["Choices"] if choice.get("Next") in targets] == paths, "P3C8 stop paths")', 'check(True, "P3C8 stop paths")'),
    ("p3c8: the order of the stop paths", 'check([choice for choice in states["PathChoice"]["Choices"] if choice.get("Next") in targets] == paths, "P3C8 stop paths")', 'check(sorted([choice for choice in states["PathChoice"]["Choices"] if choice.get("Next") in targets], key=str) == sorted(paths, key=str), "P3C8 stop paths")'),
    ("p3c8: the address read not among the stop paths", 'targets = {path["Next"] for path in paths}\n', 'paths.pop()\n    targets = {path["Next"] for path in paths}\n'),
    ("p3c8: the stop modes not compared", 'check(states["StopModeChoice"] == P3C8_STOP_MODES, "P3C8 stop modes")', 'check(True, "P3C8 stop modes")'),
    ("p3c8: the other end of the stop modes", 'check(states["StopModeChoice"] == P3C8_STOP_MODES, "P3C8 stop modes")', 'check(states["StopModeChoice"]["Choices"] == P3C8_STOP_MODES["Choices"], "P3C8 stop modes")'),
    ("p3c8: the planned holder not compared", 'check(states["PlannedHolderChoice"] == P3C8_HOLDER, "P3C8 planned holder")', 'check(True, "P3C8 planned holder")'),
    ("p3c8: the previous keeps the resets", '    for name in P3C8_ATTESTED[address]:\n        states[name]["Arguments"]["TransactItems"].pop()\n', ''),
    ("p3c8: the previous keeps the status", '        polls["Condition"] = polls["Condition"].replace(P3C8_PENDING[1], P3C8_PENDING[0])\n', ''),
    ("p3c8: the previous keeps the gate branch", '    states["PrepareGate"]["Choices"].pop()\n', ''),
    ("p3c8: the previous keeps the input", '    states["ActionChoice"] = json.loads(json.dumps(P3C9_ACTION))\n', ''),
    ("p3c8: the previous keeps the supervision's path", '    p3c7_branches(states, "PathChoice", "FenceStopOd")[0]["Condition"] = P3C8_REQUESTED\n', ''),
    ("p3c8: the previous keeps the requested stop", '    states["PathChoice"]["Choices"].remove(p3c7_branches(states, "PathChoice", "ReadStopMode")[0])\n', ''),
    ("p3c8: the previous keeps the holder", '    states["PlannedHolderChoice"] = json.loads(json.dumps(P3C9_HOLDER))\n', ''),
    ("p3c8: the previous keeps the states", '    for name in P3C8_ADDED[address]:\n        del states[name]\n', ''),
    ("spot-alerts: the mode has no entry", 'elif mode == "spot-alerts":', 'elif mode == "never":'),
    ("spot-alerts: no read-back taken", '"p3c8", "spot-alerts", "release-workflow", "cognito")\n    posture', '"p3c8", "release-workflow", "cognito")\n    posture'),
    ("spot-alerts: the two machines judged as unchanged ones", 'grants, "SPOTALERTS", updating=machines)', 'grants, "SPOTALERTS")'),
    ("spot-alerts: more than the four resources change", 'check(changed == machines | set(SPOT_ALERTS_BEFORE), "SPOTALERTS exact updates")', 'check(machines | set(SPOT_ALERTS_BEFORE) <= changed, "SPOTALERTS exact updates")'),
    ("spot-alerts: fewer than the four resources change", 'check(changed == machines | set(SPOT_ALERTS_BEFORE), "SPOTALERTS exact updates")', 'check(changed <= machines | set(SPOT_ALERTS_BEFORE), "SPOTALERTS exact updates")'),
    ("spot-alerts: a prior resource left out", 'check(set(managed) == set(prior_managed), "SPOTALERTS all prior', 'check(set(managed) <= set(prior_managed), "SPOTALERTS all prior'),
    ("spot-alerts: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "SPOTALERTS existing changed "', 'check(change.get("before") == change.get("after"), "SPOTALERTS existing changed "'),
    ("spot-alerts: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "SPOTALERTS existing', 'check(not managed[address].get("previous_address") and not change.get("importing"), "SPOTALERTS existing'),
    ("spot-alerts: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "SPOTALERTS existing', 'and not change.get("importing"), "SPOTALERTS existing'),
    ("spot-alerts: an existing resource imported", ' and not change.get("importing"), "SPOTALERTS existing unknown/moved"', ', "SPOTALERTS existing unknown/moved"'),
    ("spot-alerts: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "SPOTALERTS")\n', ''),
    ("spot-alerts: fields beside the definition", 'check(p3a2_changed_keys(before, after) == {"definition"}, "SPOTALERTS machine changed fields "', 'check("definition" in p3a2_changed_keys(before, after), "SPOTALERTS machine changed fields "'),
    ("spot-alerts: the source not compared", 'check(new == strict_json(reviewed["definition"]), "SPOTALERTS machine reviewed definition "', 'check(True, "SPOTALERTS machine reviewed definition "'),
    ("spot-alerts: states added allowed", 'set(new_states) - set(old_states) == spot_alerts_added(address) and', 'set(new_states) - set(old_states) >= spot_alerts_added(address) and'),
    ("spot-alerts: states removed allowed", '== spot_alerts_added(address) and set(old_states) <= set(new_states), "SPOTALERTS', '== spot_alerts_added(address), "SPOTALERTS'),
    ("spot-alerts: the new content not read", '    spot_alerts_reviewed(address, new_states)\n', ''),
    ("spot-alerts: the previous not compared", 'check(spot_alerts_previous(address, new) == old, "SPOTALERTS definition', 'check(True, "SPOTALERTS definition'),
    ("spot-alerts: the previous keeps the releases", '        document["States"][work]["Next"] = "Release"\n', '        pass\n'),
    ("spot-alerts: the previous keeps the states", '    for name in spot_alerts_added(address):\n        del document["States"][name]\n', ''),
    ("spot-alerts: the work not read", 'check(states[work].get("Next") == release and states[release] ==', 'check(states[release] =='),
    ("spot-alerts: the release not compared", 'states[release] == {**states["Release"], "Next": follow}, "SPOTALERTS release "', 'states[release].get("Next") == follow, "SPOTALERTS release "'),
    ("spot-alerts: an end with more than its output", 'check(set(end) == {"Type", "Comment", "Output"} and end["Type"]', 'check(end["Type"]'),
    ("spot-alerts: an end that is not one", 'end["Type"] == "Succeed" and end["Output"].get("outcome") == outcome', 'end["Output"].get("outcome") == outcome'),
    ("spot-alerts: the outcome not compared", 'end["Type"] == "Succeed" and end["Output"].get("outcome") == outcome', 'end["Type"] == "Succeed"'),
    ("spot-alerts: the launch default not compared", 'choice.get("Default") == "Done" and [item', '[item'),
    ("spot-alerts: the launch branches not compared", ' and [item.get("Next") for item in choice.get("Choices", [])] == ["SpotLaunchFailing"]', ''),
    ("spot-alerts: other fields of the rule or the target", 'check(p3a2_changed_keys(before, after) == set(kept), "SPOTALERTS changed fields "', 'check(p3a2_changed_keys(before, after) >= set(kept), "SPOTALERTS changed fields "'),
    ("spot-alerts: the previous values not compared", 'check(read(before) == kept, "SPOTALERTS previous values "', 'check(True, "SPOTALERTS previous values "'),
    ("spot-alerts: the reviewed values not compared", 'check(read(after) == read({"input_transformer": [], **reviewed}), "SPOTALERTS reviewed values "', 'check(True, "SPOTALERTS reviewed values "'),
    ("spot-alerts: the pattern not read", '    spot_alerts_pattern(strict_json(managed[SPOT_ALERTS_RULE]["change"]["after"]["event_pattern"]))\n', ''),
    ("spot-alerts: the source of the events", 'check(pattern.get("source") == ["aws.states"] and detail.get("status")', 'check(detail.get("status")'),
    ("spot-alerts: the status of the executions", ' and detail.get("status") == ["SUCCEEDED"]\n', '\n'),
    ("spot-alerts: the outcomes of the rule", '\n          and detail.get("output") == [{"wildcard": "*" + outcome + "*"} for outcome in outcomes]', ''),
    ("spot-alerts: the workflows of the rule", '\n          and [arn.rsplit(":", 1)[-1] for arn in detail.get("stateMachineArn", [])] == ["ec-portfolio-demo-origin-guard", "ec-portfolio-demo-od-standby"]', ''),
    ("spot-alerts: the tail not checked", '    cutover_tail(plan, managed, "SPOTALERTS")\n', ''),
    ("spot-alerts: the desired drift not taken out", '    cutover_tail(plan, managed, "SPOTALERTS")\n    remaining = p3c1_desired(plan, prior_managed, read_back)\n', '    cutover_tail(plan, managed, "SPOTALERTS")\n    remaining = plan\n'),
    ("spot-alerts: the drift check skipped", '    cutover_tail(plan, managed, "SPOTALERTS")\n    remaining = p3c1_desired(plan, prior_managed, read_back)\n    rules, copies = role_policy_copies(remaining, prior_managed)\n    drift_check(remaining, rules)\n',
     '    cutover_tail(plan, managed, "SPOTALERTS")\n    remaining = p3c1_desired(plan, prior_managed, read_back)\n    rules, copies = role_policy_copies(remaining, prior_managed)\n'),
    ("spot-alerts: the role copies refused", '"SPOTALERTS")\n    remaining = p3c1_desired(plan, prior_managed, read_back)\n    rules, copies = role_policy_copies(remaining, prior_managed)\n    drift_check(remaining, rules)\n',
     '"SPOTALERTS")\n    remaining = p3c1_desired(plan, prior_managed, read_back)\n    rules, copies = role_policy_copies(remaining, prior_managed)\n    drift_check(remaining)\n'),
    ("p3c4: the mode has no entry", 'elif mode == "p3c4":', 'elif mode == "never":'),
    ("p3c4: origin_guard judged as an unchanged machine", 'grants, "P3C4", updating={P3C4_GUARD})', 'grants, "P3C4")'),
    ("p3c4: the drift check skipped", '    cutover_tail(plan, managed, "P3C4")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)\n',
     '    cutover_tail(plan, managed, "P3C4")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n'),
    ("p3c4: the mode accepts the mirrors", 'cutover_tail(plan, managed, "P3C4")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)',
     'cutover_tail(plan, managed, "P3C4")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled, P3A7_DRIFT_RULES)'),
    ("p3c4: the desired drift not taken out", '    cutover_tail(plan, managed, "P3C4")\n    settled = p3c1_desired(plan, prior_managed, read_back)\n', '    cutover_tail(plan, managed, "P3C4")\n    settled = plan\n'),
    ("p3c4: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "P3C4")\n', ''),
    ("p3c4: the tail not checked", '    cutover_tail(plan, managed, "P3C4")\n', ''),
    ("p3c4: the new content not read", '    p3c4_reviewed(new_states)\n', ''),
    ("p3c4: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "P3C4 existing changed "', 'check(change.get("before") == change.get("after"), "P3C4 existing changed "'),
    ("p3c4: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C4 existing',
     'check(not managed[address].get("previous_address") and not change.get("importing"), "P3C4 existing'),
    ("p3c4: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "P3C4 existing', 'and not change.get("importing"), "P3C4 existing'),
    ("p3c4: an existing resource imported", ' and not change.get("importing"), "P3C4 existing unknown/moved"', ', "P3C4 existing unknown/moved"'),
    ("p3c4: the previous keeps the reconcile branch", '    states["Reconcile"]["Choices"] = [choice for choice in states["Reconcile"]["Choices"] if choice.get("Next") != "UnheldSpot"]\n', ''),
    ("p3c4: the previous keeps the stable branch", '    states["StablePromotionPolicy"]["Choices"] = [choice for choice in states["StablePromotionPolicy"]["Choices"] if choice != P3C4_STABLE_GUARD]\n', ''),
    ("p3c4: the policy compared with itself", '[{"Condition": states["PromotionPolicy"]["Choices"][0]["Condition"], "Next": "RecoverUnheld"}]', '[{"Condition": policy["Choices"][0]["Condition"], "Next": "RecoverUnheld"}]'),
    ("p3c4: the branch not just before the prepare", '\n          and reconcile[index + 1].get("Next") == "BootstrapPrepare", "P3C4 reconcile branch")', ', "P3C4 reconcile branch")'),
    ("p3c4: the stable branch anywhere", 'len(stable) == 3 and stable[0].get("Next") == "AbortOdMode" and stable[1] == P3C4_STABLE_GUARD', 'P3C4_STABLE_GUARD in stable'),
    ("p3c4: the reads keyed by anything", '"Key": {"pk": {"S": key}}, "ConsistentRead": True}', '"Key": state["Arguments"]["Key"], "ConsistentRead": True}'),
    ("p3c3: the mode has no entry", 'elif mode == "p3c3":', 'elif mode == "never":'),
    ("p3c3: the machines judged as unchanged ones", 'grants, "P3C3", updating=updating)', 'grants, "P3C3")'),
    ("p3c3: the drift check skipped", '    drift_check(refreshed)\n', ''),
    ("p3c3: the mode accepts the mirrors", 'drift_check(refreshed)', 'drift_check(refreshed, P3A7_DRIFT_RULES)'),
    ("p3c3: the desired drift not taken out", 'refreshed = p3c1_desired(plan, prior_managed, read_back)', 'refreshed = plan'),
    ("p3c3: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "P3C3")\n', ''),
    ("p3c3: the tail not checked", '    cutover_tail(plan, managed, "P3C3")\n', ''),
    ("p3c3: the new content not read", '        p3c3_reviewed(address, new_states)\n', ''),
    ("p3c3: the cooldown profile not bound", '.replace(P3C3_PROFILE, p3c3_profile(states))', ''),
    ("p3c3: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "P3C3 existing changed "', 'check(change.get("before") == change.get("after"), "P3C3 existing changed "'),
    ("p3c3: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "P3C3 existing',
     'check(not managed[address].get("previous_address") and not change.get("importing"), "P3C3 existing'),
    ("p3c3: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "P3C3 existing', 'and not change.get("importing"), "P3C3 existing'),
    ("p3c3: an existing resource imported", ' and not change.get("importing"), "P3C3 existing unknown/moved"', ', "P3C3 existing unknown/moved"'),
    ("p3c3: the previous keeps the tally", '        del states["LaunchTally"]\n', ''),
    ("p3c3: the previous keeps the day read edge", '        states["ReadLaunchDay"]["Next"] = "RecordLaunchDay"\n', ''),
    ("p3c3: the previous keeps the day record", '        p3c3_day_update(states["RecordLaunchDay"]).update(P3C3_LAUNCH_DAY["before"])\n', ''),
    ("p3c3: the previous keeps the candidate read", '        del states["ReadCandidateRecord"]\n', ''),
    ("p3c3: the previous keeps the hold read edge", '        states["ReadHold"]["Next"] = "ActionChoice"\n', ''),
    ("p3c3: the previous keeps the resume", '        p3c3_branch(states, "ResumePath")["Condition"] = P3C3_RESUME["before"]\n', ''),
    ("p3c3: the previous keeps the cooldown", '        p3c3_branch(states, "CooldownPath")["Condition"] = P3C3_COOLDOWN["before"]\n', ''),
    ("p3c3: the previous keeps the cooldown end", '        p3c3_day_update(states["RecordCooldown"])["ExpressionAttributeValues"] = P3C3_UNTIL["before"]\n', ''),
    ("p3c3: the previous keeps the reset", '        p3c3_day_update(states["ResetCooldown"]).update(P3C3_RESET["before"])\n', ''),
    ("p3c3: the previous keeps the lease reads and the recheck", '        for name in ("ReadCooldownDay", "ReadCooldownHold", "ReadCooldownMode", "ReadCooldownRecord", "CooldownRecheck", "ReleaseCooldownSuperseded", "CooldownSuperseded"):\n            del states[name]\n', ''),
    ("p3c3: the previous keeps the cooldown path edge", '        p3c3_cooldown_path(states)["Next"] = "ReadCooldownGroup"\n', ''),
    ("p3c3: the previous keeps the instance read edge", '        states["ReadCooldownInstances"]["Next"] = "CooldownReIpGate"\n', ''),
    ("p3c3: the recheck on the reads before the lease", '"Condition": p3c3_fresh(cooldown)', '"Condition": cooldown'),
    ("p3c3: the candidate read under the lease keyed by the group read before it", 'key or p3c3_fresh(P3C3_CANDIDATE_KEY)', 'key or P3C3_CANDIDATE_KEY'),
    ("p3c3: the superseded release unlike Release", '{**states["Release"], "Next": "CooldownSuperseded"}', '{**states["Release"], "Next": "CooldownSuperseded", "Retry": []}'),
    ("the p3a2 mode ignores the rules", 'drift_check(plan, P3A2_DRIFT_RULES)', 'drift_check(plan)'),
    ("the p3a mode uses the rules", '    drift_check(plan)\n', '    drift_check(plan, P3A2_DRIFT_RULES)\n'),
    ("every NEW resource may drift", 'check(address in first_refresh or (address in DRIFT and address not in NEW)', 'check(address in first_refresh or address in NEW or (address in DRIFT and address not in NEW)'),
    ("the rules accept any address", 'check(address in first_refresh or (address in DRIFT and address not in NEW)', 'check(first_refresh or (address in DRIFT and address not in NEW)'),
    ("the general allowlist admits NEW", 'check(address in first_refresh or (address in DRIFT and address not in NEW)', 'check(address in first_refresh or address in DRIFT'),
    ("a sixth address in the rules", 'P3A2_DRIFT_RULES = ADDRESSES["P3A2_DRIFT_RULES"]', 'P3A2_DRIFT_RULES = {**ADDRESSES["P3A2_DRIFT_RULES"], "aws_iam_role.ecs_spot": {"fields": ["inline_policy"], "observed_inline_policy": "aws_iam_role_policy.ecs_spot_origin_eip_promotion", "policy_name": "origin-eip-promotion"}}'),
    ("a rule removed", 'P3A2_DRIFT_RULES = ADDRESSES["P3A2_DRIFT_RULES"]', 'P3A2_DRIFT_RULES = {k: v for k, v in ADDRESSES["P3A2_DRIFT_RULES"].items() if k != "aws_ssm_document.spot_smoke"}'),
    ("the rules allow any field", 'allowed = first_refresh[address]["fields"] if address in first_refresh else DRIFT.get(address, ())', 'allowed = changed if address in first_refresh else DRIFT.get(address, ())'),
    ("inline: more fields than inline_policy", 'check(changed == {"inline_policy"} and before["inline_policy"] == []', 'check(before["inline_policy"] == []'),
    ("inline: a stored policy before", 'changed == {"inline_policy"} and before["inline_policy"] == [] and', 'changed == {"inline_policy"} and'),
    ("inline: more than one policy", 'len(after["inline_policy"]) == 1 and\n', 'len(after["inline_policy"]) >= 1 and\n'),
    ("inline: observation keys", 'check(set(observation) == {"name", "policy"} and ', 'check('),
    ("inline: name against the separate policy", 'observation["name"] == policy.get("name") == rule["policy_name"]', 'policy.get("name") == rule["policy_name"]'),
    ("inline: name against the rule", 'observation["name"] == policy.get("name") == rule["policy_name"]', 'observation["name"] == policy.get("name")'),
    ("inline: the role of the separate policy", 'policy.get("role") == after.get("name") and\n', '\n'),
    ("inline: the separate policy changes", 'policy_change.get("actions") == ["no-op"] and policy_change.get("before")', 'policy_change.get("before")'),
    ("document: more fields than permissions", 'check(changed == {"permissions"} and before.get("permissions") is None and', 'check(before.get("permissions") is None and'),
    ("document: stored permissions before", 'changed == {"permissions"} and before.get("permissions") is None and', 'changed == {"permissions"} and'),
    ("document: any value after", 'after.get("permissions") == {} and after.get("name")', 'after.get("name")'),
    ("document: any name", 'and after.get("name") == rule["empty_permissions_document"], "PG4 document permissions")', ', "PG4 document permissions")'),
    ("the p3a5 entry runs the p3a4 check", 'result = validate_p3a5(plan, exporter.export(context))', 'result = validate_p3a4(plan, exporter.export(context))'),
    ("the p3a5 mode has no entry", 'elif mode == "p3a5":', 'elif mode == "never":'),
    ("p3a6: any machine pin", '{version for _, version in pins} == {P3A3_VERSION_AFTER}', 'bool(pins)'),
    ("p3a6: machine coverage subset", 'sorted({name for name, _ in pins}) == sorted(P3A3_DOCUMENTS.values())', '{name for name, _ in pins} <= set(P3A3_DOCUMENTS.values())'),
    ("p3a6: only latest_version read", 'versions == [P3A3_VERSION_AFTER] * 3, "P3A6 document version "', 'versions[-1:] == [P3A3_VERSION_AFTER], "P3A6 document version "'),
    ("p3c0: only latest_version read", 'versions == [P3A3_VERSION_AFTER] * 3, "P3C0 document version "', 'versions[-1:] == [P3A3_VERSION_AFTER], "P3C0 document version "'),
    ("the p3a6 mode accepts the stale role drift", '    drift_check(plan, {})\n    return {"result": "PASS", "mode": "p3a6"', '    drift_check(plan, P3A3_DRIFT_RULES)\n    return {"result": "PASS", "mode": "p3a6"'),
    ("the p3a6 entry runs the p3a5 check", 'result = validate_p3a6(plan, exporter.export(context))', 'result = validate_p3a5(plan, exporter.export(context))'),
    ("the p3a6 mode has no entry", 'elif mode == "p3a6":', 'elif mode == "never":'),
    ("the p3c0 entry runs the p3a6 check", 'result = validate_p3c0(plan, exporter.export(context), exporter.export_grants(context))', 'result = validate_p3a6(plan, exporter.export(context))'),
    ("the p3c0 mode has no entry", 'elif mode == "p3c0":', 'elif mode == "never":'),
    ("p3c0: od_standby is scheduled", 'P3C0_SCHEDULED = ("day_close", "day_open", "origin_guard", "ready_check")', 'P3C0_SCHEDULED = ("day_close", "day_open", "origin_guard", "ready_check", "od_standby")'),
    ("p3c0: a rule left out of the DISABLED check", '    ("aws_cloudwatch_event_rule.origin_guard_signals",) + P3C0_NOTIFYING_RULES\n', '    ("aws_cloudwatch_event_rule.origin_guard_signals",)\n'),
    ("p3c0: the signals rule notifies", 'P3C0_NOTIFYING_RULES = ("aws_cloudwatch_event_rule.spot_capacity_unavailable", "aws_cloudwatch_event_rule.runtime_orchestration_failed")', 'P3C0_NOTIFYING_RULES = ("aws_cloudwatch_event_rule.spot_capacity_unavailable", "aws_cloudwatch_event_rule.runtime_orchestration_failed", "aws_cloudwatch_event_rule.origin_guard_signals")'),
    ("p3c0: the legacy stop cron not pinned", '\'aws_scheduler_schedule.runtime["ec2_stop"]\': "cron(0 17 ? * MON-FRI *)"', '\'aws_scheduler_schedule.runtime["ec2_stop"]\': "cron(15 22-23 ? * * *)"'),
    ("p3c0: the mode accepts drift", '    drift_check(plan, {})\n    return {"result": "PASS", "mode": "p3c0"', '    return {"result": "PASS", "mode": "p3c0"'),
    ("the p3c entry runs the p3c0 check", 'result = validate_p3c(plan, exporter.export(context), exporter.export_grants(context), exporter.export_cutover(context))',
     'result = validate_p3c0(plan, exporter.export(context), exporter.export_grants(context))'),
    ("the p3c mode has no entry", 'elif mode == "p3c":', 'elif mode == "never":'),
    ("the p3r entry reads the backstop as source", 'exporter.export_cutover(context, backstop=False))', 'exporter.export_cutover(context))'),
    ("the p3r mode has no entry", 'elif mode == "p3r":', 'elif mode == "never":'),
    ("p3c: the drift check skipped", '    cutover_tail(plan, managed, "P3C")\n    # The P3-a7 apply stored the two P3-c0 grant mirrors (State serial 56 on); no first-refresh rule applies.\n    drift_check(plan, {})\n', '    cutover_tail(plan, managed, "P3C")\n'),
    ("p3c: the mode accepts the mirrors", '    drift_check(plan, {})\n    return {"result": "PASS", "mode": "p3c"', '    drift_check(plan, P3A7_DRIFT_RULES)\n    return {"result": "PASS", "mode": "p3c"'),
    ("p3r: the mode accepts the mirrors", 'if d.get("address") != P3C_BACKSTOP]}, {})', 'if d.get("address") != P3C_BACKSTOP]}, P3A7_DRIFT_RULES)'),
    ("p3r: the drift check skipped", '    drift_check({**plan, "resource_drift": [d for d in plan.get("resource_drift", []) if d.get("address") != P3C_BACKSTOP]}, {})\n', ''),
    ("p3r: every drift removed before the check", 'if d.get("address") != P3C_BACKSTOP]}, {})', 'if False]}, {})'),
    ("p3c: one legacy start may stay on", 'P3C_STARTS = (\'aws_scheduler_schedule.runtime["rds_start"]\', \'aws_scheduler_schedule.runtime["ec2_start"]\')', 'P3C_STARTS = (\'aws_scheduler_schedule.runtime["rds_start"]\',)'),
    ("p3c: the new schedules not ordered", 'P3C_ORDERED = ("aws_scheduler_schedule.runtime_orchestration", ', 'P3C_ORDERED = ('),
    ("p3c: the group at rest by desired alone", '[group.get("min_size"), group.get("desired_capacity"), group.get("max_size")] == [0, 0, 2], "P3C group at rest"', 'group.get("desired_capacity") == 0, "P3C group at rest"'),
    ("p3c: backstop sizes from the rule alone", '== rule.get("sizes") == [0, 2, 0]', '== rule.get("sizes")'),
    ("p3c: backstop time zone from the rule alone", 'after.get("time_zone") == rule.get("time_zone") == "Asia/Tokyo"', 'after.get("time_zone") == rule.get("time_zone")'),
    ("p3c: the backstop allow-list may widen", 'ADDRESSES["DRIFT_ALLOWLIST"].get(P3C_BACKSTOP) == ["start_time"]', 'set(ADDRESSES["DRIFT_ALLOWLIST"].get(P3C_BACKSTOP, [])) >= {"start_time"}'),
    ("p3c: the backstop on any group", '\n          and after.get("autoscaling_group_name") == prior_managed[P3C_GROUP].get("values", {}).get("name"), "P3C backstop values")', ', "P3C backstop values")'),
    ("p3c: the backstop in the opening hour", 'P3C_SERVICE_HOURS = range(7, 22)', 'P3C_SERVICE_HOURS = range(8, 22)'),
    ("p3c: the backstop at day-close", 'P3C_SERVICE_HOURS = range(7, 22)', 'P3C_SERVICE_HOURS = range(7, 21)'),
    ("p3c: the legacy not compared with the source", '        reviewed(cutover, address, managed[address]["change"], "P3C legacy reviewed")\n', ''),
    ("p3c: the new not compared with the source", '        reviewed(rendered, address, managed[address]["change"], "P3C new reviewed")\n', ''),
    ("p3c: the backstop not compared with the source", '    reviewed(cutover, P3C_BACKSTOP, change, "P3C backstop reviewed")\n', ''),
    ("p3r: the legacy not compared with the source", '        reviewed(cutover, address, managed[address]["change"], "P3R legacy reviewed")\n', ''),
    ("p3r: the new not compared with the source", '        reviewed(rendered, address, managed[address]["change"], "P3R new reviewed")\n', ''),
    ("p3r: the destroy for any reason", '\n          and entry.get("action_reason") == "delete_because_no_resource_config", "P3R backstop destroy")', ', "P3R backstop destroy")'),
    ("p3r: the observation may change more", 'p3a2_changed_keys(before, after) == {"start_time"} and after == prior_managed', 'after == prior_managed'),
    ("p3r: the observation any action", 'drift.get("change", {}).get("actions") == ["update"] and p3a2', 'p3a2'),
    ("cutover: interlock scopes swapped", 'result["production"][address], result["rehearsal"][address] = (match[1], match[2]), (match[3], match[4])', 'result["rehearsal"][address], result["production"][address] = (match[1], match[2]), (match[3], match[4])'),
    ("cutover: EIP writer is only associate", 'r"(?i)(dis)?associateAddress"', 'r"(?i)disassociateAddress"'),
    ("cutover: an updated machine skips the source", '        if address not in updating:\n', '        if False:\n'),
    ("p3c1: every machine judged as updated", 'updating=set(P3C1_ADDED))', 'updating=set(P3C0_MACHINES))'),
    ("p3c1: the mode has no entry", 'elif mode == "p3c1":', 'elif mode == "never":'),
    ("p3c1: the drift check skipped", '    drift_check(p3c1_desired(plan, prior_managed, read_back), {})\n', '    p3c1_desired(plan, prior_managed, read_back)\n'),
    ("p3c1: the mode accepts the mirrors", 'drift_check(p3c1_desired(plan, prior_managed, read_back), {})', 'drift_check(p3c1_desired(plan, prior_managed, read_back), P3A7_DRIFT_RULES)'),
    ("p3c1: the desired drift not taken out", 'drift_check(p3c1_desired(plan, prior_managed, read_back), {})', 'drift_check(plan, {})'),
    ("p3c1: every drift taken out with the desired one", 'if not (isinstance(drift, dict) and drift.get("address") == P3C1_DESIRED)]}', 'if False]}'),
    ("p3c1: the desired drift may change the SHA", 'p3a2_changed_keys(before, after) == {"version"}', 'p3a2_changed_keys(before, after) <= {"version", "value"}'),
    ("p3c1: the desired drift may change more", 'p3a2_changed_keys(before, after) == {"version"}', '"version" in p3a2_changed_keys(before, after)'),
    ("p3c1: the desired version may go down", ' and type(before.get("version")) is int and before["version"] < after["version"], "P3C1 desired drift")', ', "P3C1 desired drift")'),
    ("p3c1: the desired drift not bound to the state", '\n              and after == desired and ', '\n              and '),
    ("p3c1: the desired drift any action", 'check(change.get("actions") == ["update"] and not change.get("after_unknown") and not change.get("importing") and not drift.get("previous_address")\n',
     'check(not change.get("after_unknown") and not change.get("importing") and not drift.get("previous_address")\n'),
    ("p3c1: the desired drift unknown", 'and not change.get("after_unknown") and not change.get("importing") and not drift.get("previous_address")\n', 'and not change.get("importing") and not drift.get("previous_address")\n'),
    ("p3c1: the desired drift moved", ' and not drift.get("previous_address")\n              and isinstance(before, dict)', '\n              and isinstance(before, dict)'),
    ("p3c1: the read-back version ignored", ' and type(desired.get("version")) is int and desired["version"] == int(match[2]), "P3C1 desired read-back")', ', "P3C1 desired read-back")'),
    ("p3c1: the last-known-good not compared", 'check(desired["value"] == prior_managed[P3C1_LAST_GOOD].get("values", {}).get("value") == p3c1_running_image', 'check(desired["value"] == p3c1_running_image'),
    ("p3c1: the running image not compared", '.get("value") == p3c1_running_image(prior_managed[P3C1_TASK].get("values", {})), "P3C1 desired image")', '.get("value"), "P3C1 desired image")'),
    ("p3c1: the running image any tag", 're.fullmatch(r"[^:]+:[0-9a-f]{40}", images[0])', 're.fullmatch(r"[^:]+:.+", images[0])'),
    ("p3c1: the new content not read", '        p3c1_reviewed(address, new_states)\n', ''),
    ("p3c1: the previous keeps the new catch", 'if entry.get("ErrorEquals") != [P3C1_EC2_ERROR]]', 'if True]'),
    ("p3c1: the previous keeps the new branches", 'if choice.get("Next") != target]', 'if True]'),
    ("p3c1: the previous keeps the orphan time", '                choice["Condition"] = choice["Condition"].replace(after, before)\n', '                pass\n'),
    ("p3c1: the classifier any error", '("$associateError = \'Ec2.Ec2Exception\'", ', '('),
    ("p3c1: the classifier any cause", '"$contains($associateCause, " + P3C1_STALE_CAUSE + ")",\n', ''),
    ("p3c1: the classifier a running holder", ',\n                   "($holder = \'\' or $instances[InstanceId=$holder][0].State.Name in [\'shutting-down\',\'terminated\'])")', ')'),
    ("p3c1: a new task any retry", ' and state.get("Retry") == P3C1_APIS[state.get("Resource")]\n', '\n'),
    ("p3c1: a new task may start an instance", 'P3C1_APIS = {"arn:aws:states:::dynamodb:getItem": ', 'P3C1_APIS = {"arn:aws:states:::aws-sdk:ec2:startInstances": None, "arn:aws:states:::dynamodb:getItem": '),
    ("the p3a6 mode lets day_close send a command", "P3A6_COMMANDLESS = {'aws_sfn_state_machine.runtime[\"day_close\"]'}", "P3A6_COMMANDLESS = set()"),
    ("the p3a5 mode omits day_close", 'P3A5_COMMANDLESS = P3A4_COMMANDLESS | {\'aws_sfn_state_machine.runtime["day_close"]\'}', 'P3A5_COMMANDLESS = P3A4_COMMANDLESS'),
    ("the p3a5 mode omits the guard", 'return validate_p3a3(plan, rendered, P3A5_COMMANDLESS, "p3a5")', 'return validate_p3a3(plan, rendered, P3A5_COMMANDLESS - P3A4_COMMANDLESS, "p3a5")'),
    ("the p3a4 mode accepts day_close", 'return validate_p3a3(plan, rendered, P3A4_COMMANDLESS, "p3a4")', 'return validate_p3a3(plan, rendered, P3A5_COMMANDLESS, "p3a4")'),
    ("the p3a4 entry runs the p3a3 check", 'result = validate_p3a4(plan, exporter.export(context))', 'result = validate_p3a3(plan, exporter.export(context))'),
    ("the p3a4 mode has no entry", 'elif mode == "p3a4":', 'elif mode == "never":'),
    ("the p3a4 mode allows no guard", 'return validate_p3a3(plan, rendered, P3A4_COMMANDLESS, "p3a4")', 'return validate_p3a3(plan, rendered, frozenset(), "p3a4")'),
    ("the p3a3 mode allows the guard", 'def validate_p3a3(plan, rendered, commandless=frozenset(), mode="p3a3"):', 'def validate_p3a3(plan, rendered, commandless=P3A4_COMMANDLESS, mode="p3a3"):'),
    ("the changed set ignores the exact list", 'check(changed == P3A3_CHANGED | set(commandless), "P3A3 exact updates")', 'check(changed >= P3A3_CHANGED, "P3A3 exact updates")'),
    ("the p3a3 entry runs the p3a2 check", 'result = validate_p3a3(plan, exporter.export(context))', 'result = validate_p3a2(plan)'),
    ("the p3a3 entry runs the p3a check", 'elif mode == "p3a3":', 'elif mode == "never":'),
    ("the p3a3 mode ignores its rule", 'drift_check(plan, P3A3_DRIFT_RULES)', 'drift_check(plan)'),
    ("the p3a3 mode reads the p3a2 rules", 'drift_check(plan, P3A3_DRIFT_RULES)', 'drift_check(plan, P3A2_DRIFT_RULES)'),
    ("removed inline: more than one policy", 'isinstance(new, list) and len(old) == len(new) + 1 and', 'isinstance(new, list) and'),
    ("removed inline: another name", '[item for item in old if item.get("name") != rule["removed_inline_policy"]] == new', 'len(old) >= len(new)'),
    ("removed inline: the policy still exists", 'check(rule["removed_policy_address"] not in prior and rule["removed_policy_address"] not in changes and\n', 'check(rule["removed_policy_address"] not in changes and\n'),
    ("removed inline: the policy still configured", 'rule["removed_policy_address"] not in config and "inline_policy" not in', '"inline_policy" not in'),
    ("removed inline: configured inline policy", 'not in config and "inline_policy" not in config.get(address, {}).get("expressions", {}), "PG4 removed inline separate-policy")', 'not in config, "PG4 removed inline separate-policy")'),
    ("p3a3: one document ignored", 'check(set(P3A3_DOCUMENTS) <= set(configuration', 'check(set(list(P3A3_DOCUMENTS)[:1]) <= set(configuration'),
    ("p3a3: any machine pin", 'check(pins and all(version == P3A3_VERSION_AFTER for _, version in pins)', 'check(pins'),
    ("p3a3: a machine with no command", 'check(pins and all(version', 'check(all(version'),
    ("p3a3: machine coverage subset", '{name for name, _ in pins} == set(P3A3_DOCUMENTS.values())', '{name for name, _ in pins} <= set(P3A3_DOCUMENTS.values())'),
    ("p3a3: only latest_version read", 'for key in ("default_version", "document_version", "latest_version")', 'for key in ("latest_version",)'),
    ("p3a3: shared document", 'check(before.get("name") == name and not before.get("permissions")', 'check(before.get("name") == name'),
    ("p3a3: another document name", 'check(before.get("name") == name and not before.get("permissions")', 'check(not before.get("permissions")'),
    ("p3a3: machines may be unknown", 'for address in P3A3_MACHINES:\n        before, after = p3a3_update(managed, prior, address, set())', 'for address in P3A3_MACHINES:\n        before, after = p3a3_update(managed, prior, address, unknown_leaves(managed[address]["change"].get("after_unknown")))'),
    ("p3a4: the guard may be unknown", 'for address in commandless:\n        before, after = p3a3_update(managed, prior, address, set())', 'for address in commandless:\n        before, after = p3a3_update(managed, prior, address, unknown_leaves(managed[address]["change"].get("after_unknown")))'),
    ("p3a4: the guard may send a command", 'check(p3a3_pins(definition) == [], "P3A3 commandless', 'check(True, "P3A3 commandless'),
    ("the p3a7 entry runs the p3c0 check", 'result = validate_p3a7(plan, exporter.export(context), exporter.export_grants(context))', 'result = validate_p3c0(plan, exporter.export(context), exporter.export_grants(context))'),
    ("the p3a7 mode has no entry", 'elif mode == "p3a7":', 'elif mode == "never":'),
    ("the p3a8 mode has no entry", 'elif mode == "p3a8":', 'elif mode == "never":'),
    ("p3a8: another resource may change too", 'check(changed == {P3A8_MACHINE}, "P3A8 exact updates")', 'check(changed >= {P3A8_MACHINE}, "P3A8 exact updates")'),
    ("p3a8: the other definitions are not compared", '        if address != P3A8_MACHINE:\n', '        if address == "never":\n'),
    ("p3a8: the holder may be read from any read", 'and read.get("Next") == P3A8_CHOICE and isinstance(read.get("Assign"), dict)', 'and isinstance(read.get("Assign"), dict)'),
    ("p3a8: more reads allowed", '    and choice["Choices"][1]["Condition"] == P3A8_POLL, "P3A8 park choice "', '    and isinstance(choice["Choices"][1]["Condition"], str), "P3A8 park choice "'),
    ("p3a8: any holder goes on", 'and P3A8_ON.fullmatch(choice["Choices"][0]["Condition"]) is not None', 'and True'),
    ("p3a8: a branch may do more", 'all(isinstance(entry, dict) and set(entry) == {"Condition", "Next"} for entry in choice["Choices"])', 'all(isinstance(entry, dict) for entry in choice["Choices"])'),
    ("p3a8: the read may fail open", 'and read.get("Catch") == [{"ErrorEquals": ["States.ALL"], "Next": "Failure"}]', 'and True'),
    ("p3a8: the rest of the definition may change", '    check(old == new, "P3A8 definition changes beyond the holder read")', '    check(True, "P3A8 definition changes beyond the holder read")'),
    ("p3a7: another resource may change too", 'check(changed == {P3A7_MACHINE}, "P3A7 exact updates")', 'check(changed >= {P3A7_MACHINE}, "P3A7 exact updates")'),
    ("p3a7: only latest_version read", 'versions == [P3A3_VERSION_AFTER] * 3, "P3A7 document version "', 'versions[-1:] == [P3A3_VERSION_AFTER], "P3A7 document version "'),
    ("p3a7: the other definitions are not compared", '        if address != P3A7_MACHINE:\n', '        if address == "never":\n'),
    ("p3a7: any machine pin", 'check(pinned == {P3A3_VERSION_AFTER}, "P3A7 machine document pin")', 'check(bool(pinned), "P3A7 machine document pin")'),
    ("p3a7: machine coverage subset", 'check(covered == sorted(P3A3_DOCUMENTS.values()), "P3A7 machine document coverage")', 'check(set(covered) <= set(P3A3_DOCUMENTS.values()), "P3A7 machine document coverage")'),
    ("p3a7: the machine may be unknown", 'before, after = p3a3_update(managed, prior, P3A7_MACHINE, set())', 'before, after = p3a3_update(managed, prior, P3A7_MACHINE, unknown_leaves(managed[P3A7_MACHINE]["change"].get("after_unknown")))'),
    ("p3a7: the wait may fail open", '          and choice["Default"] == "Failure"\n', '\n'),
    ("p3a7: another way on", ' == ["OpenMode", "WaitRds"], "P3A7 wait shape "', '[1:] == ["WaitRds"], "P3A7 wait shape "'),
    ("p3a7: the wait may return elsewhere", ' == ["OpenMode", "WaitRds"], "P3A7 wait shape "', '[:1] == ["OpenMode"], "P3A7 wait shape "'),
    ("p3a7: a branch may do more", 'all(isinstance(branch, dict) and set(branch) == {"Condition", "Next"} for branch in choice["Choices"])', 'all(isinstance(branch, dict) for branch in choice["Choices"])'),
    ("p3a7: the choice may do more", 'set(choice) == {"Type", "Choices", "Default"} and choice["Type"] == "Choice"', 'choice.get("Type") == "Choice"'),
    ("p3a7: the mode accepts drift", '    drift_check(plan, P3A7_DRIFT_RULES)\n    return {"result": "PASS", "mode": "p3a7"', '    return {"result": "PASS", "mode": "p3a7"'),
    ("p3a7: the mode accepts the stale role drift", '    drift_check(plan, P3A7_DRIFT_RULES)\n    return {"result": "PASS", "mode": "p3a7"', '    drift_check(plan, {**P3A7_DRIFT_RULES, **P3A3_DRIFT_RULES})\n    return {"result": "PASS", "mode": "p3a7"'),
    ("p3a7: the mode ignores the mirror rules", 'drift_check(plan, P3A7_DRIFT_RULES)', 'drift_check(plan, {})'),
    ("p3a7: the topic mirror rule removed", ',\n                    "aws_sns_topic.alerts": {"fields": ["policy"], "policy_mirror": "aws_sns_topic_policy.alerts"}}', '}'),
    ("p3a7: the role mirror rule allows more fields", '"aws_iam_role.scheduler": {"fields": ["inline_policy"],', '"aws_iam_role.scheduler": {"fields": ["inline_policy", "description"],'),
    ("p3c0: the mode accepts the mirrors", '    drift_check(plan, {})\n    return {"result": "PASS", "mode": "p3c0"', '    drift_check(plan, P3A7_DRIFT_RULES)\n    return {"result": "PASS", "mode": "p3c0"'),
    ("p3a6: the mode accepts the mirrors", '    drift_check(plan, {})\n    return {"result": "PASS", "mode": "p3a6"', '    drift_check(plan, P3A7_DRIFT_RULES)\n    return {"result": "PASS", "mode": "p3a6"'),
    ("mirror: the grant may change", 'changed == {field} and policy_change.get("actions") == ["no-op"] and\n', 'changed == {field} and\n'),
    ("mirror: the grant change unbound", '                  policy_change.get("before") == policy_change.get("after") == policy, "PG4 mirror separate-policy binding")', '                  True, "PG4 mirror separate-policy binding")'),
    ("mirror: more than one inline policy", 'isinstance(new, list) and len(old) == len(new) == 1 and', 'isinstance(new, list) and len(old) >= 1 and len(new) >= 1 and'),
    ("mirror: inline keys", 'isinstance(item, dict) and set(item) == {"name", "policy"} and item["name"]', 'isinstance(item, dict) and item["name"]'),
    ("mirror: inline name", ' and item["name"] == policy.get("name") for item in old + new)', ' for item in old + new)'),
    ("mirror: the role of the grant", '                      policy.get("role") == after.get("name"), "PG4 mirror inline binding")', '                      True, "PG4 mirror inline binding")'),
    ("mirror: any statement ids", '                  [statement.get("Sid") for statement in stored["Statement"]] == [*P3C0_POLICIES[policy_address], P3C0_NEW_SID[policy_address]] and\n', ''),
    ("mirror: any previous document", 'strict_json(old) == {**stored, "Statement": stored["Statement"][:-1]}, "PG4 mirror previous value"', 'True, "PG4 mirror previous value"'),
    ("mirror: a document with more keys", 'isinstance(stored, dict) and set(stored) == {"Version", "Statement"} and', 'isinstance(stored, dict) and'),
    # PG0 provider configurations (#150): each condition the whole-guard mutants cannot tell apart.
    ("provider: any AWS alias", 'not any(key.startswith("aws.") and key != US_EAST_1_PROVIDER_KEY for key in providers)', 'True'),
    ("provider: the us-east-1 alias is required", 'check(not aliased or (isinstance(us_east_1, dict) and', 'check((isinstance(us_east_1, dict) and'),
    ("provider: any us-east-1 alias settings", '{key: value for key, value in us_east_1.items() if key != "version_constraint"} == US_EAST_1_PROVIDER and', 'True and'),
    ("provider: any us-east-1 version constraint", 'us_east_1.get("version_constraint") == aws.get("version_constraint")), "PG0 us-east-1 provider config"', 'True), "PG0 us-east-1 provider config"'),
    ("provider: other resources on the alias", 'check(bound == US_EAST_1_RESOURCES, "PG0 us-east-1 provider scope")', 'check(bound <= US_EAST_1_RESOURCES, "PG0 us-east-1 provider scope")'),
    ("provider: ACM blocks off the alias", 'check(bound == US_EAST_1_RESOURCES, "PG0 us-east-1 provider scope")', 'check(bound >= US_EAST_1_RESOURCES, "PG0 us-east-1 provider scope")'),
    ("provider: without the alias, a resource names it", 'check(not bound and not US_EAST_1_RESOURCES & set(configuration)', 'check(not US_EAST_1_RESOURCES & set(configuration)'),
    ("provider: without the alias, ACM on the default provider", 'check(not bound and not US_EAST_1_RESOURCES & set(configuration)', 'check(not bound'),
    ("spot-mixed: the mode has no entry", 'elif mode == "spot-mixed":', 'elif mode == "never":'),
    ("spot-mixed: the drift check skipped", 'spotmix_night(plan, prior_managed), prior_managed, read_back)\n    drift_check(settled)\n',
     'spotmix_night(plan, prior_managed), prior_managed, read_back)\n'),
    ("spot-mixed: the mode accepts the mirrors", 'spotmix_night(plan, prior_managed), prior_managed, read_back)\n    drift_check(settled)',
     'spotmix_night(plan, prior_managed), prior_managed, read_back)\n    drift_check(settled, P3A7_DRIFT_RULES)'),
    ("spot-mixed: the desired drift not taken out", 'settled = p3c1_desired(spotmix_night(plan, prior_managed), prior_managed, read_back)', 'settled = spotmix_night(plan, prior_managed)'),
    ("spot-mixed: the night drift not taken out", 'p3c1_desired(spotmix_night(plan, prior_managed), ', 'p3c1_desired(plan, '),
    ("spot-mixed: every drift taken out with the night ones", 'if not any(drift is entry for entry in night)]', 'if False]'),
    ("spot-mixed: the night rule on any address", 'drift.get("address") in SPOTMIX_NIGHT]', 'drift.get("address") is not None]'),
    ("spot-mixed: a night drift to any value", ' and (before.get(field), after.get(field)) == (1, 0),', ','),
    ("spot-mixed: a night drift of more fields", '{key for key in set(before) | set(after) if before.get(key) != after.get(key)} == {field} and ', ''),
    ("spot-mixed: the group planned off rest", ' and after.get("desired_capacity") == 0, "SPOTMIX group desired"', ', "SPOTMIX group desired"'),
    ("spot-mixed: the hosts read for one only", '.get("instance_state"), prior_managed["aws_db_instance.demo"].get("values", {}).get("status")) == ("stopped", "stopped")',
     '.get("instance_state"), "stopped") == ("stopped", "stopped")'),
    ("spot-mixed: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "SPOTMIX")\n', ''),
    ("spot-mixed: the planned values not compared", '    planned_check(plan, managed, "SPOTMIX")\n', ''),
    ("spot-mixed: the template not read", '    spotmix_template(managed, prior)\n', ''),
    ("spot-mixed: the group not read", '    spotmix_group(managed, prior)\n', ''),
    ("spot-mixed: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "SPOTMIX existing changed "',
     'check(change.get("before") == change.get("after"), "SPOTMIX existing changed "'),
    ("spot-mixed: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "SPOTMIX existing',
     'check(not managed[address].get("previous_address") and not change.get("importing"), "SPOTMIX existing'),
    ("spot-mixed: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "SPOTMIX existing', 'and not change.get("importing"), "SPOTMIX existing'),
    ("spot-mixed: an existing resource imported", ' and not change.get("importing"), "SPOTMIX existing unknown/moved"', ', "SPOTMIX existing unknown/moved"'),
    ("spot-mixed: the template bound to the plan only", 'check(isinstance(before, dict) and before == prior[SPOTMIX_TEMPLATE].get("values") and', 'check(isinstance(before, dict) and'),
    ("spot-mixed: the group bound to the plan only", 'check(isinstance(before, dict) and before == prior[SPOTMIX_GROUP].get("values") and', 'check(isinstance(before, dict) and'),
    ("spot-mixed: any template version before", 'check(before.get("latest_version") == SPOTMIX_VERSION and ', 'check('),
    ("spot-mixed: the template keeps a market", ' and after.get("instance_market_options") in SPOTMIX_EMPTY, "SPOTMIX template market"', ', "SPOTMIX template market"'),
    ("spot-mixed: a max price", 'check(distribution[0].get("spot_max_price") in SPOTMIX_EMPTY and ', 'check('),
    ("spot-mixed: the specification of another template", 'and specification[0].get("launch_template_id") == template[0]["id"] and specification[0].get("version") is None',
     'and specification[0].get("version") is None'),
    ("spot-mixed: a known version in the specification", ' and specification[0].get("version") is None\n', '\n'),
    ("spot-mixed: the version left known", 'check(SPOTMIX_UNKNOWN in unknown and ', 'check('),
    ("spot-mixed: the group already on a policy", '\n          and before.get("mixed_instances_policy") in SPOTMIX_EMPTY and after.get("launch_template") == template, "SPOTMIX group template reference"',
     '\n          and after.get("launch_template") == template, "SPOTMIX group template reference"'),
    ("spot-bundle: the mode has no entry", 'elif mode == "spot-bundle":', 'elif mode == "never":'),
    ("spot-bundle: no read-back taken", '"p3c5", "spot-mixed", "spot-bundle", "p3c6", "p3c7", "p3c9", "p3c8", "spot-alerts", "release-workflow", "cognito")', '"p3c5", "spot-mixed", "p3c6", "p3c7", "p3c9", "p3c8", "spot-alerts", "release-workflow", "cognito")'),
    ("spot-bundle: the drift check skipped", '    settled = p3c1_desired(plan, prior_managed, read_back)\n    drift_check(settled)\n    desired = prior_managed[P3C1_DESIRED]["values"]\n    return {"result": "PASS", "mode": "spot-bundle"',
     '    settled = p3c1_desired(plan, prior_managed, read_back)\n    desired = prior_managed[P3C1_DESIRED]["values"]\n    return {"result": "PASS", "mode": "spot-bundle"'),
    ("spot-bundle: the mode accepts the mirrors", '    drift_check(settled)\n    desired = prior_managed[P3C1_DESIRED]["values"]\n    return {"result": "PASS", "mode": "spot-bundle"',
     '    drift_check(settled, P3A7_DRIFT_RULES)\n    desired = prior_managed[P3C1_DESIRED]["values"]\n    return {"result": "PASS", "mode": "spot-bundle"'),
    ("spot-bundle: the desired drift not taken out", '    bundle_outputs(plan, old, new)\n    settled = p3c1_desired(plan, prior_managed, read_back)\n', '    bundle_outputs(plan, old, new)\n    settled = plan\n'),
    ("spot-bundle: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "BUNDLE")\n', ''),
    ("spot-bundle: the planned values not compared", '    planned_check(plan, managed, "BUNDLE")\n', ''),
    ("spot-bundle: the outputs not read", '    bundle_outputs(plan, old, new)\n', ''),
    ("spot-bundle: more than the exact updates change", 'check(changed == {BUNDLE_OBJECT, BUNDLE_TEMPLATE, BUNDLE_GROUP} | measured, "BUNDLE exact updates")', 'check(changed >= {BUNDLE_OBJECT, BUNDLE_TEMPLATE, BUNDLE_GROUP} | measured, "BUNDLE exact updates")'),
    ("spot-bundle: the measurement updates not expected", 'check(changed == {BUNDLE_OBJECT, BUNDLE_TEMPLATE, BUNDLE_GROUP} | measured, "BUNDLE exact updates")', 'check(changed == {BUNDLE_OBJECT, BUNDLE_TEMPLATE, BUNDLE_GROUP}, "BUNDLE exact updates")'),
    ("spot-bundle: the switch of the source not read", 'BUNDLE_MEASURED if (bundle_measurement_switch() if measurement is None else measurement) else frozenset()', 'BUNDLE_MEASURED if (True if measurement is None else measurement) else frozenset()'),
    ("spot-bundle: the switch read as on", '    return values == ["true"]\n', '    return True\n'),
    ("spot-bundle: the switch any one value", 'check(values in (["true"], ["false"]), "BUNDLE measurement switch")', 'check(len(values) == 1, "BUNDLE measurement switch")'),
    ("spot-bundle: the measurement not judged", '    if measured:\n        bundle_measurement(', '    if False:\n        bundle_measurement('),
    ("spot-bundle: any measurement template version", 'check(before.get("latest_version") == before.get("default_version") == BUNDLE_MEASURE_VERSION and ', 'check(before.get("latest_version") == before.get("default_version") and '),
    ("spot-bundle: any measurement default version", 'before.get("latest_version") == before.get("default_version") == BUNDLE_MEASURE_VERSION', 'before.get("latest_version") == BUNDLE_MEASURE_VERSION'),
    ("spot-bundle: another measurement template", ' and before.get("name") == BUNDLE_MEASURE_NAME\n', '\n'),
    ("spot-bundle: the measurement template without Spot", '          and before.get("instance_market_options") == SPOTMIX_MARKET and isinstance(before.get("iam_instance_profile"), list)', '          and isinstance(before.get("iam_instance_profile"), list)'),
    ("spot-bundle: the measurement template on another profile", '\n          and [entry.get("name") if isinstance(entry, dict) else None for entry in before["iam_instance_profile"]] == [BUNDLE_MEASURE_NAME]\n', '\n'),
    ("spot-bundle: the measurement template is the production one", 'before["id"] not in ("", production["id"])', 'before["id"] != ""'),
    ("spot-bundle: no measurement template id", 'before["id"] not in ("", production["id"])', 'before["id"] != production["id"]'),
    ("spot-bundle: the measurement type its own", 'BUNDLE_MEASURE_OWN = frozenset({"arn", ', 'BUNDLE_MEASURE_OWN = frozenset({"instance_type", "block_device_mappings", "arn", '),
    ("spot-bundle: the production loader on the measurement target", '\n          and all(theirs[prefix] != own[prefix] for prefix in BUNDLE_MEASURE_LINES), "BUNDLE measurement loader target")', ', "BUNDLE measurement loader target")'),
    ("spot-bundle: the measurement loader longer", 'check(len(lines) == len(production_lines) and all(', 'check(all('),
    ("spot-bundle: the measurement group sizes", 'check((group.get("min_size"), group.get("desired_capacity"), group.get("max_size")) == BUNDLE_MEASURE_SIZES and ', 'check('),
    ("spot-bundle: another measurement group", ' and group.get("name") == BUNDLE_MEASURE_NAME\n', '\n'),
    ("spot-bundle: the measurement group rebalances or refreshes", '\n          and (group.get("capacity_rebalance"), group.get("instance_refresh")) == (False, []) and ', '\n          and '),
    ("spot-bundle: the measurement group on a policy", ' and group.get("mixed_instances_policy") in SPOTMIX_EMPTY,\n          "BUNDLE measurement group settings")', ',\n          "BUNDLE measurement group settings")'),
    ("spot-bundle: the measurement group with more references", 'check(isinstance(new, list) and len(new) == 1 and isinstance(new[0], dict) and ', 'check(isinstance(new, list) and isinstance(new[0], dict) and '),
    ("spot-bundle: the measurement next version known", ' and new[0].get("version") is None\n', '\n'),
    ("spot-bundle: the measurement reference beyond the version", '\n          and {key: value for key, value in new[0].items() if key != "version"} == {"id": before["id"], "name": BUNDLE_MEASURE_NAME}, "BUNDLE measurement group next version")', ', "BUNDLE measurement group next version")'),
    ("spot-bundle: a prior resource left out", 'check(set(managed) == set(prior_managed), "BUNDLE all prior resources represented")', 'check(set(managed) <= set(prior_managed), "BUNDLE all prior resources represented")'),
    ("spot-bundle: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "BUNDLE existing changed "',
     'check(change.get("before") == change.get("after"), "BUNDLE existing changed "'),
    ("spot-bundle: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "BUNDLE existing',
     'check(not managed[address].get("previous_address") and not change.get("importing"), "BUNDLE existing'),
    ("spot-bundle: an update imported", 'check(change.get("actions") == ["update"] and not change.get("importing") and not resource.get("previous_address"), "BUNDLE update in place "',
     'check(change.get("actions") == ["update"] and not resource.get("previous_address"), "BUNDLE update in place "'),
    ("spot-bundle: an update moved", ' and not resource.get("previous_address"), "BUNDLE update in place "', ', "BUNDLE update in place "'),
    ("spot-bundle: an update bound to the plan only", 'check(isinstance(before, dict) and before == prior[address].get("values") and isinstance(after, dict), "BUNDLE not bound',
     'check(isinstance(before, dict) and isinstance(after, dict), "BUNDLE not bound'),
    ("spot-bundle: more unknown leaves", 'check(unknown_leaves(change.get("after_unknown")) == unknown, "BUNDLE unknown "', 'check(unknown_leaves(change.get("after_unknown")) >= unknown, "BUNDLE unknown "'),
    ("spot-bundle: the object changes more", 'check(p3a2_changed_keys(before, after) == {"source_hash", "version_id"}, "BUNDLE object changed fields")',
     'check(p3a2_changed_keys(before, after) >= {"source_hash", "version_id"}, "BUNDLE object changed fields")'),
    ("spot-bundle: the digest before not read", 'for value in digests), "BUNDLE object digest")', 'for value in digests[1:]), "BUNDLE object digest")'),
    ("spot-bundle: a digest in capitals", 'and re.fullmatch(r"[0-9a-f]{64}", value) for value in digests)', 'and re.fullmatch(r"[0-9a-fA-F]{64}", value) for value in digests)'),
    ("spot-bundle: the version null", 'and before["version_id"] not in ("", "null"), "BUNDLE object version")', 'and before["version_id"] != "", "BUNDLE object version")'),
    ("spot-bundle: another object", 'check({key: before.get(key) for key in BUNDLE_FIXED} == BUNDLE_FIXED and isinstance', 'check(isinstance'),
    ("spot-bundle: no bucket", ' and before["bucket"] != "", "BUNDLE object identity")', ', "BUNDLE object identity")'),
    ("spot-bundle: loose base64", 'base64.b64decode(user_data, validate=True)', 'base64.b64decode(user_data)'),
    ("spot-bundle: a pin line anywhere", "check([line for line in lines if line.startswith(prefix)] == [prefix + '\"' + bundle[field] + '\"'], \"BUNDLE loader pin \"",
     "check(prefix + '\"' + bundle[field] + '\"' in lines, \"BUNDLE loader pin \""),
    ("spot-bundle: the loader not read", '    bundle_loader(before["user_data"], bundle)\n', ''),
    ("spot-bundle: the template changes more", 'check(p3a2_changed_keys(before, after) == {"latest_version", "user_data"}, "BUNDLE template changed fields")',
     'check(p3a2_changed_keys(before, after) >= {"latest_version", "user_data"}, "BUNDLE template changed fields")'),
    ("spot-bundle: any template version before", 'check(before.get("latest_version") == BUNDLE_TEMPLATE_VERSION and ', 'check('),
    ("spot-bundle: another template", ' and before.get("name") == SPOTMIX_NAME and ', ' and '),
    ("spot-bundle: the template requests Spot", ' and before.get("instance_market_options") in SPOTMIX_EMPTY\n', '\n'),
    ("spot-bundle: no template id", 'and isinstance(before.get("id"), str) and before["id"] != "" and ', 'and isinstance(before.get("id"), str) and '),
    ("spot-bundle: the group changes more", 'check(p3a2_changed_keys(before, after) == {"mixed_instances_policy"}, "BUNDLE group changed fields")',
     'check(p3a2_changed_keys(before, after) >= {"mixed_instances_policy"}, "BUNDLE group changed fields")'),
    ("spot-bundle: any group capacity", 'check(before.get("desired_capacity") in (0, 1), "BUNDLE group desired")', 'check(True, "BUNDLE group desired")'),
    ("spot-bundle: the group kept on a template", '\n          and before.get("launch_template") in SPOTMIX_EMPTY, "BUNDLE group settings")', ', "BUNDLE group settings")'),
    ("spot-bundle: another distribution", 'check(isinstance(distribution, dict) and {key: distribution.get(key) for key in SPOTMIX_DISTRIBUTION} == SPOTMIX_DISTRIBUTION\n          and ', 'check('),
    ("spot-bundle: other types", '\n          and isinstance(overrides, list) and [entry.get("instance_type") if isinstance(entry, dict) else None for entry in overrides] == SPOTMIX_TYPES, "BUNDLE group policy")',
     ', "BUNDLE group policy")'),
    ("spot-bundle: the group on another template", 'old == {"launch_template_id": template, "launch_template_name": SPOTMIX_NAME, "version": str(BUNDLE_TEMPLATE_VERSION)}',
     'old.get("version") == str(BUNDLE_TEMPLATE_VERSION)'),
    ("spot-bundle: the next version known", 'and new.get("version") is None and set(new) <= BUNDLE_SPEC, "BUNDLE group next version")', 'and set(new) <= BUNDLE_SPEC, "BUNDLE group next version")'),
    ("spot-bundle: the specification with more", ' and set(new) <= BUNDLE_SPEC, "BUNDLE group next version")', ', "BUNDLE group next version")'),
    ("spot-bundle: the policy beyond the version not compared", 'check(bundle_policy(before) == bundle_policy(after), "BUNDLE group policy beyond the version")', 'check(True, "BUNDLE group policy beyond the version")'),
    ("spot-bundle: the template version output not read", ' and template.get("before") == BUNDLE_TEMPLATE_VERSION\n', '\n'),
    ("spot-bundle: the version output before not read", ' and version.get("before") == old["version_id"]\n', '\n'),
    ("spot-bundle: the digest output not read", 'and (digest.get("before"), digest.get("after")) == (old["source_hash"], new["source_hash"])\n', '\n'),
    ("spot-bundle: the digest output unknown", '\n          and digest.get("after_unknown") is False, "BUNDLE digest output")', ', "BUNDLE digest output")'),
    ("spot-bundle: other outputs change", 'value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown")\n              for name, value in outputs.items() if name not in BUNDLE_OUTPUTS',
     'value.get("actions") == ["no-op"]\n              for name, value in outputs.items() if name not in BUNDLE_OUTPUTS'),
    ("spot-bundle: the planned digest not read", '\n          and planned.get(BUNDLE_DIGEST_OUTPUT, {}).get("value") == new["source_hash"], "BUNDLE planned outputs")', ', "BUNDLE planned outputs")'),
    ("cognito: the mode has no entry", 'elif mode == "cognito":', 'elif mode == "never":'),
    ("cognito: the drift check skipped", '    drift_check(rest, rules)\n    desired = ', '    desired = '),
    ("cognito: the mode accepts the mirrors", 'drift_check(rest, rules)\n    desired = ', 'drift_check(rest, {**rules, **P3A7_DRIFT_RULES})\n    desired = '),
    ("cognito: the desired drift not taken out", '    rest = p3c1_desired(plan, prior_managed, read_back)\n', '    rest = plan\n    p3c1_desired(plan, prior_managed, read_back)\n'),
    ("cognito: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "COGNITO")\n', ''),
    ("cognito: the planned values not compared", '    planned_check(plan, managed, "COGNITO")\n', ''),
    ("cognito: a Cognito data source in the state", 'address.startswith(("aws_cognito_", "data.aws_cognito_"))', 'address.startswith("aws_cognito_")'),
    ("cognito: an existing value other than the state", 'check(change.get("before") == change.get("after") == resource.get("values"), "COGNITO existing changed "', 'check(change.get("before") == change.get("after"), "COGNITO existing changed "'),
    ("cognito: an existing resource turned unknown", 'check(not change.get("after_unknown") and not managed[address].get("previous_address") and not change.get("importing"), "COGNITO existing',
     'check(not managed[address].get("previous_address") and not change.get("importing"), "COGNITO existing'),
    ("cognito: an existing resource moved", 'and not managed[address].get("previous_address") and not change.get("importing"), "COGNITO existing', 'and not change.get("importing"), "COGNITO existing'),
    ("cognito: an existing resource imported", ' and not change.get("importing"), "COGNITO existing unknown/moved"', ', "COGNITO existing unknown/moved"'),
    ("cognito: a create from the state", 'check(change.get("actions") == ["create"] and change.get("before") is None and not change.get("importing")', 'check(change.get("actions") == ["create"] and not change.get("importing")'),
    ("cognito: a create imported", 'and change.get("before") is None and not change.get("importing")\n              and not managed', 'and change.get("before") is None\n              and not managed'),
    ("cognito: a create moved", '\n              and not managed[address].get("previous_address"), "COGNITO create "', ', "COGNITO create "'),
    ("cognito: any configuration mode", 'check(block.get("mode") == "managed" and block.get("provider_config_key")', 'check(block.get("provider_config_key")'),
    ("cognito: any provider", 'block.get("provider_config_key") == "aws" and "count_expression"', '"count_expression"'),
    ("cognito: a count", ' and "count_expression" not in block\n', '\n'),
    ("cognito: for_each on a single resource", '\n              and (base in COGNITO_FOR_EACH) == ("for_each_expression" in block)', ''),
    ("cognito: any for_each", '\n              and exporter.canonical_refs((block.get("for_each_expression") or {}).get("references", [])) == COGNITO_FOR_EACH.get(base, [])', ''),
    ("cognito: a reference with a constant", 'set(expression) == {"references"} and exporter.canonical_refs(expression["references"]) == references,\n                  "COGNITO reference "',
     'exporter.canonical_refs(expression.get("references", [])) == references,\n                  "COGNITO reference "'),
    ("cognito: an output reference with a constant", 'set(expression) == {"references"} and exporter.canonical_refs(expression["references"]) == references,\n              "COGNITO output reference "',
     'exporter.canonical_refs(expression.get("references", [])) == references,\n              "COGNITO output reference "'),
    ("cognito: an existing output may change its value", 'check(value.get("actions") == ["no-op"] and value.get("before") == value.get("after") and not value.get("after_unknown"), "COGNITO existing',
     'check(value.get("actions") == ["no-op"] and not value.get("after_unknown"), "COGNITO existing'),
    ("cognito: an existing output may turn unknown", ' and not value.get("after_unknown"), "COGNITO existing output changed "', ', "COGNITO existing output changed "'),
    ("PG0: the runtime directory left out of the uncommitted source check", '"--", DEMO_PATH, RUNTIME_PATH) == ""', '"--", DEMO_PATH) == ""'),
    ("api: the modes have no entry", '    elif mode in API_ARGUMENTS:\n        validator', '    elif mode == "never":\n        validator'),
    ("api: the read-backs not taken", '        elif argv[1] in API_ARGUMENTS:\n            result = gate(', '        elif argv[1] == "never":\n            result = gate('),
    ("api: the argument count not checked", ' or len(argv) != (6 if argv[1] in read_back_modes else 5 + len(API_ARGUMENTS.get(argv[1], ())))',
     ' or (argv[1] not in API_ARGUMENTS and len(argv) != (6 if argv[1] in read_back_modes else 5))'),
    ("api: the release service posture not bound to its update", '        return api_release_posture(plan, posture)\n', '        return plan\n'),
    ("api: the service posture taken out for every mode", 'if mode in ("api-release", "api-rollback"):', 'if True:'),
    ("api: settle judged without the refresh-only view", '        return api_refresh_view(plan)\n', '        return plan\n'),
    ("api: the state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, label)\n    return managed, prior_managed\n', '    return managed, prior_managed\n'),
    ("api: the release desired drift not taken out", '    settled = p3c1_desired(plan, prior_managed, read_back[0])\n', '    settled = plan\n    p3c1_desired(plan, prior_managed, read_back[0])\n'),
    ("api: the release marker drift not taken out", 'drift, settled = api_take_drift(settled, API_PENDING, "API release pending")', 'drift, _ = api_take_drift(settled, API_PENDING, "API release pending")'),
    ("api: the release drift check skipped", '    drift_check(settled, rules)\n', ''),
    ("api: the release tail not checked", '    cutover_tail(plan, managed, "API release")\n', ''),
    ("api: the rollback tail not checked", '    cutover_tail(plan, managed, "API rollback")\n', ''),
    ("api: the rollback desired drift may change its SHA", 'api_parameter_drift(drift, desired, rollback_sha, rollback_sha, "API rollback desired")',
     'api_parameter_drift(drift, desired, drift.get("change", {}).get("before", {}).get("value"), rollback_sha, "API rollback desired")'),
    ("api: the rollback drift check skipped", '        api_parameter_drift(drift, desired, rollback_sha, rollback_sha, "API rollback desired")\n    drift_check(settled)\n',
     '        api_parameter_drift(drift, desired, rollback_sha, rollback_sha, "API rollback desired")\n'),
    ("api: the converged state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "API converged")\n', ''),
    ("api: the converged tail not checked", '    cutover_tail(plan, managed, "API converged")\n', ''),
    ("api: the converged drift check skipped", '    drift_check(plan)  # nothing beyond the allow-list: no parameter drifts here\n', '\n'),
    ("api: the settle state P3-c left not read", '    p3c_state(prior_managed, rendered, ignores, "API settle")\n', ''),
    ("api: the settle marker transition not required", '((P3C1_DESIRED, desired, previous), (P3C1_LAST_GOOD, last_good, previous), (API_PENDING, pending, release_sha))',
     '((P3C1_DESIRED, desired, previous), (P3C1_LAST_GOOD, last_good, previous))'),
    ("api: the settle drift check skipped", '    drift_check(rest)\n    return {"result": "PASS", "mode": "api-settle"', '    return {"result": "PASS", "mode": "api-settle"'),
]


def message_code(message):
    """The fixed text of a check code: a constant, a constant followed by values, or the shared cutover
    checks' `label + " text" ...`, which read as "<label> text"."""
    parts = []
    while isinstance(message, ast.BinOp):
        parts.append(message.right)
        message = message.left
    if isinstance(message, ast.Constant):
        return message.value
    if isinstance(message, ast.Name) and message.id == "label" and parts and isinstance(parts[-1], ast.Constant):
        return "<label>" + parts[-1].value
    return None


# How one isolated mutant run ended. Any other exit status (an exception
# outside the suite, a signal) means the run itself broke. RUN_KILLED_ALONE is
# RUN_KILLED reached by the mutant's recorded killer test run alone.
RUN_PASSED, RUN_KILLED, RUN_ERRORED, RUN_KILLED_ALONE = 10, 11, 12, 13
KILLED_STATUSES = (RUN_KILLED, RUN_KILLED_ALONE)
# For each mutant, the test that failed first when every mutant last ran the
# whole suite (--mutation --record-killers). Only an order: a mutant runs its
# recorded killer alone first, and the whole suite when that does not kill it.
KILLERS = HERE / "cold-standby-plan-gate.killers.json"
KILLERS_FORMAT = 1

# -- The copies two roles keep of their policies, after a PAY.JP step (api-release, cognito) --------
EXECUTION_ROLE, HOST_ROLE = "aws_iam_role.ecs_task_execution", "aws_iam_role.ec2"
PAYJP_ROLE_NAMES = {EXECUTION_ROLE: "ec-portfolio-demo-ecs-task-execution", HOST_ROLE: "ec-portfolio-demo-ec2"}
PAYJP_PREFIX = "arn:aws:ssm:ap-northeast-1:000000000000:parameter/ec-portfolio/demo/"
PAYJP_PARAMETER_NAMES = {
    "aws_ssm_parameter.payjp_secret_key[0]": "payjp/secret-key", "aws_ssm_parameter.payjp_webhook_token[0]": "payjp/webhook-token"}
# How many of them each stage has.
PAYJP_STAGE_PARAMETERS = {"off": 0, "parameters": 2, "on": 2}
# (the stage before, the stage of the state, the roles whose policies the step between them changes); the steps to and from
# on change the task template alone.
PAYJP_STEPS = (("off", "parameters", (HOST_ROLE, EXECUTION_ROLE)), ("parameters", "off", (HOST_ROLE, EXECUTION_ROLE)))


def payjp_documents(stage):
    """{role: {policy address: (name, document)}} as iam.tf, ecs_application.tf and payjp.tf render them at a stage, MOCK
    values. Written out here, not taken from the gate."""
    named = lambda *names: [PAYJP_PREFIX + name for name in names]
    allow = lambda sid, action, resources: {"Sid": sid, "Effect": "Allow", "Action": action, "Resource": resources}
    document = lambda *statements: {"Version": "2012-10-17", "Statement": list(statements)}
    secrets, stored = named("payjp/secret-key", "payjp/webhook-token"), named("db/master-password", "app/auth-jwt-secret")
    state = named(*("runtime/" + name for name in ("db-host", "db-port", "db-name", "db-username", "cors-allowed-origins")),
                  "deploy/desired-image-sha", "deploy/last-known-good-image-sha")
    pull = document(allow("GetEcrAuthorizationToken", "ecr:GetAuthorizationToken", "*"), allow("PullDemoApiImage", ["ecr:BatchGetImage"], "MOCK-repository"))
    return {
        EXECUTION_ROLE: {
            "aws_iam_role_policy.ecs_task_execution_ecr_pull": ("ecr-image-pull", pull),
            "aws_iam_role_policy.ecs_task_execution_runtime_secrets": ("runtime-secrets-read", document(
                allow("ReadApiRuntimeSecrets", "ssm:GetParameters", stored + ([] if stage == "off" else secrets)))),
            "aws_iam_role_policy.ecs_task_execution_logs": ("api-task-logs-write", document(allow("WriteApiTaskLogs", ["logs:CreateLogStream"], "MOCK-log-group"))),
        },
        HOST_ROLE: {
            "aws_iam_role_policy.ec2_session_manager": ("session-manager-core", document(allow("RegisterManagedInstance", "ssm:UpdateInstanceInformation", "*"))),
            "aws_iam_role_policy.ec2_runtime_deployment": ("runtime-deployment-read", document(
                *pull["Statement"], allow("ReadDemoApplicationSecrets", "ssm:GetParameter", stored + ([] if stage == "off" else secrets)))),
            "aws_iam_role_policy.ec2_deployment_state": ("deployment-state", document(
                allow("ReadDeploymentState", "ssm:GetParameter", state), allow("RecordLastKnownGoodImage", "ssm:PutParameter", state[-1]))),
            "aws_iam_role_policy.ec2_origin_tls_backup": ("origin-tls-backup", document(allow("ReadWriteOriginTlsArchive", ["s3:GetObject"], "MOCK-archive"))),
            "aws_iam_role_policy.ec2_origin_verification": ("origin-verification-read", document(
                allow("ReadOriginVerificationToken", "ssm:GetParameter", named("origin/verify-token")[0]))),
            "aws_iam_role_policy.ec2_acme_dns_route53": ("acme-dns-route53", document(allow("PollDnsChange", "route53:GetChange", "MOCK-change"))),
        }}


def payjp_copy(role, stage):
    """The role's inline_policy at a stage, as AWS lists it."""
    return [{"name": name, "policy": json.dumps(document)} for name, document in payjp_documents(stage)[role].values()]


def payjp_put(plan, address, values):
    """A refreshed resource the plan leaves as it is, in place of the one of that address or added. A refresh-only plan
    has neither changes nor planned resources, and gets neither."""
    kind, name = address.split("[")[0].split(".")
    entry = lambda **rest: {"address": address, "mode": "managed", "type": kind, "name": name, **copy.deepcopy(rest)}
    others = lambda items: [item for item in items if item["address"] != address]
    prior, planned = plan["prior_state"]["values"]["root_module"], plan.get("planned_values", {}).get("root_module", {})
    prior["resources"] = others(prior["resources"]) + [entry(values=values)]
    if "resource_changes" in plan:
        plan["resource_changes"] = others(plan["resource_changes"]) + [entry(change={"actions": ["no-op"], "before": values, "after": values, "after_unknown": {}})]
    if "resources" in planned:
        planned["resources"] = others(planned["resources"]) + [entry(values=values)]


def payjp_state(plan, stage):
    """The plan on the state of a PAY.JP stage: its secrets, the template's provider, and the two roles with their policies and
    their copies."""
    if stage == "on":
        payjp_put(plan, "aws_ecs_task_definition.api_template", {"container_definitions": json.dumps([
            {"name": "valkey", "environment": []}, {"name": "api", "environment": [{"name": "APP_PAYMENT_PROVIDER", "value": "payjp"}]}])})
    for address in list(PAYJP_PARAMETER_NAMES)[:PAYJP_STAGE_PARAMETERS[stage]]:
        payjp_put(plan, address, {"name": "/ec-portfolio/demo/" + PAYJP_PARAMETER_NAMES[address], "version": 1})
    for role, policies in payjp_documents(stage).items():
        name = PAYJP_ROLE_NAMES[role]
        for address, (policy, document) in policies.items():
            payjp_put(plan, address, {"id": name + ":" + policy, "name": policy, "role": name, "policy": json.dumps(document)})
        payjp_put(plan, role, {"id": name, "name": name, "tags": {"Name": name}, "inline_policy": payjp_copy(role, stage)})
    return plan


def payjp_left(plan, previous, *roles):
    """The drift the step from `previous` leaves in the next plan: the recorded copy of each role is still that stage's."""
    for role in roles:
        values = copy.deepcopy(prior_entry(plan, role)["values"])
        plan["resource_drift"] = plan["resource_drift"] + [{"address": role, "mode": "managed", "type": "aws_iam_role", "name": role.split(".")[1], "change": {
            "actions": ["update"], "before": {**copy.deepcopy(values), "inline_policy": payjp_copy(role, previous)}, "after": values, "after_unknown": {}}}]
    return plan


def payjp_only(stage, previous=None, *roles):
    """Only the state of a stage and the drift of a step to it, for the rule by itself."""
    plan = {"prior_state": {"values": {"root_module": {"resources": []}}}, "resource_changes": [], "resource_drift": [],
            "configuration": {"root_module": {"resources": [{"address": role, "mode": "managed", "expressions": {"name": {"constant_value": name}}}
                                                            for role, name in PAYJP_ROLE_NAMES.items()]}}}
    return payjp_left(payjp_state(plan, stage), previous, *roles)


class RolePolicyCopyTests(CutoverCase):
    """role_policy_copies: the drift a PAY.JP step leaves in two roles, in the first plan of another change. Three modes
    take it, for those two roles alone, and only between exactly the reviewed policies and the ones of the stage before."""
    MODES = {"api-release": (api_release_plan, lambda plan: api_judge("api-release", plan)),
             "spot-alerts": (spot_alerts_plan, lambda plan: G.validate_spot_alerts(plan, SOURCE_LIVE, GRANTS, P3C1_READ_BACK)),
             "cognito": (cognito_plan, lambda plan: G.validate_cognito(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS))}

    @staticmethod
    def rule(plan):
        """The rule and the drift check behind it, as each of the three modes runs them."""
        rules, copies = G.role_policy_copies(plan, {item["address"]: item for item in plan["prior_state"]["values"]["root_module"]["resources"]})
        G.drift_check(plan, rules)
        return copies

    def passes(self, call):
        try:
            return call()
        except G.Rejected as error:
            self.fail("valid plan rejected: %s" % error)

    def refused(self, plan, prefix):
        self.judge(lambda: self.rule(plan), prefix)

    def test_each_step_in_the_three_modes(self):
        for mode, (factory, validate) in self.MODES.items():
            for previous, stage, roles in PAYJP_STEPS:
                with self.subTest(mode=mode, step=(previous, stage)):
                    clean = self.passes(lambda: validate(payjp_state(factory(), stage)))
                    self.assertEqual((clean["result"], clean["mode"], "role_policy_copies" in clean), ("PASS", mode, False))
                    result = self.passes(lambda: validate(payjp_left(payjp_state(factory(), stage), previous, *roles)))
                    self.assertEqual(result, {**clean, "role_policy_copies": {"payjp_stage": stage, "roles": sorted(roles)}})

    def test_beside_the_drift_each_mode_takes_already(self):
        desired = lambda plan: api_parameter_drift(plan, DESIRED, API_OLD, 30)
        for mode, others in {"api-release": (desired,), "cognito": (desired_drift, backstop_drift), "spot-alerts": (desired_drift, backstop_drift)}.items():
            factory, validate = self.MODES[mode]
            with self.subTest(mode=mode):
                plan = payjp_left(payjp_state(factory(), "parameters"), "off", HOST_ROLE, EXECUTION_ROLE)
                plan["resource_drift"] = plan["resource_drift"] + [other(plan) for other in others]
                self.assertEqual(self.passes(lambda: validate(plan))["role_policy_copies"]["payjp_stage"], "parameters")

    def test_every_other_mode_still_refuses_it(self):
        api = {mode: (factory, lambda plan, mode=mode: api_judge(mode, plan)) for mode, factory in
               {"api-converged": api_converged_plan, "api-rollback": api_rollback_plan, "api-settle": api_settle_plan}.items()}
        later = {"p3c9": (p3c9_plan, lambda plan: G.validate_p3c9(plan, before_runtime_recovery(RENDERED_LIVE), GRANTS, P3C1_READ_BACK)),
                 "p3c8": (p3c8_plan, lambda plan: G.validate_p3c8(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK))}
        earlier = {mode: judged for mode, judged in posture_modes().items() if mode not in self.MODES}
        for mode, (factory, validate) in {**earlier, **later, **api}.items():
            with self.subTest(mode=mode):
                clean = outcome(lambda: validate(payjp_state(factory(), "parameters")))
                if mode not in earlier:
                    self.assertIsInstance(clean, dict, clean)
                moved = outcome(lambda: validate(payjp_left(payjp_state(factory(), "parameters"), "off", HOST_ROLE)))
                self.assertTrue(isinstance(moved, str) and moved.startswith("REJECT"), moved)
                if isinstance(clean, dict):
                    self.assertEqual(moved, "REJECT PG4 unexpected drift")

    def test_nothing_for_a_plan_without_such_a_drift(self):
        for stage in PAYJP_STAGE_PARAMETERS:
            self.assertEqual(self.passes(lambda: self.rule(payjp_only(stage))), {})
        # Not even the state is read: it can be one of no stage.
        self.assertEqual(self.passes(lambda: G.role_policy_copies({"resource_drift": []}, {})), ({}, {}))

    def test_one_role_alone_and_another_order_and_spacing(self):
        for previous, stage, roles in PAYJP_STEPS:
            for role in roles:
                with self.subTest(step=(previous, stage), role=role):
                    plan = payjp_only(stage, previous, role)
                    self.assertEqual(self.passes(lambda: self.rule(plan)), {"role_policy_copies": {"payjp_stage": stage, "roles": [role]}})
                    before = plan["resource_drift"][0]["change"]["before"]
                    before["inline_policy"] = [{**item, "policy": json.dumps(json.loads(item["policy"]), indent=2)} for item in reversed(before["inline_policy"])]
                    self.passes(lambda: self.rule(plan))

    @staticmethod
    def release_left(plan, *roles):
        """The drift the release-workflow apply leaves in the next plan: the recorded copy of each role lacks the policy it created.
        The roles and policies are put into the plan first, all three or none, as that apply leaves them."""
        for role, policies in G.RELEASE_ROLES.items():
            name = "ec-portfolio-demo-" + role.split(".")[1]
            documents = {address: {"name": policy, "policy": json.dumps({"Version": "2012-10-17", "Statement": [{"Sid": address}]})} for address, policy in policies.items()}
            payjp_put(plan, role, {"name": name, "inline_policy": list(documents.values())})
            for address, values in documents.items():
                payjp_put(plan, address, {**values, "role": name})
            if role in roles:
                values = prior_entry(plan, role)["values"]
                before = [item for address, item in documents.items() if address != G.RELEASE_ROLE_CREATED[role]]
                plan["resource_drift"].append({"address": role, "mode": "managed", "type": "aws_iam_role", "name": role.split(".")[1], "change": {
                    "actions": ["update"], "before": {**copy.deepcopy(values), "inline_policy": before}, "after": copy.deepcopy(values), "after_unknown": {}}})
        return plan

    def test_the_copies_the_adoption_of_api_release_leaves(self):
        base = lambda *roles: self.release_left({"resource_changes": [], "resource_drift": [], "prior_state": {"values": {"root_module": {"resources": []}}}}, *roles)
        self.assertEqual(self.passes(lambda: self.rule(base())), {})
        every = sorted(G.RELEASE_ROLES)
        for roles in ([role] for role in every):
            self.assertEqual(self.passes(lambda: self.rule(base(*roles))), {"role_policy_copies": {"release_roles": roles}})
        self.assertEqual(self.passes(lambda: self.rule(base(*every))), {"role_policy_copies": {"release_roles": every}})
        # Beside a PAY.JP step, each kind by its own rule.
        plan = self.release_left(payjp_only("parameters", "off", HOST_ROLE), *every)
        self.assertEqual(self.passes(lambda: self.rule(plan)), {"role_policy_copies": {"payjp_stage": "parameters", "roles": [HOST_ROLE], "release_roles": every}})
        for role in every:
            def edited(edit):
                plan = base(*every)
                edit(plan, next(drift for drift in plan["resource_drift"] if drift["address"] == role)["change"])
                return plan
            with self.subTest(role=role):
                other = {"name": "other", "policy": "{}"}
                self.refused(edited(lambda plan, change: change["before"]["inline_policy"].append(other)), "PG4 role policies previous value")
                self.refused(edited(lambda plan, change: change["before"].update(inline_policy=copy.deepcopy(change["after"]["inline_policy"][:-1]) + [other])), "PG4 role policies previous value")
                self.refused(edited(lambda plan, change: change["before"].update(name="other")), "PG4 unexpected drift fields")
                self.refused(edited(lambda plan, change: payjp_put(plan, "aws_iam_role_policy.other", {**other, "role": change["after"]["name"]})), "ROLECOPY reviewed policies " + role)
                self.refused(edited(lambda plan, change: resource(plan, G.RELEASE_ROLE_CREATED[role])["change"].update(actions=["update"])), "ROLECOPY policy not as reviewed")
        # Of the policies of the changed role only the created one may be missing from the copy.
        plan = base("aws_iam_role.github_backend_deploy")
        plan["resource_drift"][0]["change"]["before"]["inline_policy"] = copy.deepcopy(plan["resource_drift"][0]["change"]["after"]["inline_policy"][1:])
        self.refused(plan, "PG4 role policies previous value")

    def test_the_release_roles_are_the_ones_of_the_source(self):
        found = {role: {} for role in G.RELEASE_ROLES}
        for path in ORIGINAL.exporter.DEMO.glob("*.tf"):
            for address, body in re.findall(r'(?ms)^resource "aws_iam_role_policy" "(\w+)" \{\n(.*?)^\}', path.read_text(encoding="utf-8")):
                role = re.search(r"(?m)^  role\s*= (aws_iam_role\.\w+)", body)[1]
                if role in found:
                    found[role]["aws_iam_role_policy." + address] = re.search(r'(?m)^  name\s*= "([^"]+)"$', body)[1]
        self.assertEqual(found, G.RELEASE_ROLES)
        self.assertEqual({role: address for role, policies in found.items() for address in policies if address in RELEASE_SHAPE}, G.RELEASE_ROLE_CREATED)

    def test_the_policies_are_the_reviewed_ones(self):
        address, changed = "aws_iam_role_policy.ec2_origin_tls_backup", "runtime-deployment-read"
        name = PAYJP_ROLE_NAMES[HOST_ROLE]

        def edited(edit):
            """The state after `edit` of the separate policies, with the role's copy on both sides following it."""
            plan = payjp_only("parameters")
            edit(plan)
            separate = [item["values"] for item in plan["prior_state"]["values"]["root_module"]["resources"]
                        if item["address"].startswith("aws_iam_role_policy.") and item["values"]["role"] == name]
            now = [{"name": values["name"], "policy": values["policy"]} for values in separate]
            payjp_put(plan, HOST_ROLE, {**prior_entry(plan, HOST_ROLE)["values"], "inline_policy": now})
            before = {item["name"]: item["policy"] for item in payjp_copy(HOST_ROLE, "off")}
            payjp_left(plan, "off", HOST_ROLE)
            plan["resource_drift"][0]["change"]["before"]["inline_policy"] = [
                {**item, "policy": before[changed]} if item["name"] == changed else item for item in now]
            return plan

        def gone(plan):
            for items in (plan["prior_state"]["values"]["root_module"]["resources"], plan["resource_changes"]):
                items[:] = [item for item in items if item["address"] != address]

        self.passes(lambda: self.rule(edited(lambda plan: None)))
        values = {"id": "MOCK", "name": "added", "role": name, "policy": json.dumps({"Version": "2012-10-17", "Statement": []})}
        cases = {"one more": lambda plan: payjp_put(plan, "aws_iam_role_policy.added", values), "one less": gone,
                 "another name": lambda plan: payjp_put(plan, address, {**prior_entry(plan, address)["values"], "name": "renamed"})}
        for case, edit in cases.items():
            with self.subTest(case):
                self.refused(edited(edit), "ROLECOPY reviewed policies " + HOST_ROLE)

    def test_the_plan_leaves_each_policy_as_it_is(self):
        address = "aws_iam_role_policy.ec2_origin_tls_backup"
        other = json.dumps({"Version": "2012-10-17", "Statement": []})
        for case, edit in {
                "an update": lambda change: change.update(actions=["update"], after={**change["after"], "policy": other}),
                "an update to the same": lambda change: change.update(actions=["update"]),
                "another document after": lambda change: change.update(after={**change["after"], "policy": other}),
                "an unknown document": lambda change: change.update(after_unknown={"policy": True})}.items():
            with self.subTest(case):
                plan = payjp_only("parameters", "off", HOST_ROLE)
                edit(resource(plan, address)["change"])
                self.refused(plan, "ROLECOPY policy not as reviewed " + address)
        plan = payjp_only("parameters", "off", HOST_ROLE)
        plan["resource_changes"].remove(resource(plan, address))
        self.refused(plan, "ROLECOPY policy not as reviewed " + address)

    def test_the_copy_now_is_exactly_those_policies(self):
        for role, name in ((EXECUTION_ROLE, "api-task-logs-write"), (HOST_ROLE, "origin-tls-backup")):
            now = payjp_copy(role, "parameters")
            for case, value in {"one more": now + [{"name": "added", "policy": "{}"}], "one less": [item for item in now if item["name"] != name],
                                "another document": [{**item, "policy": "{}"} if item["name"] == name else item for item in now],
                                "a changed one as it was": payjp_copy(role, "off")}.items():
                with self.subTest(case, role=role):
                    plan = payjp_only("parameters")
                    payjp_put(plan, role, {**prior_entry(plan, role)["values"], "inline_policy": value})
                    payjp_left(plan, "off", role)
                    if case == "a changed one as it was":
                        plan["resource_drift"][0]["change"]["before"]["inline_policy"] = now
                    self.refused(plan, "PG4 role policies refreshed value")

    def test_the_copy_before_is_exactly_the_one_of_the_stage_before(self):
        def document(name, edit):
            def apply(policies):
                item = next(item for item in policies if item["name"] == name)
                content = json.loads(item["policy"])
                edit(content["Statement"])
                item["policy"] = json.dumps(content)
            return apply

        for role, changed, other in ((EXECUTION_ROLE, "runtime-secrets-read", "api-task-logs-write"), (HOST_ROLE, "runtime-deployment-read", "origin-tls-backup")):
            cases = {
                "one more grant": document(changed, lambda s: s.append({"Sid": "Other", "Effect": "Allow", "Action": "s3:*", "Resource": "*"})),
                "a wider action": document(changed, lambda s: s[-1].update(Action="ssm:*")),
                "a wildcard": document(changed, lambda s: s[-1]["Resource"].append("*")),
                "one parameter less": document(changed, lambda s: s[-1]["Resource"].pop()),
                "another order": document(changed, lambda s: s[-1]["Resource"].reverse()),
                "a policy no step changes": document(other, lambda s: s[0].update(Resource="*")),
                "one more policy": lambda policies: policies.append({"name": "added", "policy": "{}"}),
                "one policy less": lambda policies: policies.pop(0),
                "a renamed policy": lambda policies: policies[0].update(name="renamed"),
                "none": lambda policies: policies.clear(),
            }
            for case, edit in cases.items():
                with self.subTest(case, role=role):
                    plan = payjp_only("parameters", "off", role)
                    edit(plan["resource_drift"][0]["change"]["before"]["inline_policy"])
                    self.refused(plan, "PG4 role policies previous value")

    def test_one_step_from_a_neighbour_explains_every_role(self):
        for role in (HOST_ROLE, EXECUTION_ROLE):
            self.refused(payjp_only("on", "off", role), "PG4 role policies previous value")
            # The step to on moves neither.
            self.refused(payjp_only("on", "parameters", role), "PG4 empty drift")

    def test_the_stage_of_the_state(self):
        def refused(stage, edit):
            plan = payjp_only(stage, "off", HOST_ROLE)
            edit(plan)
            self.refused(plan, "PJ prior state")

        def without(*addresses):
            def edit(plan):
                for items in (plan["prior_state"]["values"]["root_module"]["resources"], plan["resource_changes"]):
                    items[:] = [item for item in items if item["address"] not in addresses]
            return edit

        def provider(value):
            return lambda plan: payjp_put(plan, "aws_ecs_task_definition.api_template", {"container_definitions": json.dumps([
                {"name": "api", "environment": [{"name": "APP_PAYMENT_PROVIDER", "value": value}]}])})
        for stage in ("parameters", "on"):
            for address in PAYJP_PARAMETER_NAMES:
                refused(stage, without(address))
        # A template that names secrets which are not there, and a provider no stage has.
        refused("on", without(*PAYJP_PARAMETER_NAMES))
        refused("parameters", provider("stripe"))
        refused("parameters", provider("mock"))
        # A template without the setting, without the api container, and none at all.
        for definitions in ([{"name": "api"}], [{"name": "api", "environment": [{"name": "OTHER", "value": "payjp"}]}], [{"name": "valkey", "environment": [{"name": "APP_PAYMENT_PROVIDER", "value": "payjp"}]}]):
            plan = payjp_only("parameters", "off", HOST_ROLE)
            payjp_put(plan, "aws_ecs_task_definition.api_template", {"container_definitions": json.dumps(definitions)})
            self.assertEqual(self.passes(lambda: self.rule(plan))["role_policy_copies"]["payjp_stage"], "parameters")

    def test_the_documents_and_their_prefix(self):
        prior = {address: {"policy": json.dumps(document)} for policies in payjp_documents("on").values() for address, (_, document) in policies.items()}
        address = "aws_iam_role_policy.ec2_runtime_deployment"
        self.assertEqual(self.passes(lambda: G.payjp_arns(prior)), {parameter: PAYJP_PREFIX + name for parameter, name in PAYJP_PARAMETER_NAMES.items()})
        for policy, prefix in ((None, "PJ policy before " + address + " not JSON"), ("{", "PJ policy before " + address + " not JSON"),
                               ("[]", "PJ policy before " + address + " shape"), ('{"Statement": {}}', "PJ policy before " + address + " shape"),
                               (prior[address]["policy"].replace(":000000000000:", ":111111111111:"), "PJ parameter ARN prefix")):
            with self.subTest(policy=policy):
                self.judge(lambda: G.payjp_arns({**prior, address: {"policy": policy}}), prefix)
        self.judge(lambda: G.payjp_arns({name: {"policy": '{"Statement": [{"Resource": "*"}]}'} for name in prior}), "PJ parameter ARN prefix")

    def test_these_two_roles_and_this_field_alone(self):
        plan = payjp_only("parameters", "off", HOST_ROLE)
        plan["resource_drift"][0]["change"]["before"]["tags"] = {"Name": "other"}
        self.refused(plan, "PG4 unexpected drift fields")
        plan = payjp_only("parameters", "off", HOST_ROLE)
        resource(plan, HOST_ROLE)["change"]["actions"] = ["update"]
        self.refused(plan, "PG4 drift refreshed no-op binding")
        plan = payjp_only("parameters", "off", HOST_ROLE)
        configuration(plan, HOST_ROLE)["expressions"]["inline_policy"] = [{}]
        self.refused(plan, "PG4 configured role policies")
        # The same move of another role, alone and beside one of the two.
        for beside in ((), (HOST_ROLE,)):
            plan = payjp_only("parameters", "off", *beside)
            other = "aws_iam_role.github_frontend_deploy"
            payjp_put(plan, other, {"name": "MOCK-deploy", "inline_policy": [{"name": "deploy", "policy": "{}"}]})
            values = copy.deepcopy(prior_entry(plan, other)["values"])
            plan["resource_drift"].append({"address": other, "mode": "managed", "type": "aws_iam_role", "change": {
                "actions": ["update"], "before": {**values, "inline_policy": []}, "after": values, "after_unknown": {}}})
            self.refused(plan, "PG4 unexpected drift")


# The two capacities the runtime owns (#161), refreshed in the posture a plan is made in.
POSTURE_GROUP, POSTURE_SERVICE = "aws_autoscaling_group.ecs_spot", "aws_ecs_service.api"


def posture_refreshed(plan, address, value):
    """The refreshed value of one runtime-owned capacity, in the state, the planned no-op change and the planned values."""
    field = G.RUNTIME_OWNED[address]
    for values in ([r["values"] for r in plan["prior_state"]["values"]["root_module"]["resources"] if r["address"] == address] +
                   [resource(plan, address)["change"]["before"], resource(plan, address)["change"]["after"]] +
                   [r["values"] for r in plan["planned_values"]["root_module"]["resources"] if r["address"] == address]):
        values[field] = value


def posture_drift(plan, address, recorded, refreshed):
    """The refresh of one runtime-owned capacity: the state of the last apply recorded one value, the runtime now has
    another (as the real plans of 2026-12-07 12:38 and 22:38 JST showed it)."""
    posture_refreshed(plan, address, refreshed)
    field = G.RUNTIME_OWNED[address]
    values = copy.deepcopy(prior_entry(plan, address)["values"])
    return {"address": address, "mode": "managed", "type": address.split(".")[0], "name": address.split(".")[1], "change": {
        "actions": ["update"], "before": {**values, field: recorded}, "after": values, "after_unknown": {}}}


def posture_modes():
    """Every mode: its exact plan, as the mode's tests build it, and the mode's own validation."""
    return {
        "p3a": (lambda: copy.deepcopy(PLAN), lambda plan: G.validate(plan, RENDERED)),
        "p3a2": (p3a2_plan, G.validate_p3a2),
        "p3a3": (p3a3_plan, lambda plan: G.validate_p3a3(plan, RENDERED)),
        "p3a4": (p3a4_plan, lambda plan: G.validate_p3a4(plan, RENDERED)),
        "p3a5": (p3a5_plan, lambda plan: G.validate_p3a5(plan, RENDERED)),
        "p3a6": (p3a6_plan, lambda plan: G.validate_p3a6(plan, RENDERED)),
        "p3c0": (p3c0_plan, lambda plan: G.validate_p3c0(plan, RENDERED, GRANTS)),
        "p3a7": (p3a7_plan, lambda plan: G.validate_p3a7(plan, p3a7_reviewed(RENDERED), GRANTS)),
        "p3a8": (p3a8_plan, lambda plan: G.validate_p3a8(plan, RENDERED, GRANTS)),
        "p3c": (p3c_plan, lambda plan: G.validate_p3c(plan, RENDERED_LIVE, GRANTS, CUTOVER)),
        "p3r": (p3r_plan, lambda plan: G.validate_p3r(plan, RENDERED, GRANTS, ROLLBACK, [])),
        "p3c1": (p3c1_plan, lambda plan: G.validate_p3c1(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK)),
        "p3c2": (p3c2_plan, lambda plan: G.validate_p3c2(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK)),
        "p3c3": (p3c3_plan, lambda plan: G.validate_p3c3(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK)),
        "p3c4": (p3c4_plan, lambda plan: G.validate_p3c4(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK)),
        "p3c5": (p3c5_plan, lambda plan: G.validate_p3c5(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK)),
        "spot-bundle": (spot_bundle_plan, lambda plan: G.validate_spot_bundle(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK)),
        "p3c6": (p3c6_plan, lambda plan: G.validate_p3c6(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK)),
        "p3c7": (p3c7_plan, lambda plan: G.validate_p3c7(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK)),
        "cognito": (cognito_plan, lambda plan: G.validate_cognito(plan, RENDERED_LIVE, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS)),
    }


def outcome(call):
    try:
        return call()
    except G.Rejected as error:
        return "REJECT " + str(error)


class RuntimePostureTests(unittest.TestCase):
    """--runtime-posture day|rest (#161): the drift of the two capacities the runtime owns toward the posture, and only
    that, is taken out before the mode judges the plan; without the argument nothing changes."""

    @staticmethod
    def postured(posture, address=POSTURE_GROUP, values=None):
        """The cognito plan with one drift of a runtime-owned capacity: toward the posture, or (recorded, refreshed)."""
        plan = cognito_plan()
        plan["resource_drift"].append(posture_drift(plan, address, *(values or G.RUNTIME_POSTURES[posture])))
        return plan

    def reject(self, plan, posture, prefix):
        with self.assertRaises(G.Rejected) as caught:
            G.runtime_posture(plan, posture)
        self.assertTrue(str(caught.exception).startswith(prefix), str(caught.exception))

    def test_the_contract(self):
        self.assertEqual(G.RUNTIME_OWNED, {POSTURE_GROUP: "desired_capacity", POSTURE_SERVICE: "desired_count"})
        self.assertEqual(G.RUNTIME_POSTURES, {"day": (0, 1), "rest": (1, 0)})
        for address in G.RUNTIME_OWNED:
            self.assertNotIn(address, G.DRIFT)
            self.assertNotIn(address, ORIGINAL.ADDRESSES["CUTOVER_DRIFT_RULES"])

    def test_every_mode_judges_the_postured_plan_as_the_plan_without_the_drift(self):
        """In each mode: the plan refreshed in a posture, with no drift, is judged as before (O1). With the drift of an
        apply in the other posture, the matching posture is judged exactly as O1, no posture refuses as before, and the
        other posture refuses the drift itself."""
        for mode, (factory, validate) in posture_modes().items():
            for posture, other in (("day", "rest"), ("rest", "day")):
                start, end = G.RUNTIME_POSTURES[posture]
                for addresses in ((POSTURE_GROUP,), (POSTURE_SERVICE,), (POSTURE_GROUP, POSTURE_SERVICE)):
                    with self.subTest(mode=mode, posture=posture, addresses=addresses):
                        refreshed = factory()
                        for address in addresses:
                            posture_refreshed(refreshed, address, end)
                        expected = outcome(lambda: validate(copy.deepcopy(refreshed)))
                        self.assertEqual(outcome(lambda: validate(G.runtime_posture(copy.deepcopy(refreshed), posture))), expected)
                        drifted = factory()
                        for address in addresses:
                            drifted["resource_drift"].append(posture_drift(drifted, address, start, end))
                        # A plan that changes the capacity's resource itself (P3-a2 updates the group) is refused: the
                        # drift is taken out only beside a no-op.
                        updated = [address for address in addresses if resource(drifted, address)["change"]["actions"] != ["no-op"]]
                        self.assertEqual(outcome(lambda: validate(G.runtime_posture(copy.deepcopy(drifted), posture))),
                                         "REJECT POSTURE drift refreshed no-op binding" if updated else expected)
                        unpostured = outcome(lambda: validate(copy.deepcopy(drifted)))
                        self.assertTrue(isinstance(unpostured, str) and unpostured.startswith("REJECT"), (mode, unpostured))
                        if not isinstance(expected, str):
                            self.assertEqual(unpostured, "REJECT PG4 unexpected drift")
                        with self.assertRaises(G.Rejected) as caught:
                            G.runtime_posture(drifted, other)
                        self.assertEqual(str(caught.exception), "POSTURE drift " + ("refreshed no-op binding" if updated else G.RUNTIME_OWNED[addresses[0]]))

    def test_the_cognito_plan_in_daytime_after_an_at_rest_apply(self):
        """The case of #161: #155 Stage 1 applied at rest records 0; the daytime cognito plan refreshes 1."""
        plan = cognito_plan()
        for address in G.RUNTIME_OWNED:
            plan["resource_drift"].append(posture_drift(plan, address, 0, 1))
        validate = posture_modes()["cognito"][1]
        self.assertEqual(outcome(lambda: validate(copy.deepcopy(plan))), "REJECT PG4 unexpected drift")
        self.assertEqual(validate(G.runtime_posture(copy.deepcopy(plan), "day"))["mode"], "cognito")
        self.reject(copy.deepcopy(plan), "rest", "POSTURE drift desired_capacity")

    def test_the_p3c4_plan_in_daytime_after_an_at_rest_apply(self):
        """P3-c4 after #155 Stage 1 applied at rest (0 recorded): the daytime plan refreshes 1 and needs the day posture."""
        plan = p3c4_plan()
        for address in G.RUNTIME_OWNED:
            plan["resource_drift"].append(posture_drift(plan, address, 0, 1))
        validate = posture_modes()["p3c4"][1]
        self.assertEqual(outcome(lambda: validate(copy.deepcopy(plan))), "REJECT PG4 unexpected drift")
        self.assertEqual(validate(G.runtime_posture(copy.deepcopy(plan), "day"))["mode"], "p3c4")
        self.reject(copy.deepcopy(plan), "rest", "POSTURE drift desired_capacity")

    def test_no_posture_returns_the_plan_itself(self):
        plan = self.postured("day")
        self.assertIs(G.runtime_posture(plan, None), plan)
        plan = cognito_plan()
        self.assertEqual(G.runtime_posture(copy.deepcopy(plan), "day"), plan)

    def test_only_the_named_direction_and_values(self):
        # Refused even when there is no drift to take out.
        for posture in ("night", "", "DAY"):
            self.reject(cognito_plan(), posture, "POSTURE unknown")
        self.reject(self.postured("day"), "night", "POSTURE unknown")
        for posture, values in (("day", (1, 0)), ("rest", (0, 1)), ("day", (0, 2)), ("day", (2, 1)), ("rest", (2, 0)), ("rest", (1, 2)),
                                ("day", (None, 1)), ("day", ("0", 1)), ("rest", (1, None))):
            for address in G.RUNTIME_OWNED:
                self.reject(self.postured(posture, address, values), posture, "POSTURE drift " + G.RUNTIME_OWNED[address])

    def test_only_the_one_field(self):
        for address, other in ((POSTURE_GROUP, "max_size"), (POSTURE_GROUP, "desired_capacity_type"), (POSTURE_SERVICE, "task_definition"), (POSTURE_SERVICE, "desired_capacity")):
            plan = self.postured("day", address)
            plan["resource_drift"][-1]["change"]["before"][other] = "MOCK-other"
            self.reject(plan, "day", "POSTURE drift " + G.RUNTIME_OWNED[address])
        # The other address's field is not this address's.
        plan = cognito_plan()
        posture_refreshed(plan, POSTURE_SERVICE, 1)
        values = copy.deepcopy(prior_entry(plan, POSTURE_SERVICE)["values"])
        plan["resource_drift"].append({"address": POSTURE_SERVICE, "mode": "managed", "type": "aws_ecs_service", "name": "api", "change": {
            "actions": ["update"], "before": {**values, "desired_capacity": 0}, "after": values, "after_unknown": {}}})
        self.reject(plan, "day", "POSTURE drift desired_count")

    def test_the_drift_shape(self):
        for edit in (lambda d: d["change"].update(actions=["delete"]), lambda d: d["change"].update(actions=["update", "create"]),
                     lambda d: d["change"].update(after_unknown={"desired_capacity": True}), lambda d: d["change"].update(importing={"id": "MOCK"}),
                     lambda d: d.update(previous_address="aws_autoscaling_group.old")):
            plan = self.postured("day")
            edit(plan["resource_drift"][-1])
            self.reject(plan, "day", "POSTURE drift action/unknown")
        plan = self.postured("day")
        plan["resource_drift"].append(copy.deepcopy(plan["resource_drift"][-1]))
        self.reject(plan, "day", "POSTURE drift duplicate")
        plan = self.postured("day")
        plan["resource_drift"] = {POSTURE_GROUP: plan["resource_drift"][-1]}
        self.reject(plan, "day", "POSTURE drift shape")
        plan = self.postured("day")
        plan["prior_state"]["values"]["root_module"]["resources"].append(copy.deepcopy(prior_entry(plan, POSTURE_GROUP)))
        self.reject(plan, "day", "POSTURE prior")

    def test_the_drift_is_bound_to_the_refreshed_state_and_a_no_op(self):
        for edit in (lambda p: p["resource_drift"][-1]["change"].update(before=None),
                     lambda p: p["resource_drift"][-1]["change"].update(after=None),
                     lambda p: prior_entry(p, POSTURE_GROUP)["values"].update(desired_capacity=0),
                     lambda p: prior_entry(p, POSTURE_GROUP)["values"].update(max_size=3),
                     lambda p: resource(p, POSTURE_GROUP)["change"].update(actions=["update"]),
                     lambda p: resource(p, POSTURE_GROUP)["change"]["after"].update(desired_capacity=0),
                     lambda p: resource(p, POSTURE_GROUP)["change"]["before"].update(desired_capacity=0),
                     lambda p: p["resource_changes"].remove(resource(p, POSTURE_GROUP))):
            plan = self.postured("day")
            edit(plan)
            self.reject(plan, "day", "POSTURE drift refreshed no-op binding")

    def test_every_other_drift_is_left_to_the_mode(self):
        plan = self.postured("day")
        plan["resource_drift"].append(other_drift(plan, LAST_GOOD))
        taken = G.runtime_posture(copy.deepcopy(plan), "day")
        self.assertEqual([d["address"] for d in taken["resource_drift"]], [LAST_GOOD])
        self.assertEqual(outcome(lambda: posture_modes()["cognito"][1](taken)), "REJECT PG4 unexpected drift")
        # A malformed entry is not taken out, and the mode refuses it.
        plan = self.postured("day")
        plan["resource_drift"].append("MOCK-not-a-drift")
        self.assertEqual(G.runtime_posture(copy.deepcopy(plan), "day")["resource_drift"], ["MOCK-not-a-drift"])

    def test_the_command_line(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        plan = cognito_plan()
        for address in G.RUNTIME_OWNED:
            plan["resource_drift"].append(posture_drift(plan, address, 0, 1))
        with tempfile.TemporaryDirectory() as temporary:
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("cognito", "--runtime-posture", "day", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            result = json.loads(out)
            self.assertEqual((result.get("mode"), result.get("runtime_posture"), result.get("plan_json_sha256")), ("cognito", "day", hashlib.sha256(path.read_bytes()).hexdigest()))
            code, out, err = entry.call("cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("REJECT PG4 unexpected drift", err)
            code, out, err = entry.call("cognito", "--runtime-posture", "rest", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("REJECT POSTURE drift desired_capacity", err)
            for argv in (("cognito", "--runtime-posture", "night", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK),
                         ("cognito", "--runtime-posture", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK),
                         ("cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK, "--runtime-posture", "day"),
                         ("--runtime-posture", "day", "cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK),
                         ("verify", "--runtime-posture", "day", str(saved), "a" * 64, "b" * 40),
                         ("cognito", "--runtime-posture", "day", "--runtime-posture", "day", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)):
                self.assertEqual(entry.call(*argv)[0], 2, argv)
        # Without the option the output is exactly as before: no posture key.
        with tempfile.TemporaryDirectory() as temporary:
            plan = cognito_plan()
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("cognito", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertNotIn("runtime_posture", json.loads(out))
            code, out, err = entry.call("cognito", "--runtime-posture", "rest", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out).get("runtime_posture"), "rest")
        # A mode without the read-back argument takes it as well.
        with tempfile.TemporaryDirectory() as temporary:
            plan = p3c_plan()
            plan["resource_drift"].append(posture_drift(plan, POSTURE_SERVICE, 1, 0))
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            self.assertIn("REJECT PG4 unexpected drift", entry.call("p3c", str(saved), str(path), ACCOUNT_SHA)[2])
            code, out, err = entry.call("p3c", "--runtime-posture", "rest", str(saved), str(path), ACCOUNT_SHA)
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out).get("runtime_posture"), "rest")
        self.assertIn("--runtime-posture day|rest", G.USAGE)


class FirstFailureResult(unittest.TextTestResult):
    """Ends a run as soon as result.failures is not empty.

    The kill verdict is whether the run has an assertion failure, a failing
    subTest included, and it cannot change after the first one. An error alone
    neither ends the run (unittest's failfast would) nor kills."""

    def stopTest(self, test):
        super().stopTest(test)
        if self.failures:
            self.stop()


def test_id(test):
    """Class.method of a test, or of the test a failing subTest belongs to."""
    test = getattr(test, "test_case", test)
    return "%s.%s" % (type(test).__name__, test._testMethodName)


RELEASE_SHAPE = json.loads((HERE / "fixtures/terraform116-provider662-release-workflow.json").read_text())
API_TEMPLATE = "aws_ecs_task_definition.api_template"
RELEASE_MACHINE, RELEASE_ROLE = "aws_sfn_state_machine.api_release", "aws_iam_role.runtime_api_release"
RELEASE_POLICIES = ("aws_iam_role_policy.runtime_api_release", "aws_iam_role_policy.github_api_publish", "aws_iam_role_policy.github_backend_release")
RELEASE_OWNER = {"Environment": "demo", "Owner": "MOCK", "Project": "ec-portfolio"}


def release_sync(plan):
    p3a3_sync(plan)
    planned = plan["planned_values"]["root_module"]
    planned["resources"] = [r for r in planned["resources"] if r["address"] != API_TD]


def spot_alerts_applied(plan):
    """The state spot-alerts leaves, the last one before the adoption."""
    for address in SPOT_ALERTS_STATES:
        bind_definition(plan, address, SOURCE_LIVE["resources"][address]["definition"])
    for address, real in SPOT_ALERTS_REAL.items():
        bind_refreshed(plan, address, copy.deepcopy(real["after"]))
        noop(plan, address)
    return plan


def release_values(address):
    """The planned values of one create of api_release.tf: the shape of the real plan, the documents of the source."""
    values = copy.deepcopy(RELEASE_SHAPE[address]["after"])
    return {key: RELEASE_SOURCE["resources"][address][key] if value == "RENDERED" else value for key, value in values.items()}


def template_values(running):
    containers = api_configured(API_TD, "set-by-api-release")
    return {**{key: copy.deepcopy(running[key]) for key in G.API_TASK_AFTER}, **dict.fromkeys(G.API_TASK_EMPTY_TO_NULL), "family": "ec-portfolio-demo-api-template",
            "container_definitions": json.dumps(containers), "tags": {"Name": "ec-portfolio-demo-api-template"},
            "tags_all": {"Name": "ec-portfolio-demo-api-template", **RELEASE_OWNER}}


def release_plan(base=None):
    """The adoption on the state spot-alerts left: 7 creates, 2 updates, and the revision that runs forgotten."""
    plan = api_state(spot_alerts_applied(base or api_base()), API_OLD)
    plan["variables"] = {"owner": {"value": "MOCK"}}
    configured = plan["configuration"]["root_module"]["resources"]
    configured[:] = [block for block in configured if block["address"] != API_TD]
    for address in sorted(RELEASE_SHAPE):
        shape = RELEASE_SHAPE[address]
        if shape["actions"] != ["create"]:
            continue
        kind, name = address.split(".")
        values = template_values(after(plan, API_TD)) if address == API_TEMPLATE else release_values(address)
        plan["resource_changes"].append({"address": address, "mode": "managed", "type": kind, "name": name, "change": {
            "actions": ["create"], "before": None, "after": values, "after_unknown": copy.deepcopy(shape["after_unknown"])}})
        expressions = {} if address == API_TEMPLATE else cfg(RELEASE_SOURCE["expressions"][address], RELEASE_SOURCE["resources"][address])
        configured.append({"address": address, "mode": "managed", "type": kind, "name": name, "provider_config_key": "aws", "expressions": expressions})
    for address, key in ((GUARD, "definition"), (FAILED_RULE, "event_pattern")):
        resource(plan, address)["change"].update(actions=["update"], after={**after(plan, address), key: SOURCE_ADOPTED["resources"][address][key]})
    entry = resource(plan, API_TD)
    entry["action_reason"] = RELEASE_SHAPE[API_TD]["action_reason"]
    entry["change"].update(actions=["forget"], after=None, after_unknown={})
    release_sync(plan)
    return plan


def adopted(plan, revision=2):
    """Any no-op plan on the state the adoption leaves: the revision that runs is no longer in the state, the template and
    the release resources are, and the service runs `revision`."""
    done = release_plan()
    account = "000000000000"
    for address in (GUARD, FAILED_RULE):
        bind_refreshed(plan, address, after(done, address))
    for part in (plan["resource_changes"], plan["prior_state"]["values"]["root_module"]["resources"]):
        part[:] = [r for r in part if r["address"] != API_TD]
    for address in RELEASE_SHAPE:
        if address == API_TD:
            continue
        kind, name = address.split(".")
        values = {**after(done, address), "id": "MOCK-" + name, "arn": "arn:aws:iam::" + account + ":role/MOCK-" + name}
        plan["prior_state"]["values"]["root_module"]["resources"].append({"address": address, "mode": "managed", "type": kind, "values": copy.deepcopy(values)})
        plan["resource_changes"].append({"address": address, "mode": "managed", "type": kind, "name": name, "change": {
            "actions": ["no-op"], "before": copy.deepcopy(values), "after": copy.deepcopy(values), "after_unknown": {}}})
    name = API_ARN + "task-definition/ec-portfolio-demo-api"
    identity = {k: v for k, v in after(plan, API_SERVICE).items() if k in ("arn", "id", "name")}
    bind_refreshed(plan, API_SERVICE, {**api_service_values(API_SERVICE, name + ":" + str(revision), 0), **identity})
    return plan


def released_drift(plan, before=2, **recorded):
    """The refresh after a release: the state of the last apply has the revision before it."""
    values = copy.deepcopy(prior_entry(plan, API_SERVICE)["values"])
    family = values["task_definition"].rpartition(":")[0]
    return {"address": API_SERVICE, "mode": "managed", "type": "aws_ecs_service", "name": "api", "change": {
        "actions": ["update"], "before": {**values, "task_definition": family + ":" + str(before), **recorded}, "after": values, "after_unknown": {}}}


class ReleaseWorkflowTests(CutoverCase):
    """validate_release_workflow on the exact plan of the adoption: 7 creates, 2 updates, 1 forget."""

    def judged(self, plan, rendered=None, release=None, ignores=None, read_back=P3C1_READ_BACK):
        return lambda: G.validate_release_workflow(plan, rendered or SOURCE_ADOPTED, GRANTS, release or RELEASE_SOURCE, read_back, ignores)

    def reject(self, mutate, prefix, sync=True, **options):
        plan = release_plan()
        mutate(plan)
        if sync:
            release_sync(plan)
        self.judge(self.judged(plan, **options), prefix)

    def passes(self, call):
        try:
            return call()
        except G.Rejected as error:
            self.fail("the exact plan was refused: %s" % error)

    @staticmethod
    def container(plan, name, edit, side="after"):
        """Edits one container of the template as planned, or of the revision as the state holds it."""
        address = API_TEMPLATE if side == "after" else API_TD
        targets = [resource(plan, address)["change"][side]] + ([prior_entry(plan, address)["values"]] if side == "before" else [])
        for values in targets:
            containers = json.loads(values["container_definitions"])
            edit(next(c for c in containers if c["name"] == name))
            values["container_definitions"] = json.dumps(containers)

    def test_the_exact_plan_passes_with_and_without_the_allowed_drift(self):
        plan = release_plan()
        result = self.passes(self.judged(plan))
        self.assertEqual({k: result[k] for k in ("result", "mode", "creates", "changes", "destroys", "forgets", "running_revision", "desired_image_sha", "desired_version")},
                         {"result": "PASS", "mode": "release-workflow", "creates": 7, "changes": 2, "destroys": 0, "forgets": 1, "running_revision": 2,
                          "desired_image_sha": API_OLD, "desired_version": 31})
        plan["resource_drift"] = [backstop_drift(plan), desired_drift(plan)]
        self.passes(self.judged(plan))

    def test_the_plan_is_the_one_the_provider_made(self):
        """Written out, not read from the gate: the addresses, and what the offline plan of provider 6.62.0 left unknown."""
        self.assertEqual({a: s["actions"] for a, s in RELEASE_SHAPE.items()}, {API_TD: ["forget"], API_TEMPLATE: ["create"], RELEASE_MACHINE: ["create"],
                         RELEASE_ROLE: ["create"], "aws_iam_role.github_api_publish": ["create"], **{a: ["create"] for a in RELEASE_POLICIES}})
        self.assertEqual(RELEASE_SHAPE[API_TEMPLATE]["after_unknown"], G.API_TASK_UNKNOWN)
        self.assertEqual(set(RELEASE_SHAPE[API_TEMPLATE]["after"]), G.API_TASK_AFTER)
        self.assertEqual(set(RELEASE_SOURCE["resources"]), set(RELEASE_SHAPE) - {API_TD, API_TEMPLATE})
        self.assertNotIn("local.ecs_api_image_sha", (ORIGINAL.exporter.DEMO / "ecs_application.tf").read_text())

    def test_the_transition_is_from_spot_alerts_to_the_reviewed_source(self):
        moved = {address for address, values in SOURCE_ADOPTED["resources"].items() if values != SOURCE_LIVE["resources"][address]}
        self.assertEqual(moved, {GUARD, FAILED_RULE})
        self.assertEqual(canonical_digest(SOURCE_LIVE["resources"][GUARD]["definition"]), SPOT_ALERTS_REVIEWED[GUARD])
        self.assertEqual(json.loads(SOURCE_LIVE["resources"][GUARD]["definition"]), G.release_guard_previous(json.loads(SOURCE_ADOPTED["resources"][GUARD]["definition"])))

    def test_no_other_mode_takes_it_and_it_takes_no_other_plan(self):
        self.judge(self.judged(api_state(spot_alerts_applied(api_base()), API_OLD)), "RELEASE exact changes")
        self.judge(self.judged(api_state(api_base(), API_OLD)), "RELEASE machine definition " + STANDBY)
        self.judge(lambda: G.validate_spot_alerts(release_plan(), SOURCE_LIVE, GRANTS, P3C1_READ_BACK), "SPOTALERTS exact updates")
        self.judge(lambda: G.validate_cognito(release_plan(), SOURCE_LIVE, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS), "COGNITO")
        # Already adopted: the resources are in the state.
        self.judge(self.judged(adopted(spot_alerts_applied(cognito_plan()))), "RELEASE resource already in the state")

    def test_anything_else_changing_rejects(self):
        for other in (OPEN, CLOSE, STANDBY, API_SERVICE, API_SERVICE_MEASURE, API_TD_MEASURE, GROUP, "aws_instance.demo", DESIRED, LAST_GOOD, API_PENDING,
                      SPOT_RULE, "aws_iam_role_policy.runtime_orchestrator"):
            self.reject(lambda p, a=other: self.change(p, a).update(actions=["update"]), "RELEASE exact changes")
        for address in (GUARD, FAILED_RULE):
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["no-op"]), "RELEASE exact changes")
            self.reject(lambda p, a=address: self.change(p, a).update(actions=["delete", "create"]), "RELEASE exact changes")
            self.reject(lambda p, a=address: self.change(p, a).update(after_unknown={"arn": True}), "P3A3 update unknown " + address)
        for actions in (["delete"], ["no-op"], ["delete", "create"]):
            self.reject(lambda p, a=actions: self.change(p, API_TD).update(actions=a), "RELEASE exact changes")
        self.reject(lambda p: self.change(p, API_TEMPLATE).update(actions=["update"]), "RELEASE exact changes")
        self.reject(lambda p: p["resource_changes"].remove(resource(p, "aws_instance.demo")), "RELEASE all prior resources represented")
        self.reject(lambda p: self.change(p, CLOSE)["after"].update(definition="{}"), "RELEASE existing changed " + CLOSE)
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(before={"MOCK": "other"}, after={"MOCK": "other"}), "RELEASE existing changed")
        self.reject(lambda p: self.change(p, CLOSE).update(after_unknown={"definition": True}), "RELEASE existing unknown/moved")
        self.reject(lambda p: resource(p, "aws_instance.demo").update(previous_address="aws_instance.old"), "RELEASE existing unknown/moved")
        self.reject(lambda p: self.change(p, "aws_instance.demo").update(importing={"id": "i-0123456789abcdef0"}), "RELEASE existing unknown/moved")

    def test_the_creates(self):
        for address in RELEASE_SOURCE["resources"]:
            self.reject(lambda p, a=address: resource(p, a).update(previous_address="aws_iam_role.old"), "RELEASE create " + address)
            self.reject(lambda p, a=address: self.change(p, a).update(importing={"id": "x"}), "RELEASE create " + address)
            self.reject(lambda p, a=address: self.change(p, a).update(before={}), "RELEASE create " + address)
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(name="another"), "RELEASE planned values " + address)
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(added="x"), "RELEASE planned values " + address)
            self.reject(lambda p, a=address: self.change(p, a)["after_unknown"].update(name=True), "RELEASE unknown " + address)
            self.reject(lambda p, a=address: self.change(p, a)["after_unknown"].pop("id"), "RELEASE unknown " + address)
            for key, value in (("mode", "data"), ("provider_config_key", "aws.us_east_1"), ("count_expression", {"constant_value": 1}), ("for_each_expression", {})):
                self.reject(lambda p, a=address, k=key, v=value: configuration(p, a).update({k: v}), "RELEASE configuration " + address)
            self.reject(lambda p, a=address: configuration(p, a)["expressions"].update(added={"constant_value": 1}), "PG5 configuration attributes " + address)
        for address in (RELEASE_ROLE, "aws_iam_role.github_api_publish"):
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(assume_role_policy="{}"), "RELEASE planned values " + address)
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(max_session_duration=43200), "RELEASE planned values " + address)
        for address in RELEASE_POLICIES:
            self.reject(lambda p, a=address: self.change(p, a)["after"].update(policy=json.dumps({"Version": "2012-10-17", "Statement": [
                {"Effect": "Allow", "Action": "*", "Resource": "*"}]})), "RELEASE planned values " + address)
        self.reject(lambda p: self.change(p, RELEASE_POLICIES[2])["after"].update(role="ec-portfolio-demo-ecs-spot"), "RELEASE planned values " + RELEASE_POLICIES[2])
        self.reject(lambda p: self.change(p, RELEASE_MACHINE)["after"].update(definition="{}"), "RELEASE planned values " + RELEASE_MACHINE)
        self.reject(lambda p: self.change(p, RELEASE_MACHINE)["after"].update(type="EXPRESS"), "RELEASE planned values " + RELEASE_MACHINE)
        self.reject(lambda p: p.update(variables={"owner": {"value": " "}}), "RELEASE owner variable")
        self.reject(lambda p: p.update(variables={"owner": {"value": "another"}}), "RELEASE planned values")

    def test_the_source_of_the_creates(self):
        def writer(release):
            document = json.loads(release["resources"][RELEASE_MACHINE]["definition"])
            next(s for s in document["States"].values() if s["Type"] == "Task")["Resource"] = "arn:aws:states:::aws-sdk:ec2:associateAddress"
            release["resources"][RELEASE_MACHINE]["definition"] = json.dumps(document)
        release = copy.deepcopy(RELEASE_SOURCE)
        writer(release)
        self.reject(lambda p: self.change(p, RELEASE_MACHINE)["after"].update(definition=release["resources"][RELEASE_MACHINE]["definition"]), "RELEASE EIP writer", release=release)
        fewer = copy.deepcopy(RELEASE_SOURCE)
        del fewer["resources"][RELEASE_POLICIES[2]]
        self.reject(lambda p: None, "RELEASE source resources", release=fewer)

    def test_the_template_is_the_running_revision_without_its_image(self):
        def image(value):
            return lambda p: self.container(p, "api", lambda c: c.update(image=value))
        for value in (API_REPO + ":" + API_OLD, API_REPO + ":latest", "another/repository:set-by-api-release"):
            self.reject(image(value), "RELEASE template image")
        self.reject(lambda p: self.container(p, "valkey", lambda c: c.update(image="valkey/valkey:9")), "RELEASE template container valkey")
        self.reject(lambda p: self.container(p, "api", lambda c: c["environment"].append({"name": "NEW", "value": "x"})), "RELEASE template container api")
        self.reject(lambda p: self.container(p, "api", lambda c: c["secrets"].pop()), "RELEASE template container api")
        self.reject(lambda p: self.container(p, "api", lambda c: c.pop("secrets")), "RELEASE template container keys api")
        self.reject(lambda p: self.container(p, "api", lambda c: c.update(privileged=True)), "RELEASE template container api")
        self.reject(lambda p: self.container(p, "api", lambda c: c.update(entryPoint=["sh"])), "RELEASE template container keys api")
        self.reject(lambda p: self.container(p, "api", lambda c: c["environment"].append({"name": "OLD", "value": "x"}), "before"), "RELEASE template container api")
        self.reject(lambda p: self.container(p, "valkey", lambda c: c.update(name="cache")), "RELEASE template containers")
        for key, value in (("network_mode", "bridge"), ("execution_role_arn", "another"), ("task_role_arn", "arn:aws:iam::000000000000:role/MOCK"), ("cpu", "256"),
                           ("requires_compatibilities", ["FARGATE"]), ("family", "ec-portfolio-demo-api"), ("skip_destroy", True), ("tags", {}), ("tags_all", {})):
            self.reject(lambda p, k=key, v=value: self.change(p, API_TEMPLATE)["after"].update({k: v}), "RELEASE template attribute " + key)
        self.reject(lambda p: self.change(p, API_TEMPLATE)["after"].update(added=1), "RELEASE template keys")
        self.reject(lambda p: prior_entry(p, API_TD)["values"].pop("volume"), "RELEASE template keys")
        self.reject(lambda p: self.change(p, API_TEMPLATE)["after_unknown"].update(container_definitions=True), "RELEASE template unknown")
        self.reject(lambda p: resource(p, API_TEMPLATE).update(previous_address=API_TD), "RELEASE template create")
        self.reject(lambda p: self.change(p, API_TEMPLATE).update(importing={"id": "x"}), "RELEASE template create")
        self.reject(lambda p: self.change(p, API_TEMPLATE).update(before={}), "RELEASE template create")

    def test_the_forgotten_revision_is_the_one_the_service_runs(self):
        for edit in (lambda p: resource(p, API_TD).update(action_reason="delete_because_count_index"), lambda p: self.change(p, API_TD).update(before={}),
                     lambda p: self.change(p, API_TD).update(after={}), lambda p: self.change(p, API_TD).update(after_unknown={"arn": True}),
                     lambda p: resource(p, API_TD).update(previous_address="aws_ecs_task_definition.old"), lambda p: resource(p, API_TD).update(deposed="0a1b2c3d")):
            self.reject(edit, "RELEASE forgotten revision")
        self.reject(lambda p: bind_refreshed(p, API_SERVICE, {**after(p, API_SERVICE), "task_definition": API_ARN + "task-definition/ec-portfolio-demo-api:1"}),
                    "RELEASE service runs the forgotten revision")
        self.reject(lambda p: p["configuration"]["root_module"]["resources"].append({"address": API_TD}), "RELEASE revision still configured")
        def still_planned(plan):
            release_sync(plan)
            plan["planned_values"]["root_module"]["resources"].append({"address": API_TD, "mode": "managed", "type": "aws_ecs_task_definition", "values": {}})
        self.reject(still_planned, "RELEASE planned resource coverage", sync=False)

    def test_origin_guard_and_the_failure_mail(self):
        def edited(edit):
            document = json.loads(SOURCE_ADOPTED["resources"][GUARD]["definition"])
            edit(document["States"])
            rendered = copy.deepcopy(SOURCE_ADOPTED)
            rendered["resources"][GUARD]["definition"] = json.dumps(document)
            return rendered, lambda p: self.change(p, GUARD)["after"].update(definition=json.dumps(document))
        for edit, prefix in ((lambda s: s["Release"].update(Comment="unreviewed"), "RELEASE guard changes beyond the reviewed states"),
                             (lambda s: s.pop("ReleaseInProgress"), "RELEASE guard added states"),
                             (lambda s: s.update(Extra={"Type": "Succeed"}), "RELEASE guard added states"),
                             (lambda s: s["BootstrapBusy"]["Choices"].reverse(), "RELEASE guard busy branch"),
                             (lambda s: s["BootstrapBusy"]["Choices"][-1].update(Next="Failed"), "RELEASE guard busy branch")):
            rendered, planned = edited(edit)
            self.reject(planned, prefix, rendered=rendered)
            self.reject(planned, "RELEASE guard reviewed definition")
        self.reject(lambda p: self.change(p, GUARD)["after"].update(name="another"), "RELEASE guard changed fields")
        # The state is not what spot-alerts left.
        def stored(plan):
            document = json.loads(self.change(plan, GUARD)["before"]["definition"])
            document["States"]["Release"]["TimeoutSeconds"] = 99
            for values in (self.change(plan, GUARD)["before"], prior_entry(plan, GUARD)["values"]):
                values["definition"] = json.dumps(document)
        self.reject(stored, "RELEASE guard changes beyond the reviewed states")
        def pattern(edit):
            changed = json.loads(SOURCE_ADOPTED["resources"][FAILED_RULE]["event_pattern"])
            edit(changed)
            rendered = copy.deepcopy(SOURCE_ADOPTED)
            rendered["resources"][FAILED_RULE]["event_pattern"] = json.dumps(changed)
            return rendered, lambda p: self.change(p, FAILED_RULE)["after"].update(event_pattern=json.dumps(changed))
        def another(e):
            e["detail"]["stateMachineArn"][-1] += "-old"
        for edit in (lambda e: e["detail"]["stateMachineArn"].reverse(), lambda e: e["detail"]["stateMachineArn"].pop(0), lambda e: e["detail"].update(status=["FAILED"]), another):
            rendered, planned = pattern(edit)
            self.reject(planned, "RELEASE rule previous pattern", rendered=rendered)
            self.reject(planned, "RELEASE rule reviewed pattern")
        self.reject(lambda p: self.change(p, FAILED_RULE)["after"].update(description="another"), "RELEASE rule changed fields")

    def test_the_starting_state_outputs_and_drift(self):
        self.reject(lambda p: bind_definition(p, OPEN, without_runtime_recovery(OPEN, RENDERED_LIVE["resources"][OPEN]["definition"])), "RELEASE machine definition " + OPEN)
        self.reject(lambda p: None, "RELEASE group desired owner", ignores=["[desired_capacity]", "[min_size]"])
        def output(plan):
            plan["output_changes"]["aws_region"] = {"actions": ["update"], "before": "ap-northeast-1", "after": "us-east-1", "after_unknown": False}
        self.reject(output, "RELEASE output changed")
        self.reject(lambda p: p["resource_drift"].append(other_drift(p, LAST_GOOD)), "PG4 unexpected drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p, after={"value": "0" * 40})), "P3C1 desired drift")
        self.reject(lambda p: p["resource_drift"].append(desired_drift(p)), "P3C1 desired read-back", read_back=API_OLD + "@30")
        # A deployment that has not ended: the three SHAs differ before the adoption.
        self.reject(lambda p: bind_refreshed(p, LAST_GOOD, api_parameter_values(LAST_GOOD, API_OTHER, 12)), "P3C1 desired image")

    def test_entry_point(self):
        self.assertIn("cold-standby-plan-gate.sh release-workflow <saved.tfplan> <plan.json> <approved-account-sha256> <desired-image-sha>@<desired-version>", G.USAGE)
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        with tempfile.TemporaryDirectory() as temporary:
            plan = release_plan()
            plan["resource_drift"] = [desired_drift(plan), posture_drift(plan, POSTURE_GROUP, 1, 0), posture_drift(plan, POSTURE_SERVICE, 1, 0)]
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("release-workflow", "--runtime-posture", "rest", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 0, err)
            self.assertEqual({k: json.loads(out)[k] for k in ("mode", "creates", "changes", "destroys", "forgets", "runtime_posture")},
                             {"mode": "release-workflow", "creates": 7, "changes": 2, "destroys": 0, "forgets": 1, "runtime_posture": "rest"})
            self.assertEqual(entry.call("release-workflow", str(saved), str(path), ACCOUNT_SHA)[0], 2)
            code, out, err = entry.call("spot-alerts", "--runtime-posture", "rest", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual(code, 1)
            self.assertIn("REJECT SPOTALERTS exact updates", err)


class AdoptedStateTests(CutoverCase):
    """The other modes on the state the adoption leaves, with cognito as the mode that is still ahead."""

    def plan(self, revision=2):
        plan = adopted(spot_alerts_applied(cognito_plan()), revision)
        cognito_sync(plan)
        return plan

    def judged(self, plan, read_back=P3C1_READ_BACK, posture=None):
        return lambda: G.validate_cognito(G.runtime_posture(G.released_service(plan), posture), SOURCE_ADOPTED, GRANTS, read_back, COGNITO_INPUTS)

    def passes(self, plan, **options):
        try:
            return self.judged(plan, **options)()
        except G.Rejected as error:
            self.fail("the plan was refused: %s" % error)

    def test_the_adopted_state_is_a_complete_root(self):
        self.assertEqual(self.passes(self.plan())["mode"], "cognito")
        for address in (API_TEMPLATE, RELEASE_MACHINE, RELEASE_ROLE, "aws_instance.demo"):
            plan = self.plan()
            for part in (plan["resource_changes"], plan["prior_state"]["values"]["root_module"]["resources"]):
                part[:] = [r for r in part if r["address"] != address]
            self.judge(self.judged(plan), "COGNITO wrong/incomplete root")
        # Neither state: the revision and the template both there, or neither.
        both = spot_alerts_applied(cognito_plan())
        prior = both["prior_state"]["values"]["root_module"]["resources"]
        prior.append({"address": API_TEMPLATE, "mode": "managed", "type": "aws_ecs_task_definition", "values": {}})
        self.assertFalse(G.release_adopted({r["address"] for r in prior}))
        self.assertFalse(G.release_adopted(set()))

    def test_the_desired_image_is_read_back_alone(self):
        """The running image is not in the state any more, and the On-Demand standby takes a release at its next boot."""
        plan = self.plan()
        bind_refreshed(plan, LAST_GOOD, api_parameter_values(LAST_GOOD, API_OTHER, 12))
        cognito_sync(plan)
        self.passes(plan)
        self.judge(self.judged(plan, read_back=API_OTHER + "@31"), "P3C1 desired read-back")

    def released(self, before=API_OTHER, versions=(29, 9)):
        """The plan after a release and the standby's next boot: both parameters moved from `before` to the live SHA."""
        plan = self.plan(revision=5)
        plan["resource_drift"] = [released_drift(plan)]
        for address, version in zip((DESIRED, LAST_GOOD), versions):
            plan["resource_drift"].append(api_parameter_drift(plan, address, before, version))
        return plan

    def test_the_images_a_release_recorded(self):
        """The shape of the saved plan of 2026-12-08, the one real plan with both values moved: value and version alone."""
        plan = self.released()
        self.assertEqual([sorted(k for k, v in d["change"]["after"].items() if d["change"]["before"][k] != v) for d in plan["resource_drift"][1:]], [["value", "version"]] * 2)
        self.passes(plan)
        for left in (DESIRED, LAST_GOOD):  # Each alone: the standby has not booted yet, or an apply came between.
            only = copy.deepcopy(plan)
            only["resource_drift"] = [d for d in plan["resource_drift"] if d["address"] == left]
            self.passes(only)
        self.passes(self.released(before=P3C1_SHA))
        self.judge(self.judged(plan, read_back=P3C1_SHA + "@30"), "P3C1 desired read-back")
        self.judge(self.judged(plan, read_back=API_OTHER + "@31"), "P3C1 desired read-back")

    def test_a_parameter_drift_that_is_no_release(self):
        for position, address in ((1, DESIRED), (2, LAST_GOOD)):
            def rejected(edit, prefix, address=address, position=position):
                plan = self.released()
                edit(plan, plan["resource_drift"][position])
                with self.subTest(address=address, prefix=prefix):
                    self.judge(self.judged(plan), prefix)
            label = "RELEASED " + address
            rejected(lambda p, d: p["resource_drift"].append(copy.deepcopy(d)), label + " drift duplicate")
            for value in ("none", API_OTHER[:39], API_OTHER + "0", API_OTHER.upper().replace("0", "A"), "", None, 7):
                rejected(lambda p, d, v=value: d["change"]["before"].update(value=v), "RELEASED parameter value")
            rejected(lambda p, d: d["change"]["after"].update(value="none"), "RELEASED parameter value")
            rejected(lambda p, d: d["change"].update(before=None), "RELEASED parameter value")
            rejected(lambda p, d: d["change"].update(actions=["delete", "create"]), label + " drift action")
            rejected(lambda p, d: d["change"].update(after_unknown={"value": True}), label + " drift action")
            rejected(lambda p, d: d["change"].update(importing={"id": "x"}), label + " drift action")
            rejected(lambda p, d: d.update(previous_address="aws_ssm_parameter.old"), label + " drift action")
            for field, value in (("type", "SecureString"), ("tier", "Advanced"), ("allowed_pattern", ".*"), ("description", "other"), ("tags", {"Name": "other"})):
                rejected(lambda p, d, f=field, v=value: d["change"]["before"].update({f: v}), label + " drift fields")
            for version in (31 if address == DESIRED else 12, 99, "9", None):
                rejected(lambda p, d, v=version: d["change"]["before"].update(version=v), label + " drift ")
            rejected(lambda p, d: d["change"]["after"].update(value="0" * 40), label + " drift values")
            rejected(lambda p, d: d["change"]["after"].update(version=98), label + " drift values")
            rejected(lambda p, d, a=address: self.change(p, a).update(actions=["update"]), "COGNITO")

    def test_the_marker_of_a_pending_migration_stays_a_drift(self):
        for value in ("none", API_OTHER):
            plan = self.released()
            plan["resource_drift"].append(api_parameter_drift(plan, API_PENDING, value, 1))
            self.judge(self.judged(plan), "PG4 unexpected drift")

    def test_before_the_adoption_no_parameter_moves(self):
        for address, version, prefix in ((DESIRED, 29, "P3C1 desired drift"), (LAST_GOOD, 9, "PG4 unexpected drift")):
            plan = spot_alerts_applied(cognito_plan())
            cognito_sync(plan)
            plan["resource_drift"] = [api_parameter_drift(plan, address, API_OTHER, version)]
            self.judge(lambda: G.validate_cognito(plan, SOURCE_LIVE, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS), prefix)

    def test_the_revision_a_release_set(self):
        plan = self.plan(revision=5)
        plan["resource_drift"] = [released_drift(plan)]
        self.judge(lambda: G.validate_cognito(plan, SOURCE_ADOPTED, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS), "PG4 unexpected drift")
        self.passes(plan)
        # At rest the same drift also has the capacity, and the posture check takes that field alone.
        plan["resource_drift"] = [released_drift(plan, desired_count=1)]
        self.passes(plan, posture="rest")
        self.judge(self.judged(plan), "PG4 unexpected drift")
        plan["resource_drift"] = [released_drift(plan, desired_count=7)]
        self.judge(self.judged(plan, posture="rest"), "POSTURE drift desired_count")
        plan["resource_drift"] = [released_drift(plan, desired_count=1, name="another")]
        self.judge(self.judged(plan, posture="rest"), "POSTURE drift desired_count")
        plan["resource_drift"] = [released_drift(plan, name="another")]
        self.judge(self.judged(plan), "PG4 unexpected drift")

    def test_a_drift_that_is_no_release(self):
        def rejected(edit, prefix):
            plan = self.plan(revision=5)
            drift = released_drift(plan)
            plan["resource_drift"] = [drift]
            edit(plan, drift)
            self.judge(self.judged(plan), prefix)
        rejected(lambda p, d: p["resource_drift"].append(copy.deepcopy(d)), "RELEASED service drift duplicate")
        rejected(lambda p, d: d["change"].update(actions=["delete"]), "RELEASED service drift action")
        rejected(lambda p, d: d["change"].update(after_unknown={"arn": True}), "RELEASED service drift action")
        rejected(lambda p, d: d["change"].update(importing={"id": "x"}), "RELEASED service drift action")
        rejected(lambda p, d: d.update(previous_address="aws_ecs_service.old"), "RELEASED service drift action")
        rejected(lambda p, d: prior_entry(p, API_SERVICE)["values"].update(name="another"), "RELEASED service drift binding")
        rejected(lambda p, d: self.change(p, API_SERVICE).update(actions=["update"]), "RELEASED service drift binding")
        rejected(lambda p, d: self.change(p, API_SERVICE)["before"].update(name="another"), "RELEASED service drift binding")
        rejected(lambda p, d: self.change(p, API_SERVICE)["after"].update(name="another"), "RELEASED service drift binding")
        family = API_ARN + "task-definition/ec-portfolio-demo-api"
        for before in (family + "-measure:2", family + "-template:2", family, family + ":0", family.replace("000000000000", "111111111111") + ":2", None):
            rejected(lambda p, d, b=before: d["change"]["before"].update(task_definition=b), "RELEASED service revision")
        def running(plan, drift):
            for values in (drift["change"]["after"], prior_entry(plan, API_SERVICE)["values"], self.change(plan, API_SERVICE)["before"], self.change(plan, API_SERVICE)["after"]):
                values["task_definition"] = family + "-template:2"
        rejected(running, "RELEASED service revision")

    def test_before_the_adoption_the_service_revision_stays_a_drift(self):
        plan = spot_alerts_applied(cognito_plan())
        identity = {k: v for k, v in after(plan, API_SERVICE).items() if k in ("arn", "id", "name")}
        bind_refreshed(plan, API_SERVICE, {**api_service_values(API_SERVICE, API_ARN + "task-definition/ec-portfolio-demo-api:5", 0), **identity})
        cognito_sync(plan)
        plan["resource_drift"] = [released_drift(plan)]
        self.assertIs(G.released_service(plan), plan)
        self.judge(lambda: G.validate_cognito(G.released_service(plan), SOURCE_LIVE, GRANTS, P3C1_READ_BACK, COGNITO_INPUTS), "PG4 unexpected drift")

    def test_the_entry_point_takes_it_in_every_mode(self):
        entry = EntryTests("test_p3a3_mode_runs_its_own_validation")
        entry.setUp()
        entry.adopted = True
        with tempfile.TemporaryDirectory() as temporary:
            plan = self.plan(revision=5)
            posture_refreshed(plan, POSTURE_SERVICE, 0)
            plan["resource_drift"] = [released_drift(plan, desired_count=1), posture_drift(plan, POSTURE_GROUP, 1, 0)]
            entry.show_plan = plan
            saved, path = entry.files(temporary, plan)
            code, out, err = entry.call("cognito", "--runtime-posture", "rest", str(saved), str(path), ACCOUNT_SHA, P3C1_READ_BACK)
            self.assertEqual((code, json.loads(out or "{}").get("mode")), (0, "cognito"), err)


def suite_tests():
    """Every test of suite(), by test_id."""
    def flat(tests):
        for test in tests:
            yield from flat(test) if isinstance(test, unittest.TestSuite) else (test,)
    return {test_id(test): test for test in flat(suite())}


def mutant_run(mutated, only=None, record=None):
    """The suite against the mutated gate: the whole suite, or with `only` that one test. With `record`,
    the id of the first failing test is written to that path."""
    global G
    subject = types.ModuleType("p3a_gate_mutant")
    subject.__file__ = str(HERE / "cold-standby-plan-gate.py")
    exec(compile(mutated, "<syntactically-valid-offline-mutant>", "exec"), subject.__dict__)
    G = subject
    if only is None:
        tests = suite()
    else:
        test = suite_tests()[only]
        tests = unittest.TestSuite([type(test)(test._testMethodName)])
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0, resultclass=FirstFailureResult).run(tests)
    # A killed guard must allow an invalid fixture through (an assertion
    # failure). A mere malformed-shape exception is not a meaningful kill.
    if result.failures:
        if record:
            Path(record).write_text(test_id(result.failures[0][0]))
        return RUN_KILLED
    return RUN_PASSED if result.wasSuccessful() else RUN_ERRORED


def killer_first_run(mutated, killer, record=None):
    """The recorded killer alone in a fork of this untouched process; only if that is not an assertion
    failure (it passed, errored or broke), the whole suite here, exactly as mutant_run. With `record`,
    the killer is written to that path."""
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        status = os.EX_SOFTWARE
        try:
            status = mutant_run(mutated, only=killer)
        except BaseException:
            traceback.print_exc()
        finally:
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            finally:
                os._exit(status)
    _, wait_status = os.waitpid(pid, 0)
    if os.waitstatus_to_exitcode(wait_status) == RUN_KILLED:
        if record:
            Path(record).write_text(killer)
        return RUN_KILLED_ALONE
    return mutant_run(mutated, record=record)


def available_cpus():
    """The CPUs this process may run on (its affinity where the OS has one), not the host's count."""
    if hasattr(os, "process_cpu_count"):
        return os.process_cpu_count() or 1
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0)) or 1
    return os.cpu_count() or 1


def isolated_runs(jobs, workers):
    """Every job (a call returning a run status), each in a fresh fork of this
    process, at most `workers` at a time, so no run sees what another one
    changed. Returns the exit statuses in order, None for a run that never
    reported."""
    statuses = [None] * len(jobs)
    pending = list(enumerate(jobs))[::-1]
    running = {}
    sys.stdout.flush()
    sys.stderr.flush()
    while pending or running:
        while pending and len(running) < workers:
            index, job = pending.pop()
            pid = os.fork()
            if pid == 0:
                status = os.EX_SOFTWARE
                try:
                    status = job()
                except BaseException:
                    traceback.print_exc()
                finally:
                    try:
                        sys.stdout.flush()
                        sys.stderr.flush()
                    finally:
                        os._exit(status)
            running[pid] = index
        pid, wait_status = os.wait()
        if pid in running:
            statuses[running.pop(pid)] = os.waitstatus_to_exitcode(wait_status)
    return statuses


# Guards added by the drift revision (R1); reported separately.
REVISION_CODES = {"PG0 refreshed caller account mismatch", "PG0 caller provider binding", "PG0 provider credential override",
                  "PG4 unexpected drift", "PG4 document permissions", "PG4 configured document permissions",
                  "PG4 drift action/unknown", "PG4 drift refreshed no-op binding", "PG4 exact null-to-empty normalization", "PG4 inline observation shape",
                  "PG4 inline separate-policy binding", "PG4 inline policy content", "PG4 configured inline policy", "PG4 backstop schedule contract", "PG4 backstop unconfigured time", "PG4 backstop next occurrence"}


def mutation_runs(source):
    """Every mutant of the gate source in a fixed order: (id, kind, code, mutated source). The order and
    so the ids follow the source alone, which is what lets each shard pick its part of the same list."""
    tree = ast.parse(source)
    # Select every check guard that the behavioural fixtures exercise. A few
    # generic input-shape/duplicate guards are covered by negative fixtures but
    # not mutated when removing them merely causes an earlier Python shape
    # failure. No malformed mutant counts as killed.
    selected = {"PG0 refreshed caller account mismatch", "PG0 caller provider binding", "PG0 provider credential override",
                "PG0 us-east-1 provider config", "PG0 us-east-1 provider scope",
                "PG0 plan JSON is not a regular file", "PG0 saved plan is not a regular file", "PG0 terraform show of the saved plan failed",
                "PG0 plan JSON is not the saved plan", "PG0 Git source state unreadable", "PG0 source commit", "PG0 uncommitted Demo source",
                "PG0 source changed during the gate", "PG0 saved plan changed since review", "PG0 source commit changed since review",
                "PG5 new schedule/rule not DISABLED",
                "PG4 drift action/unknown", "PG4 drift refreshed no-op binding", "PG4 exact null-to-empty normalization", "PG4 inline observation shape",
                "PG4 inline separate-policy binding", "PG4 inline policy content", "PG4 configured inline policy", "PG4 backstop schedule contract", "PG4 backstop unconfigured time", "PG4 backstop next occurrence",
                "PG4 backstop recurrence shape", "PG0 plan format/version", "PG0 incomplete plan", "PG0 errored plan", "PG0 non-applyable plan",
                "PG1 replace/delete/update", "PG1 import/move", "PG2 wrong/incomplete root", "PG2 all prior resources represented",
                "PG2 planned resource coverage", "PG2 planned value inconsistency", "PG3 output changed", "PG3 output snapshot changed",
                "PG4 unexpected drift", "PG4 document permissions", "PG4 configured document permissions",
                "PG4 unexpected drift fields", "PG5 configuration provider/mode", "PG5 for_each mapping", "PG5 SM logging/tracing/version",
                "PG5 table extras", "PG5 shared SSM document", "PG5 target extras", "PG5 role extra permissions", "PG0 instance context", "PG0 ENI context", "PG0 EIP context", "PG0 unapproved account", "PG0 planned caller account mismatch",
                "PG0 database scope", "PG0 ASG scope", "PG0 CloudFront context", "PG2 unknown leaf has concrete value",
                "PG4 mirror separate-policy binding", "PG4 mirror inline binding", "PG4 mirror topic binding", "PG4 mirror refreshed value",
                "PG4 mirror previous value", "PG4 configured mirror", "PG4 database patch upgrade",
                "PG4 role policies binding", "PG4 role policies refreshed value", "PG4 role policies previous value", "PG4 configured role policies",
                "PG4 role policies shape", "PG4 role policies duplicate name"}
    # "PG4 mirror document shape" is not mutated: without it a document that is not a string still fails, as a
    # TypeError the entry point reports as NOT VERIFIED; it stays as the named second line.
    # "PG5 computed setting with a planned value " and "PG5 computed setting
    # configured " are not mutated: an unknown leaf with a value is rejected by
    # PG2 first, and a configured setting by the exact configuration match and
    # the reviewed values; they stay as a second line.
    prefixes = {"PG2 existing changed ", "PG2 existing unknown/moved", "PG5 configuration references ", "PG5 configuration constant ", "PG5 configuration block ",
                "PG5 unexpected unknown ", "PG5 partially unknown computed setting ",
                "PG5 configuration attributes ", "PG5 unverifiable unknown ", "PG5 reviewed JSON content ", "PG5 reviewed source value ", "PG5 reviewed source collection ", "PG0 scope "}
    chosen = []
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.func.id != "check" or len(call.args) != 2:
            continue
        code = message_code(call.args[1])
        if code in selected or code in prefixes or (code or "").startswith(("P3A2 ", "P3A3 ", "P3A6 ", "P3C0 ", "P3A7 ", "P3A8 ", "P3C ", "P3R ", "P3C1 ", "P3C2 ", "P3C3 ", "P3C4 ", "P3C5 ", "P3C6 ", "P3C7 ", "P3C9 ", "P3C8 ", "SPOTALERTS ", "RELEASE ", "RELEASED ", "SPOTMIX ", "BUNDLE ", "COGNITO ", "API ", "POSTURE ", "ROLECOPY ", "PJ ", "<label> ", "PG4 removed inline")):
            chosen.append((call, code))
    lines = source.splitlines(keepends=True)
    runs = []
    for index, (call, code) in enumerate(chosen):
        condition = call.args[0]
        start = sum(map(len, lines[:condition.lineno - 1])) + condition.col_offset
        end = sum(map(len, lines[:condition.end_lineno - 1])) + condition.end_col_offset
        runs.append(("G%03d" % index, "guard", code, source[:start] + "True" + source[end:]))
    # The scope of the first-refresh rules and each condition inside their guards,
    # which replacing a whole guard cannot tell apart. Every one must match
    # before any mutant runs.
    for index, (label, old, new) in enumerate(SCOPE_MUTATIONS):
        if source.count(old) != 1:
            raise AssertionError("scope mutation does not match once: " + label)
        runs.append(("S%03d" % index, "scope", label, source.replace(old, new)))
    return runs


def mutant_keys(runs):
    """A key for each mutant that unrelated gate edits keep: its kind, its code, and which occurrence of
    that code in the fixed mutant list it is."""
    seen = {}
    keys = []
    for _, kind, code, _ in runs:
        occurrence = seen[kind, code] = seen.get((kind, code), -1) + 1
        keys.append("%s %d %s" % (kind, occurrence, code))
    return keys


def recorded_killers():
    """The recorded killer of each mutant key (see KILLERS); none when there is no record yet."""
    if not KILLERS.exists():
        print("No recorded killers: every mutant runs the whole suite")
        return {}
    data = json.loads(KILLERS.read_text())
    killers = data.get("killers") if isinstance(data, dict) else None
    if not isinstance(killers, dict) or data.get("format") != KILLERS_FORMAT or not all(
            isinstance(key, str) and isinstance(test, str) for key, test in killers.items()):
        raise AssertionError("malformed recorded killers: " + KILLERS.name)
    return killers


def usable_killers(killers, source, workers):
    """The recorded killers that are still tests of the suite and pass alone on the unmodified gate, each
    in a fresh fork as a mutant's would run. One that fails alone depends on another test: it is not
    used, and its mutants run the whole suite."""
    tests = sorted(set(killers) & set(suite_tests()))
    statuses = isolated_runs([functools.partial(mutant_run, source, only=test) for test in tests], workers)
    usable = {test for test, status in zip(tests, statuses) if status == RUN_PASSED}
    if len(usable) != len(tests):
        print("Recorded killers not used (they do not pass alone on the unmodified gate): " + ", ".join(sorted(set(tests) - usable)))
    return usable


def run_isolated(runs, keys, source, record=None):
    """Each mutant runs in its own fork of this process, as many at a time as
    this process has CPUs: its recorded killer alone first, and the whole
    suite when that does not kill it. With `record` (a directory), the test
    that killed each mutant is written there under its position. The
    unmodified source runs the whole suite the same way as the control: the
    runner itself must not fail the suite, or no kill would mean anything.
    Returns the status of each run and of the control."""
    workers = available_cpus()
    killers = recorded_killers()
    usable = usable_killers({killers[key] for key in keys if key in killers}, source, workers)
    paths = [os.path.join(record, str(index)) if record else None for index in range(len(runs))]
    jobs = [functools.partial(killer_first_run, mutated, killers[key], record=path) if killers.get(key) in usable
            else functools.partial(mutant_run, mutated, record=path) for (_, _, _, mutated), key, path in zip(runs, keys, paths)]
    print("Mutation runs: %d mutants and the unmodified control, %d at a time" % (len(runs), workers))
    *statuses, control = isolated_runs(jobs + [functools.partial(mutant_run, source)], workers)
    print("Killed by the recorded killer alone: %d; by the whole suite: %d" % (statuses.count(RUN_KILLED_ALONE), statuses.count(RUN_KILLED)))
    return statuses, control


def mutations(record=None):
    """Every mutant and the control; with `record` (a file), the test that killed each mutant (its
    recorded killer, or the first failing test of the whole suite) is written there as the recorded
    killers, only when every mutant was killed."""
    source = (HERE / "cold-standby-plan-gate.py").read_text()
    runs = mutation_runs(source)
    keys = mutant_keys(runs)
    with tempfile.TemporaryDirectory() as directory:
        statuses, control = run_isolated(runs, keys, source, record=directory if record else None)
        found = {key: Path(directory, str(index)).read_text() for index, key in enumerate(keys) if Path(directory, str(index)).exists()}
    unfinished = [code for (_, _, code, _), status in zip(runs, statuses) if status not in (RUN_PASSED, RUN_ERRORED) + KILLED_STATUSES]
    if unfinished:
        raise AssertionError("mutant runs did not finish: " + ", ".join(unfinished))
    if control != RUN_PASSED:
        raise AssertionError("unmodified control failed in the mutant runner")
    killed = [(kind, code) for (_, kind, code, _), status in zip(runs, statuses) if status in KILLED_STATUSES]
    survived = [code for (_, _, code, _), status in zip(runs, statuses) if status not in KILLED_STATUSES]
    guards = [code for _, kind, code, _ in runs if kind == "guard"]
    killed_guards = [code for kind, code in killed if kind == "guard"]
    print("Plan gate mutation: %d/%d killed" % (len(killed_guards), len(guards)))
    print("First-refresh scope mutation: %d/%d killed" % (sum(kind == "scope" for kind, _ in killed), len(SCOPE_MUTATIONS)))
    print("Original guards: %d/%d; R1 guards: %d/%d" % (
        sum(c not in REVISION_CODES for c in killed_guards), sum(c not in REVISION_CODES for c in guards),
        sum(c in REVISION_CODES for c in killed_guards), sum(c in REVISION_CODES for c in guards)))
    if survived:
        print("SURVIVED: " + ", ".join(survived))
        return 1
    if record:
        if sorted(found) != sorted(keys):
            raise AssertionError("a killed mutant recorded no killer")
        Path(record).write_text(json.dumps({"format": KILLERS_FORMAT, "killers": found}, sort_keys=True, indent=1) + "\n")
        print("Recorded the killers of %d mutants in %s" % (len(found), record))
    return 0


def mutation_shard(shard, shards, report):
    """Runs the mutants of one shard (see cold-standby-plan-gate.shards.py) and the control, and writes
    the shard report the aggregation checks. Fails on anything but a passed control and all killed."""
    source = (HERE / "cold-standby-plan-gate.py").read_text()
    runs = mutation_runs(source)
    keys = mutant_keys(runs)
    manifest = [{"id": mutant, "kind": kind, "code": code, "revision": kind == "guard" and code in REVISION_CODES,
                 "sha256": SHARDS.sha256_text(mutated)} for mutant, kind, code, mutated in runs]
    positions = [position for position in range(len(runs)) if SHARDS.in_shard(position, shard, shards)]
    selected = [runs[position] for position in positions]
    print("Mutation shard %d/%d: %d of the %d mutants" % (shard, shards, len(selected), len(runs)))
    statuses, control = run_isolated(selected, [keys[position] for position in positions], source)
    names = {RUN_KILLED: SHARDS.KILLED, RUN_KILLED_ALONE: SHARDS.KILLED, RUN_PASSED: SHARDS.SURVIVED, RUN_ERRORED: SHARDS.ERRORED}
    results = {mutant: names.get(status, SHARDS.UNFINISHED) for (mutant, _, _, _), status in zip(selected, statuses)}
    control_status = SHARDS.CONTROL_PASSED if control == RUN_PASSED else "failed (%r)" % (control,)
    SHARDS.write_report(report, shard, shards, manifest, control_status, results)
    failed = ["%s %s (%s)" % (mutant, code, results[mutant]) for mutant, _, code, _ in selected if results[mutant] != SHARDS.KILLED]
    print("Mutation shard %d/%d: %d/%d killed, control %s" % (shard, shards, len(selected) - len(failed), len(selected), control_status))
    if failed:
        print("NOT KILLED: " + ", ".join(failed))
    return 0 if not failed and control_status == SHARDS.CONTROL_PASSED else 1


if __name__ == "__main__":
    def offline_process_audit(event, arguments):
        if event == "subprocess.Popen":
            if arguments[1] != [ORIGINAL.exporter.TF_DEFAULT, "console", "-no-color"]:
                raise RuntimeError("offline tests forbid every subprocess except provider-free Terraform console")
        if event in ("socket.connect", "socket.getaddrinfo"):
            raise RuntimeError("offline tests forbid network access")
    sys.addaudithook(offline_process_audit)
    # Actual HCL is evaluated once; behavioural cases reuse the independent
    # console result. It is not a policy implementation copied into fixtures.
    SOURCE_ADOPTED = ORIGINAL.exporter.export(ORIGINAL.exporter.fixture_context())
    RELEASE_SOURCE = ORIGINAL.exporter.export_release(ORIGINAL.exporter.fixture_context())
    SOURCE_LIVE = before_release_workflow(SOURCE_ADOPTED)
    RENDERED_LIVE = before_spot_alerts(SOURCE_LIVE)
    RENDERED = inert(RENDERED_LIVE)
    GRANTS = ORIGINAL.exporter.export_grants(ORIGINAL.exporter.fixture_context())
    CUTOVER = ORIGINAL.exporter.export_cutover(ORIGINAL.exporter.fixture_context())
    COGNITO_INPUTS = ORIGINAL.cognito_contract.real_inputs()
    ROLLBACK = rollback_source(CUTOVER)
    PLAN = json.loads(json.dumps(make_plan(RENDERED)))
    REVISION_NEGATIVES = 0
    shard = len(sys.argv) == 6 and sys.argv[1] == "--mutation" and sys.argv[2] == "--shard" and sys.argv[4] == "--report"
    if not (len(sys.argv) == 1 or shard or sys.argv[1:] == ["--mutation"] or (len(sys.argv) == 4 and sys.argv[1:3] == ["--mutation", "--record-killers"])):
        raise SystemExit("Only --mutation [--shard I/N --report FILE | --record-killers FILE] is accepted; no gate bypass or AWS execution mode")
    # A shard does not run the suite first: CI runs it in the offline suite job,
    # and the shard's control runs the whole suite on the unmodified gate.
    if not shard:
        result = unittest.TextTestRunner(verbosity=2).run(suite())
        print("Fixture negative checks:", FIXTURE_CHECKS)
        print("R1 drift negative checks:", REVISION_NEGATIVES)
        print("Test cases:", suite().countTestCases())
        if not result.wasSuccessful():
            sys.exit(1)
    if sys.argv[1:] == ["--mutation"]:
        sys.exit(mutations())
    if len(sys.argv) == 4:
        sys.exit(mutations(record=sys.argv[3]))
    if shard:
        sys.exit(mutation_shard(*SHARDS.parse_shard(sys.argv[3]), sys.argv[5]))
