#!/usr/bin/env python3
"""Tests for ci-release-retry.py against answers shaped like those of GitHub, and for what release-retry.yml may do."""
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ci_release_retry", HERE / "ci-release-retry.py")
retry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retry)
HEAD = "a" * 40


class Retry(unittest.TestCase):
    def setUp(self):
        self.run_of_main = {"id": 7, "status": "completed", "conclusion": "failure", "head_sha": HEAD}
        self.jobs = [{"id": 1, "name": "Backend", "conclusion": "success"}, {"id": 2, "name": "Release Demo API", "conclusion": "failure"},
                     {"id": 3, "name": "Deploy Store and Admin frontends", "conclusion": "skipped"}]
        self.notes = [{"title": "", "message": "Process completed with exit code 1."}, {"title": "API release: NOT_NOW", "message": "NOT_NOW (not-serving) after 3 s"}]
        self.total = None
        self.broken = "-"

    def go(self):
        self.asked = []
        answers = {"commits/main": {"sha": HEAD}, "actions/workflows/ci.yml/runs": {"workflow_runs": [self.run_of_main] if self.run_of_main else []},
                   "actions/runs/7/jobs": {"total_count": self.total or len(self.jobs), "jobs": self.jobs}, "check-runs/2/annotations": self.notes,
                   "actions/runs/7/rerun-failed-jobs": {}}

        def run(command, **_):
            self.assertEqual(command[:2], ["gh", "api"])
            path = command[-1].removeprefix("repos/example/shop/")
            self.asked.append(" ".join([*command[2:-1], path]))
            failed = path.startswith(self.broken)
            return subprocess.CompletedProcess(command, 1 if failed else 0, "" if failed else json.dumps(answers[path.split("?")[0]]), "HTTP 403" if failed else "")
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "example/shop"}), mock.patch.object(retry.subprocess, "run", run), mock.patch("builtins.print") as said:
            try:
                retry.main()
                return said.call_args.args[0]
            except retry.Failed as why:
                return "ERROR " + str(why)

    def left_alone(self, words):
        said = self.go()
        self.assertIn(words, said)
        self.assertFalse([request for request in self.asked if "POST" in request], said)

    def test_a_release_that_had_to_wait(self):
        self.assertEqual(self.go(), "[release-retry] started again: the release of aaaaaaaa had to wait")
        self.assertEqual(self.asked, ["commits/main", "actions/workflows/ci.yml/runs?branch=main&event=push&head_sha=%s&per_page=1" % HEAD,
                                      "actions/runs/7/jobs?filter=latest&per_page=100", "check-runs/2/annotations", "-X POST actions/runs/7/rerun-failed-jobs"])

    def test_every_other_result_needs_a_person(self):
        source = (HERE / "ci-api-release.py").read_text(encoding="utf-8")
        others = set(re.findall(r'^    "([A-Z_]+)": ', source, re.M)) - {"NOT_NOW"}
        self.assertTrue({"ROLLED_BACK", "ROLLBACK_FAILED", "SETTINGS_PENDING", "BASE_CHANGED", "NO_IMAGE", "NO_BACKUP"} <= others)
        for name in others:
            with self.subTest(name):
                self.notes[1] = {"title": "API release: " + name, "message": "NOT_NOW"}
                self.left_alone("another reason than NOT_NOW")
        self.notes = []
        self.left_alone("another reason than NOT_NOW")

    def test_nothing_waits(self):
        self.run_of_main["conclusion"] = "success"
        self.left_alone("nothing waits")
        self.run_of_main.update(status="in_progress", conclusion=None)
        self.left_alone("goes on")
        self.run_of_main = None
        self.left_alone("no run yet")

    def test_another_failed_job(self):
        for conclusion in ("failure", "cancelled", "timed_out"):
            self.jobs[0]["conclusion"] = conclusion
            self.left_alone("did not fail at the release alone")
        self.jobs[0]["conclusion"] = "success"
        self.jobs[1]["conclusion"] = "cancelled"
        self.notes = []
        self.left_alone("another reason")
        self.jobs[1]["conclusion"], self.jobs[2]["conclusion"] = "success", "failure"
        self.left_alone("did not fail at the release alone")

    def test_answers_that_do_not_come(self):
        for self.broken in ("commits", "actions/workflows", "actions/runs/7/jobs", "check-runs"):
            self.left_alone("ERROR GitHub did not answer for " + self.broken)
        self.broken = "actions/runs/7/rerun"
        self.assertIn("ERROR GitHub did not answer", self.go())
        self.broken, self.total = "-", 101
        self.left_alone("not complete")

    def test_one_title_in_the_three_scripts(self):
        for name in ("ci-release-retry.py", "ci-api-release-plan.py"):
            self.assertIn('\nWAITED = "API release: NOT_NOW"\n', (HERE / name).read_text(encoding="utf-8"))
        self.assertIn('"::error title=API release: %s::%s" % (name, line)', (HERE / "ci-api-release.py").read_text(encoding="utf-8"))
        workflow = (HERE.parents[2] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        self.assertIn("\n    name: %s\n" % retry.RELEASE_JOB, workflow)

    def test_what_the_workflow_may_do(self):
        text = (HERE.parents[2] / ".github/workflows/release-retry.yml").read_text(encoding="utf-8")
        self.assertIn("\npermissions: {}\n", text)
        self.assertEqual(re.findall(r"^      ([a-z-]+): (read|write)$", text, re.M), [("actions", "write"), ("checks", "read"), ("contents", "read")])
        self.assertNotRegex(text, r"id-token|aws|secrets\.|environment:")
        self.assertIn("if: github.ref == 'refs/heads/main'", text)
        # In UTC; every one falls on a weekday between 08:05 and 21:30 in Japan.
        self.assertEqual(re.findall(r'cron: "(.*)"', text), ["23 23 * * 0-4", "23 1,4,8 * * 1-5"])


if __name__ == "__main__":
    unittest.main()
