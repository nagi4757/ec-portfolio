#!/usr/bin/env python3
"""Offline tests of the plan gate mutation shard reports and their aggregation."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("plan_gate_shards", HERE / "cold-standby-plan-gate.shards.py")
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

SHARDS = 3
MANIFEST = [{"id": "G%03d" % index, "kind": "guard", "code": "guard %d" % index, "revision": index % 4 == 0, "sha256": "%064x" % index}
            for index in range(7)] + [{"id": "S%03d" % index, "kind": "scope", "code": "scope %d" % index, "revision": False, "sha256": "%064x" % (100 + index)}
                                      for index in range(4)]


def shard_results(shard, status=S.KILLED):
    return {entry["id"]: status for position, entry in enumerate(MANIFEST) if S.in_shard(position, shard, SHARDS)}


class AggregationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="plan-gate-shards-MOCK-")
        self.root = Path(self.directory.name)
        for shard in range(1, SHARDS + 1):
            self.write(shard)

    def tearDown(self):
        self.directory.cleanup()

    def write(self, shard, results=None, manifest=None, control=S.CONTROL_PASSED, shards=SHARDS, name=None):
        path = self.root / (name or "plan-gate-mutation-%d.json" % shard)
        S.write_report(path, shard, shards, MANIFEST if manifest is None else manifest, control,
                       shard_results(shard) if results is None else results)
        return path

    def edit(self, shard, change):
        path = self.root / ("plan-gate-mutation-%d.json" % shard)
        report = json.loads(path.read_text())
        change(report)
        path.write_text(json.dumps(report))

    def reject(self, text):
        with self.assertRaises(S.ShardError) as caught:
            S.aggregate(self.root, SHARDS)
        self.assertIn(text, str(caught.exception))

    def test_complete_killed_run_passes_with_the_summary_of_a_full_run(self):
        lines = S.aggregate(self.root, SHARDS)
        self.assertEqual(lines[:3], ["Plan gate mutation: 7/7 killed", "First-refresh scope mutation: 4/4 killed",
                                     "Original guards: 5/5; R1 guards: 2/2"])
        self.assertIn("every one of the 11 mutants reported once", lines[3])

    def test_round_robin_covers_every_position_exactly_once(self):
        for total in range(0, 40):
            for shards in range(1, 9):
                owners = [[shard for shard in range(1, shards + 1) if S.in_shard(position, shard, shards)] for position in range(total)]
                self.assertTrue(all(len(owner) == 1 for owner in owners))

    def test_a_missing_or_extra_report_fails(self):
        (self.root / "plan-gate-mutation-2.json").unlink()
        self.reject("expected 3 shard reports, found 2")
        self.write(2)
        self.write(2, name="copy.json")
        self.reject("expected 3 shard reports, found 4")

    def test_a_report_for_another_shard_count_fails(self):
        self.write(3, shards=4)
        self.reject("not of 3")

    def test_the_same_shard_twice_fails(self):
        (self.root / "plan-gate-mutation-3.json").unlink()
        self.write(2, name="again.json")
        self.reject("shard 2 reported twice")

    def test_another_gate_or_suite_fails(self):
        self.edit(1, lambda report: report.update(gate_sha256="0" * 64))
        self.reject("ran another gate or suite")

    def test_a_manifest_that_does_not_match_its_digest_fails(self):
        self.edit(2, lambda report: report["manifest"][0].update(code="changed"))
        self.reject("does not match its digest")

    def test_shards_listing_other_mutants_fail(self):
        self.write(3, manifest=MANIFEST[:-1])
        self.reject("lists other mutants")

    def test_a_failed_control_fails(self):
        self.write(1, control="failed (11)")
        self.reject("control did not pass")

    def test_a_mutant_missing_from_its_shard_fails(self):
        results = shard_results(1)
        results.pop(sorted(results)[0])
        self.write(1, results=results)
        self.reject("shard 1 ran")

    def test_a_mutant_of_another_shard_fails(self):
        results = shard_results(1)
        results.update(shard_results(2))
        self.write(1, results=results)
        self.reject("foreign")

    def test_an_unknown_mutant_fails(self):
        results = shard_results(1)
        results["G999"] = S.KILLED
        self.write(1, results=results)
        self.reject("unknown ['G999']")

    def test_a_repeated_id_in_the_mutant_list_fails(self):
        manifest = MANIFEST + [MANIFEST[0]]
        for shard in range(1, SHARDS + 1):
            self.write(shard, manifest=manifest, results={entry["id"]: S.KILLED for position, entry in enumerate(manifest)
                                                          if S.in_shard(position, shard, SHARDS)})
        self.reject("repeats an id")

    def test_any_mutant_not_killed_fails(self):
        for status in (S.SURVIVED, S.ERRORED, S.UNFINISHED, "cancelled", None):
            with self.subTest(status=status):
                results = shard_results(2)
                results[sorted(results)[0]] = status
                self.write(2, results=results)
                self.reject("NOT KILLED: ")
                self.write(2)

    def test_a_malformed_report_fails(self):
        (self.root / "plan-gate-mutation-1.json").write_text("{")
        self.reject("unreadable report")
        self.write(1)
        self.edit(1, lambda report: report.update(extra=True))
        self.reject("unexpected report shape")

    def test_the_command_line_reports_pass_and_fail(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(S.main(["shards", str(self.root), str(SHARDS)]), 0)
        self.assertIn("PASS: plan gate mutation shards", output.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(S.main(["shards", str(self.root), "4"]), 1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(S.main(["shards", str(self.root)]), 2)
            self.assertEqual(S.main(["shards", str(self.root), "0"]), 2)

    def test_shard_arguments(self):
        self.assertEqual(S.parse_shard("3/8"), (3, 8))
        for value in ("0/8", "9/8", "8", "1/8/2", "a/8", "01/8", "-1/8", " 1/8", "1/0"):
            with self.subTest(value=value), self.assertRaises(S.ShardError):
                S.parse_shard(value)


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromTestCase(AggregationTests))
    sys.exit(0 if result.wasSuccessful() else 1)
