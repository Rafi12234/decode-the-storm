"""Check the Phase 4 consolidated acceptance harness without invoking run.py.

Mocks focused unit test execution and phase3_benchmark.main() inside a tempdir
so every Phase 4 acceptance gate, recon check, report schema and failure path is
verified quickly and deterministically.
"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import phase3_benchmark, phase4_benchmark


def fake_test_result(*, run=50, failures=0, errors=0):
    return SimpleNamespace(
        testsRun=run,
        failures=[("t", "fail")] * failures,
        errors=[("t", "err")] * errors,
        wasSuccessful=lambda: failures == 0 and errors == 0,
    )


def fake_phase3_report(*, status="passed", recon_overrides=None, scenario_results=None):
    recon = {
        "pub_01_valley_ops": (0, 0),
        "pub_02_gale_corridor": (1, 1),
        "pub_03_cold_chain_surge": (1, 1),
        "pub_04_frontier_relay": (1, 1),
    }
    if recon_overrides:
        recon.update(recon_overrides)

    if scenario_results is None:
        scenario_results = [
            {
                "scenario_id": sid,
                "status": "passed",
                "score": {"total": 540.0},
                "operations": {
                    "delivered": 80,
                    "total_orders": 145,
                    "recon_scanned": scanned,
                    "recon_total": total,
                    "crashes": 0,
                    "nfz_violations": 0,
                    "invalid_actions": 0,
                },
            }
            for sid, (scanned, total) in recon.items()
        ]
    return {
        "schema_version": 1,
        "phase": 3,
        "status": status,
        "phase3_public_aggregate": {
            "complete": True,
            "final_score": 534.744,
            "delta_vs_phase2": 31.6085,
            "score_guard": True,
        },
        "scenario_results": scenario_results,
        "weakest_map_replay": {
            "valid": True,
            "scenario_id": "pub_04_frontier_relay",
            "frame_count": 240,
        },
    }


class Phase4BenchmarkTests(unittest.TestCase):
    def run_harness(
        self,
        *,
        test_result=None,
        p3_report=None,
        p3_exit=0,
        write_p3_json=True,
    ):
        if test_result is None:
            test_result = fake_test_result()
        if p3_report is None:
            p3_report = fake_phase3_report()

        called = {"phase3": 0}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p3_dir = root / "p3"
            p4_dir = root / "p4"
            p3_dir.mkdir()

            def fake_p3_main():
                called["phase3"] += 1
                if write_p3_json:
                    (p3_dir / "phase3-results.json").write_text(
                        json.dumps(p3_report), encoding="utf-8"
                    )
                return p3_exit

            with (
                patch.object(phase4_benchmark, "ARTIFACT_DIR", p4_dir),
                patch.object(phase4_benchmark, "run_focused_tests", return_value=test_result),
                patch.object(phase3_benchmark, "ARTIFACT_DIR", p3_dir),
                patch.object(phase3_benchmark, "main", side_effect=fake_p3_main),
                redirect_stdout(io.StringIO()),
            ):
                code = phase4_benchmark.main()

            report_path = p4_dir / "phase4-results.json"
            report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else None
            md_path = p4_dir / "phase4-report.md"
            markdown = md_path.read_text(encoding="utf-8") if md_path.is_file() else None

        return code, report, markdown, called["phase3"]

    def test_flatten_handles_nested_suites(self):
        class Dummy(unittest.TestCase):
            def test_a(self):
                pass

            def test_b(self):
                pass

        nested = unittest.TestSuite([
            unittest.TestSuite([Dummy("test_a")]),
            Dummy("test_b"),
        ])
        ids = [t.id() for t in phase4_benchmark.flatten(nested)]
        self.assertEqual(len(ids), 2)
        self.assertTrue(ids[0].endswith(".test_a"))
        self.assertTrue(ids[1].endswith(".test_b"))

    def test_run_focused_tests_excludes_duplicate_full_map_test(self):
        seen_ids = []

        class FakeRunner:
            def __init__(self, verbosity=2):
                pass

            def run(self, suite):
                seen_ids.extend(t.id() for t in phase4_benchmark.flatten(suite))
                return fake_test_result(run=len(seen_ids))

        with patch.object(unittest, "TextTestRunner", FakeRunner):
            result = phase4_benchmark.run_focused_tests()

        self.assertGreater(result.testsRun, 30)
        self.assertFalse(any(phase4_benchmark.EXCLUDED_TEST in tid for tid in seen_ids))
        for prefix in ("test_phase2.", "test_phase3.", "test_phase4."):
            self.assertTrue(any(tid.startswith(prefix) for tid in seen_ids), prefix)

    def test_focused_test_failure_stops_before_benchmark_and_writes_report(self):
        code, report, markdown, p3_calls = self.run_harness(
            test_result=fake_test_result(run=50, failures=1)
        )
        self.assertEqual(code, 1)
        self.assertEqual(p3_calls, 0)
        self.assertEqual(report["status"], "failed")
        self.assertFalse(report["unit_tests"]["successful"])
        self.assertEqual(report["unit_tests"]["failures"], 1)
        self.assertIsNone(markdown)

    def test_passing_run_writes_complete_json_and_markdown_evidence(self):
        code, report, markdown, p3_calls = self.run_harness()
        self.assertEqual(code, 0)
        self.assertEqual(p3_calls, 1)
        self.assertEqual(report["phase"], 4)
        self.assertEqual(report["status"], "passed")
        self.assertTrue(all(report["acceptance"].values()))
        self.assertTrue(report["recon_coverage"]["pub_01_valley_ops"]["passed"])
        self.assertEqual(report["recon_coverage"]["pub_01_valley_ops"]["total"], 0)
        for sid in ("pub_02_gale_corridor", "pub_03_cold_chain_surge", "pub_04_frontier_relay"):
            self.assertTrue(report["recon_coverage"][sid]["passed"], sid)
        self.assertIsNotNone(markdown)
        self.assertIn("Status: **PASSED**", markdown)
        self.assertIn("pub_04_frontier_relay", markdown)

    def test_zero_recon_on_any_map_with_recon_zones_fails_acceptance(self):
        for sid in ("pub_02_gale_corridor", "pub_03_cold_chain_surge", "pub_04_frontier_relay"):
            with self.subTest(scenario_id=sid):
                code, report, markdown, _ = self.run_harness(
                    p3_report=fake_phase3_report(recon_overrides={sid: (0, 1)}),
                    p3_exit=0,
                )
                self.assertEqual(code, 1)
                self.assertEqual(report["status"], "failed")
                self.assertFalse(report["recon_coverage"][sid]["passed"])
                self.assertFalse(
                    report["acceptance"]["at_least_one_recon_scan_per_map_with_recon_zones"]
                )
                self.assertIn("Status: **FAILED**", markdown)

    def test_phase3_failure_blocks_phase4_even_when_recon_passes(self):
        for p3_exit, p3_status in ((1, "passed"), (0, "failed"), (1, "failed")):
            with self.subTest(p3_exit=p3_exit, p3_status=p3_status):
                code, report, _, _ = self.run_harness(
                    p3_report=fake_phase3_report(status=p3_status),
                    p3_exit=p3_exit,
                )
                self.assertEqual(code, 1)
                self.assertEqual(report["status"], "failed")
                self.assertTrue(
                    report["acceptance"]["at_least_one_recon_scan_per_map_with_recon_zones"]
                )

    def test_missing_phase3_results_file_raises_runtime_error(self):
        with self.assertRaises(RuntimeError):
            self.run_harness(write_p3_json=False)

    def test_empty_scenario_results_or_missing_operations_cannot_pass_recon_gate(self):
        duplicate_rows = fake_phase3_report()["scenario_results"]
        duplicate_rows = duplicate_rows[:-1] + [duplicate_rows[0]]
        for label, rows in (
            ("empty_scenarios", []),
            ("null_operations", [{"scenario_id": "pub_02_gale_corridor", "status": "passed", "operations": None}]),
            ("duplicate_scenarios", duplicate_rows),
        ):
            with self.subTest(case=label):
                code, report, _, _ = self.run_harness(
                    p3_report=fake_phase3_report(scenario_results=rows),
                    p3_exit=0,
                )
                self.assertEqual(code, 1, f"{label} should not pass Phase 4 acceptance")
                self.assertEqual(report["status"], "failed")
                self.assertFalse(
                    report["acceptance"]["at_least_one_recon_scan_per_map_with_recon_zones"]
                )

    def test_stale_phase3_results_cannot_replace_missing_benchmark_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p3_dir = root / "p3"
            p4_dir = root / "p4"
            p3_dir.mkdir()
            (p3_dir / "phase3-results.json").write_text(
                json.dumps(fake_phase3_report()), encoding="utf-8"
            )
            with (
                patch.object(phase4_benchmark, "ARTIFACT_DIR", p4_dir),
                patch.object(phase4_benchmark, "run_focused_tests", return_value=fake_test_result()),
                patch.object(phase3_benchmark, "ARTIFACT_DIR", p3_dir),
                patch.object(phase3_benchmark, "main", return_value=0),
                redirect_stdout(io.StringIO()),
                self.assertRaises(RuntimeError),
            ):
                phase4_benchmark.main()


if __name__ == "__main__":
    unittest.main()
