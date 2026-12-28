#!/usr/bin/env python3
"""Run Phase 3 routing/energy regression against the frozen Phase 2 results."""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ARTIFACT_DIR = ROOT / "phase3-artifacts"
PHASE2_PATH = ROOT / "benchmarks" / "phase2-results.json"
EXPECTED = (
    "pub_01_valley_ops",
    "pub_02_gale_corridor",
    "pub_03_cold_chain_surge",
    "pub_04_frontier_relay",
)

BLOCK_RE = re.compile(
    r"Checking scenario: (?P<file>[A-Za-z0-9_.-]+\.json)(?P<body>.*?)(?=\nChecking scenario:|\n\[RESULT\]|\Z)",
    re.DOTALL,
)
SCORE_RE = re.compile(
    r"Score: (?P<total>[0-9.]+).*?\(val=(?P<value>[0-9.]+), "
    r"sla=(?P<sla>[0-9.]+), eff=(?P<eff>[0-9.]+), "
    r"safe=(?P<safe>[0-9.]+), early=\+(?P<early>[0-9.]+)\)"
)
OPS_RE = re.compile(
    r"Ops: deliv=(?P<delivered>\d+)/(\d+), "
    r"recon=(?P<recon>\d+)/(\d+), crashes=(?P<crashes>\d+), "
    r"nfz=(?P<nfz>\d+), invalid=(?P<invalid>\d+)"
)
TIMING_RE = re.compile(
    r"Timing OK \(init_cpu: (?P<init>[0-9.]+) ms, "
    r"total_cpu: (?P<cpu>[0-9.]+) ms, "
    r"avg_wall: (?P<avg>[0-9.]+) ms, "
    r"max_wall: (?P<max>[0-9.]+) ms\)"
)


def run_command(command: list[str], log_path: Path) -> tuple[str, int]:
    result = subprocess.run(
        command,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    output = result.stdout or ""
    log_path.write_text(output, encoding="utf-8")
    print(output, end="" if output.endswith("\n") or not output else "\n", flush=True)
    return output, result.returncode


def parse_results(output: str) -> tuple[list[dict[str, Any]], dict[str, bool]]:
    global_checks = {
        "ast_security": "[PASS] AST security & import check passed." in output,
        "sandbox_load": "[PASS] SkyFleetController loaded in sandbox successfully." in output,
    }
    matches = list(BLOCK_RE.finditer(output))
    blocks = {
        Path(match.group("file")).stem: match.group("body")
        for match in matches
    }
    rows: list[dict[str, Any]] = []

    for scenario_id in EXPECTED:
        body = blocks.get(scenario_id, "")
        score = SCORE_RE.search(body)
        ops = OPS_RE.search(body)
        timing = TIMING_RE.search(body)
        fleet = re.search(r"^\s*Fleet: (.+)$", body, re.MULTILINE)
        deterministic = "[PASS] 100% deterministic across repeated runs." in body
        timing_ok = timing is not None and "[FAIL] Timing" not in body
        failures = [line.strip() for line in body.splitlines() if "[FAIL]" in line]
        metrics_ok = score is not None and ops is not None and fleet is not None
        safety_ok = (
            ops is not None
            and int(ops.group("crashes")) == 0
            and int(ops.group("nfz")) == 0
            and int(ops.group("invalid")) == 0
        )
        if not body:
            failures.append("Scenario did not run; no runner output block was found.")

        rows.append({
            "scenario_id": scenario_id,
            "status": (
                "passed"
                if metrics_ok and timing_ok and deterministic and safety_ok and not failures
                else "failed"
            ),
            "score": {
                "total": float(score.group("total")),
                "delivery_value": float(score.group("value")),
                "ontime_sla": float(score.group("sla")),
                "energy_efficiency": float(score.group("eff")),
                "fleet_safety": float(score.group("safe")),
                "early_bonus": float(score.group("early")),
            } if score else None,
            "operations": {
                "delivered": int(ops.group("delivered")),
                "total_orders": int(ops.group(2)),
                "recon_scanned": int(ops.group("recon")),
                "recon_total": int(ops.group(4)),
                "crashes": int(ops.group("crashes")),
                "nfz_violations": int(ops.group("nfz")),
                "invalid_actions": int(ops.group("invalid")),
            } if ops else None,
            "fleet": fleet.group(1).strip() if fleet else None,
            "runtime_ms": {
                "init_cpu": float(timing.group("init")),
                "decide_cpu_total": float(timing.group("cpu")),
                "average_tick_wall": float(timing.group("avg")),
                "max_tick_wall": float(timing.group("max")),
            } if timing else None,
            "checks": {
                "metrics": metrics_ok,
                "timing": timing_ok,
                "determinism": deterministic,
                "crash_free": ops is not None and int(ops.group("crashes")) == 0,
                "nfz_free": ops is not None and int(ops.group("nfz")) == 0,
                "invalid_action_free": ops is not None and int(ops.group("invalid")) == 0,
            },
            "failures": failures,
        })

    global_checks["four_public_maps"] = len(matches) == len(EXPECTED) and set(blocks) == set(EXPECTED)
    return rows, global_checks


def validate_replay(data: Any, expected_scenario: str, expected_score: float) -> None:
    if not isinstance(data, dict):
        raise ValueError("Replay root must be a JSON object.")
    if data.get("scenario_id") != expected_scenario:
        raise ValueError(f"Expected replay for {expected_scenario}.")
    max_ticks = data.get("max_ticks")
    frames = data.get("frames")
    if (type(max_ticks) is not int or max_ticks != 240
            or not isinstance(frames, list) or len(frames) != 240):
        raise ValueError("Replay must contain exactly 240 frames.")
    for tick, frame in enumerate(frames):
        if not isinstance(frame, dict) or type(frame.get("tick")) is not int or frame["tick"] != tick:
            raise ValueError(f"Replay frame {tick} is missing or out of order.")
        for key in ("drones", "hubs", "orders", "storms"):
            if not isinstance(frame.get(key), list):
                raise ValueError(f"Replay frame {tick} has invalid {key}.")
    if not isinstance(data.get("events"), list):
        raise ValueError("Replay events must be a list.")
    if not isinstance(data.get("final_score"), dict):
        raise ValueError("Replay final_score must be an object.")
    score = data["final_score"].get("total_score")
    if type(score) not in (int, float) or score != expected_score:
        raise ValueError(f"Expected replay score {expected_score}, got {score!r}.")


def main() -> int:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    if not PHASE2_PATH.is_file():
        raise RuntimeError(f"Phase 2 reference results not found: {PHASE2_PATH}")
    phase2 = json.loads(PHASE2_PATH.read_text(encoding="utf-8"))
    # Reject duplicates before indexing. A missing comparison must never
    # silently disable the per-map regression limit.
    if not isinstance(phase2, dict):
        phase2 = {}
    reference = phase2.get("scenario_results")
    if not isinstance(reference, list):
        reference = []
    phase2_scores = {}
    for item in reference:
        if not isinstance(item, dict) or item.get("scenario_id") not in EXPECTED:
            continue
        score = item.get("score")
        if type(score) in (float, int) and math.isfinite(score):
            phase2_scores[item["scenario_id"]] = score
    comparison = phase2.get("phase1_comparison")
    phase2_aggregate = comparison.get("phase2_aggregate") if isinstance(comparison, dict) else None
    baseline_ok = (
        len(reference) == len(EXPECTED) == len(phase2_scores)
        and type(phase2_aggregate) in (float, int) and math.isfinite(phase2_aggregate)
    )
    if not baseline_ok:
        phase2_aggregate = None
        print("[FAIL] Expected exactly one Phase 2 score per public map and a finite aggregate.")

    output, exit_code = run_command(
        [sys.executable, str(ROOT / "run.py"), "--check", "--all"],
        ARTIFACT_DIR / "phase3-preflight.log",
    )
    rows, global_checks = parse_results(output)
    global_checks["phase2_reference"] = baseline_ok

    for row in rows:
        baseline = phase2_scores.get(row["scenario_id"])
        current = row["score"]["total"] if row["score"] else None
        row["phase2_baseline_score"] = baseline
        row["score_delta_vs_phase2"] = (
            round(current - baseline, 2)
            if current is not None and baseline is not None else None
        )

    scores = [row["score"]["total"] for row in rows if row["score"] is not None]
    complete = len(scores) == len(EXPECTED)
    average = sum(scores) / len(scores) if scores else None
    minimum = min(scores) if scores else None
    aggregate = 0.70 * average + 0.30 * minimum if complete else None

    weakest = min(
        (row for row in rows if row["score"] is not None),
        key=lambda row: row["score"]["total"],
        default=None,
    )
    replay_status: dict[str, Any] = {"valid": False, "scenario_id": None}
    if weakest is not None:
        scenario_id = weakest["scenario_id"]
        replay_status["scenario_id"] = scenario_id
        replay_path = ARTIFACT_DIR / "weakest-map-replay.json"
        replay_path.unlink(missing_ok=True)
        _, replay_code = run_command(
            [
                sys.executable, str(ROOT / "run.py"),
                "--scenario", scenario_id,
                "--save-replay", str(replay_path),
                "--no-snapshots",
            ],
            ARTIFACT_DIR / "phase3-replay-run.log",
        )
        replay_status["exit_code"] = replay_code
        replay_status["file_size_bytes"] = replay_path.stat().st_size if replay_path.is_file() else 0
        if replay_code == 0 and replay_path.is_file() and replay_path.stat().st_size > 0:
            try:
                replay_data = json.loads(replay_path.read_text(encoding="utf-8"))
                validate_replay(replay_data, scenario_id, weakest["score"]["total"])
                replay_status["valid"] = True
                replay_status["frame_count"] = len(replay_data["frames"])
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                replay_status["error"] = str(exc)

    delta = round(aggregate - phase2_aggregate, 4) if complete and baseline_ok else None
    score_guard = delta is not None and delta >= -10.0
    for row in rows:
        if row["score_delta_vs_phase2"] is not None and row["score_delta_vs_phase2"] < -15.0:
            score_guard = False

    passed = (
        exit_code == 0
        and all(global_checks.values())
        and all(row["status"] == "passed" for row in rows)
        and score_guard
        and replay_status["valid"]
    )

    report = {
        "schema_version": 1,
        "phase": 3,
        "status": "passed" if passed else "failed",
        "engine_version": "2.1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": os.environ.get("GITHUB_SHA", "local"),
        "preflight_exit_code": exit_code,
        "global_checks": global_checks,
        "phase2_reference": {
            "aggregate": phase2_aggregate,
            "scenario_scores": phase2_scores,
        },
        "phase3_public_aggregate": {
            "complete": complete,
            "average_score": round(average, 4) if average is not None else None,
            "minimum_score": round(minimum, 4) if minimum is not None else None,
            "final_score": round(aggregate, 4) if aggregate is not None else None,
            "delta_vs_phase2": delta,
            "score_guard": score_guard,
            "guard_policy": "aggregate may not regress by more than 10 points; no map may regress by more than 15 points",
        },
        "scenario_results": rows,
        "weakest_map_replay": replay_status,
    }
    (ARTIFACT_DIR / "phase3-results.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )

    reference_label = f"{phase2_aggregate:.2f}" if baseline_ok else "invalid"
    lines = [
        "# Phase 3 — Safe Routing, Battery and Charging",
        "",
        f"- Status: **{report['status'].upper()}**",
        f"- Commit: {report['git_commit']}",
        f"- Generated: {report['generated_at_utc']}",
        "",
        "| Public map | Phase 2 | Phase 3 | Delta | Delivered | Crashes | NFZ | Invalid |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        score = row["score"] or {}
        ops = row["operations"] or {}
        lines.append(
            f"| {row['scenario_id']} | {row['phase2_baseline_score'] if row['phase2_baseline_score'] is not None else '—'} | "
            f"{score.get('total', '—')} | {row['score_delta_vs_phase2'] if row['score_delta_vs_phase2'] is not None else '—'} | "
            f"{ops.get('delivered', '—')}/{ops.get('total_orders', '—')} | "
            f"{ops.get('crashes', '—')} | {ops.get('nfz_violations', '—')} | "
            f"{ops.get('invalid_actions', '—')} |"
        )
    lines.extend([
        "",
        f"- Phase 2 aggregate: **{reference_label}**",
        f"- Phase 3 average: **{average:.2f}**" if average is not None else "- Phase 3 average: —",
        f"- Phase 3 minimum: **{minimum:.2f}**" if minimum is not None else "- Phase 3 minimum: —",
        f"- Phase 3 aggregate: **{aggregate:.2f}**" if aggregate is not None else "- Phase 3 aggregate: —",
        f"- Aggregate change: **{delta:+.2f}**" if delta is not None else "- Aggregate change: —",
        "",
        "## Validation",
        "",
        f"- AST security: {'PASS' if global_checks['ast_security'] else 'FAIL'}",
        f"- Sandbox loading: {'PASS' if global_checks['sandbox_load'] else 'FAIL'}",
        f"- Four public maps: {'PASS' if global_checks['four_public_maps'] else 'FAIL'}",
        f"- No crashes, NFZ violations or invalid actions: {'PASS' if all(row['status'] == 'passed' for row in rows) else 'FAIL'}",
        f"- Phase 2 score regression guard: {'PASS' if score_guard else 'FAIL'}",
        f"- Weakest-map replay: {'VALID' if replay_status['valid'] else 'MISSING/INVALID'}",
        "",
        "The Phase 3 benchmark preserves Phase 2 as the comparison reference. Safety, deterministic execution, runtime and replay validation are hard gates; score changes are measured against Phase 2.",
        "",
    ])
    (ARTIFACT_DIR / "phase3-report.md").write_text("\n".join(lines), encoding="utf-8")

    print("\nPHASE 3 SUMMARY")
    print(f"Status: {report['status'].upper()}")
    print(f"Phase 2 aggregate: {reference_label}")
    print(f"Phase 3 aggregate: {aggregate}")
    print(f"Evidence: {ARTIFACT_DIR}")
    if not passed:
        print("[RESULT] Phase 3 validation FAILED; inspect preserved evidence.")
        return 1
    print("[RESULT] Phase 3 consolidated regression PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
