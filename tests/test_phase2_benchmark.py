"""Exercise the official Phase 2 runner once, then inject faults into its evidence."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from scripts import phase2_benchmark as bench


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class Phase2BenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(bench, "ARTIFACT_DIR", root), redirect_stdout(io.StringIO()) as log:
                code = bench.main()
            if code:
                raise AssertionError(log.getvalue())
            cls.report = read_json(root / "phase2-results.json")
            cls.replay = read_json(root / "weakest-map-replay.json")
            cls.output = (root / "phase2-preflight.log").read_text(encoding="utf-8")
        cls.baseline = read_json(bench.BASELINE_PATH)

    def test_all_maps_pass_checks_and_compare_against_correct_baseline(self):
        report = self.report
        self.assertEqual(report["status"], "passed")
        for key in ("ast_security", "sandbox_load", "four_public_maps"):
            self.assertTrue(report["global_checks"][key])
        rows = report["scenario_results"]
        first = {r["scenario_id"]: r["score"] for r in self.baseline["scenario_results"]}
        self.assertEqual(len(first), 4)
        self.assertCountEqual([r["scenario_id"] for r in rows], list(first))
        for row in rows:
            self.assertTrue(all(row["checks"].values()), row["scenario_id"])
            self.assertEqual(row["failures"], [])
            old = first[row["scenario_id"]]
            self.assertEqual(row["phase1_baseline_score"], old)
            self.assertAlmostEqual(row["score_delta_vs_phase1"], row["score"]["total"] - old)

    def test_aggregate_and_delta_are_calculated_from_scores(self):
        totals = [row["score"]["total"] for row in self.report["scenario_results"]]
        aggregate = self.report["phase2_public_aggregate"]
        value = .7 * sum(totals) / 4 + .3 * min(totals)
        self.assertTrue(aggregate["complete"])
        self.assertAlmostEqual(aggregate["final_score"], value, places=4)
        self.assertAlmostEqual(aggregate["delta_vs_phase1"],
                               value - self.baseline["public_aggregate"]["final_score"], places=4)

    def test_real_export_matches_lowest_scoring_map(self):
        worst = min(self.report["scenario_results"], key=lambda row: row["score"]["total"])
        self.assertEqual(self.replay["scenario_id"], worst["scenario_id"])
        self.assertEqual(self.replay["final_score"]["total_score"], worst["score"]["total"])
        self.assertEqual([frame["tick"] for frame in self.replay["frames"]], list(range(240)))

    def test_safety_penalties_fail_independently(self):
        for key in ("crashes", "nfz", "invalid"):
            with self.subTest(counter=key):
                log = self.output.replace(key + "=0", key + "=1", 1)
                rows, _ = bench.parse_results(log)
                self.assertEqual(rows[0]["status"], "failed")
                self.assertTrue(all(row["status"] == "passed" for row in rows[1:]))

    def test_explicit_failure_overrides_pass_markers(self):
        log = self.output.replace("Fleet:", "[FAIL] Invalid fleet\n       Fleet:", 1)
        rows, _ = bench.parse_results(log)
        self.assertTrue(rows[0]["failures"])
        self.assertEqual(rows[0]["status"], "failed")

    def check_rejection(self, *, replay=None, baseline=None, log=None, code=0):
        # Keep all evidence real except for the single fault being tested.
        def command(args, log_path):
            if "--check" in args:
                return self.output if log is None else log, code
            path = Path(args[args.index("--save-replay") + 1])
            path.write_text(json.dumps(self.replay if replay is None else replay), encoding="utf-8")
            return "", 0

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / "base.json"
            base.write_text(json.dumps(self.baseline if baseline is None else baseline), encoding="utf-8")
            with patch.multiple(bench, ARTIFACT_DIR=root, BASELINE_PATH=base,
                                run_command=command), redirect_stdout(io.StringIO()):
                status = bench.main()
            report = read_json(root / "phase2-results.json")
        self.assertNotEqual(status, 0, "Benchmark accepted incomplete or contradictory evidence")
        self.assertEqual(report["status"], "failed")
        if replay is not None:
            self.assertFalse(report["weakest_map_replay"]["valid"])

    def test_preflight_exit_code_cannot_be_ignored(self):
        self.check_rejection(code=1)

    def test_missing_public_map(self):
        self.check_rejection(log=self.output.rsplit("Checking scenario:", 1)[0])

    def test_missing_security_and_timing_markers(self):
        for marker in ("[PASS] AST", "[PASS] SkyFleetController", "[PASS] Timing OK",
                       "[PASS] 100% deterministic"):
            with self.subTest(marker=marker):
                self.check_rejection(log=self.output.replace(marker, "MISSING", 1))

    def test_missing_baseline_comparison(self):
        baseline = deepcopy(self.baseline)
        baseline["scenario_results"].pop()
        self.check_rejection(baseline=baseline)

    def test_wrong_replay_map(self):
        self.check_rejection(replay=dict(self.replay, scenario_id="different_map"))

    def test_incomplete_replay(self):
        self.check_rejection(replay=dict(self.replay, frames=self.replay["frames"][:-1]))
