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

    phase3_report_path = phase3_benchmark.ARTIFACT_DIR / "phase3-results.json"
    phase3_report_path.unlink(missing_ok=True)
    benchmark_code = phase3_benchmark.main()
    if not phase3_report_path.is_file():
        raise RuntimeError("Consolidated benchmark did not produce phase3-results.json.")
    benchmark = json.loads(phase3_report_path.read_text(encoding="utf-8"))

    expected_scenarios = set(phase3_benchmark.EXPECTED)
    scenario_results = benchmark.get("scenario_results")
    recon_coverage = {}
    recon_passed = isinstance(scenario_results, list) and len(scenario_results) == len(expected_scenarios)
    if isinstance(scenario_results, list):
        for row in scenario_results:
            if not isinstance(row, dict) or not isinstance(row.get("scenario_id"), str):
                recon_passed = False
                continue
            sid = row["scenario_id"]
            if sid in recon_coverage:
                recon_passed = False
            operations = row.get("operations")
            total = operations.get("recon_total") if isinstance(operations, dict) else None
            scanned = operations.get("recon_scanned") if isinstance(operations, dict) else None
            valid_counts = (
                type(total) is int and type(scanned) is int and total >= 0 and scanned >= 0
            )
            if not valid_counts:
                recon_coverage[sid] = {"scanned": None, "total": None, "passed": False}
                recon_passed = False
                continue
            row_passed = total == 0 or scanned >= 1
            recon_coverage[sid] = {
                "scanned": scanned,
                "total": total,
                "passed": row_passed,
            }
            if not row_passed:
                recon_passed = False
    if set(recon_coverage) != expected_scenarios:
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
        scanned_label = values["scanned"] if values["scanned"] is not None else "—"
        total_label = values["total"] if values["total"] is not None else "—"
        lines.append(
            f"| {scenario_id} | {scanned_label} | {total_label} | "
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
