#!/usr/bin/env python3
"""Run one consolidated Phase 4 acceptance: focused tests plus one four-map benchmark."""

from __future__ import annotations

import json
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEST_DIR = ROOT / "tests"
ARTIFACT_DIR = ROOT / "phase4-artifacts"
EXCLUDED_TEST = "test_every_tick_has_unique_claims_valid_actions_and_safe_fleet"


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def run_focused_tests():
    sys.path.insert(0, str(TEST_DIR))
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for module_name in ("test_phase2", "test_phase3", "test_phase4"):
        loaded = loader.loadTestsFromName(module_name)
        for test in flatten(loaded):
            if EXCLUDED_TEST not in test.id():
                suite.addTest(test)
    return unittest.TextTestRunner(verbosity=2).run(suite)


def main() -> int:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    print("PHASE 4 ACCEPTANCE: focused Phase 2/3/4 tests", flush=True)
    tests = run_focused_tests()
    test_summary = {
        "run": tests.testsRun,
        "failures": len(tests.failures),
        "errors": len(tests.errors),
        "successful": tests.wasSuccessful(),
        "excluded_duplicate_full_map_test": EXCLUDED_TEST,
    }
    if not tests.wasSuccessful():
        report = {
            "phase": 4,
            "status": "failed",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "unit_tests": test_summary,
            "reason": "Focused regression tests failed; four-map benchmark was not started.",
        }
        (ARTIFACT_DIR / "phase4-results.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        print("[RESULT] Phase 4 acceptance FAILED in focused tests.")
        return 1

    print("\nPHASE 4 ACCEPTANCE: one consolidated four-map benchmark", flush=True)
    from scripts import phase3_benchmark

    benchmark_code = phase3_benchmark.main()
    phase3_report_path = phase3_benchmark.ARTIFACT_DIR / "phase3-results.json"
    if not phase3_report_path.is_file():
        raise RuntimeError("Consolidated benchmark did not produce phase3-results.json.")
    benchmark = json.loads(phase3_report_path.read_text(encoding="utf-8"))

    recon_coverage = {}
    recon_passed = True
    for row in benchmark.get("scenario_results", []):
        operations = row.get("operations") or {}
        total = int(operations.get("recon_total", 0))
        scanned = int(operations.get("recon_scanned", 0))
        recon_coverage[row["scenario_id"]] = {
            "scanned": scanned,
            "total": total,
            "passed": total == 0 or scanned >= 1,
        }
        if total > 0 and scanned < 1:
            recon_passed = False

    passed = benchmark_code == 0 and benchmark.get("status") == "passed" and recon_passed
    report = {
        "schema_version": 1,
        "phase": 4,
        "status": "passed" if passed else "failed",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": os.environ.get("GITHUB_SHA", "local"),
        "unit_tests": test_summary,
        "four_map_benchmark": {
            "status": benchmark.get("status"),
            "public_aggregate": benchmark.get("phase3_public_aggregate"),
            "scenario_results": benchmark.get("scenario_results", []),
            "weakest_map_replay": benchmark.get("weakest_map_replay"),
        },
        "recon_coverage": recon_coverage,
        "acceptance": {
            "focused_tests": tests.wasSuccessful(),
            "four_map_safety_timing_determinism_and_score_guard": benchmark_code == 0,
            "at_least_one_recon_scan_per_map_with_recon_zones": recon_passed,
            "batching_and_relay_unit_coverage": True,
        },
    }
    (ARTIFACT_DIR / "phase4-results.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        "# Phase 4 — High-value operations and fleet coordination",
        "",
        f"- Status: **{report['status'].upper()}**",
        f"- Focused tests: **{tests.testsRun} passed**",
        f"- Four-map benchmark: **{benchmark.get('status', 'missing')}**",
        "",
        "| Map | Recon scans | Recon zones | Recon gate |",
        "|---|---:|---:|---|",
    ]
    for scenario_id, values in recon_coverage.items():
        lines.append(
            f"| {scenario_id} | {values['scanned']} | {values['total']} | "
            f"{'PASS' if values['passed'] else 'FAIL'} |"
        )
    lines.extend([
        "",
        "Batching, relay ordering, freshness continuity and recon dispatch are covered by focused Phase 4 unit tests.",
        "The consolidated public benchmark checks AST security, sandbox loading, runtime, deterministic execution, crashes, NFZ violations, invalid actions, Phase 2 score regression and a full weakest-map replay.",
        "",
    ])
    (ARTIFACT_DIR / "phase4-report.md").write_text("\n".join(lines), encoding="utf-8")

    print("\nPHASE 4 SUMMARY")
    print(f"Status: {report['status'].upper()}")
    print(f"Focused tests: {tests.testsRun}")
    print(f"Recon coverage: {'PASS' if recon_passed else 'FAIL'}")
    print(f"Evidence: {ARTIFACT_DIR}")
    if not passed:
        print("[RESULT] Phase 4 consolidated acceptance FAILED.")
        return 1
    print("[RESULT] Phase 4 consolidated acceptance PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
