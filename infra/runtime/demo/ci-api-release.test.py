#!/usr/bin/env python3
"""Tests for ci-api-release-plan.py, in a throwaway repository with the real ci-migration-rule.py and stubs of aws and gh, and
for ci-api-release.py, against answers shaped like those of Step Functions."""
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
MIGRATIONS = "apps/api/src/main/resources/db/migration"
STUB = """#!%s
import json, os, sys
with open(os.environ["CALLS"], "a") as calls:
    calls.write(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]) + "\\n")
answer = os.environ["ECR" if sys.argv[1] == "ecr" else "NOTES" if "/check-runs/" in sys.argv[2] else os.path.basename(sys.argv[0]).upper()]
if answer == "fail":
    sys.exit("An error occurred (AccessDeniedException): arn:aws:iam::123456789012:role/x")
print(answer)
""" % sys.executable


class Plan(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name) / "repository"
        self.calls, self.output, self.summary = (pathlib.Path(folder.name) / name for name in ("calls", "output", "summary"))
        tools = pathlib.Path(folder.name) / "bin"
        tools.mkdir()
        for name in ("aws", "gh"):
            (tools / name).write_text(STUB)
            (tools / name).chmod(0o755)
        self.path = "%s:%s" % (tools, os.environ["PATH"])
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("init", "-q", "--bare", str(self.root / ".git/origin"))
        self.git("remote", "add", "origin", str(self.root / ".git/origin"))
        self.write("apps/api/src/main/resources/application.properties", "spring.flyway.enabled=true\n")
        self.write("apps/api/build.gradle.kts", "plugins {}\n")
        self.write("apps/api/src/main/kotlin/App.kt", "class App\n")
        self.write(MIGRATIONS + "/V1__init.sql", "CREATE TABLE a (id INT);\n")
        for name in ("ci-api-release-plan.py", "ci-migration-rule.py"):
            (self.root / "infra/runtime/demo").mkdir(parents=True, exist_ok=True)
            shutil.copy(HERE / name, self.root / "infra/runtime/demo" / name)
        self.first = self.commit()
        self.write("apps/api/src/main/kotlin/App.kt", "class Shop\n")
        self.live = self.commit()

    def git(self, *arguments):
        environment = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        for role in ("AUTHOR", "COMMITTER"):
            environment.update({"GIT_%s_NAME" % role: "test", "GIT_%s_EMAIL" % role: "test@example.test"})
        return subprocess.run(["git", *arguments], cwd=self.root, env=environment, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, path, text):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        self.git("push", "-q", "-f", "origin", "HEAD:refs/heads/main")
        return self.git("rev-parse", "HEAD")

    @staticmethod
    def deployments(*entries):
        """(states, branch) of each deployment, newest first. The address names the job: the first deployment has job 1."""
        nodes = [{"ref": {"name": branch}, "statuses": {"nodes": [
            {"state": state, "logUrl": "https://github.com/example/shop/actions/runs/7/job/%d" % job} for state in states.split()]}}
            for job, (states, branch) in enumerate(entries, 1)]
        return json.dumps({"data": {"repository": {"deployments": {"nodes": nodes}}}})

    def images(self, newer=0, older=3, live=None, also=None):
        """The answer of ECR with the image in service and so many newer and older ones, in no order."""
        def image(day, *names):
            return {"registryId": "123456789012", "imageTags": list(names), "imagePushedAt": "2026-12-%02dT09:00:00.123000+00:00" % day}
        rest = [image(day, "%040x" % day) for day in [*range(5 - older, 5), *range(6, 6 + newer)]]
        return json.dumps({"imageDetails": rest[::2] + [image(5, live or self.live)] + rest[1::2] + ([image(4, also)] if also else [])})

    def plan(self, release="push", live=None, gh=None, **inputs):
        for file in (self.calls, self.output, self.summary):
            file.write_text("")
        environment = {"PATH": self.path, "AWS": live or self.live, "GH": gh or self.deployments(("SUCCESS IN_PROGRESS WAITING", "main")),
                       "CALLS": str(self.calls), "GITHUB_OUTPUT": str(self.output), "GITHUB_STEP_SUMMARY": str(self.summary),
                       "GITHUB_REPOSITORY": "example/shop", "GITHUB_RUN_ATTEMPT": "1", "ECR": self.images(), "NOTES": "[]", "RELEASE": release, "MIGRATIONS": "", "ROLLBACK_SHA": "", **inputs}
        done = subprocess.run([sys.executable, "-B", "infra/runtime/demo/ci-api-release-plan.py"], cwd=self.root, env=environment,
                              capture_output=True, text=True, check=False)
        self.said = done.stdout + done.stderr
        return dict(line.split("=", 1) for line in self.output.read_text().splitlines()) if done.returncode == 0 else None

    def expect(self, plan, **outputs):
        self.assertEqual(plan, {"image": "", "current": self.live, "migration": "false", "publish": "false", "compat": "", **outputs}, self.said)

    def refused(self, plan, words):
        self.assertIsNone(plan)
        self.assertIn(words, self.said)
        self.assertEqual(self.output.read_text(), "")

    def test_nothing_of_the_image_changed(self):
        for path in ("README.md", "apps/store-web/App.tsx", "apps/api/README.md", "apps/api/src/test/kotlin/AppTest.kt", "infra/terraform/demo/main.tf"):
            self.write(path, "changed\n")
        self.commit()
        self.expect(self.plan(), release="none")
        self.assertEqual([json.loads(line)[:3] for line in self.calls.read_text().splitlines()], [["aws", "ssm", "get-parameter"]])

    def test_a_change_without_a_migration(self):
        for path in ("apps/api/src/main/kotlin/App.kt", "apps/api/Dockerfile", "infra/runtime/demo/publish-api-image.sh"):
            with self.subTest(path):
                self.git("reset", "-q", "--hard", self.live)
                self.write(path, "changed\n")
                head = self.commit()
                self.expect(self.plan(), release="start", image=head, publish="true")

    def test_a_change_of_an_earlier_push_is_still_due(self):
        self.write("apps/api/src/main/kotlin/App.kt", "class Later\n")
        self.commit()
        self.write("README.md", "changed\n")
        head = self.commit()
        self.expect(self.plan(), release="start", image=head, publish="true")

    def test_a_newer_commit_of_main_decides(self):
        head = self.add(("V2__b", "DROP TABLE a;"))
        self.write("README.md", "newer\n")
        self.commit()
        self.git("checkout", "-q", "--detach", head)
        for release in ("push", "migration", "settings", "rollback"):
            self.expect(self.plan(release, MIGRATIONS="V2", ROLLBACK_SHA=self.first), release="superseded")
        self.git("push", "-q", "origin", ":refs/heads/main")
        self.refused(self.plan(), "head of main cannot be read")

    def add(self, *files):
        for name, sql in files:
            self.write("%s/%s.sql" % (MIGRATIONS, name), sql)
        return self.commit()

    def test_an_automatic_migration(self):
        head = self.add(("V2__b", "CREATE TABLE b (id INT);"))
        expected = {"image": head, "migration": "true", "publish": "true", "compat": "%s %s automatic" % (self.live, head)}
        self.expect(self.plan(), release="start", **expected)
        # The same after a cancelled run, a run of another branch, or a failure that a later success followed.
        for entries in ((("ERROR WAITING", "main"), ("SUCCESS IN_PROGRESS", "main")), (("FAILURE IN_PROGRESS", "other"),),
                        (("IN_PROGRESS WAITING", "main"), ("SUCCESS IN_PROGRESS", "main"), ("FAILURE IN_PROGRESS", "main")), ()):
            with self.subTest(entries):
                self.expect(self.plan(gh=self.deployments(*entries)), release="start", **expected)

    def test_an_automatic_migration_after_a_failed_release(self):
        head = self.add(("V2__b", "CREATE TABLE b (id INT);"), ("V3__c", "CREATE TABLE c (id INT);"))
        failed = self.deployments(("ERROR WAITING", "main"), ("FAILURE IN_PROGRESS WAITING", "main"), ("SUCCESS IN_PROGRESS", "main"))
        expected = {"image": head, "migration": "true", "publish": "true", "compat": "%s %s automatic" % (self.live, head)}
        self.expect(self.plan(gh=failed), release="stop", **expected)
        self.assertIn("migrations=V2,V3", self.summary.read_text())
        self.expect(self.plan("migration", gh=failed, MIGRATIONS="V2,V3"), release="start", **expected)
        self.refused(self.plan(gh="fail"), "gh api graphql failed")
        self.assertNotIn("123456789012", self.said)

    def test_an_automatic_migration_after_a_release_that_had_to_wait(self):
        self.add(("V2__b", "CREATE TABLE b (id INT);"))
        waited = json.dumps([{"title": "", "message": "exit 1"}, {"title": "API release: NOT_NOW", "message": "x"}])
        entries = ("FAILURE IN_PROGRESS WAITING", "main"), ("SUCCESS IN_PROGRESS", "main")
        self.assertEqual(self.plan(gh=self.deployments(*entries), NOTES=waited)["release"], "start")
        self.assertIn(["gh", "api", "repos/example/shop/check-runs/1/annotations"], [json.loads(line) for line in self.calls.read_text().splitlines()])
        # The one before it counts, and what is not known to have waited is a failure.
        rolled_back = json.dumps([{"title": "API release: ROLLED_BACK", "message": "NOT_NOW"}])
        self.assertEqual(self.plan(gh=self.deployments(*entries), NOTES=rolled_back)["release"], "stop")
        self.assertEqual(self.plan(gh=self.deployments(*entries))["release"], "stop")
        for address in (None, "https://github.com/example/shop/actions/runs/7"):
            unknown = json.loads(self.deployments(*entries))
            for status in unknown["data"]["repository"]["deployments"]["nodes"][0]["statuses"]["nodes"]:
                status["logUrl"] = address
            self.assertEqual(self.plan(gh=json.dumps(unknown), NOTES=waited)["release"], "stop")
        self.refused(self.plan(gh=self.deployments(*entries), NOTES="fail"), "gh api repos/example/shop/check-runs/1/annotations failed")

    def test_a_change_without_a_migration_after_a_failed_release(self):
        self.write("apps/api/src/main/kotlin/App.kt", "class Fixed\n")
        head = self.commit()
        self.expect(self.plan(gh="fail"), release="start", image=head, publish="true")

    def test_a_migration_that_stops(self):
        head = self.add(("V2__b", "CREATE TABLE b (id INT);"), ("V3__c", "DROP TABLE a;"), ("V10__d", "DELETE FROM b;"))
        expected = {"image": head, "migration": "true", "publish": "true", "compat": "%s %s stop" % (self.live, head)}
        self.expect(self.plan(), release="stop", **expected)
        self.assertIn("migrations=V3,V10", self.summary.read_text())
        for reviewed in ("V3,V10", " V10 , V3 "):
            self.expect(self.plan("migration", MIGRATIONS=reviewed), release="start", **expected)
        for reviewed in ("", "V3", "V2,V3,V10", "V3 V10", "v3,v10", "all"):
            with self.subTest(reviewed):
                self.refused(self.plan("migration", MIGRATIONS=reviewed), "exactly V3,V10")

    def test_a_review_without_a_migration(self):
        self.refused(self.plan("migration", MIGRATIONS="V2"), "did not change")
        self.write("apps/api/src/main/kotlin/App.kt", "class Later\n")
        self.commit()
        for reviewed in ("", "V2"):
            self.refused(self.plan("migration", MIGRATIONS=reviewed), "use a push")

    def test_the_settings_again(self):
        self.add(("V2__b", "DROP TABLE a;"))
        self.expect(self.plan("settings"), release="start", image=self.live)

    def test_an_earlier_image(self):
        self.expect(self.plan("rollback", ROLLBACK_SHA=self.first), release="start", image=self.first)
        live = self.add(("V2__b", "CREATE TABLE b (id INT);"))
        self.write("README.md", "main moved on\n")
        head = self.commit()
        plan = self.plan("rollback", live=live, ROLLBACK_SHA=self.first)
        self.expect(plan, release="start", image=self.first, current=live, compat="%s %s automatic" % (self.first, live))
        for target, words in ((live, "in service already"), (head, "not an earlier commit"), (self.first[:12], "full commit"), ("", "full commit"), ("0" * 40, "failed")):
            with self.subTest(target):
                self.refused(self.plan("rollback", live=live, ROLLBACK_SHA=target), words)

    def test_what_is_in_service_cannot_be_used(self):
        head = self.commit()
        self.git("checkout", "-q", "-b", "other", self.first)
        other = self.commit()
        self.git("checkout", "-q", "main")
        self.git("push", "-q", "-f", "origin", "main")
        for live, words in (("fail", "aws ssm get-parameter failed"), ("none", "does not hold a commit"), (other, "not of an earlier commit"), ("0" * 40, "failed")):
            with self.subTest(words):
                self.refused(self.plan(live=live), words)
                self.assertNotIn("123456789012", self.said)
        self.refused(self.plan("Push"), "RELEASE has to be")
        self.assertTrue(head)

    def test_the_image_in_service_stays_in_ecr(self):
        head = self.add(("V2__b", "DROP TABLE a;"))
        start = {"image": head, "migration": "true", "publish": "true", "compat": "%s %s stop" % (self.live, head)}
        by_hand = ({"release": "migration", "MIGRATIONS": "V2"}, {"GITHUB_RUN_ATTEMPT": "2"})
        self.expect(self.plan(ECR=self.images(19, older=4)), release="stop", **start)
        # An image without a tag is not counted by that rule of ECR, and has no imageTags.
        self.assertIn(["aws", "ecr", "describe-images", "--repository-name", "ec-portfolio-demo-api", "--filter", "tagStatus=TAGGED", "--output", "json"],
                      [json.loads(line) for line in self.calls.read_text().splitlines()])
        for newer in (20, 24):
            self.refused(self.plan(ECR=self.images(newer)), "%d images are newer" % newer)
            self.assertIn("run the failed job again", self.said)
            for inputs in by_hand:
                self.assertIsNotNone(self.plan(ECR=self.images(newer), **inputs), self.said)
        for inputs in ({}, *by_hand):
            self.refused(self.plan(ECR=self.images(25), **inputs), "never released")
            # Saved already: nothing is added.
            self.assertIsNotNone(self.plan(ECR=self.images(25, also=head), **inputs), self.said)
            self.refused(self.plan(ECR=self.images(live="0" * 40), **inputs), "cannot start again")
            self.refused(self.plan(ECR="fail", **inputs), "aws ecr describe-images failed")
            self.assertNotIn("123456789012", self.said)
        # Nothing is saved for these, so they are never held up.
        self.expect(self.plan("settings", ECR="fail"), release="start", image=self.live)
        self.expect(self.plan("rollback", ECR="fail", ROLLBACK_SHA=self.first), release="start", image=self.first)

    def test_the_limits_fit_the_rule_of_ecr(self):
        rules = (HERE.parents[1] / "terraform/demo/ecr.tf").read_text()
        kept = re.search(r'tagStatus\s*=\s*"tagged".*?countType\s*=\s*"imageCountMoreThan"\s*countNumber\s*=\s*(\d+)', rules, re.S)
        source = (HERE / "ci-api-release-plan.py").read_text()
        first, by_hand = map(int, re.search(r"^NEWER_IMAGES, NEWER_IMAGES_BY_HAND = (\d+), (\d+)$", source, re.M).groups())
        self.assertEqual(kept[1], "30")
        # The image in service, the newer ones, the one that is saved now, and room for a run at the same time.
        self.assertTrue(first < by_hand and 1 + by_hand + 1 < int(kept[1]))

    def test_a_changed_migration(self):
        self.write(MIGRATIONS + "/V1__init.sql", "CREATE TABLE a (id BIGINT);\n")
        self.commit()
        self.refused(self.plan(), "could not be judged")


spec = importlib.util.spec_from_file_location("ci_api_release", HERE / "ci-api-release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
ARN = "arn:aws:states:ap-northeast-1:123456789012:execution:ec-portfolio-demo-api-release:x"


class Release(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.summary = pathlib.Path(folder.name) / "summary"
        self.environment = {"IMAGE": "a" * 40, "CURRENT": "b" * 40, "MIGRATION": "true", "AWS_REGION": "ap-northeast-1", "AWS_ACCOUNT_ID": "123456789012",
                            "GITHUB_RUN_ID": "77", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_STEP_SUMMARY": str(self.summary)}

    def run_main(self, *answers, **environment):
        """Runs with the answers of aws in order (the last one repeats): a document, or the text of an error."""
        self.calls, self.now, answers = [], 0, list(answers)

        def run(command, **_):
            self.calls.append(command)
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
            failed = isinstance(answer, str)
            return subprocess.CompletedProcess(command, 254 if failed else 0, "" if failed else json.dumps(answer), answer if failed else "")

        def sleep(seconds):
            self.now += seconds
        with mock.patch.dict(os.environ, {**self.environment, **environment}), mock.patch.object(release.subprocess, "run", run), \
                mock.patch.object(release.time, "sleep", sleep), mock.patch.object(release.time, "monotonic", lambda: self.now), mock.patch("builtins.print") as said:
            try:
                release.main()
                return "in service", " ".join(str(call.args[0]) for call in said.call_args_list)
            except release.Failed as why:
                return "failed", str(why)
            finally:
                self.noted = [str(call.args[0]) for call in said.call_args_list if str(call.args[0]).startswith("::")]

    STARTED = {"executionArn": ARN, "startDate": "2027-01-05T10:00:00+09:00"}
    RUNNING = {"status": "RUNNING"}

    @staticmethod
    def ended(result, reason=""):
        return {"status": "SUCCEEDED", "output": json.dumps({"result": result, "reason": reason, "imageSha": "a" * 40})}

    def test_the_request(self):
        self.assertEqual(self.run_main(self.STARTED, self.ended("RELEASED"))[0], "in service")
        start, describe = self.calls
        self.assertEqual(start[:6], ["aws", "stepfunctions", "start-execution", "--state-machine-arn",
                                     "arn:aws:states:ap-northeast-1:123456789012:stateMachine:ec-portfolio-demo-api-release", "--name"])
        self.assertEqual(start[6], "a" * 12 + "-77-2")
        request = json.loads(start[8])
        self.assertRegex(request.pop("scheduledTime"), r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(request, {"trigger": "manual", "imageSha": "a" * 40, "expectedCurrentSha": "b" * 40, "migration": True})
        self.assertEqual(describe[:5], ["aws", "stepfunctions", "describe-execution", "--execution-arn", ARN])
        self.run_main(self.STARTED, self.ended("RELEASED"), MIGRATION="false")
        self.assertIs(json.loads(self.calls[0][8])["migration"], False)

    def test_each_result(self):
        for name in ("RELEASED", "ALREADY_LIVE"):
            outcome, said = self.run_main(self.STARTED, self.RUNNING, self.RUNNING, self.ended(name))
            self.assertEqual((outcome, self.noted), ("in service", []))
            self.assertIn("%s after 20 s" % name, said)
        for name in ("NOT_NOW", "BASE_CHANGED", "SETTINGS_PENDING", "NO_IMAGE", "NO_BACKUP", "ROLLED_BACK", "ROLLBACK_FAILED"):
            for answer in (self.ended(name), {"status": "FAILED", "error": name, "cause": "secret of " + ARN}):
                with self.subTest(name):
                    outcome, said = self.run_main(self.STARTED, answer)
                    self.assertEqual(outcome, "failed")
                    self.assertTrue(said.startswith(name + " after"))
                    self.assertIn("## API release: %s\n" % name, self.summary.read_text())
                    self.assertNotIn("123456789012", said + self.summary.read_text())
                    self.assertEqual(self.noted, ["::error title=API release: %s::%s" % (name, said)])

    def test_pending_settings_say_what_to_do_first(self):
        outcome, said = self.run_main(self.STARTED, self.ended("SETTINGS_PENDING", "settings-not-released"))
        self.assertEqual((outcome, said.startswith("SETTINGS_PENDING (settings-not-released) after 0 s: nothing was changed")), ("failed", True))
        for text in (said, self.summary.read_text()):
            self.assertIn("Run workflow with release=settings first, then run this job again", text)

    def test_the_reason(self):
        for reason, shown in (("not-serving", " (not-serving)"), ("no-recent-restore-point", " (no-recent-restore-point)"), ("", ""), (None, ""), (7, ""),
                              (ARN, ""), ("not-serving\nrole/x", ""), ("Lost", "")):
            with self.subTest(reason):
                _, said = self.run_main(self.STARTED, self.ended("NOT_NOW", reason))
                self.assertTrue(said.startswith("NOT_NOW%s after 0 s: nothing" % shown), said)

    def test_an_unknown_result_is_a_failure(self):
        for answer in (self.ended(None), self.ended("DONE"), {"status": "ABORTED"}, {"status": "TIMED_OUT"}, {"status": "FAILED", "error": "States.Runtime"},
                       {"status": "PENDING_REDRIVE"}, {"status": "SUCCEEDED", "output": "{}"}):
            with self.subTest(answer):
                outcome, said = self.run_main(self.STARTED, answer)
                self.assertEqual((outcome, "without a known result" in said), ("failed", True))

    def test_it_could_not_be_started(self):
        outcome, said = self.run_main("An error occurred (AccessDeniedException) when calling: " + ARN)
        self.assertEqual((outcome, said, len(self.calls)), ("failed", "The release could not be started (AccessDeniedException). Nothing was changed.", 1))
        for name, value in (("IMAGE", "a" * 39), ("CURRENT", ""), ("MIGRATION", "yes"), ("AWS_ACCOUNT_ID", "1")):
            with self.subTest(name):
                self.assertEqual((self.run_main(self.STARTED, **{name: value})[0], self.calls), ("failed", []))

    def test_answers_that_do_not_come(self):
        lost = "Could not connect to the endpoint URL"
        self.assertEqual(self.run_main(self.STARTED, *[lost] * 5, self.RUNNING, *[lost] * 5, self.ended("RELEASED"))[0], "in service")
        outcome, said = self.run_main(self.STARTED, lost)
        self.assertEqual((outcome, "goes on in AWS" in said, len(self.calls)), ("failed", True, 7))

    def test_no_result_in_time(self):
        outcome, said = self.run_main(self.STARTED, self.RUNNING)
        self.assertEqual((outcome, "No result after 20 minutes" in said, self.now), ("failed", True, 1200))


if __name__ == "__main__":
    unittest.main()
