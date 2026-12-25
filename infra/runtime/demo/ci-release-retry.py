#!/usr/bin/env python3
"""Runs the release job of the newest commit of main again when it ended NOT_NOW. Started by release-retry.yml.

usage: ci-release-retry.py     GITHUB_REPOSITORY, GH_TOKEN (actions: write, checks: read, contents: read)

NOT_NOW means that the release workflow changed nothing: outside of the service hours, On-Demand is serving, or maintenance.
ci-api-release.py leaves it as the title of an annotation of its job. Every other failure, such as ROLLED_BACK, needs a person
and is left alone. An older commit is left alone as well: the run of the newest one releases its changes.

GitHub runs the failed job and the jobs that waited for it again, with the outputs of the first attempt: the same image, and
the screens after it. The run is refused as stale when main moves on in between.
"""
import json
import os
import subprocess
import sys

WAITED = "API release: NOT_NOW"
RELEASE_JOB = "Release Demo API"


class Failed(Exception):
    pass


def gh(path, *options):
    done = subprocess.run(["gh", "api", *options, "repos/%s/%s" % (os.environ["GITHUB_REPOSITORY"], path)],
                          capture_output=True, text=True, encoding="utf-8", check=False)
    if done.returncode:
        raise Failed("GitHub did not answer for %s. Nothing was started." % path.split("?")[0])
    return json.loads(done.stdout) if done.stdout.strip() else None


def decide():
    """The run to repeat, or None, and why."""
    head = gh("commits/main")["sha"]
    runs = gh("actions/workflows/ci.yml/runs?branch=main&event=push&head_sha=%s&per_page=1" % head)["workflow_runs"]
    if not runs:
        return None, "main has no run yet"
    run = runs[0]
    if run["status"] != "completed":
        return None, "the run of main goes on"
    if run["conclusion"] == "success":
        return None, "nothing waits, the run of main succeeded"
    listed = gh("actions/runs/%d/jobs?filter=latest&per_page=100" % run["id"])
    if len(listed["jobs"]) != listed["total_count"]:
        raise Failed("The list of jobs is not complete. Nothing was started.")
    failed = [job for job in listed["jobs"] if job["conclusion"] not in ("success", "skipped")]
    if [job["name"] for job in failed] != [RELEASE_JOB]:
        return None, "the run of main did not fail at the release alone: a person has to look at it"
    if WAITED not in [note["title"] for note in gh("check-runs/%d/annotations" % failed[0]["id"])]:
        return None, "the release failed for another reason than NOT_NOW: a person has to look at it"
    return run["id"], "the release of %s had to wait" % head[:8]


def main():
    run, why = decide()
    if run:
        gh("actions/runs/%d/rerun-failed-jobs" % run, "-X", "POST")
    print("[release-retry] %s: %s" % ("started again" if run else "nothing to do", why))


if __name__ == "__main__":
    try:
        main()
    except Failed as why:
        print("[release-retry] ERROR: %s" % why, file=sys.stderr)
        sys.exit(1)
