#!/usr/bin/env python3
"""Offline tests of the plan gate mutant runner in cold-standby-plan-test.py, on a synthetic gate and suite.

A mutant is killed only by an assertion failure of the suite. The recorded killer of a mutant is only an
order: it runs alone first, in a fork, and anything but an assertion failure there (a pass, an error, a
crash, an exit) leaves the verdict to the whole suite, run in a process that ran no mutant code. A recorded
killer that is no test of the suite, or that fails alone on the unmodified gate, is not used at all.
"""
import functools
import importlib.util
import io
import contextlib
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("plan_gate_mutation_runner", HERE / "cold-standby-plan-test.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)


def offline_audit(event, arguments):
    # Forks only: no other process, no network.
    if event in ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("the mutant runner tests start no process and open no connection: " + event)


sys.addaudithook(offline_audit)

# The synthetic gate and its mutants: module sources the runner compiles as the gate (R.G).
GATE = "VALUE = 1\nFLAG = True\n"
VALUE_CHANGED = "VALUE = 2\nFLAG = True\n"
FLAG_CHANGED = "VALUE = 1\nFLAG = False\n"
VALUE_MISSING = "FLAG = False\n"
NAMES_MISSING = ""
CRASHES = "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n"
EXITS_KILLED = "raise SystemExit(%d)\n" % R.RUN_KILLED
# Counts how often a mutant was compiled in this process.
COUNTED = "import builtins\nbuiltins.mutant_compiles = getattr(builtins, 'mutant_compiles', 0) + 1\n" + GATE


class Synthetic(unittest.TestCase):
    """The synthetic suite, in this order."""
    seen = []

    def test_value(self):
        self.assertEqual(R.G.VALUE, 1)

    def test_flag(self):
        self.assertTrue(R.G.FLAG)

    def test_sets(self):
        Synthetic.seen.append(1)

    def test_needs_sets(self):
        # Passes after test_sets in the suite order; fails alone.
        self.assertTrue(Synthetic.seen)

    def test_one_compile_in_this_process(self):
        import builtins
        self.assertEqual(getattr(builtins, "mutant_compiles", 1), 1)


VALUE = "Synthetic.test_value"
FLAG = "Synthetic.test_flag"
NEEDS_SETS = "Synthetic.test_needs_sets"


def synthetic_suite():
    return unittest.TestSuite(Synthetic(name) for name in
                              ("test_value", "test_flag", "test_sets", "test_needs_sets", "test_one_compile_in_this_process"))


R.suite = synthetic_suite


def run(*jobs):
    """Each job in its own fork through the runner, the way the mutants run."""
    return R.isolated_runs(list(jobs), 4)


def quietly(call, *arguments, **keywords):
    with contextlib.redirect_stdout(io.StringIO()):
        return call(*arguments, **keywords)


class KillerFirstTests(unittest.TestCase):
    def test_a_killer_that_fails_alone_kills(self):
        self.assertEqual(run(functools.partial(R.killer_first_run, VALUE_CHANGED, VALUE),
                             functools.partial(R.mutant_run, VALUE_CHANGED)), [R.RUN_KILLED_ALONE, R.RUN_KILLED])

    def test_the_unmodified_gate_is_never_killed(self):
        self.assertEqual(run(functools.partial(R.killer_first_run, GATE, VALUE),
                             functools.partial(R.killer_first_run, GATE, FLAG)), [R.RUN_PASSED, R.RUN_PASSED])

    def test_a_wrong_killer_leaves_the_verdict_to_the_whole_suite(self):
        # The recorded killer passes on this mutant; the whole suite kills it, not the killer.
        self.assertEqual(run(functools.partial(R.killer_first_run, FLAG_CHANGED, VALUE)), [R.RUN_KILLED])

    def test_an_error_alone_is_no_kill(self):
        statuses = run(functools.partial(R.mutant_run, VALUE_MISSING, only=VALUE),
                       functools.partial(R.killer_first_run, VALUE_MISSING, VALUE),
                       functools.partial(R.killer_first_run, NAMES_MISSING, VALUE))
        # Alone the killer errors; the whole suite then decides: a later assertion failure kills, errors only do not.
        self.assertEqual(statuses, [R.RUN_ERRORED, R.RUN_KILLED, R.RUN_ERRORED])

    def test_a_crash_or_an_exit_is_no_kill(self):
        crashed, exited = run(functools.partial(R.killer_first_run, CRASHES, VALUE),
                              functools.partial(R.killer_first_run, EXITS_KILLED, VALUE))
        self.assertEqual(crashed, -signal.SIGKILL)
        self.assertEqual(exited, os.EX_SOFTWARE)
        self.assertNotIn(crashed, R.KILLED_STATUSES)
        self.assertNotIn(exited, R.KILLED_STATUSES)

    def test_the_whole_suite_runs_in_a_process_that_ran_no_mutant_code(self):
        # The killer passes alone; had it run in the process of the whole suite, that process would have
        # compiled the mutant twice and test_one_compile_in_this_process would kill it.
        self.assertEqual(run(functools.partial(R.killer_first_run, COUNTED, FLAG)), [R.RUN_PASSED])


class RecordedKillerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="plan-gate-killers-MOCK-")
        self.original = R.KILLERS
        R.KILLERS = Path(self.directory.name) / "killers.json"

    def tearDown(self):
        R.KILLERS = self.original
        self.directory.cleanup()

    def record(self, killers, form=R.KILLERS_FORMAT):
        R.KILLERS.write_text(json.dumps({"format": form, "killers": killers}))

    def test_a_missing_or_order_dependent_killer_is_not_used(self):
        usable = quietly(R.usable_killers, {VALUE, NEEDS_SETS, "Missing.test_gone"}, GATE, 2)
        self.assertEqual(usable, {VALUE})

    def test_mutant_keys_do_not_depend_on_position(self):
        runs = [("M1", "guard", "PG1 a", ""), ("M2", "scope", "S b", ""), ("M3", "guard", "PG1 a", "")]
        self.assertEqual(R.mutant_keys(runs), ["guard 0 PG1 a", "scope 0 S b", "guard 1 PG1 a"])
        # A mutant of another code added in front changes no key.
        self.assertEqual(R.mutant_keys([("M0", "guard", "PG9 c", "")] + runs)[1:], R.mutant_keys(runs))

    def test_the_record_must_be_well_formed(self):
        self.assertEqual(quietly(R.recorded_killers), {})
        for text in ("[]", json.dumps({"format": 2, "killers": {}}), json.dumps({"format": 1, "killers": {"k": 1}}),
                     json.dumps({"format": 1})):
            with self.subTest(text=text):
                R.KILLERS.write_text(text)
                with self.assertRaises(AssertionError):
                    R.recorded_killers()

    def test_each_mutant_uses_only_its_own_usable_killer(self):
        runs = [("M1", "guard", "value", VALUE_CHANGED), ("M2", "guard", "flag", FLAG_CHANGED),
                ("M3", "guard", "missing", VALUE_MISSING), ("M4", "guard", "unrecorded", VALUE_CHANGED)]
        keys = R.mutant_keys(runs)
        # M2's killer is order dependent and M3's is no test: both run the whole suite; M4 has no record.
        self.record({keys[0]: VALUE, keys[1]: NEEDS_SETS, keys[2]: "Missing.test_gone"})
        with tempfile.TemporaryDirectory(prefix="plan-gate-killers-MOCK-") as found:
            statuses, control = quietly(R.run_isolated, runs, keys, GATE, record=found)
            recorded = {index: Path(found, str(index)).read_text() for index in range(len(runs))}
        self.assertEqual(statuses, [R.RUN_KILLED_ALONE, R.RUN_KILLED, R.RUN_KILLED, R.RUN_KILLED])
        self.assertEqual(control, R.RUN_PASSED)
        self.assertEqual(recorded, {0: VALUE, 1: FLAG, 2: FLAG, 3: VALUE})

    def test_the_control_runs_the_whole_suite(self):
        # A gate the suite fails: its control is no pass, whatever was recorded.
        self.record({})
        _, control = quietly(R.run_isolated, [], [], FLAG_CHANGED)
        self.assertEqual(control, R.RUN_KILLED)


if __name__ == "__main__":
    tests = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(case) for case in (KillerFirstTests, RecordedKillerTests))
    result = unittest.TextTestRunner(verbosity=2).run(tests)
    sys.exit(0 if result.wasSuccessful() else 1)
