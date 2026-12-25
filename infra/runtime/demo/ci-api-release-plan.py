#!/usr/bin/env python3
"""Decides what a main run releases to the API in service. Changes nothing.

usage: ci-api-release-plan.py     RELEASE=push|migration|settings|rollback

The base of every decision is the image in service: the parameter desired-image-sha, which the release workflow writes after it
has confirmed a release. Not a deployment record of GitHub, and not the previous commit of main.

push        a push to main: the commit, when what the image is built from changed since the image in service. Starts by itself
            only when ci-migration-rule.py finds nothing to stop for.
migration   Run workflow: the same, after a person reviewed the migrations and named them in MIGRATIONS (such as "V19,V20").
settings    Run workflow: the image in service once more, to take over settings that Terraform changed.
rollback    Run workflow: an earlier image, ROLLBACK_SHA. The migrations stay, so it has to work on the schema of today.

Outputs: release   none (nothing to release), start, stop (a person has to look first), or superseded (main moved on: the run of
                   the newer commit decides, and its release holds this one)
         image     the commit whose image is released          current   the commit of the image in service
         migration true when the release applies migrations     publish   true when the image has to be built
         compat    "<older> <newer> <verdict>" for ci-migration-compat.py, or empty when no schema lies between the two
"""
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
PARAMETER = "/ec-portfolio/demo/deploy/desired-image-sha"
REPOSITORY = "ec-portfolio-demo-api"
# ECR keeps the 30 newest images (ecr.tf). A push saves no more once this many are newer than the image in service; a person
# who runs the job again, to release, gets a few more, because only an image that is saved can be released.
NEWER_IMAGES, NEWER_IMAGES_BY_HAND = 20, 25
MIGRATIONS = "apps/api/src/main/resources/db/migration"
# What apps/api/Dockerfile puts into the image, and the script that builds it.
IMAGE_INPUTS = ("apps/api", "infra/runtime/demo/publish-api-image.sh", ":(exclude)apps/api/README.md", ":(exclude)apps/api/src/test")
SHA = re.compile(r"[0-9a-f]{40}")
WAITED = "API release: NOT_NOW"
FAILED_RELEASE = """
query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) {
  deployments(environments: ["demo-backend"], first: 30, orderBy: {field: CREATED_AT, direction: DESC}) {
    nodes { ref { name } statuses(first: 30) { nodes { state logUrl } } } } } }"""


class Refused(Exception):
    pass


def run(*command, allowed=(0,), **options):
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False, **options)
    if done.returncode not in allowed:
        raise Refused("%s failed." % " ".join(command[:3]))
    return done.stdout if allowed == (0,) else done.returncode


def in_service():
    value = run("aws", "ssm", "get-parameter", "--name", PARAMETER, "--query", "Parameter.Value", "--output", "text").strip()
    if not SHA.fullmatch(value):
        raise Refused("desired-image-sha does not hold a commit.")
    return value


def is_main_head(commit):
    listed = run("git", "ls-remote", "origin", "refs/heads/main").split()
    if not listed or not SHA.fullmatch(listed[0]):
        raise Refused("The head of main cannot be read.")
    return listed[0] == commit


def is_ancestor(older, newer):
    return run("git", "merge-base", "--is-ancestor", older, newer, allowed=(0, 1)) == 0


def differs(older, newer, *paths):
    return run("git", "diff", "--quiet", older, newer, "--", *paths, allowed=(0, 1)) == 1


def judge(older, newer):
    """The verdict of ci-migration-rule.py and the versions it stopped."""
    with tempfile.NamedTemporaryFile("r", suffix=".output") as output:
        done = subprocess.run([str(HERE / "ci-migration-rule.py"), older, newer], env={**os.environ, "GITHUB_OUTPUT": output.name}, check=False)
        found = dict(line.split("=", 1) for line in output.read().splitlines())
    if done.returncode or found.get("migration") not in ("none", "automatic", "stop"):
        raise Refused("The migrations between %s and %s could not be judged." % (older[:8], newer[:8]))
    return found["migration"], [item for item in found["stopped"].split(",") if item]


def had_to_wait(statuses):
    """Whether the job of a failed deployment ended NOT_NOW (ci-api-release.py): the release changed nothing."""
    jobs = {found[1] for status in statuses if (found := re.search(r"/job/([0-9]+)$", status["logUrl"] or ""))}
    return len(jobs) == 1 and WAITED in [
        note["title"] for note in json.loads(run("gh", "api", "repos/%s/check-runs/%s/annotations" % (os.environ["GITHUB_REPOSITORY"], jobs.pop())))]


def last_release_failed():
    """Whether the newest finished demo-backend deployment from main failed. A migration that stopped half-way leaves a record
    in the database that lets no newer version start, so the next one would only interrupt the service again. A release that
    only had to wait tells nothing about the database: the one before it counts."""
    owner, name = os.environ["GITHUB_REPOSITORY"].split("/")
    answer = json.loads(run("gh", "api", "graphql", "-f", "owner=" + owner, "-f", "name=" + name, "-f", "query=" + FAILED_RELEASE))
    for node in answer["data"]["repository"]["deployments"]["nodes"]:
        states = {status["state"] for status in node["statuses"]["nodes"]}
        # A run that was cancelled or rejected before its first step changed nothing.
        if (node["ref"] or {}).get("name") == "main" and "IN_PROGRESS" in states and states & {"SUCCESS", "FAILURE", "ERROR"}:
            if "SUCCESS" in states:
                return False
            if not had_to_wait(node["statuses"]["nodes"]):
                return True
    return False


def check_room(head, current, by_hand):
    """Refuses to save another image when ECR would soon delete the one in service: no server could start from it any more."""
    images = json.loads(run("aws", "ecr", "describe-images", "--repository-name", REPOSITORY, "--filter", "tagStatus=TAGGED", "--output", "json"))["imageDetails"]
    saved = {tag: image["imagePushedAt"] for image in images for tag in image["imageTags"]}
    if head in saved:
        return
    if current not in saved:
        raise Refused("The image in service is not in ECR. The servers cannot start again: look at this first.")
    newer = sum(image["imagePushedAt"] >= saved[current] for image in images) - 1
    if newer >= NEWER_IMAGES_BY_HAND:
        raise Refused("%d images are newer than the one in service, and ECR keeps 30. Delete images that were never released, then run this job again." % newer)
    if newer >= NEWER_IMAGES and not by_hand:
        raise Refused("%d images are newer than the one in service, and ECR keeps 30. To release this commit, run the failed job again." % newer)


def versions(text):
    return sorted({item.strip() for item in text.split(",") if item.strip()})


def new_release(head, current, reviewed):
    """A release of the checked-out commit. `reviewed` is None for a push, or the migrations a person named."""
    if not is_ancestor(current, head):
        raise Refused("The image in service, %s, is not of an earlier commit of main." % current)
    if not differs(current, head, *IMAGE_INPUTS):
        if reviewed is not None:
            raise Refused("The API did not change since the image in service, so there is no migration to release.")
        return {"release": "none"}, "nothing the image is built from changed"
    verdict, stopped = judge(current, head)
    added = run("git", "diff", "--no-renames", "--diff-filter=A", "--name-only", current, head, "--", MIGRATIONS).split()
    confirm = stopped or [path.rsplit("/", 1)[1].split("__")[0] for path in added]
    plan = {"release": "start", "image": head, "migration": str(verdict != "none").lower(), "publish": "true",
            "compat": "%s %s %s" % (current, head, verdict) if verdict != "none" else ""}
    if reviewed is not None:
        if not confirm or versions(reviewed) != sorted(confirm):
            raise Refused("MIGRATIONS has to be exactly %s." % (",".join(confirm) or "empty: use a push for a release without one"))
        return plan, "released after the review of " + ",".join(confirm)
    reason = None
    if verdict == "stop":
        reason = "a person has to review " + ",".join(confirm)
    elif verdict == "automatic" and last_release_failed():
        reason = "the last release failed: look at the database before the next migration"
    if reason:
        return {**plan, "release": "stop"}, "%s, then Run workflow with release=migration, migrations=%s" % (reason, ",".join(confirm))
    return plan, "released by itself, migrations: " + verdict


def earlier_release(current, target):
    if not SHA.fullmatch(target):
        raise Refused("ROLLBACK_SHA has to be a full commit SHA.")
    if target == current:
        raise Refused("That image is in service already. Use release=settings to start it again.")
    if not is_ancestor(target, current):
        raise Refused("ROLLBACK_SHA is not an earlier commit than the image in service.")
    verdict, _ = judge(target, current)
    return {"release": "start", "image": target, "compat": "%s %s %s" % (target, current, verdict) if verdict != "none" else ""}, "back to an earlier image"


def main():
    kind, head = os.environ["RELEASE"], run("git", "rev-parse", "HEAD").strip()
    current = in_service()
    if not is_main_head(head):
        plan, why = {"release": "superseded"}, "main moved on, the run of the newer commit decides"
    elif kind in ("push", "migration"):
        plan, why = new_release(head, current, os.environ["MIGRATIONS"] if kind == "migration" else None)
    elif kind == "settings":
        plan, why = {"release": "start", "image": current}, "the image in service again, with the settings of today"
    elif kind == "rollback":
        plan, why = earlier_release(current, os.environ["ROLLBACK_SHA"].strip())
    else:
        raise Refused("RELEASE has to be push, migration, settings or rollback.")
    if plan.get("publish") == "true":
        check_room(head, current, by_hand=kind != "push" or os.environ["GITHUB_RUN_ATTEMPT"] != "1")
    plan = {"release": "", "image": "", "current": current, "migration": "false", "publish": "false", "compat": "", **plan}
    print("[api-release-plan] %s: %s" % (plan["release"], why))
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write("".join("%s=%s\n" % item for item in plan.items()))
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        summary.write("## API release: %s\n\n%s\n\n- in service: `%s`\n- to release: `%s`\n" % (plan["release"], why, current, plan["image"] or "-"))


if __name__ == "__main__":
    try:
        main()
    except Refused as why:
        print("[api-release-plan] ERROR: %s" % why, file=sys.stderr)
        sys.exit(1)
