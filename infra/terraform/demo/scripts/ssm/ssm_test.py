#!/usr/bin/env python3
"""Offline document, host-fixture and mutation checks; zero subprocess AWS calls.

Mutation runs the same behavioural fixtures against altered production code.
All transport/command access is replaced by FakeHost, never a real Host.
"""
import ast
import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import types
import unittest
from unittest import mock

sys.dont_write_bytecode = True
import ssm_documents as documents
import ssm_runtime as runtime

ROOT = Path(__file__).resolve().parents[2]
MODULE = runtime
FIXTURE_ACCOUNT = "000000000000"
ENV = {"SSM_expectedImageSha": "a" * 40,
       "SSM_expectedImageRepository": FIXTURE_ACCOUNT + ".dkr.ecr.ap-northeast-1.amazonaws.com/ec-portfolio-demo-api",
       "SSM_expectedTaskDefinitionArn": "arn:aws:ecs:ap-northeast-1:" + FIXTURE_ACCOUNT + ":task-definition/ec-portfolio-demo-api:23",
       "SSM_checkMode": "local", "SSM_cloudFrontDomain": "dexample.cloudfront.net"}
TOKEN = "MOCK_SECRET_MUST_NEVER_BE_LOGGED_123456789"
CONTAINER_ID = "abcdef012345"
CONVERGED = "Result=success\nExecMainStatus=0\nExecMainStartTimestampMonotonic=100\nActiveState=inactive\nSubState=dead\nJob=\n"
CONVERGING = "Result=success\nExecMainStatus=0\nExecMainStartTimestampMonotonic=100\nActiveState=activating\nSubState=start\nJob=12\n"
START_QUEUED = "Result=success\nExecMainStatus=0\nExecMainStartTimestampMonotonic=0\nActiveState=inactive\nSubState=dead\nJob=12\n"


class Service:
    """What Amazon ECS documents ("Container image resolution"): the first task of a deployment starts with the reference of the
    task definition and fixes the digest; every later task of that deployment starts with both. A deployment made while no host
    runs fixes no digest. Seen on 2026-12-25: 3 releases passed, and the host that replaced the released one was refused (#253)."""
    IMAGE, DIGEST = ENV["SSM_expectedImageRepository"] + ":" + "a" * 40, "@sha256:" + "5" * 64

    def __init__(self):
        self.hosts, self.digest = 0, ""

    def start_task(self, first):
        image = self.IMAGE + self.digest
        if first:
            self.digest = self.DIGEST
        return image

    def deploy(self):
        """A release: the reference the running host's task starts with; none without a host."""
        self.digest = ""
        return self.start_task(True) if self.hosts else None

    def replace_host(self):
        self.hosts = 1
        return self.start_task(False)


class FakeHost:
    def __init__(self):
        self.calls = []
        self.converge = CONVERGED
        self.api = {"State": {"Running": True}, "Config": {"Image": ENV["SSM_expectedImageRepository"] + ":" + "a" * 40,
                    "Labels": {"com.amazonaws.ecs.cluster": "ec-portfolio-demo", "com.amazonaws.ecs.task-definition-family": "ec-portfolio-demo-api",
                               "com.amazonaws.ecs.task-definition-version": "23"}},
                    "NetworkSettings": {"Ports": {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8080"}]}},
                    "HostConfig": {"NetworkMode": "host"}}
        self.valkey = {"State": {"Running": True}, "NetworkSettings": {"Ports": {"6379/tcp": None}}}
        self.docker_ids = CONTAINER_ID + "\n"
        self.markers = True
        self.fail_command = None
        self.http80 = ""
        self.ipv4 = {}
        self.ipv6 = ""
        self.health = {"status": "UP", "components": {"readinessState": {"status": "UP"}, "db": {"status": "UP"}, "redis": {"status": "UP"}}}
        self.readiness_status = 200
        self.origin_denied = 403
        self.origin_invalid = 403
        self.origin_valid = 200
        self.origin_tls = True
        self.public_status = 200
        self.public_body = "[]"
        self.echo = True
        self.duplicate_echo = False
        self.log_present = True
        self.log_duplicate = False
        self.log_change = {}
        self.log_delay = 0
        self.log_reads = 0
        self.last_correlation = ""
        self.inspect_shape = None

    def command(self, argv, timeout=20):
        self.calls.append(("command", argv))
        if self.fail_command and self.fail_command in argv:
            raise MODULE.CheckFailure("mock-command-failed")
        if argv[:2] == ["systemctl", "show"]:
            return self.converge
        if argv[:2] == ["systemctl", "is-active"]:
            return ""
        if argv[:2] == ["docker", "ps"]:
            return self.docker_ids
        if argv[:2] == ["docker", "inspect"]:
            if self.inspect_shape is not None:
                return json.dumps(self.inspect_shape)
            return json.dumps([self.valkey if argv[2] == "ec-portfolio-demo-valkey" else self.api])
        if argv[:2] == ["docker", "logs"]:
            self.log_reads += 1
            if not self.log_present or self.log_reads <= self.log_delay:
                return ""
            record = {"correlationId": self.last_correlation, "httpMethod": "GET", "requestPath": "/api/public/categories", "httpStatus": 200, "message": "HTTP request completed"}
            record.update(self.log_change)
            result = json.dumps(record) + "\n"
            return result * (2 if self.log_duplicate else 1)
        if argv[0] == "ss":
            port = argv[-1].split(":")[-1]
            if port == "80":
                return self.http80
            if "-ltn6" in argv:
                return self.ipv6
            return self.ipv4.get(port, "LISTEN 0 100 127.0.0.1:" + port + " 0.0.0.0:*\n")
        raise AssertionError("Unmocked command: " + repr(argv))

    def exists(self, path):
        self.calls.append(("exists", path))
        return self.markers

    def token(self):
        self.calls.append(("token",))
        return TOKEN

    def pause(self):
        self.calls.append(("pause",))

    def request(self, domain, path, headers=None, local_tls=False):
        # Only the fixed, reviewed HTTP routes may be used by production code.
        self.calls.append(("request", domain, path, local_tls))
        assert domain in ("127.0.0.1", "origin-demo.yoonec.dev", "dexample.cloudfront.net")
        assert path == "/actuator/health/readiness" or path.startswith("/api/public/categories?p3probe=")
        if local_tls:
            if not self.origin_tls:
                raise MODULE.CheckFailure("mock-tls-failed")
            if (headers or {}).get("X-Origin-Verify") != TOKEN:
                return (self.origin_invalid if headers else self.origin_denied), [], "DENIED"
            return self.origin_valid, [], json.dumps(self.health)
        if path.startswith("/api/public/categories"):
            self.last_correlation = headers["X-Correlation-ID"]
            echoed = [("X-Correlation-ID", self.last_correlation if self.echo else "wrong-host")]
            if self.duplicate_echo:
                echoed *= 2
            return self.public_status, echoed, self.public_body
        return self.readiness_status, [], json.dumps(self.health)


class HostChecks(unittest.TestCase):
    def run_check(self, kind="od", host=None, mode="local", env=None):
        values = dict(ENV if env is None else env)
        values["SSM_checkMode"] = mode
        return MODULE.check(kind, values, host or FakeHost(), now=1700000000)

    def reject(self, mutate, kind="od", mode="local", code=None):
        host = FakeHost()
        mutate(host)
        with self.assertRaises(MODULE.CheckFailure) as err:
            self.run_check(kind, host, mode)
        if code:
            self.assertEqual(str(err.exception), code)

    def test_local_and_e2e_success_both_hosts(self):
        for kind in ("od", "spot"):
            for mode in ("local", "endToEnd"):
                with self.subTest(kind=kind, mode=mode):
                    host = FakeHost()
                    result = self.run_check(kind, host, mode)
                    self.assertEqual(result["result"], "PASS")
                    self.assertEqual(result["imageSha"], "a" * 40)
                    self.assertEqual(any(c[0] == "command" and c[1][:2] == ["docker", "logs"] for c in host.calls), mode == "endToEnd")
                    self.assertNotIn(TOKEN, json.dumps(result))

    def test_missing_env_every_parameter(self):
        for key in ENV:
            env = dict(ENV)
            del env[key]
            with self.subTest(key=key), self.assertRaises(MODULE.CheckFailure):
                MODULE.parameters(env)

    def test_parameter_injections(self):
        for key in ENV:
            for value in ("$(touch /tmp/P3A-MUST-NOT-EXIST)", "'; exit 0; #", "value\nextra", ""):
                env = dict(ENV, **{key: value})
                with self.subTest(key=key, value=value), self.assertRaises(MODULE.CheckFailure):
                    MODULE.parameters(env)

    def test_parameters_exact_scope(self):
        for key, value in (("SSM_expectedImageSha", "A" * 40), ("SSM_expectedImageSha", "a" * 41),
                           ("SSM_expectedImageRepository", ENV["SSM_expectedImageRepository"].replace("-api", "-api-measure")),
                           ("SSM_expectedTaskDefinitionArn", ENV["SSM_expectedTaskDefinitionArn"].replace("000000000000", "111111111111")),
                           ("SSM_expectedTaskDefinitionArn", ENV["SSM_expectedTaskDefinitionArn"].replace(":23", ":0")),
                           ("SSM_cloudFrontDomain", "https://dexample.cloudfront.net"), ("SSM_cloudFrontDomain", "dexample.cloudfront.net.attacker.test")):
            with self.subTest(key=key, value=value), self.assertRaises(MODULE.CheckFailure):
                MODULE.parameters(dict(ENV, **{key: value}))

    def test_convergence_failed_not_completed_or_never_ran(self):
        for before, after in (("Result=success", "Result=exit-code"), ("ExecMainStatus=0", "ExecMainStatus=1"),
                              ("Monotonic=100", "Monotonic=0"), ("ActiveState=inactive", "ActiveState=activating")):
            self.reject(lambda h: setattr(h, "converge", h.converge.replace(before, after)), code="convergence-not-successful-this-boot")

    def test_convergence_running_is_not_ready_not_failure(self):
        for state, code in ((CONVERGING, "convergence-in-progress"), (START_QUEUED, "convergence-start-queued")):
            for mode in ("local", "endToEnd"):
                host = FakeHost()
                host.converge = state
                with self.subTest(code=code, mode=mode), self.assertRaises(MODULE.NotReady) as caught:
                    self.run_check("od", host, mode)
                self.assertEqual(str(caught.exception), code)
                # No later check runs, so a partial boot cannot pass or fail any of them.
                self.assertEqual([c[1][:2] for c in host.calls], [["systemctl", "show"]])

    def test_not_ready_is_not_a_check_failure(self):
        self.assertFalse(issubclass(MODULE.NotReady, MODULE.CheckFailure))

    def test_convergence_states_that_must_fail(self):
        no_job = lambda text: text.replace("Job=12", "Job=")
        started_failed = CONVERGED.replace("Result=success", "Result=exit-code").replace("ExecMainStatus=0", "ExecMainStatus=1").replace("ActiveState=inactive", "ActiveState=failed").replace("SubState=dead", "SubState=failed")
        for label, value in (("failed", started_failed),
                             ("failed by timeout", started_failed.replace("Result=exit-code", "Result=timeout")),
                             ("never started", no_job(START_QUEUED)),
                             ("never started, no job field", START_QUEUED.replace("Job=12\n", "")),
                             ("never started, job zero", START_QUEUED.replace("Job=12", "Job=0")),
                             ("activating without a start this boot", CONVERGING.replace("Monotonic=100", "Monotonic=0")),
                             ("activating after a failure", CONVERGING.replace("Result=success", "Result=exit-code")),
                             ("activating with an exit status", CONVERGING.replace("ExecMainStatus=0", "ExecMainStatus=1")),
                             ("activating in another sub-state", CONVERGING.replace("SubState=start", "SubState=auto-restart")),
                             ("queued after a failure", START_QUEUED.replace("Result=success", "Result=exit-code")),
                             ("queued with an exit status", START_QUEUED.replace("ExecMainStatus=0", "ExecMainStatus=1")),
                             ("queued in another state", START_QUEUED.replace("ActiveState=inactive", "ActiveState=deactivating")),
                             ("finished with a job pending", CONVERGED.replace("Job=", "Job=13")),
                             ("deactivating", CONVERGED.replace("ActiveState=inactive", "ActiveState=deactivating")),
                             ("reloading", CONVERGED.replace("ActiveState=inactive", "ActiveState=reloading")),
                             ("unknown active state", CONVERGED.replace("ActiveState=inactive", "ActiveState=maintenance")),
                             ("no sub-state", CONVERGED.replace("SubState=dead\n", "")),
                             ("no active state", CONVERGED.replace("ActiveState=inactive\n", "")),
                             ("no result", CONVERGED.replace("Result=success\n", "")),
                             ("no exit status", CONVERGED.replace("ExecMainStatus=0\n", "")),
                             ("no start time", CONVERGED.replace("ExecMainStartTimestampMonotonic=100\n", "")),
                             ("start time not a number", CONVERGED.replace("Monotonic=100", "Monotonic=soon")),
                             ("job not a number", START_QUEUED.replace("Job=12", "Job=start")),
                             ("empty answer", "")):
            with self.subTest(label):
                self.reject(lambda h, v=value: setattr(h, "converge", v), code="convergence-not-successful-this-boot")

    def test_later_failures_still_fail_after_convergence(self):
        self.reject(lambda h: h.api["State"].update(Running=False), code="api-not-running")
        self.reject(lambda h: h.valkey["State"].update(Running=False), code="valkey-not-running")
        self.reject(lambda h: setattr(h, "readiness_status", 503), code="readiness-http-status")
        self.reject(lambda h: setattr(h, "origin_tls", False), code="mock-tls-failed")
        self.reject(lambda h: setattr(h, "fail_command", "docker"), code="mock-command-failed")

    def test_spot_never_reads_or_waits_for_convergence(self):
        for state in (CONVERGING, START_QUEUED, "ActiveState=failed\n"):
            host = FakeHost()
            host.converge = state
            self.assertEqual(self.run_check("spot", host)["result"], "PASS")
            self.assertFalse(any(c[0] == "command" and c[1][:2] == ["systemctl", "show"] for c in host.calls))

    def run_main(self, side_effect=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(MODULE, "check", side_effect=side_effect, return_value={"result": "PASS"}), \
                mock.patch.object(MODULE.os, "geteuid", return_value=0), mock.patch.object(MODULE.sys, "argv", ["doc", "od"]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = MODULE.main()
        return code, out.getvalue(), err.getvalue()

    def test_main_exit_contract(self):
        self.assertEqual(self.run_main()[0], 0)
        for reason in ("convergence-in-progress", "convergence-start-queued"):
            self.assertEqual(self.run_main(MODULE.NotReady(reason)), (75, "NOT_READY " + reason + "\n", ""))
        self.assertEqual(self.run_main(MODULE.CheckFailure("api-not-running")), (1, "", "FAIL api-not-running\n"))
        self.assertEqual(self.run_main(KeyError("x")), (1, "", "FAIL unexpected-response-shape\n"))

    def test_convergence_duplicate_field(self):
        self.reject(lambda h: setattr(h, "converge", h.converge + "Result=success\n"))
        self.reject(lambda h: setattr(h, "converge", h.converge + "not-a-property\n"))

    def test_invalid_kind_and_inspect_shape(self):
        with self.assertRaises(MODULE.CheckFailure):
            self.run_check("measure")
        for shape in ([], [{}, {}], {}):
            self.reject(lambda h: setattr(h, "inspect_shape", shape))

    def test_images_must_match_exact_repository_and_sha(self):
        for kind in ("od", "spot"):
            for image in (ENV["SSM_expectedImageRepository"] + ":" + "b" * 40, "attacker/image:" + "a" * 40):
                self.reject(lambda h: h.api["Config"].update(Image=image), kind, code="running-image-mismatch")

    def test_a_spot_host_replaced_after_a_release(self):
        """#253: a release, then another host (an interruption, the next morning), as often as it happens."""
        service, seen = Service(), []
        for step in (service.replace_host, service.deploy, service.replace_host, service.replace_host, service.deploy, service.deploy, service.replace_host):
            host = FakeHost()
            host.api["Config"]["Image"] = step()
            seen.append(host.api["Config"]["Image"])
            for mode in ("local", "endToEnd"):
                self.assertEqual(self.run_check("spot", host, mode)["result"], "PASS")
        self.assertEqual([image.endswith(Service.DIGEST) for image in seen], [False, False, True, True, False, False, True])
        service.hosts = 0
        self.assertIsNone(service.deploy())
        self.assertEqual(service.replace_host(), Service.IMAGE)

    def test_a_digest_does_not_replace_the_tag(self):
        image, digest = Service.IMAGE, Service.DIGEST
        for wrong in (ENV["SSM_expectedImageRepository"] + digest, ENV["SSM_expectedImageRepository"] + ":" + "b" * 40 + digest, "attacker/image:" + "a" * 40 + digest, image + digest[:-1],
                      image + digest + "5", image + digest.replace("5", "F"), image + digest.replace("sha256", "sha512"), image + digest + digest, image + "@", image + digest + "\n", " " + image,
                      image.replace(".", "x") + digest, "", None, [image]):
            self.reject(lambda h: h.api["Config"].update(Image=wrong), "spot", code="running-image-mismatch")
        self.reject(lambda h: h.api["Config"].update(Image=image + digest), "od", code="running-image-mismatch")

    def test_running_and_valkey(self):
        self.reject(lambda h: h.api["State"].update(Running=False), code="api-not-running")
        self.reject(lambda h: h.valkey["State"].update(Running=False), code="valkey-not-running")
        self.reject(lambda h: h.valkey["NetworkSettings"]["Ports"].update({"6379/tcp": [{"HostIp": "0.0.0.0", "HostPort": "6379"}]}), code="valkey-public-port")

    def test_api_port_binding(self):
        for binding in (None, [], [{"HostIp": "0.0.0.0", "HostPort": "8080"}], [{"HostIp": "127.0.0.1", "HostPort": "8081"}]):
            self.reject(lambda h: h.api["NetworkSettings"]["Ports"].update({"8080/tcp": binding}), code="api-non-loopback-binding")
        self.reject(lambda h: h.api["NetworkSettings"]["Ports"].update({"9999/tcp": [{"HostIp": "0.0.0.0", "HostPort": "9999"}]}), code="api-extra-published-port")

    def test_spot_markers_agent_count_and_td(self):
        self.reject(lambda h: setattr(h, "markers", False), "spot", code="spot-bootstrap-not-ready")
        self.reject(lambda h: setattr(h, "fail_command", "ecs"), "spot")
        for ids in ("", CONTAINER_ID + "\n" + CONTAINER_ID + "\n", "$(shell)"):
            self.reject(lambda h: setattr(h, "docker_ids", ids), "spot", code="ecs-api-count-or-identifier")
        for key, value, code in (("com.amazonaws.ecs.cluster", "ec-portfolio-demo-measure", "ecs-cluster-mismatch"),
                                  ("com.amazonaws.ecs.task-definition-family", "ec-portfolio-demo-api-measure", "ecs-task-definition-mismatch"),
                                  ("com.amazonaws.ecs.task-definition-version", "22", "ecs-task-definition-mismatch")):
            self.reject(lambda h: h.api["Config"]["Labels"].update({key: value}), "spot", code=code)
        self.reject(lambda h: h.api["HostConfig"].update(NetworkMode="bridge"), "spot", code="ecs-network-mode")

    def test_spot_loopback_exact(self):
        for port in ("8080", "6379"):
            for listing in ("", "LISTEN 0 100 0.0.0.0:" + port + " 0.0.0.0:*\n", "LISTEN 0 100 127.0.0.1:" + port + " 0.0.0.0:*\n" * 2):
                self.reject(lambda h: h.ipv4.update({port: listing}), "spot", code="ecs-non-loopback-listener")
        self.reject(lambda h: setattr(h, "ipv6", "LISTEN 0 10 [::]:8080 [::]:*\n"), "spot", code="ecs-non-loopback-listener")

    def test_readiness_all_components(self):
        self.reject(lambda h: setattr(h, "readiness_status", 503), code="readiness-http-status")
        self.reject(lambda h: h.health.update(status="DOWN"), code="readiness-not-up")
        self.reject(lambda h: h.health["components"]["db"].update(status="DOWN"), code="readiness-component-not-up")
        self.reject(lambda h: h.health["components"]["redis"].update(status="DOWN"), code="readiness-component-not-up")
        self.reject(lambda h: h.health.update(components=[]), code="readiness-components-shape")
        self.reject(lambda h: h.health.update(components={}), code="readiness-components-contract")

    def test_origin_security_and_tls(self):
        self.reject(lambda h: setattr(h, "http80", "LISTEN 0 100 *:80 *:*\n"), code="origin-http-listener")
        self.reject(lambda h: setattr(h, "fail_command", "nginx"))
        self.reject(lambda h: setattr(h, "origin_tls", False), code="mock-tls-failed")
        self.reject(lambda h: setattr(h, "origin_denied", 200), code="origin-no-header-not-denied")
        self.reject(lambda h: setattr(h, "origin_invalid", 200), code="origin-invalid-header-not-denied")
        self.reject(lambda h: setattr(h, "origin_valid", 403), code="readiness-http-status")

    def test_e2e_cannot_accept_remote200_without_localproof(self):
        self.reject(lambda h: setattr(h, "echo", False), mode="endToEnd", code="cloudfront-correlation-mismatch")
        self.reject(lambda h: setattr(h, "duplicate_echo", True), mode="endToEnd", code="cloudfront-correlation-mismatch")
        self.reject(lambda h: setattr(h, "public_status", 403), mode="endToEnd", code="cloudfront-public-read-failed")
        self.reject(lambda h: setattr(h, "public_body", "{}"), mode="endToEnd", code="cloudfront-public-read-failed")
        self.reject(lambda h: setattr(h, "log_present", False), mode="endToEnd", code="local-correlation-not-proven")
        self.reject(lambda h: setattr(h, "log_duplicate", True), mode="endToEnd", code="local-correlation-not-proven")
        for key, value in (("httpMethod", "POST"), ("requestPath", "/other"), ("httpStatus", 500), ("message", "other")):
            self.reject(lambda h: h.log_change.update({key: value}), mode="endToEnd", code="local-correlation-request-mismatch")

    def test_e2e_logging_lag_is_bounded(self):
        host = FakeHost()
        host.log_delay = 4
        self.run_check(host=host, mode="endToEnd")
        self.assertEqual(host.log_reads, 5)
        host = FakeHost()
        host.log_delay = 5
        with self.assertRaises(MODULE.CheckFailure):
            self.run_check(host=host, mode="endToEnd")
        self.assertEqual(host.log_reads, 5)

    def test_json_duplicate_rejected(self):
        with self.assertRaises(MODULE.CheckFailure):
            MODULE.strict_json('{"status":"DOWN","status":"UP"}')

    def test_environment_has_no_identity_endpoint_proxy_trust_hooks(self):
        with mock.patch.dict(os.environ, {"AWS_ACCESS_KEY_ID": "MOCK", "HTTPS_PROXY": "attacker", "SSL_CERT_FILE": "/attacker", "PYTHONPATH": "/attacker"}):
            env = MODULE.clean_environment()
        for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "HTTPS_PROXY", "SSL_CERT_FILE", "PYTHONPATH", "AWS_ENDPOINT_URL"):
            self.assertNotIn(name, env)
        self.assertEqual(env["AWS_SHARED_CREDENTIALS_FILE"], "/dev/null")
        self.assertEqual(env["AWS_CONFIG_FILE"], "/dev/null")
        self.assertEqual(env["AWS_MAX_ATTEMPTS"], "1")


class DocumentChecks(unittest.TestCase):
    def test_documents_match_reviewed_generator_and_limits(self):
        for kind, name in (("od", "od-readiness.yaml"), ("spot", "spot-smoke.yaml")):
            path = ROOT / "ssm-documents" / name
            content = path.read_text()
            doc = json.loads(content)
            self.assertEqual(doc, documents.document(kind))
            self.assertLess(len(content.encode()), 65536)
            self.assertEqual(doc["schemaVersion"], "2.2")
            self.assertNotIn("permissions", doc)
            self.assertEqual(len(doc["mainSteps"]), 1)
            self.assertEqual(doc["mainSteps"][0]["action"], "aws:runShellScript")
            command = doc["mainSteps"][0]["inputs"]["runCommand"][0]
            self.assertNotIn("{{", command)
            self.assertIn("exec env -i ", command)
            self.assertIn("python3 -I - " + kind, command)
            self.assertEqual(subprocess.run(["/bin/sh", "-n"], input=command.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode, 0)
            for param in doc["parameters"].values():
                self.assertEqual(param["interpolationType"], "ENV_VAR")

    def test_workflow_uses_the_exact_exit_contract(self):
        # Both sides of the contract, so neither can move alone.
        definition = json.loads((ROOT / "state-machines" / "od-standby.asl.json").read_text().replace("${timeout_seconds}", "0"))
        choice = next(c["Condition"] for c in definition["States"]["OdReadinessChoice"]["Choices"] if c["Next"] == "OdReadinessRecheck")
        self.assertIn("$commandCode=" + str(runtime.EXIT_NOT_READY) + " and", choice)
        self.assertEqual(sorted(re.findall(r"'NOT_READY ([a-z-]+)'", choice)), sorted(re.findall(r'raise NotReady\("([a-z-]+)"\)', Path(runtime.__file__).read_text())))
        self.assertNotIn(runtime.EXIT_NOT_READY, (0, 1, 2, 126, 127, 194))

    def test_exit_code_reaches_ssm_through_the_shell(self):
        # The generated exec boundary with the host program replaced: its exit code is what SSM reports.
        command = documents.document("od")["mainSteps"][0]["inputs"]["runCommand"][0]
        prefix = command.split(" python3 -I - od <<", 1)[0]
        script = prefix + " python3 -I -c 'print(\"NOT_READY convergence-in-progress\");raise SystemExit(" + str(runtime.EXIT_NOT_READY) + ")'\n"
        env = dict(os.environ, **{"SSM_" + name: "x" for name in documents.PARAMETERS})
        result = subprocess.run(["/bin/sh", "-c", script], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((result.returncode, result.stdout), (75, b"NOT_READY convergence-in-progress\n"))

    def test_source_has_no_resource_write_or_shell_eval(self):
        source = (Path(__file__).resolve().with_name("ssm_runtime.py")).read_text()
        ast.parse(source)
        for forbidden in ("shell=True", "eval(", "exec(", "start-instances", "stop-instances", "associate-address", "modify-network-interface", "put-parameter", "sync-origin-tls", "deploy-api-from-ssm.sh"):
            self.assertNotIn(forbidden, source)

    def test_envvar_shell_boundary_does_not_execute_parameter_text(self):
        # Execute only the generated env boundary, replacing the whole host
        # program with a stdlib environment echo. No host command or network.
        command = documents.document("od")["mainSteps"][0]["inputs"]["runCommand"][0]
        prefix = command.split(" python3 -I - od <<", 1)[0]
        script = prefix + " python3 -I -c 'import json,os;print(json.dumps(dict(os.environ)))'\n"
        env = dict(os.environ)
        for name in documents.PARAMETERS:
            env["SSM_" + name] = "$(printf MUST_NOT_EXECUTE); ' \" `printf MUST_NOT_EXECUTE`\nvalue"
        env.update(SSL_CERT_FILE="/MOCK_UNTRUSTED", HTTPS_PROXY="MOCK_UNTRUSTED", AWS_ACCESS_KEY_ID="MOCK_UNTRUSTED", PYTHONPATH="/MOCK_UNTRUSTED")
        result = subprocess.run(["/bin/sh", "-c", script], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(result.returncode, 0)
        received = json.loads(result.stdout)
        for name in documents.PARAMETERS:
            self.assertEqual(received["SSM_" + name], env["SSM_" + name])
        for name in ("SSL_CERT_FILE", "HTTPS_PROXY", "AWS_ACCESS_KEY_ID", "PYTHONPATH"):
            self.assertNotIn(name, received)

    def test_token_only_uses_readonly_instance_credentials_and_never_leaks_errors(self):
        success = types.SimpleNamespace(returncode=0, stdout=(TOKEN + "\n").encode(), stderr=b"")
        with mock.patch.object(MODULE.subprocess, "run", return_value=success) as invoke:
            self.assertEqual(MODULE.Host().token(), TOKEN)
            argv = invoke.call_args[0][0]
            self.assertEqual(argv[:3], ["aws", "ssm", "get-parameter"])
            self.assertEqual(argv[argv.index("--name") + 1], "/ec-portfolio/demo/origin/verify-token")
            self.assertNotIn("shell", invoke.call_args[1])
            self.assertEqual(invoke.call_args[1]["env"]["AWS_CONFIG_FILE"], "/dev/null")
        failure = types.SimpleNamespace(returncode=1, stdout=TOKEN.encode(), stderr=TOKEN.encode())
        with mock.patch.object(MODULE.subprocess, "run", return_value=failure):
            with self.assertRaises(MODULE.CheckFailure) as error:
                MODULE.Host().token()
            self.assertNotIn(TOKEN, str(error.exception))
        for token in ("None", "x" * 31, "x" * 129, "x" * 32 + "\nattack", "x" * 32 + ":"):
            success.stdout = token.encode()
            with mock.patch.object(MODULE.subprocess, "run", return_value=success):
                with self.assertRaises(MODULE.CheckFailure):
                    MODULE.Host().token()

    def test_tls_checks_served_cert_and_14day_boundary(self):
        # Fully fake socket/SSL/HTTP classes: exercises production TLS logic
        # without opening a socket, reading a cert, or sending a real request.
        for remaining, accepted in ((1209599, False), (1209600, True), (1209601, True)):
            conn = mock.MagicMock()
            response = mock.MagicMock()
            response.status = 403
            response.read.return_value = b"DENIED"
            response.getheaders.return_value = []
            conn.getresponse.return_value = response
            wrapped = mock.MagicMock()
            wrapped.getpeercert.return_value = {"notAfter": "MOCK-DATE"}
            context = mock.MagicMock()
            context.wrap_socket.return_value = wrapped
            with mock.patch.object(runtime.ssl, "create_default_context", return_value=context), mock.patch.object(runtime.socket, "create_connection"), mock.patch.object(runtime.http.client, "HTTPSConnection", return_value=conn), mock.patch.object(runtime.ssl, "cert_time_to_seconds", return_value=100 + remaining), mock.patch.object(runtime.time, "time", return_value=100):
                if accepted:
                    self.assertEqual(MODULE.Host().request(runtime.ORIGIN, runtime.READINESS, local_tls=True)[0], 403)
                else:
                    with self.assertRaises(MODULE.CheckFailure):
                        MODULE.Host().request(runtime.ORIGIN, runtime.READINESS, local_tls=True)
                context.wrap_socket.assert_called_once()
                self.assertEqual(context.wrap_socket.call_args[1]["server_hostname"], runtime.ORIGIN)
                conn.close.assert_called_once()


def run_suite(cls, stream):
    return unittest.TextTestRunner(stream=stream, verbosity=1).run(unittest.defaultTestLoader.loadTestsFromTestCase(cls))


# Conditions inside the convergence decision, which removing a whole require() cannot tell apart.
BOOT_RACE_MUTATIONS = [
    ("not-ready exits zero", 'EXIT_NOT_READY = 75', 'EXIT_NOT_READY = 0'),
    ("not-ready exits one", 'EXIT_NOT_READY = 75', 'EXIT_NOT_READY = 1'),
    ("not-ready output moves to stderr", 'print("NOT_READY " + str(exc))', 'print("NOT_READY " + str(exc), file=sys.stderr)'),
    ("not-ready is a check failure", 'class NotReady(Exception):', 'class NotReady(CheckFailure):'),
    ("activating counts as converged", 'raise NotReady("convergence-in-progress")', 'return'),
    ("a queued job counts as converged", 'raise NotReady("convergence-start-queued")', 'return'),
    ("activating ignores the result", 'if clean and state == ("activating", "start") and ran:', 'if state == ("activating", "start") and ran:'),
    ("activating accepts any sub-state", 'if clean and state == ("activating", "start") and ran:', 'if clean and state[0] == "activating" and ran:'),
    ("activating needs no start evidence", 'if clean and state == ("activating", "start") and ran:', 'if clean and state == ("activating", "start"):'),
    ("queued ignores the result", 'if clean and state == ("inactive", "dead") and not ran and queued:', 'if state == ("inactive", "dead") and not ran and queued:'),
    ("queued accepts any state", 'if clean and state == ("inactive", "dead") and not ran and queued:', 'if clean and not ran and queued:'),
    ("never started is transient", 'and not ran and queued:', 'and not ran:'),
    ("queued after it ran", 'and not ran and queued:', 'and queued:'),
    ("a pending job counts as converged", 'and ran and not queued:', 'and ran:'),
    ("no start evidence needed", 'and ran and not queued:', 'and not queued:'),
    ("every other state is transient", 'raise CheckFailure("convergence-not-successful-this-boot")', 'raise NotReady("convergence-in-progress")'),
    ("result not checked", 'clean = fields.get("Result") == "success" and fields.get("ExecMainStatus") == "0"', 'clean = fields.get("ExecMainStatus") == "0"'),
    ("exit status not checked", 'clean = fields.get("Result") == "success" and fields.get("ExecMainStatus") == "0"', 'clean = fields.get("Result") == "success"'),
    ("a job of any shape", '(job == "" or job.isdigit())', 'True'),
    ("job zero is queued", 'queued = job not in ("", "0")', 'queued = job != ""'),
    ("spot waits for convergence too", '    if kind == "od":\n        require_convergence(host)', '    require_convergence(host)\n    if kind == "od":'),
]


IMAGE_MUTATIONS = [
    ("no digest accepted", 'r"(?:@sha256:[0-9a-f]{64})?" if kind == "spot" else ""', '""'),
    ("a digest on the On-Demand host too", ' if kind == "spot" else ""', ''),
    ("any digest", '@sha256:[0-9a-f]{64}', '@.*'),
    ("a digest of any length", '[0-9a-f]{64})?', '[0-9a-f]+)?'),
    ("only the start compared", 're.fullmatch(re.escape(expected) + digest', 're.match(re.escape(expected) + digest'),
    ("the expected name as a pattern", 're.escape(expected)', 'expected'),
    ("another type passes on", 'isinstance(reference, str) and ', ''),
]


def mutation_test():
    global MODULE
    source = (Path(__file__).resolve().with_name("ssm_runtime.py")).read_text()
    # Each selected production guard is independently disabled. All mutants
    # must be killed by the same behavioural suite, including success controls.
    tree = ast.parse(source)
    guards = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "require" and len(node.args) == 2 and isinstance(node.args[1], ast.Constant)]
    excluded = {"root-required", "invalid-argument-count", "oversized-command-result", "non-utf8-command-result", "command-failed:", "command-unavailable-or-timeout:", "oversized-http-result"}
    killed, survived = [], []
    for guard in guards:
        code = guard.args[1].value
        if not isinstance(code, str) or code in excluded:
            continue
        start = sum(len(line) for line in source.splitlines(keepends=True)[:guard.args[0].lineno - 1]) + guard.args[0].col_offset
        end = sum(len(line) for line in source.splitlines(keepends=True)[:guard.args[0].end_lineno - 1]) + guard.args[0].end_col_offset
        mutated = source[:start] + "True" + source[end:]
        module = types.ModuleType("mutant_ssm_runtime")
        exec(compile(mutated, "<offline-mutant>", "exec"), module.__dict__)
        MODULE = module
        suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(HostChecks),
                                   unittest.defaultTestLoader.loadTestsFromTestCase(DocumentChecks)])
        result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
        (killed if not result.wasSuccessful() else survived).append(code)
    race_killed, race_survived = [], []
    for label, old, new in BOOT_RACE_MUTATIONS + IMAGE_MUTATIONS:
        assert source.count(old) == 1, "mutation does not match once: " + label
        module = types.ModuleType("mutant_ssm_runtime")
        exec(compile(source.replace(old, new), "<offline-mutant>", "exec"), module.__dict__)
        MODULE = module
        suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(HostChecks),
                                   unittest.defaultTestLoader.loadTestsFromTestCase(DocumentChecks)])
        result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
        (race_killed if not result.wasSuccessful() else race_survived).append(label)
    MODULE = runtime
    require_control = run_suite(HostChecks, io.StringIO())
    assert require_control.wasSuccessful(), "unmutated behavioural control failed"
    print("SSM mutation: %d/%d killed" % (len(killed), len(killed) + len(survived)))
    print("SSM boot race and image mutation: %d/%d killed" % (len(race_killed), len(BOOT_RACE_MUTATIONS + IMAGE_MUTATIONS)))
    if survived or race_survived:
        print("SURVIVED: " + ", ".join(survived + race_survived))
        return 1
    return 0


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([
        unittest.defaultTestLoader.loadTestsFromTestCase(HostChecks),
        unittest.defaultTestLoader.loadTestsFromTestCase(DocumentChecks)]))
    if not result.wasSuccessful():
        sys.exit(1)
    sys.exit(mutation_test())
