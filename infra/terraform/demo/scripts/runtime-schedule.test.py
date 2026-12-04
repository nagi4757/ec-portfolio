#!/usr/bin/env python3
"""A week of every schedule that can start or stop Demo capacity, read from the real HCL, and the
conflicts between them (Phase 6C-5c P3-c cutover). Offline and pure: no AWS, no Terraform, no state.

    python3 -I -B runtime-schedule.test.py              # the real source and broken variants of it
    python3 -I -B runtime-schedule.test.py --mutation   # every weakened check must fail the tests

Since P3-c the source is the cutover: the workflows run the Spot origin 07:15-22:00 on weekdays, the
legacy start schedules are DISABLED, and the legacy stops plus an Auto Scaling backstop hold the night.
The state before it (P3-c0, and what P3-r restores) is derived from the source and day-open's
rehearsal interlock, and must be conflict-free as well.
"""
import copy
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
DEMO = HERE.parent

WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
LEGACY_EFFECT = {"rds_start": ("rds", "start"), "ec2_start": ("od", "start"), "ec2_stop": ("od", "stop"), "rds_stop": ("rds", "stop")}
# What each scheduled workflow does to capacity when it runs. ready-check and the guard tick only read or
# act on signals; day-close leaves the RDS stop to the legacy rds-stop.
WORKFLOW_EFFECT = {"day_open": [("rds", "start"), ("spot", "start")], "day_close": [("spot", "stop"), ("od", "stop")], "ready_check": [], "origin_guard_tick": []}
RULES = ("origin_guard_signals", "spot_capacity_unavailable", "runtime_orchestration_failed")
ORDERED = (("aws_scheduler_schedule", "runtime_orchestration"),) + tuple(("aws_cloudwatch_event_rule", name) for name in RULES)
SERVICE = (7 * 60 + 15, 22 * 60)        # the Spot origin's day, weekdays
LEGACY_DAY = (10 * 60, 17 * 60)         # the On-Demand origin's day before the cutover
OPEN_BUDGET = 45                        # day-open must be READY before ready-check (RDS <= 20 min + Spot)
CLOSE_BUDGET = 15                       # day-close must finish before the first night backstop
MORNING_MARGIN = 30                     # the last night backstop stays this far ahead of day-open
NIGHT_HOURS = set(range(0, 7)) | {22, 23}


def expand_field(field, low, high, names=None):
    """One cron field to its values: *, ?, a, a-b, a/b, lists, and day names."""
    if field in ("*", "?"):
        return set(range(low, high + 1))
    values = set()
    for part in field.split(","):
        step = 1
        if "/" in part:
            part, step = part.split("/")
            step = int(step)
        if names:
            part = re.sub("[A-Z]{3}", lambda m: str(names.index(m[0]) + low), part)
        if part in ("*", ""):
            start, end = low, high
        elif "-" in part:
            start, end = (int(x) for x in part.split("-"))
        else:
            start = int(part)
            end = start if step == 1 else high
        if not (low <= start <= end <= high):
            raise ValueError("cron field out of range: " + field)
        values |= set(range(start, end + 1, step))
    return values


def scheduler_cron(expression):
    """EventBridge Scheduler cron(min hour dom month dow year) -> {(weekday 0=MON, minute of day)}."""
    match = re.fullmatch(r"cron\((\S+) (\S+) (\S+) (\S+) (\S+) (\S+)\)", expression)
    if not match:
        raise ValueError("not a scheduler cron: " + expression)
    minute, hour, dom, month, dow, year = match.groups()
    if (dom, month, year) not in (("?", "*", "*"), ("*", "*", "*")) or dow not in ("?", "*") and dom != "?":
        raise ValueError("only daily or day-of-week schedules are modelled: " + expression)
    days = expand_field(dow, 1, 7, WEEKDAYS) if dow not in ("?", "*") else set(range(1, 8))
    return {(d - 1, h * 60 + m) for d in days for h in expand_field(hour, 0, 23) for m in expand_field(minute, 0, 59)}


def unix_cron(expression):
    """An Auto Scaling recurrence (min hour dom month dow), every day only."""
    minute, hour, dom, month, dow = expression.split()
    if (dom, month, dow) != ("*", "*", "*"):
        raise ValueError("only daily recurrences are modelled: " + expression)
    return {(d, h * 60 + m) for d in range(7) for h in expand_field(hour, 0, 23) for m in expand_field(minute, 0, 59)}


def block(text, key):
    """The `key = { ... }` object of a locals map, by brace matching."""
    start = re.search(r"\n\s*" + re.escape(key) + r"\s*=\s*\{", text)
    if not start:
        raise ValueError("missing " + key)
    depth, i = 0, start.end() - 1
    while True:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start.end():i]
        i += 1


def resource(text, kind, name):
    start = text.index('resource "' + kind + '" "' + name + '" {')
    return text[start:text.index("\n}\n", start)]


def read_config(demo):
    """Every value that decides when capacity starts or stops, from the HCL itself."""
    demo = Path(demo)
    scheduler, orchestration, spot = ((demo / n).read_text() for n in ("scheduler.tf", "runtime_orchestration.tf", "compute_spot.tf"))
    legacy_resource = resource(scheduler, "aws_scheduler_schedule", "runtime")
    # As Terraform reads it: a literal state on the resource applies to every entry; each.value.state takes
    # the entry's own; anything else is not a configuration this model understands.
    fixed = re.search(r'\n  state\s*=\s*"(ENABLED|DISABLED)"', legacy_resource)
    per_entry = re.search(r"\n  state\s*=\s*each\.value\.state\b", legacy_resource)
    if bool(fixed) == bool(per_entry):
        raise ValueError("legacy schedule state is neither a literal nor each.value.state")
    legacy = {}
    schedules = block(scheduler, "runtime_schedules")
    for key in LEGACY_EFFECT:
        body = block(schedules, key)
        state = re.search(r'\bstate\s*=\s*"(ENABLED|DISABLED)"', body)
        legacy[key] = {"cron": re.search(r'schedule_expression\s*=\s*"([^"]+)"', body)[1], "state": fixed[1] if fixed else (state[1] if state else None)}
        if legacy[key]["state"] is None:
            raise ValueError("legacy state not readable for " + key)
    new = {}
    new_body = block(orchestration, "runtime_orchestration_schedules")
    new_state = re.search(r'\n  state\s*=\s*"(ENABLED|DISABLED)"', resource(orchestration, "aws_scheduler_schedule", "runtime_orchestration"))[1]
    for key in WORKFLOW_EFFECT:
        new[key] = {"cron": re.search(r'schedule_expression\s*=\s*"([^"]+)"', block(new_body, key))[1], "state": new_state}
    rules = {name: re.search(r'\n  state\s*=\s*"(ENABLED|DISABLED)"', resource(orchestration, "aws_cloudwatch_event_rule", name))[1] for name in RULES}
    group = resource(spot, "aws_autoscaling_group", "ecs_spot")
    ignore = re.search(r"\n  lifecycle \{\n    ignore_changes = \[([^\]]*)\]", group)
    backstop = None
    if 'resource "aws_autoscaling_schedule" "ecs_spot_backstop"' in spot:
        body = resource(spot, "aws_autoscaling_schedule", "ecs_spot_backstop")
        backstop = {k: re.search(r"\b" + k + r'\s*=\s*"?([^"\n]+)"?', body)[1] for k in ("recurrence", "time_zone", "min_size", "max_size", "desired_capacity")}
    depends = all("depends_on = [aws_scheduler_schedule.runtime]" in resource(orchestration, kind, name) for kind, name in ORDERED)
    return {"legacy": legacy, "new": new, "rules": rules, "backstop": backstop, "ignore_desired": bool(ignore and "desired_capacity" in ignore[1]), "new_after_legacy": depends}


INTERLOCK_NAMES = {"legacyRdsStart": "rds_start", "legacyEc2Start": "ec2_start", "legacyEc2Stop": "ec2_stop", "legacyRdsStop": "rds_stop"}


def interlock_values(demo):
    """What day-open's LegacyInterlock accepts per scope: {'production'|'rehearsal': {key: (state, cron)}}."""
    definition = (Path(demo) / "state-machines/day-open.asl.json").read_text()
    result = {"production": {}, "rehearsal": {}}
    for variable, key in INTERLOCK_NAMES.items():
        branch = r"\$" + variable + r"\.State = '(ENABLED|DISABLED)' and \$" + variable + r"\.ScheduleExpression = '(cron\([^)]*\))'"
        match = re.search(r"\$mode\.scope\.S = 'production' \? \(" + branch + r"\) : \(" + branch + r"\)", definition)
        if not match:
            raise ValueError("LegacyInterlock not readable for " + key)
        result["production"][key], result["rehearsal"][key] = (match[1], match[2]), (match[3], match[4])
    return result


def before_cutover(config, interlock):
    """The configuration P3-c0 runs and P3-r restores: the legacy four as day-open's rehearsal branch
    accepts them, the new schedules and rules DISABLED, no backstop, Terraform owning desired_capacity."""
    result = copy.deepcopy(config)
    for key, (state, cron) in interlock["rehearsal"].items():
        result["legacy"][key] = {"state": state, "cron": cron}
    for schedule in result["new"].values():
        schedule["state"] = "DISABLED"
    result["rules"] = dict.fromkeys(result["rules"], "DISABLED")
    result.update(backstop=None, ignore_desired=False, new_after_legacy=False)
    return result


def events(config):
    """(weekday, minute, actor, target, action) for every enabled schedule over one week."""
    result = []
    for key, schedule in config["legacy"].items():
        if schedule["state"] == "ENABLED":
            target, action = LEGACY_EFFECT[key]
            result += [(d, m, "legacy " + key, target, action) for d, m in scheduler_cron(schedule["cron"])]
    for key, schedule in config["new"].items():
        if schedule["state"] == "ENABLED":
            for target, action in WORKFLOW_EFFECT[key]:
                result += [(d, m, "workflow " + key, target, action) for d, m in scheduler_cron(schedule["cron"])]
    if config["backstop"]:
        result += [(d, m, "backstop", "spot", "stop") for d, m in unix_cron(config["backstop"]["recurrence"])]
    return sorted(result)


def findings(config, interlock):
    """Every conflict, as (severity, code, text). CONFLICT and GAP make the configuration unusable."""
    out = []
    ev = events(config)
    new_on = {k for k, s in config["new"].items() if s["state"] == "ENABLED"}
    legacy_start = {k for k in ("rds_start", "ec2_start") if config["legacy"][k]["state"] == "ENABLED"}
    legacy = {k: (v["state"], v["cron"]) for k, v in config["legacy"].items()}

    def add(severity, code, text):
        out.append((severity, code, text))

    # C1: one start owner. The workflows and the legacy start schedules never both run.
    if new_on and legacy_start:
        add("CONFLICT", "two-start-owners", "workflows and legacy " + ", ".join(sorted(legacy_start)) + " are both enabled")
    if new_on and new_on != set(WORKFLOW_EFFECT):
        add("CONFLICT", "partial-workflows", "only " + ", ".join(sorted(new_on)) + " enabled")
    if not new_on and not legacy_start:
        add("GAP", "no-start-owner", "nothing starts the origin on a weekday")
    if new_on:
        # C2: nothing stops capacity during the Spot day except day-close at its end.
        for d, m, actor, target, action in ev:
            if action == "stop" and d < 5 and SERVICE[0] <= m < SERVICE[1] and actor != "workflow day_close":
                add("CONFLICT", "stop-during-service", actor + " stops " + target + " at " + WEEKDAYS[d] + " %02d:%02d" % divmod(m, 60))
        # C3: the night is held by stops the workflows cannot skip, every hour 22:15-06:15.
        night_od = {(d, m) for d, m, a, t, x in ev if a.startswith("legacy") and t == "od" and x == "stop"}
        night_spot = {(d, m) for d, m, a, t, x in ev if a == "backstop"}
        if not config["backstop"]:
            add("GAP", "no-spot-backstop", "no Auto Scaling backstop returns the group to 0 at night")
        elif tuple(config["backstop"][k] for k in ("min_size", "max_size", "desired_capacity", "time_zone")) != ("0", "2", "0", "Asia/Tokyo"):
            add("CONFLICT", "backstop-values", "the backstop must be 0/2/0 in Asia/Tokyo (the Apply role allows MinSize 0, MaxSize <= 2)")
        for name, points in (("od", night_od), ("spot", night_spot)):
            for d in range(7):
                missing = sorted(NIGHT_HOURS - {m // 60 for day, m in points if day == d})
                if missing:
                    add("GAP", "night-backstop-" + name, WEEKDAYS[d] + " has no " + name + " stop in hours " + str(missing))
        open_minute = min(m for d, m in scheduler_cron(config["new"]["day_open"]["cron"]))
        close_minute = min(m for d, m in scheduler_cron(config["new"]["day_close"]["cron"]))
        ready_minute = min(m for d, m in scheduler_cron(config["new"]["ready_check"]["cron"]))
        for d, m in night_od | night_spot:
            if open_minute - MORNING_MARGIN < m < open_minute + OPEN_BUDGET:
                add("CONFLICT", "backstop-at-open", "a backstop at %02d:%02d is too close to day-open" % divmod(m, 60))
            if close_minute <= m < close_minute + CLOSE_BUDGET:
                add("CONFLICT", "backstop-inside-close", "a backstop at %02d:%02d is inside the day-close budget" % divmod(m, 60))
        if ready_minute - open_minute < OPEN_BUDGET:
            add("CONFLICT", "ready-before-open", "ready-check comes %d min after day-open, less than %d" % (ready_minute - open_minute, OPEN_BUDGET))
        rds_stops = [m for d, m, a, t, x in ev if t == "rds" and x == "stop" and d < 5]
        if not rds_stops:
            add("GAP", "no-rds-stop", "nothing stops RDS after the day")
        elif any(close_minute <= m < close_minute + CLOSE_BUDGET or m < SERVICE[1] for m in rds_stops):
            add("CONFLICT", "rds-stop-inside-day", "the RDS stop is not after day-close and its budget")
        # C4: weekends start nothing.
        if any(action == "start" and d >= 5 for d, m, a, t, action in ev):
            add("CONFLICT", "weekend-start", "something starts capacity on a weekend")
        # C5: the workflows own desired_capacity; Terraform must not write it back during the day.
        if not config["ignore_desired"]:
            add("CONFLICT", "desired-owner", "Terraform still owns desired_capacity: any plan/apply during the day scales the origin to 0")
        if not config["new_after_legacy"]:
            add("WARN", "apply-order", "the new schedules and rules do not depend on the legacy ones: a partial apply can enable them first")
        if any(state != "ENABLED" for state in config["rules"].values()):
            add("GAP", "rules-disabled", "signals or alerts are DISABLED: " + ", ".join(k for k, v in config["rules"].items() if v != "ENABLED"))
        # C6: day-open refuses any other legacy state (LegacyInterlock): a mismatch means no service at all.
        if legacy != interlock["production"]:
            add("CONFLICT", "interlock-mismatch", "day-open in production accepts only " + str(interlock["production"]))
    else:
        # The legacy origin: the new schedules and rules inert, Terraform keeping desired 0.
        if any(state == "ENABLED" for state in config["rules"].values()):
            add("CONFLICT", "rules-before-cutover", "a rule is ENABLED before the cutover")
        if config["backstop"]:
            add("WARN", "backstop-before-cutover", "a Spot backstop exists before the workflows own the group")
        if config["ignore_desired"]:
            add("WARN", "desired-unowned", "desired_capacity is ignored before the workflows own it: an out-of-band change is invisible")
        for d, m, actor, target, action in ev:
            if action == "stop" and d < 5 and LEGACY_DAY[0] <= m < LEGACY_DAY[1]:
                add("CONFLICT", "stop-during-legacy-day", actor + " stops " + target + " at %02d:%02d" % divmod(m, 60))
        # A rehearsal runs before the cutover: day-open in rehearsal scope accepts only today's legacy values.
        if legacy != interlock["rehearsal"]:
            add("CONFLICT", "interlock-rehearsal-mismatch", "day-open in rehearsal accepts only " + str(interlock["rehearsal"]))
    return out


# The cutover review scenarios, each mapped to the replay tests that already exercise it at definition
# level in runtime-asl.test.mjs. A renamed or removed replay test fails here.
SCENARIOS = {
    "weekday 07:15 day-open": ["day-open real expression happy path", "interlock/"],
    "Spot ready by 08:00": ["production morning refresh waits without a lease then refreshes ready before08:00", "fresh07:55 Spot proof makes08tick read-only",
                            "ready-check freshly attested Spot is read-only"],
    "Spot capacity shortage": ["launch abandon count recognizes lowercase StatusMessage on exact ASG", "good Spot wins before OD: no EIP steal and independent OD stop request"],
    "Spot interruption -> OD cold standby": ["holder interruption boots only exact OD", "OD cold standby prepares exact host and ends with actual simulated holder readback",
                                             "lease race: interruption during the wait writes nothing, then OD promotes once the host is gone"],
    "EIP move failure": ["EIP IAM failure is not retried blindly", "EIP response without holder change fails bounded verification", "lost association response reconciles holder without secondAssociate"],
    "RDS start failure": ["RDS never ready blocks Spot and OD", "RDS actual elapsed20min bound cannot be extended by slow API"],
    "22:00 day-close": ["day-close drains before parking and never starts OD", "production close verification deadline cannot wrap at midnight", "completed day-close duplicate cannot change off mode"],
    "Spot/OD/RDS left running": ["exact OD state-change requests stop for stray running host", "standby-hold cannot block day-close OD stop"],
    "duplicate scheduler run": ["duplicate execution has no external write", "boot race: a duplicate execution and a live lease write nothing", "live lock cannot be adopted or overwritten"],
    "legacy and new schedules at once": ["interlock/"],
}
SOURCE = read_config(DEMO)
INTERLOCK = interlock_values(DEMO)
BEFORE = before_cutover(SOURCE, INTERLOCK)


def codes(config, interlock=INTERLOCK):
    return {f[1] for f in findings(config, interlock) if f[0] in ("CONFLICT", "GAP", "WARN")}


def bad(config):
    return [f for f in findings(config, INTERLOCK) if f[0] in ("CONFLICT", "GAP", "WARN")]


class Parser(unittest.TestCase):
    def test_cron_expansion(self):
        self.assertEqual(scheduler_cron("cron(15 7 ? * MON-FRI *)"), {(d, 435) for d in range(5)})
        self.assertEqual(len(scheduler_cron("cron(0/30 8-21 ? * MON-FRI *)")), 5 * 14 * 2)
        self.assertEqual({m // 60 for d, m in scheduler_cron("cron(15 0-6,22-23 * * ? *)") if d == 6}, NIGHT_HOURS)
        self.assertEqual(unix_cron("15 0-6,22-23 * * *"), scheduler_cron("cron(15 0-6,22-23 * * ? *)"))
        self.assertEqual(scheduler_cron("cron(0 10 ? * SAT *)"), {(5, 600)})
        for broken in ("rate(1 hour)", "cron(0 25 ? * MON-FRI *)", "cron(0 10 1 * ? *)", "cron(0 10 ? * MON-FRI 2027)"):
            self.assertRaises(ValueError, scheduler_cron, broken)
        self.assertRaises(ValueError, unix_cron, "15 0 * * 1-5")


class RealSource(unittest.TestCase):
    def test_the_source_is_the_cutover_and_conflict_free(self):
        self.assertEqual(bad(SOURCE), [])
        self.assertEqual({k: v["state"] for k, v in SOURCE["legacy"].items()}, {"rds_start": "DISABLED", "ec2_start": "DISABLED", "ec2_stop": "ENABLED", "rds_stop": "ENABLED"})
        self.assertEqual((SOURCE["legacy"]["ec2_stop"]["cron"], SOURCE["legacy"]["rds_stop"]["cron"]), ("cron(15 0-6,22-23 * * ? *)", "cron(30 22 ? * MON-FRI *)"))
        self.assertEqual({v["state"] for v in SOURCE["new"].values()} | set(SOURCE["rules"].values()), {"ENABLED"})
        self.assertEqual(SOURCE["backstop"], {"recurrence": "15 0-6,22-23 * * *", "time_zone": "Asia/Tokyo", "min_size": "0", "max_size": "2", "desired_capacity": "0"})
        self.assertTrue(SOURCE["ignore_desired"] and SOURCE["new_after_legacy"])

    def test_day_open_accepts_the_source_in_production_and_the_state_before_in_rehearsal(self):
        self.assertEqual(INTERLOCK["production"], {k: (v["state"], v["cron"]) for k, v in SOURCE["legacy"].items()})
        self.assertEqual(INTERLOCK["rehearsal"], {"rds_start": ("ENABLED", "cron(50 9 ? * MON-FRI *)"), "ec2_start": ("ENABLED", "cron(0 10 ? * MON-FRI *)"),
                                                  "ec2_stop": ("ENABLED", "cron(0 17 ? * MON-FRI *)"), "rds_stop": ("ENABLED", "cron(10 17 ? * MON-FRI *)")})

    def test_the_state_before_the_cutover_and_after_a_rollback_is_conflict_free(self):
        self.assertEqual(bad(BEFORE), [])
        self.assertEqual(len(events(BEFORE)), 4 * 5)

    def test_scenarios_map_to_existing_replay_tests(self):
        source = (HERE / "runtime-asl.test.mjs").read_text()
        for scenario, names in SCENARIOS.items():
            for name in names:
                self.assertIn("test('" + name, source, scenario + ": " + name)


class StateReading(unittest.TestCase):
    """The model reads `state` as Terraform does; a configuration it cannot read is an error, not a guess."""

    def variant(self, edit, filename="scheduler.tf"):
        directory = Path(tempfile.mkdtemp(prefix="runtime-schedule-"))
        self.addCleanup(shutil.rmtree, directory)
        for name in ("scheduler.tf", "runtime_orchestration.tf", "compute_spot.tf"):
            shutil.copy2(DEMO / name, directory / name)
        path = directory / filename
        text = path.read_text()
        changed = edit(text)
        self.assertNotEqual(changed, text)
        path.write_text(changed)
        return directory

    def test_a_literal_resource_state_wins_over_entry_states(self):
        demo = self.variant(lambda text: text.replace("  state                        = each.value.state", '  state                        = "ENABLED"'))
        self.assertEqual({v["state"] for v in read_config(demo)["legacy"].values()}, {"ENABLED"})

    def test_an_unreadable_state_fails(self):
        self.assertRaises(ValueError, read_config, self.variant(lambda text: text.replace("= each.value.state", "= local.whatever")))
        entries = lambda text: re.sub(r'\n      state               = "(ENABLED|DISABLED)"[^\n]*', "", text)
        self.assertRaises(ValueError, read_config, self.variant(entries))

    def test_order_and_owner_are_read_from_every_resource(self):
        for name in RULES:
            def drop(text, n=name):
                start = text.index('resource "aws_cloudwatch_event_rule" "' + n + '" {')
                end = text.index("\n}\n", start)
                return text[:start] + text[start:end].replace("depends_on = [aws_scheduler_schedule.runtime]", "") + text[end:]
            self.assertFalse(read_config(self.variant(drop, "runtime_orchestration.tf"))["new_after_legacy"], name)
        demo = self.variant(lambda text: text.replace("ignore_changes = [desired_capacity]", "ignore_changes = [max_size]"), "compute_spot.tf")
        self.assertFalse(read_config(demo)["ignore_desired"])


class BrokenCutover(unittest.TestCase):
    def broken(self, edit, expected, base=None):
        config = copy.deepcopy(base or SOURCE)
        edit(config)
        found = codes(config)
        self.assertIn(expected, found, found)

    def test_cases(self):
        self.broken(lambda c: c["legacy"]["ec2_start"].update(state="ENABLED"), "two-start-owners")
        self.broken(lambda c: c["legacy"]["rds_start"].update(state="ENABLED"), "two-start-owners")
        self.broken(lambda c: c["legacy"]["ec2_stop"].update(cron="cron(0 17 ? * MON-FRI *)"), "stop-during-service")
        self.broken(lambda c: c["legacy"]["ec2_stop"].update(cron="cron(0 17 ? * MON-FRI *)"), "night-backstop-od")
        self.broken(lambda c: c["backstop"].update(recurrence="15 0-5,22-23 * * *"), "night-backstop-spot")
        self.broken(lambda c: c["backstop"].update(recurrence="15 0-7,22-23 * * *"), "backstop-at-open")
        self.broken(lambda c: c["backstop"].update(recurrence="15 0-7,22-23 * * *"), "stop-during-service")
        self.broken(lambda c: c["backstop"].update(recurrence="5 0-6,22-23 * * *"), "backstop-inside-close")
        self.broken(lambda c: c.update(ignore_desired=False), "desired-owner")
        self.broken(lambda c: c.update(backstop=None), "no-spot-backstop")
        for key, value in (("max_size", "3"), ("min_size", "1"), ("desired_capacity", "1"), ("time_zone", "UTC")):
            self.broken(lambda c, k=key, v=value: c["backstop"].update({k: v}), "backstop-values")
        self.broken(lambda c: c["legacy"]["rds_stop"].update(cron="cron(5 22 ? * MON-FRI *)"), "rds-stop-inside-day")
        self.broken(lambda c: c["legacy"]["rds_stop"].update(cron="cron(10 17 ? * MON-FRI *)"), "rds-stop-inside-day")
        self.broken(lambda c: c["legacy"]["rds_stop"].update(state="DISABLED"), "no-rds-stop")
        self.broken(lambda c: c["new"]["ready_check"].update(cron="cron(30 7 ? * MON-FRI *)"), "ready-before-open")
        self.broken(lambda c: c["new"]["day_close"].update(state="DISABLED"), "partial-workflows")
        self.broken(lambda c: c["rules"].update(origin_guard_signals="DISABLED"), "rules-disabled")
        self.broken(lambda c: c["legacy"]["ec2_stop"].update(cron="cron(15 0-5,22-23 * * ? *)"), "interlock-mismatch")
        self.broken(lambda c: c["legacy"]["rds_stop"].update(cron="cron(45 22 ? * MON-FRI *)"), "interlock-mismatch")
        self.broken(lambda c: c["new"]["day_open"].update(cron="cron(15 7 * * ? *)"), "weekend-start")
        self.broken(lambda c: c.update(new_after_legacy=False), "apply-order")

    def test_partial_applies(self):
        """Terraform applies legacy -> backstop -> new. Each prefix of it is a state a failed apply can leave."""
        legacy_only = copy.deepcopy(SOURCE)
        for schedule in legacy_only["new"].values():
            schedule["state"] = "DISABLED"
        legacy_only["rules"] = dict.fromkeys(legacy_only["rules"], "DISABLED")
        self.assertIn("no-start-owner", codes(legacy_only))  # no service the next weekday: finish the apply or P3-r
        reversed_order = copy.deepcopy(SOURCE)
        reversed_order["legacy"] = copy.deepcopy(BEFORE["legacy"])
        found = codes(reversed_order)
        self.assertIn("two-start-owners", found)
        self.assertIn("interlock-mismatch", found)  # day-open would refuse: no Spot day, the legacy OD runs 10-17


class BrokenBefore(unittest.TestCase):
    def test_cases(self):
        c = copy.deepcopy(BEFORE)
        c["rules"]["spot_capacity_unavailable"] = "ENABLED"
        self.assertIn("rules-before-cutover", codes(c))
        c = copy.deepcopy(BEFORE)
        c["legacy"]["ec2_stop"]["cron"] = "cron(0 12 ? * MON-FRI *)"
        self.assertIn("stop-during-legacy-day", codes(c))
        c = copy.deepcopy(BEFORE)
        c["legacy"]["ec2_start"]["state"] = c["legacy"]["rds_start"]["state"] = "DISABLED"
        self.assertIn("no-start-owner", codes(c))
        c = copy.deepcopy(BEFORE)
        c["ignore_desired"] = True
        self.assertIn("desired-unowned", codes(c))
        c = copy.deepcopy(BEFORE)
        c["backstop"] = copy.deepcopy(SOURCE["backstop"])
        self.assertIn("backstop-before-cutover", codes(c))
        c = copy.deepcopy(BEFORE)
        c["legacy"]["rds_start"]["cron"] = "cron(45 9 ? * MON-FRI *)"
        self.assertIn("interlock-rehearsal-mismatch", codes(c))  # a rehearsal day-open would refuse


# Each mutant weakens one check above; the unchanged tests must fail on every one.
MUTANTS = [
    ("two start owners", "    if new_on and legacy_start:\n", "    if False:\n"),
    ("partial workflows", "    if new_on and new_on != set(WORKFLOW_EFFECT):\n", "    if False:\n"),
    ("no start owner", "    if not new_on and not legacy_start:\n", "    if False:\n"),
    ("stop during service", 'actor != "workflow day_close":\n', "False:\n"),
    ("no spot backstop", '        if not config["backstop"]:\n            add("GAP"', '        if False:\n            add("GAP"'),
    ("backstop values", '!= ("0", "2", "0", "Asia/Tokyo"):', '!= tuple(config["backstop"][k] for k in ("min_size", "max_size", "desired_capacity", "time_zone")):'),
    ("night gaps", "                if missing:\n", "                if False:\n"),
    ("backstop at open", "            if open_minute - MORNING_MARGIN < m < open_minute + OPEN_BUDGET:\n", "            if False:\n"),
    ("backstop inside close", "            if close_minute <= m < close_minute + CLOSE_BUDGET:\n", "            if False:\n"),
    ("ready before open", "        if ready_minute - open_minute < OPEN_BUDGET:\n", "        if False:\n"),
    ("no rds stop", "        if not rds_stops:\n", "        if False:\n"),
    ("rds stop inside day", "or m < SERVICE[1] for m in rds_stops):", "for m in rds_stops):"),
    ("weekend start", '        if any(action == "start" and d >= 5 for d, m, a, t, action in ev):\n', "        if False:\n"),
    ("desired owner", '        if not config["ignore_desired"]:\n', "        if False:\n"),
    ("apply order", '        if not config["new_after_legacy"]:\n', "        if False:\n"),
    ("rules disabled", '        if any(state != "ENABLED" for state in config["rules"].values()):\n', "        if False:\n"),
    ("interlock production", '        if legacy != interlock["production"]:\n', "        if False:\n"),
    ("interlock rehearsal", '        if legacy != interlock["rehearsal"]:\n', "        if False:\n"),
    ("rules before cutover", '        if any(state == "ENABLED" for state in config["rules"].values()):\n', "        if False:\n"),
    ("backstop before cutover", '        if config["backstop"]:\n            add("WARN"', '        if False:\n            add("WARN"'),
    ("stop during legacy day", '            if action == "stop" and d < 5 and LEGACY_DAY[0] <= m < LEGACY_DAY[1]:\n', "            if False:\n"),
    ("desired unowned", '        if config["ignore_desired"]:\n', "        if False:\n"),
    ("cron day names", '            part = re.sub("[A-Z]{3}", lambda m: str(names.index(m[0]) + low), part)\n', '            part = re.sub("[A-Z]{3}", lambda m: str(low), part)\n'),
    ("cron step", "            step = int(step)\n", "            step = 1\n"),
    ("legacy state: literal wins", '"state": fixed[1] if fixed else (state[1] if state else None)}', '"state": state[1] if state else (fixed[1] if fixed else None)}'),
    ("legacy state: unreadable fails", "    if bool(fixed) == bool(per_entry):\n", "    if False:\n"),
    ("order: one resource is enough", "    depends = all(", "    depends = any("),
    ("night hours", "NIGHT_HOURS = set(range(0, 7)) | {22, 23}", "NIGHT_HOURS = set(range(0, 6)) | {22, 23}"),
]


def mutation():
    # Only the checks are mutated, never the mutant list itself, which repeats their text.
    checks, marker, rest = Path(__file__).read_text().partition("\n# Each mutant weakens one check above")
    def run(old, new):
        with tempfile.TemporaryDirectory(prefix="runtime-schedule-mutant-") as temporary:
            # The copy reads the same real source and replay tests as this file.
            mutant = Path(temporary) / "runtime-schedule.test.py"
            mutated = checks.replace(old, new).replace("HERE = Path(__file__).resolve().parent\n", "HERE = Path(" + repr(str(HERE)) + ")\n", 1)
            mutant.write_text(mutated + marker + rest)
            return subprocess.run([sys.executable, "-I", "-B", str(mutant)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120).returncode
    # An unmutated copy must pass the same way, or every "kill" below would mean nothing.
    if run("", "") != 0:
        raise AssertionError("the unmutated copy fails")
    killed, survived = 0, []
    for name, old, new in MUTANTS:
        if checks.count(old) != 1:
            raise AssertionError("mutant does not match once: " + name)
        if run(old, new):
            killed += 1
        else:
            survived.append(name)
    print("Schedule simulation mutation: %d/%d killed" % (killed, len(MUTANTS)))
    if survived:
        print("SURVIVED: " + ", ".join(survived))
    return 1 if survived else 0


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__]))
    if not result.wasSuccessful():
        sys.exit(1)
    if sys.argv[1:] == ["--mutation"]:
        sys.exit(mutation())
    if sys.argv[1:]:
        raise SystemExit("usage: runtime-schedule.test.py [--mutation]")
