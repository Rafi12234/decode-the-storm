#!/usr/bin/env python3
"""One final Phase 1-5 acceptance run; no duplicate per-phase CI jobs."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TEST_DIR = ROOT / "tests"
ARTIFACT_DIR = ROOT / "phase5-artifacts"
BASELINE_PATH = ROOT / "benchmarks" / "phase4-baseline.json"
PHASE1_BASELINE_PATH = ROOT / "benchmarks" / "phase1-baseline.json"
PHASE2_RESULTS_PATH = ROOT / "benchmarks" / "phase2-results.json"
EXCLUDED_DUPLICATE = "test_every_tick_has_unique_claims_valid_actions_and_safe_fleet"
EXPECTED_SCENARIOS = {
    "pub_01_valley_ops",
    "pub_02_gale_corridor",
    "pub_03_cold_chain_surge",
    "pub_04_frontier_relay",
}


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
    for module_name in (
        "test_phase2",
        "test_phase3",
        "test_phase3_audit",
        "test_phase3_benchmark",
        "test_phase3_dense",
        "test_phase3_simulation",
        "test_phase3_supplemental",
        "test_phase3_wind",
        "test_phase4",
        "test_phase5",
        "test_generalization",
    ):
        loaded = loader.loadTestsFromName(module_name)
        for test in flatten(loaded):
            if EXCLUDED_DUPLICATE not in test.id():
                suite.addTest(test)
    return unittest.TextTestRunner(verbosity=2).run(suite)


def write_failure(test_summary, reason):
    report = {
        "schema_version": 1,
        "phase": 5,
        "status": "failed",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": os.environ.get("GITHUB_SHA", "local"),
        "controller_sha256": hashlib.sha256((ROOT / "bot.py").read_bytes()).hexdigest(),
        "unit_tests": test_summary,
        "reason": reason,
    }
    (ARTIFACT_DIR / "phase5-results.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main() -> int:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    controller_sha256 = hashlib.sha256((ROOT / "bot.py").read_bytes()).hexdigest()
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    phase1_baseline = json.loads(PHASE1_BASELINE_PATH.read_text(encoding="utf-8"))
    phase2_reference = json.loads(PHASE2_RESULTS_PATH.read_text(encoding="utf-8"))

    phase1_aggregate = float(phase1_baseline["public_aggregate"]["final_score"])
    phase2_phase1_aggregate = float(
        phase2_reference["phase1_comparison"]["baseline_aggregate"]
    )
    phase2_scores = {
        row["scenario_id"]: float(row["score"])
        for row in phase2_reference["scenario_results"]
    }
    phase2_average = float(phase2_reference["phase1_comparison"]["phase2_average"])
    phase2_minimum = float(phase2_reference["phase1_comparison"]["phase2_minimum"])
    phase2_aggregate = float(phase2_reference["phase1_comparison"]["phase2_aggregate"])
    phase2_calculated_average = (
        sum(phase2_scores.values()) / len(phase2_scores)
        if phase2_scores else 0.0
    )
    phase2_calculated_minimum = min(phase2_scores.values()) if phase2_scores else 0.0
    phase4_scores = {
        scenario_id: float(score)
        for scenario_id, score in baseline["scenario_scores"].items()
    }
    phase4_calculated_average = (
        sum(phase4_scores.values()) / len(phase4_scores)
        if phase4_scores else 0.0
    )
    phase4_calculated_minimum = min(phase4_scores.values()) if phase4_scores else 0.0
    phase4_calculated_aggregate = (
        0.70 * phase4_calculated_average + 0.30 * phase4_calculated_minimum
    )
    phase4_reference_passed = (
        baseline.get("phase") == 4
        and baseline.get("status") == "passed"
        and len(str(baseline.get("source", {}).get("controller_commit", ""))) == 40
        and set(phase4_scores) == EXPECTED_SCENARIOS
        and abs(phase4_calculated_average - float(baseline["average_score"])) <= 0.0001
        and abs(phase4_calculated_minimum - float(baseline["minimum_score"])) <= 0.0001
        and abs(phase4_calculated_aggregate - float(baseline["aggregate"])) <= 0.0001
    )
    phase1_phase2_reference_passed = (
        phase1_baseline.get("phase") == 1
        and phase2_reference.get("phase") == 2
        and phase2_reference.get("status") == "passed"
        and set(phase2_scores) == EXPECTED_SCENARIOS
        and abs(phase1_aggregate - phase2_phase1_aggregate) <= 0.0001
        and abs((0.70 * phase2_average + 0.30 * phase2_minimum) - phase2_aggregate) <= 0.0001
        and abs(phase2_calculated_average - phase2_average) <= 0.0001
        and abs(phase2_calculated_minimum - phase2_minimum) <= 0.0001
    )
    if not phase1_phase2_reference_passed or not phase4_reference_passed:
        write_failure(
            {"run": 0, "failures": 0, "errors": 0, "successful": False},
            "Frozen Phase 1, Phase 2 and Phase 4 reference integrity checks failed.",
        )
        print("[RESULT] Phase 5 acceptance FAILED: Phase 1/2 baseline integrity.")
        return 1

    print("PHASE 5 ACCEPTANCE: focused Phase 2/3/4/5 regression tests", flush=True)
    tests = run_focused_tests()
    test_summary = {
        "run": tests.testsRun,
        "failures": len(tests.failures),
        "errors": len(tests.errors),
        "successful": tests.wasSuccessful(),
        "excluded_duplicate_full_map_test": EXCLUDED_DUPLICATE,
    }
    if not tests.wasSuccessful():
        write_failure(
            test_summary,
            "Focused regression tests failed; the four-map benchmark was not started.",
        )
        print("[RESULT] Phase 5 acceptance FAILED in focused tests.")
        return 1

    # This is the only full public-map run. It retains the Phase 2 regression
    # guard and validates sandbox, security, runtime, determinism and replay.
    print("\nPHASE 5 ACCEPTANCE: one consolidated four-map benchmark", flush=True)
    from scripts import phase3_benchmark

    benchmark_code = phase3_benchmark.main()
    benchmark_path = phase3_benchmark.ARTIFACT_DIR / "phase3-results.json"
    if not benchmark_path.is_file():
        write_failure(test_summary, "Consolidated public benchmark report is missing.")
        return 1
    benchmark = json.loads(benchmark_path.read_text(encoding="utf-8"))

    rows = benchmark.get("scenario_results", [])
    score_by_map = {
        row.get("scenario_id"): (row.get("score") or {}).get("total")
        for row in rows
        if row.get("scenario_id")
    }
    complete = set(score_by_map) == EXPECTED_SCENARIOS and all(
        score_by_map.get(scenario_id) is not None for scenario_id in EXPECTED_SCENARIOS
    )
    scores = [float(score_by_map[key]) for key in sorted(EXPECTED_SCENARIOS)] if complete else []
    average = sum(scores) / len(scores) if scores else None
    minimum = min(scores) if scores else None
    aggregate = 0.70 * average + 0.30 * minimum if complete else None

    baseline_scores = baseline["scenario_scores"]
    per_map_guard = {
        scenario_id: (
            complete
            and float(score_by_map[scenario_id])
            >= float(baseline_scores[scenario_id])
            - float(baseline["guard_policy"]["per_map_maximum_regression"])
        )
        for scenario_id in sorted(EXPECTED_SCENARIOS)
    }
    aggregate_guard = (
        complete
        and aggregate is not None
        and aggregate
        >= float(baseline["aggregate"])
        - float(baseline["guard_policy"]["aggregate_maximum_regression"])
    )
    global_checks = benchmark.get("global_checks", {})
    global_checks_passed = bool(global_checks) and all(
        value is True for value in global_checks.values()
    )
    scenario_gates_passed = complete and all(
        row.get("status") == "passed" for row in rows
        if row.get("scenario_id") in EXPECTED_SCENARIOS
    )
    safety_counts_passed = complete and all(
        int((row.get("operations") or {}).get("crashes", -1)) == 0
        and int((row.get("operations") or {}).get("nfz_violations", -1)) == 0
        and int((row.get("operations") or {}).get("invalid_actions", -1)) == 0
        for row in rows if row.get("scenario_id") in EXPECTED_SCENARIOS
    )

    recon_coverage = {}
    recon_passed = True
    for row in rows:
        scenario_id = row.get("scenario_id")
        if scenario_id not in EXPECTED_SCENARIOS:
            continue
        operations = row.get("operations") or {}
        total = int(operations.get("recon_total", 0))
        scanned = int(operations.get("recon_scanned", 0))
        passed = total == 0 or scanned >= 1
        recon_coverage[scenario_id] = {
            "scanned": scanned,
            "total": total,
            "passed": passed,
        }
        if not passed:
            recon_passed = False

    replay = benchmark.get("weakest_map_replay") or {}
    replay_valid = bool(replay.get("valid"))
    phase3_passed = benchmark.get("status") == "passed" and benchmark_code == 0
    passed = (
        phase1_phase2_reference_passed
        and phase4_reference_passed
        and tests.wasSuccessful()
        and phase3_passed
        and complete
        and aggregate_guard
        and all(per_map_guard.values())
        and global_checks_passed
        and scenario_gates_passed
        and safety_counts_passed
        and recon_passed
        and replay_valid
    )

    report = {
        "schema_version": 1,
        "phase": 5,
        "status": "passed" if passed else "failed",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": os.environ.get("GITHUB_SHA", "local"),
        "controller_sha256": controller_sha256,
        "unit_tests": test_summary,
        "phase1_phase2_reference": {
            "phase1_baseline_aggregate": phase1_aggregate,
            "phase2_reference_phase1_aggregate": phase2_phase1_aggregate,
            "phase2_reference_aggregate": phase2_aggregate,
            "phase2_reference_status": phase2_reference.get("status"),
            "passed": phase1_phase2_reference_passed,
        },
        "phase4_reference_integrity": {
            "calculated_average": round(phase4_calculated_average, 4),
            "calculated_minimum": round(phase4_calculated_minimum, 4),
            "calculated_aggregate": round(phase4_calculated_aggregate, 4),
            "passed": phase4_reference_passed,
        },
        "phase4_reference": baseline,
        "public_results": {
            "complete": complete,
            "average_score": round(average, 4) if average is not None else None,
            "minimum_score": round(minimum, 4) if minimum is not None else None,
            "aggregate": round(aggregate, 4) if aggregate is not None else None,
            "aggregate_delta_vs_phase4": (
                round(aggregate - float(baseline["aggregate"]), 4)
                if aggregate is not None else None
            ),
            "score_guard": aggregate_guard,
            "per_map_score_guard": per_map_guard,
            "scenario_scores": score_by_map,
        },
        "global_checks": global_checks,
        "scenario_gates_passed": scenario_gates_passed,
        "recon_coverage": recon_coverage,
        "weakest_map_replay": replay,
        "acceptance": {
            "phase1_frozen_baseline_and_phase2_reference": phase1_phase2_reference_passed,
            "phase4_baseline_integrity": phase4_reference_passed,
            "focused_phase2_to_phase5_tests": tests.wasSuccessful(),
            "four_public_maps_complete": complete,
            "phase2_regression_guard": phase3_passed,
            "phase4_aggregate_guard": aggregate_guard,
            "phase4_per_map_guard": all(per_map_guard.values()),
            "security_sandbox_four_map_discovery": global_checks_passed,
            "timing_determinism_and_all_scenario_gates": scenario_gates_passed,
            "zero_crashes_nfz_and_invalid_actions": safety_counts_passed,
            "recon_scanned_on_maps_with_zones": recon_passed,
            "weakest_map_replay_valid": replay_valid,
        },
    }
    (ARTIFACT_DIR / "phase5-results.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        "# Phase 5 — Final optimization and acceptance",
        "",
        f"- Status: **{report['status'].upper()}**",
        f"- Commit: {report['git_commit']}",
        f"- Focused tests: **{tests.testsRun - len(tests.failures) - len(tests.errors)}/{tests.testsRun} successful**",
        "",
        "| Public map | Phase 4 baseline | Final | Delta | Guard |",
        "|---|---:|---:|---:|---|",
    ]
    for scenario_id in sorted(EXPECTED_SCENARIOS):
        current = score_by_map.get(scenario_id)
        old = float(baseline_scores[scenario_id])
        delta = float(current) - old if current is not None else None
        if current is not None:
            lines.append(
                f"| {scenario_id} | {old:.2f} | {float(current):.2f} | "
                f"{delta:+.2f} | {'PASS' if per_map_guard[scenario_id] else 'FAIL'} |"
            )
        else:
            lines.append(f"| {scenario_id} | {old:.2f} | — | — | FAIL |")
    lines.extend([
        "",
        f"- Phase 4 aggregate: **{float(baseline['aggregate']):.4f}**",
        f"- Final aggregate: **{aggregate:.4f}**" if aggregate is not None else "- Final aggregate: —",
        f"- Aggregate change: **{aggregate - float(baseline['aggregate']):+.4f}**" if aggregate is not None else "- Aggregate change: —",
        "",
        "## Acceptance gates",
        "",
        f"- Frozen Phase 1 and Phase 2 baseline chain: {'PASS' if phase1_phase2_reference_passed else 'FAIL'}",
        f"- Phase 4 baseline integrity: {'PASS' if phase4_reference_passed else 'FAIL'}",
        f"- Focused Phase 2–5 tests: {'PASS' if tests.wasSuccessful() else 'FAIL'}",
        f"- Phase 2 regression and four-map benchmark: {'PASS' if phase3_passed else 'FAIL'}",
        f"- Phase 4 aggregate regression guard: {'PASS' if aggregate_guard else 'FAIL'}",
        f"- Phase 4 per-map regression guard: {'PASS' if all(per_map_guard.values()) else 'FAIL'}",
        f"- AST security, sandbox and four-map discovery: {'PASS' if global_checks_passed else 'FAIL'}",
        f"- Per-map timing, determinism and metric gates: {'PASS' if scenario_gates_passed else 'FAIL'}",
        f"- Zero crashes, NFZ violations and invalid actions: {'PASS' if safety_counts_passed else 'FAIL'}",
        f"- Recon scan on every map with a recon zone: {'PASS' if recon_passed else 'FAIL'}",
        f"- Weakest-map replay: {'VALID' if replay_valid else 'MISSING/INVALID'}",
        "",
        "The four public maps are executed once by the consolidated preflight. The duplicate all-ticks unit test is excluded because the same public-map end-to-end coverage is provided by that preflight.",
        "",
    ])
    (ARTIFACT_DIR / "phase5-report.md").write_text(
        "\n".join(lines), encoding="utf-8"
    )

    print("\nPHASE 5 SUMMARY")
    print(f"Status: {report['status'].upper()}")
    print(f"Focused tests: {tests.testsRun}")
    print(f"Final aggregate: {aggregate}")
    print(f"Evidence: {ARTIFACT_DIR}")
    if not passed:
        print("[RESULT] Phase 5 final acceptance FAILED; inspect preserved evidence.")
        return 1
    print("[RESULT] Phase 1-5 consolidated acceptance PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
