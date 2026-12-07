#!/usr/bin/env python3
"""Shards of the plan gate mutation run, and the check that puts them back together.

`cold-standby-plan-test.py --mutation --shard I/N --report FILE` runs every
mutant whose position in the fixed mutant list is I - 1 modulo N, plus the
unmodified control, and writes one report with this module. The aggregation
then accepts the run only when all N reports are there, were made from the
gate and suite of this checkout, list the same mutants, cover each mutant
exactly once in its own shard, pass their controls and kill every mutant.
Anything else (a missing, extra or malformed report, a survivor, an error, a
run that never reported) fails.

Usage: cold-standby-plan-gate.shards.py REPORT_DIRECTORY SHARDS
"""
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
GATE = HERE / "cold-standby-plan-gate.py"
SUITE = HERE / "cold-standby-plan-test.py"
REPORT_FORMAT = 1
KILLED, SURVIVED, ERRORED, UNFINISHED = "killed", "survived", "errored", "unfinished"
CONTROL_PASSED = "passed"


class ShardError(Exception):
    pass


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def parse_shard(value):
    """"I/N" with 1 <= I <= N, as integers."""
    parts = value.split("/")
    if len(parts) != 2 or not all(part.isdigit() and part == str(int(part)) for part in parts):
        raise ShardError("shard must be I/N, got " + repr(value))
    shard, shards = int(parts[0]), int(parts[1])
    if not 1 <= shard <= shards:
        raise ShardError("shard must be I/N with 1 <= I <= N, got " + repr(value))
    return shard, shards


def in_shard(position, shard, shards):
    """Round robin over the fixed mutant list, so neighbouring mutants of one guard family spread out."""
    return position % shards == shard - 1


def manifest_digest(manifest):
    return sha256_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")))


def write_report(path, shard, shards, manifest, control, results):
    """results maps the id of every mutant of this shard to KILLED, SURVIVED, ERRORED or UNFINISHED."""
    report = {
        "format": REPORT_FORMAT,
        "shard": shard,
        "shards": shards,
        "gate_sha256": sha256_file(GATE),
        "suite_sha256": sha256_file(SUITE),
        "manifest_sha256": manifest_digest(manifest),
        "manifest": manifest,
        "control": control,
        "results": results,
    }
    Path(path).write_text(json.dumps(report, sort_keys=True, indent=1) + "\n")


def load_reports(directory):
    paths = sorted(Path(directory).rglob("*.json"))
    reports = []
    for path in paths:
        if not path.is_file() or path.is_symlink():
            raise ShardError("report is not a regular file: " + path.name)
        try:
            report = json.loads(path.read_text())
        except (OSError, ValueError) as error:
            raise ShardError("unreadable report %s: %s" % (path.name, error)) from None
        if not isinstance(report, dict):
            raise ShardError("report is not an object: " + path.name)
        reports.append((path.name, report))
    return reports


def aggregate(directory, shards):
    """Returns the summary lines of a complete, fully killed run; raises ShardError otherwise."""
    reports = load_reports(directory)
    if len(reports) != shards:
        raise ShardError("expected %d shard reports, found %d" % (shards, len(reports)))
    gate_sha, suite_sha = sha256_file(GATE), sha256_file(SUITE)
    keys = {"format", "shard", "shards", "gate_sha256", "suite_sha256", "manifest_sha256", "manifest", "control", "results"}
    manifest = None
    seen_shards = set()
    reported = {}
    for name, report in reports:
        if set(report) != keys or report["format"] != REPORT_FORMAT:
            raise ShardError("unexpected report shape: " + name)
        if report["shards"] != shards or not isinstance(report["shard"], int) or not 1 <= report["shard"] <= shards:
            raise ShardError("report %s is shard %r of %r, not of %d" % (name, report["shard"], report["shards"], shards))
        if report["shard"] in seen_shards:
            raise ShardError("shard %d reported twice" % report["shard"])
        seen_shards.add(report["shard"])
        if report["gate_sha256"] != gate_sha or report["suite_sha256"] != suite_sha:
            raise ShardError("shard %d ran another gate or suite than this checkout" % report["shard"])
        if report["manifest_sha256"] != manifest_digest(report["manifest"]):
            raise ShardError("shard %d manifest does not match its digest" % report["shard"])
        if manifest is None:
            manifest = report["manifest"]
        elif report["manifest"] != manifest:
            raise ShardError("shard %d lists other mutants than the other shards" % report["shard"])
        if report["control"] != CONTROL_PASSED:
            raise ShardError("shard %d unmodified control did not pass: %r" % (report["shard"], report["control"]))
        if not isinstance(report["results"], dict):
            raise ShardError("shard %d results are not an object" % report["shard"])
        reported[report["shard"]] = report["results"]

    ids = [entry["id"] for entry in manifest]
    if not ids or len(set(ids)) != len(ids):
        raise ShardError("the mutant list is empty or repeats an id")
    owner = {}
    for shard, results in sorted(reported.items()):
        expected = {ids[position] for position in range(len(ids)) if in_shard(position, shard, shards)}
        if set(results) != expected:
            unknown = sorted(set(results) - set(ids))
            raise ShardError("shard %d ran %d mutants, not its %d (missing %s, foreign %s, unknown %s)" % (
                shard, len(results), len(expected), sorted(expected - set(results))[:5],
                sorted(set(results) - expected - set(unknown))[:5], unknown[:5]))
        for mutant in results:
            if mutant in owner:
                raise ShardError("mutant %s reported by shards %d and %d" % (mutant, owner[mutant], shard))
            owner[mutant] = shard
    if set(owner) != set(ids):
        raise ShardError("mutants never reported: " + ", ".join(sorted(set(ids) - set(owner))[:10]))

    status = {mutant: reported[owner[mutant]][mutant] for mutant in ids}
    entries = {entry["id"]: entry for entry in manifest}
    guards = [entry for entry in manifest if entry["kind"] == "guard"]
    scopes = [entry for entry in manifest if entry["kind"] == "scope"]
    killed = lambda entries_: sum(status[entry["id"]] == KILLED for entry in entries_)
    lines = [
        "Plan gate mutation: %d/%d killed" % (killed(guards), len(guards)),
        "First-refresh scope mutation: %d/%d killed" % (killed(scopes), len(scopes)),
        "Original guards: %d/%d; R1 guards: %d/%d" % (
            killed([g for g in guards if not g["revision"]]), sum(not g["revision"] for g in guards),
            killed([g for g in guards if g["revision"]]), sum(bool(g["revision"]) for g in guards)),
        "Shards: %d of %d, every control passed, every one of the %d mutants reported once" % (len(reported), shards, len(ids)),
    ]
    failed = [mutant for mutant in ids if status[mutant] != KILLED]
    if failed:
        raise ShardError("\n".join(lines + ["NOT KILLED: " + ", ".join(
            "%s %s (%s)" % (mutant, entries[mutant]["code"], status[mutant]) for mutant in failed)]))
    return lines


def main(argv):
    if len(argv) != 3 or not argv[2].isdigit() or int(argv[2]) < 1:
        print("Usage: cold-standby-plan-gate.shards.py REPORT_DIRECTORY SHARDS", file=sys.stderr)
        return 2
    try:
        lines = aggregate(argv[1], int(argv[2]))
    except ShardError as error:
        print("FAIL: plan gate mutation shards: %s" % error)
        return 1
    print("\n".join(lines))
    print("PASS: plan gate mutation shards")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
