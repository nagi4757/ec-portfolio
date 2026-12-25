#!/usr/bin/env python3
"""Starts the release workflow api-release and waits for its result.

usage: ci-api-release.py     IMAGE, CURRENT (commits), MIGRATION=true|false, AWS_REGION, AWS_ACCOUNT_ID

The workflow in AWS does the release: it replaces the task, checks it, and goes back to the previous image by itself when the
new one is not healthy. This script only waits, so a lost runner or a cancelled job does not stop a release half-way; running
the job again finds the image in service (ALREADY_LIVE).

The repository is public: only the name of the result, its reason, the commits and the time are printed, never an answer of AWS.
Exit 0 when the image is in service; 1 otherwise.
"""
import json
import os
import re
import subprocess
import sys
import time

STATE_MACHINE = "ec-portfolio-demo-api-release"
# The workflow ends by itself after 15 minutes.
WAIT_SECONDS = 20 * 60
POLL_SECONDS = 10
UNREADABLE_LIMIT = 6
IN_SERVICE = {"RELEASED": "the new image is in service", "ALREADY_LIVE": "the image was in service already, nothing was changed"}
NOT_IN_SERVICE = {
    "NOT_NOW": "nothing was changed: outside of the service hours, On-Demand is serving, or maintenance. A push is released by itself in the "
               "next service hours (release-retry.yml). Run a release that was started by hand again later",
    "BASE_CHANGED": "nothing was changed: another image is in service than the one this release was tested against. Run all jobs again",
    "SETTINGS_PENDING": "nothing was changed: Terraform changed settings that are not in service yet, and one release never changes both the image "
                        "and the settings. Run workflow with release=settings first, then run this job again",
    "NO_IMAGE": "nothing was changed: the new image, or the one to go back to, is not in ECR any more",
    "NO_BACKUP": "nothing was changed: the database has no backup recent enough for a migration",
    "ROLLED_BACK": "the new image was not healthy, the previous one is in service again. The database keeps its migrations",
    "ROLLBACK_FAILED": "neither the new nor the previous image is healthy. origin-guard moves the service to On-Demand",
}


class Failed(Exception):
    pass


def aws(*arguments):
    done = subprocess.run(["aws", "stepfunctions", *arguments, "--output", "json"], capture_output=True, text=True, encoding="utf-8", check=False)
    if done.returncode:
        code = re.search(r"An error occurred \((\w+)\)", done.stderr)
        raise Failed(code[1] if code else "no answer")
    return json.loads(done.stdout)


def start():
    image, current, migration = (os.environ[name] for name in ("IMAGE", "CURRENT", "MIGRATION"))
    if not all(re.fullmatch(r"[0-9a-f]{40}", commit) for commit in (image, current)) or migration not in ("true", "false"):
        raise Failed("IMAGE and CURRENT have to be commits, and MIGRATION true or false.")
    if not re.fullmatch(r"[0-9]{12}", os.environ["AWS_ACCOUNT_ID"]):
        raise Failed("AWS_ACCOUNT_ID has to be twelve digits.")
    request = {"trigger": "manual", "scheduledTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "imageSha": image, "expectedCurrentSha": current, "migration": migration == "true"}
    try:
        return aws("start-execution", "--state-machine-arn",
                   "arn:aws:states:%s:%s:stateMachine:%s" % (os.environ["AWS_REGION"], os.environ["AWS_ACCOUNT_ID"], STATE_MACHINE),
                   "--name", "%s-%s-%s" % (image[:12], os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]),
                   "--input", json.dumps(request))["executionArn"]
    except Failed as why:
        raise Failed("The release could not be started (%s). Nothing was changed." % why) from None


def result(execution):
    """The name of the result and its reason: `result` and `reason` of the output, or `error` of an execution that failed."""
    end, unreadable = time.monotonic() + WAIT_SECONDS, 0
    while time.monotonic() < end:
        try:
            answer, unreadable = aws("describe-execution", "--execution-arn", execution), 0
        except Failed as why:
            unreadable += 1
            if unreadable == UNREADABLE_LIMIT:
                raise Failed("The release cannot be read any more (%s). It goes on in AWS: run this job again to see the result." % why) from None
            answer = {"status": "RUNNING"}
        if answer["status"] == "SUCCEEDED":
            output = json.loads(answer["output"])
            return output.get("result"), output.get("reason")
        if answer["status"] != "RUNNING":
            return answer.get("error"), None
        time.sleep(POLL_SECONDS)
    raise Failed("No result after %d minutes. The release goes on in AWS: run this job again to see the result." % (WAIT_SECONDS / 60))


def main():
    started = time.monotonic()
    print("[api-release] %s -> %s, migration: %s" % (os.environ["CURRENT"][:8], os.environ["IMAGE"][:8], os.environ["MIGRATION"]), flush=True)
    name, reason = result(start())
    meaning = {**IN_SERVICE, **NOT_IN_SERVICE}.get(name)
    if not meaning:
        raise Failed("The release ended without a known result. Look at the execution in AWS before the next one.")
    known = isinstance(reason, str) and re.fullmatch(r"[a-z]+(-[a-z]+){0,5}", reason)
    line = "%s%s after %d s: %s" % (name, " (%s)" % reason if known else "", time.monotonic() - started, meaning)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        summary.write("## API release: %s\n\n%s.\n\n- image: `%s`\n- before: `%s`\n" % (name, line, os.environ["IMAGE"], os.environ["CURRENT"]))
    if name in NOT_IN_SERVICE:
        # The title of an annotation of this job. ci-release-retry.py repeats a release only when it says NOT_NOW, and
        # ci-api-release-plan.py does not take that one for a failed release.
        print("::error title=API release: %s::%s" % (name, line), flush=True)
        raise Failed(line)
    print("[api-release] " + line)


if __name__ == "__main__":
    try:
        main()
    except Failed as why:
        print("[api-release] ERROR: %s" % why, file=sys.stderr)
        sys.exit(1)
