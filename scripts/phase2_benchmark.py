#!/usr/bin/env python3
"""Run one consolidated Phase 2 regression and compare it with Phase 1."""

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
ARTIFACT_DIR = ROOT / "phase2-artifacts"
BASELINE_PATH = ROOT / "benchmarks" / "phase1-baseline.json"
REPLAY_TICKS = 240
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
    blocks = {
        Path(match.group("file")).stem: match.group("body")
        for match in BLOCK_RE.finditer(output)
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
        safety_ok = (
            ops is not None
            and int(ops.group("crashes")) == 0
            and int(ops.group("nfz")) == 0
            and int(ops.group("invalid")) == 0
        )
        metrics_ok = score is not None and ops is not None and fleet is not None
        passed = metrics_ok and timing_ok and deterministic and safety_ok and not failures

        rows.append(
            {
                "scenario_id": scenario_id,
                "status": "passed" if passed else "failed",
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
                    "timing": timing_ok,
                    "determinism": deterministic,
                    "metrics": metrics_ok,
                    "crash_free": ops is not None and int(ops.group("crashes")) == 0,
                    "nfz_free": ops is not None and int(ops.group("nfz")) == 0,
                    "invalid_action_free": ops is not None and int(ops.group("invalid")) == 0,
                },
                "failures": failures,
            }
        )

    if len(blocks) != 4 or set(blocks) != set(EXPECTED):
        global_checks["four_public_maps"] = False
    else:
        global_checks["four_public_maps"] = True
    return rows, global_checks


def validate_replay(data: Any, scenario_id: str, score: float) -> None:
    """Verify the export belongs to the weakest map and contains its full run."""
    if not isinstance(data, dict) or data.get("scenario_id") != scenario_id:
        raise ValueError(f"Expected a replay for {scenario_id}.")
    frames = data.get("frames")
    if (
        data.get("max_ticks") != REPLAY_TICKS
        or not isinstance(frames, list)
        or len(frames) != REPLAY_TICKS
    ):
        raise ValueError(f"Expected a complete {REPLAY_TICKS}-tick replay.")
    for tick, frame in enumerate(frames):
        actual = frame.get("tick") if isinstance(frame, dict) else None
        if type(actual) is not int or actual != tick:
            raise ValueError(f"Invalid or out-of-order replay frame at tick {tick}.")
    final = data.get("final_score")
    if not isinstance(final, dict) or final.get("total_score") != score:
        raise ValueError(f"Replay score does not match the measured score of {score}.")


def main() -> int:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    output, exit_code = run_command(
        [sys.executable, str(ROOT / "run.py"), "--check", "--all"],
        ARTIFACT_DIR / "phase2-preflight.log",
    )
    rows, global_checks = parse_results(output)

    if not BASELINE_PATH.is_file():
        raise RuntimeError(f"Frozen Phase 1 baseline not found: {BASELINE_PATH}")
    baseline_data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    baseline_rows = baseline_data.get("scenario_results", [])
    baseline_scores = {
        item["scenario_id"]: float(item["score"])
        for item in baseline_rows
        if isinstance(item, dict) and item.get("scenario_id") in EXPECTED
        and type(item.get("score")) in (int, float) and math.isfinite(item["score"])
    }
    global_checks["baseline_complete"] = (
        len(baseline_rows) == len(EXPECTED) and set(baseline_scores) == set(EXPECTED)
    )

    for row in rows:
        base = baseline_scores.get(row["scenario_id"])
        if base is None:
            row["failures"].append("Missing or invalid Phase 1 score.")
            row["status"] = "failed"
        current = row["score"]["total"] if row["score"] else None
        row["phase1_baseline_score"] = base
        row["score_delta_vs_phase1"] = round(current - base, 2) if current is not None and base is not None else None

    scores = [row["score"]["total"] for row in rows if row["score"] is not None]
    complete = len(scores) == 4
    average = sum(scores) / len(scores) if scores else None
    minimum = min(scores) if scores else None
    aggregate = 0.70 * average + 0.30 * minimum if complete else None
    baseline_aggregate = (
        float(baseline_data["public_aggregate"]["final_score"])
        if global_checks["baseline_complete"] else None
    )
    replay_scenario = min(
        (row for row in rows if row["score"] is not None),
        key=lambda row: row["score"]["total"],
        default=None,
    )

    replay_status: dict[str, Any] = {"valid": False, "scenario_id": None}
    if replay_scenario is not None:
        replay_status["scenario_id"] = replay_scenario["scenario_id"]
        replay_path = ARTIFACT_DIR / "weakest-map-replay.json"
        # A previous export cannot count as evidence for this run.
        replay_path.unlink(missing_ok=True)
        _, replay_code = run_command(
            [
                sys.executable,
                str(ROOT / "run.py"),
                "--scenario",
                replay_scenario["scenario_id"],
                "--save-replay",
                str(replay_path),
                "--no-snapshots",
            ],
            ARTIFACT_DIR / "phase2-replay-run.log",
        )
        replay_status["exit_code"] = replay_code
        replay_status["file_size_bytes"] = replay_path.stat().st_size if replay_path.is_file() else 0
        if replay_code == 0 and replay_path.is_file() and replay_path.stat().st_size > 0:
            try:
                replay_json = json.loads(replay_path.read_text(encoding="utf-8"))
                validate_replay(replay_json, replay_scenario["scenario_id"], replay_scenario["score"]["total"])
                replay_status["valid"] = True
            except (OSError, ValueError) as exc:
                replay_status["error"] = str(exc)
                print(f"[FAIL] Invalid weakest-map replay: {exc}")

    passed = (
        exit_code == 0
        and all(global_checks.values())
        and all(row["status"] == "passed" for row in rows)
        and all(
            all(row["checks"].values())
            for row in rows
        )
        and replay_status["valid"]
    )

    report = {
        "phase": 2,
        "status": "passed" if passed else "failed",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": os.environ.get("GITHUB_SHA", "local"),
        "preflight_exit_code": exit_code,
        "global_checks": global_checks,
        "phase1_baseline_aggregate": baseline_aggregate,
        "phase2_public_aggregate": {
            "complete": complete,
            "average_score": round(average, 4) if average is not None else None,
            "minimum_score": round(minimum, 4) if minimum is not None else None,
            "final_score": round(aggregate, 4) if aggregate is not None else None,
            "delta_vs_phase1": (
                round(aggregate - baseline_aggregate, 4)
                if aggregate is not None and baseline_aggregate is not None else None
            ),
        },
        "scenario_results": rows,
        "weakest_map_replay": replay_status,
    }
    (ARTIFACT_DIR / "phase2-results.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )

    baseline_label = f"{baseline_aggregate:.2f}" if baseline_aggregate is not None else "unavailable"
    delta = report["phase2_public_aggregate"]["delta_vs_phase1"]
    lines = [
        "# Phase 2 — Consolidated Regression Report",
        "",
        f"- Status: **{report['status'].upper()}**",
        f"- Commit: `{report['git_commit']}`",
        f"- Generated: {report['generated_at_utc']}",
        "",
        "| Public map | Phase 1 | Phase 2 | Delta | Delivered | Crashes | NFZ | Invalid | Fleet |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in rows:
        score = row["score"] or {}
        ops = row["operations"] or {}
        lines.append(
            f"| {row['scenario_id']} | {row['phase1_baseline_score'] if row['phase1_baseline_score'] is not None else '—'} | "
            f"{score.get('total', '—')} | {row['score_delta_vs_phase1'] if row['score_delta_vs_phase1'] is not None else '—'} | "
            f"{ops.get('delivered', '—')}/{ops.get('total_orders', '—')} | "
            f"{ops.get('crashes', '—')} | {ops.get('nfz_violations', '—')} | "
            f"{ops.get('invalid_actions', '—')} | {row['fleet'] or '—'} |"
        )
    lines.extend(
        [
            "",
            f"- Phase 1 aggregate: **{baseline_label}**",
            f"- Phase 2 average: **{average:.2f}**" if average is not None else "- Phase 2 average: —",
            f"- Phase 2 minimum: **{minimum:.2f}**" if minimum is not None else "- Phase 2 minimum: —",
            f"- Phase 2 aggregate: **{aggregate:.2f}**" if aggregate is not None else "- Phase 2 aggregate: —",
            f"- Aggregate change: **{delta:+.2f}**" if delta is not None else "- Aggregate change: —",
            "",
            "## Validation",
            "",
            f"- AST security: {'PASS' if global_checks['ast_security'] else 'FAIL'}",
            f"- Sandbox load: {'PASS' if global_checks['sandbox_load'] else 'FAIL'}",
            f"- Four public maps: {'PASS' if global_checks['four_public_maps'] else 'FAIL'}",
            f"- Phase 1 comparison: {'PASS' if global_checks['baseline_complete'] else 'FAIL'}",
            f"- Weakest-map replay: {'VALID' if replay_status['valid'] else 'MISSING/INVALID'}",
            "",
            "A score increase is reported rather than used as a brittle pass/fail condition; all maps, security, runtime, determinism and replay checks must pass.",
            "",
        ]
    )
    (ARTIFACT_DIR / "phase2-report.md").write_text("\n".join(lines), encoding="utf-8")

    print("\nPHASE 2 SUMMARY")
    print(f"Status: {report['status'].upper()}")
    print(f"Phase 1 aggregate: {baseline_label}")
    print(f"Phase 2 aggregate: {aggregate}")
    print(f"Evidence: {ARTIFACT_DIR}")
    if not passed:
        print("[RESULT] Phase 2 validation FAILED; inspect preserved evidence.")
        return 1
    print("[RESULT] Phase 2 consolidated regression PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
