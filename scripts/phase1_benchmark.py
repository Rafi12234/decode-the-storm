#!/usr/bin/env python3
"""Run the complete Phase 1 baseline once and preserve reproducible evidence.

Development tooling only: this script does not change the submitted bot,
the engine, or the public scenarios.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "phase1-artifacts"
EXPECTED_STARTER_BOT_BLOB_SHA = "9e96fda0a68e53c2136dd7a150bb7bf052b95383"
REPLAY_SCENARIO = "pub_03_cold_chain_surge"
REPLAY_TICKS = 240
EXPECTED_SCENARIOS = (
    "pub_01_valley_ops",
    "pub_02_gale_corridor",
    REPLAY_SCENARIO,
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
    """Run a stage and preserve its complete output, even when it fails."""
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


def verify_original_starter() -> bool:
    """Check the committed starter and the working file that run.py reads."""
    for source, command in (
        ("HEAD", ["git", "rev-parse", "HEAD:bot.py"]),
        ("working tree", ["git", "hash-object", "bot.py"]),
    ):
        result = subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        actual_sha = result.stdout.strip()
        if result.returncode != 0 or not actual_sha:
            print(f"[FAIL] Could not verify bot.py in {source}.")
            return False
        if actual_sha != EXPECTED_STARTER_BOT_BLOB_SHA:
            print(f"[FAIL] bot.py in {source} does not match the frozen starter.")
            print(f"Expected blob: {EXPECTED_STARTER_BOT_BLOB_SHA}")
            print(f"Actual blob:   {actual_sha}")
            return False
    return True


def parse_baseline(output: str) -> tuple[list[dict[str, Any]], dict[str, bool]]:
    """Extract complete or partial per-map results without hiding failures."""
    global_checks = {
        "security": "[PASS] AST security & import check passed." in output,
        "sandbox_load": "[PASS] SkyFleetController loaded in sandbox successfully." in output,
    }
    blocks = {
        Path(match.group("file")).stem: match.group("body")
        for match in BLOCK_RE.finditer(output)
    }

    rows: list[dict[str, Any]] = []
    for scenario_id in EXPECTED_SCENARIOS:
        body = blocks.get(scenario_id)
        failures: list[str] = []
        if body is None:
            failures.append("Scenario did not run; no runner output block was found.")
            body = ""

        score = SCORE_RE.search(body)
        ops = OPS_RE.search(body)
        timing = TIMING_RE.search(body)
        fleet = re.search(r"^\s*Fleet: (.+)$", body, re.MULTILINE)
        deterministic = "[PASS] 100% deterministic across repeated runs." in body
        timing_ok = timing is not None and "[FAIL] Timing" not in body
        metrics_ok = score is not None and ops is not None and fleet is not None

        failures.extend(
            line.strip() for line in body.splitlines() if "[FAIL]" in line
        )
        if not metrics_ok and body:
            failures.append("One or more score, operations, or fleet metrics are missing.")
        if not timing_ok and body and not any("Timing" in item for item in failures):
            failures.append("Timing validation did not report PASS.")
        if not deterministic and body:
            failures.append("Repeated-run determinism validation did not report PASS.")
        if not global_checks["security"]:
            failures.append("Global AST security validation did not report PASS.")
        if not global_checks["sandbox_load"]:
            failures.append("Global sandbox controller loading did not report PASS.")

        score_data = None
        if score:
            score_data = {
                "total": float(score.group("total")),
                "delivery_value": float(score.group("value")),
                "ontime_sla": float(score.group("sla")),
                "energy_efficiency": float(score.group("eff")),
                "fleet_safety": float(score.group("safe")),
                "early_bonus": float(score.group("early")),
            }

        operations = None
        if ops:
            operations = {
                "delivered_orders": int(ops.group("delivered")),
                "total_orders": int(ops.group(2)),
                "recon_scanned": int(ops.group("recon")),
                "recon_total": int(ops.group(4)),
                "crashes": int(ops.group("crashes")),
                "nfz_violations": int(ops.group("nfz")),
                "invalid_actions": int(ops.group("invalid")),
            }

        runtime = None
        if timing:
            runtime = {
                "init_cpu": float(timing.group("init")),
                "decide_cpu_total": float(timing.group("cpu")),
                "average_tick_wall": float(timing.group("avg")),
                "max_tick_wall": float(timing.group("max")),
            }

        checks = {
            "security": global_checks["security"],
            "sandbox_load": global_checks["sandbox_load"],
            "metrics": metrics_ok,
            "timing": timing_ok,
            "determinism": deterministic,
        }
        status = "passed" if all(checks.values()) and not failures else "failed"

        rows.append(
            {
                "scenario_id": scenario_id,
                "status": status,
                "score": score_data,
                "operations": operations,
                "fleet": fleet.group(1).strip() if fleet else None,
                "runtime_ms": runtime,
                "checks": checks,
                "failures": failures,
            }
        )

    return rows, global_checks


def write_reports(
    rows: list[dict[str, Any]],
    global_checks: dict[str, bool],
    preflight_exit_code: int,
    replay_status: dict[str, Any],
) -> dict[str, Any]:
    available_scores = [
        row["score"]["total"] for row in rows if row["score"] is not None
    ]
    complete_scores = len(available_scores) == len(EXPECTED_SCENARIOS)
    average = sum(available_scores) / len(available_scores) if available_scores else None
    minimum = min(available_scores) if available_scores else None
    aggregate = (
        0.70 * average + 0.30 * minimum
        if complete_scores and average is not None and minimum is not None
        else None
    )
    all_passed = (
        preflight_exit_code == 0
        and all(global_checks.values())
        and all(row["status"] == "passed" for row in rows)
        and replay_status.get("valid") is True
    )

    report: dict[str, Any] = {
        "phase": 1,
        "status": "passed" if all_passed else "failed",
        "baseline_controller": "bot.py (untouched starter)",
        "baseline_bot_blob_sha": EXPECTED_STARTER_BOT_BLOB_SHA,
        "engine_version": "2.1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": os.environ.get("GITHUB_SHA", "local"),
        "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
        "preflight_exit_code": preflight_exit_code,
        "global_checks": global_checks,
        "scenario_results": rows,
        "public_aggregate": {
            "complete": complete_scores,
            "formula": "0.70 * average + 0.30 * minimum",
            "average_score": round(average, 4) if average is not None else None,
            "minimum_score": round(minimum, 4) if minimum is not None else None,
            "final_score": round(aggregate, 4) if aggregate is not None else None,
        },
        "replay": replay_status,
    }

    (OUTPUT_DIR / "phase1-baseline.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )

    def show(value: Any, digits: int = 1) -> str:
        return "—" if value is None else f"{value:.{digits}f}"

    table = [
        "| Scenario | Status | Total | Delivery | SLA | Efficiency | Safety | Early | Delivered | Recon | Crashes | NFZ | Invalid | Decide CPU ms |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        s = row["score"] or {}
        o = row["operations"] or {}
        t = row["runtime_ms"] or {}
        delivered = (
            f"{o['delivered_orders']}/{o['total_orders']}"
            if "delivered_orders" in o else "—"
        )
        recon = (
            f"{o['recon_scanned']}/{o['recon_total']}"
            if "recon_scanned" in o else "—"
        )
        table.append(
            f"| {row['scenario_id']} | {row['status']} | "
            f"{show(s.get('total'), 2)} | {show(s.get('delivery_value'))} | "
            f"{show(s.get('ontime_sla'))} | {show(s.get('energy_efficiency'))} | "
            f"{show(s.get('fleet_safety'))} | {show(s.get('early_bonus'))} | "
            f"{delivered} | {recon} | {o.get('crashes', '—')} | "
            f"{o.get('nfz_violations', '—')} | {o.get('invalid_actions', '—')} | "
            f"{show(t.get('decide_cpu_total'))} |"
        )

    markdown_lines = [
        "# Phase 1 — Measured Starter Baseline",
        "",
        f"- Status: **{report['status'].upper()}**",
        f"- Engine: Decode the Storm {report['engine_version']}",
        "- Controller: unchanged starter bot.py",
        f"- Commit: {report['git_commit']}",
        f"- Generated: {report['generated_at_utc']}",
        "",
        *table,
        "",
        f"- Average score: **{show(average, 2)}**",
        f"- Minimum score: **{show(minimum, 2)}**",
        f"- Public aggregate (70% average + 30% minimum): **{show(aggregate, 2)}**",
        "",
        f"- AST security: **{'PASS' if global_checks['security'] else 'FAIL'}**",
        f"- Sandbox load: **{'PASS' if global_checks['sandbox_load'] else 'FAIL'}**",
        f"- Cold Chain replay JSON: **{'VALID' if replay_status.get('valid') else 'MISSING/INVALID'}**",
        "",
        "Per-map failures:",
    ]
    for row in rows:
        if row["failures"]:
            markdown_lines.append(f"- {row['scenario_id']}: " + " ".join(row["failures"]))
    if all_passed:
        markdown_lines.extend(
            [
                "",
                "All four maps passed AST security, sandbox loading, fleet, timing, and repeated-run determinism checks.",
            ]
        )
    else:
        markdown_lines.extend(
            [
                "",
                "The baseline is incomplete or one or more checks failed. Review phase1-preflight.log and phase1-replay-run.log before proceeding.",
            ]
        )
    markdown_lines.extend(
        [
            "",
            "See phase1-preflight.log for full runner output and phase1-replay-run.log plus cold-chain-surge-replay.json for replay evidence.",
            "",
        ]
    )
    (OUTPUT_DIR / "phase1-baseline.md").write_text(
        "\n".join(markdown_lines), encoding="utf-8"
    )
    return report


def validate_replay(data: Any) -> None:
    """Require the full Cold Chain timeline, including every tick in order."""
    if not isinstance(data, dict) or data.get("scenario_id") != REPLAY_SCENARIO:
        raise ValueError(f"Expected a replay for {REPLAY_SCENARIO}.")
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


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    if not verify_original_starter():
        message = (
            "Phase 1 baseline aborted: bot.py does not match the original starter blob.\n"
        )
        (OUTPUT_DIR / "phase1-preflight.log").write_text(message, encoding="utf-8")
        print(message, end="")
        return 1

    # One authoritative suite: --check repeats each scenario only to verify
    # determinism; its first run also supplies the score and runtime baseline.
    preflight, preflight_code = run_command(
        [sys.executable, str(ROOT / "run.py"), "--check", "--all"],
        OUTPUT_DIR / "phase1-preflight.log",
    )
    rows, global_checks = parse_baseline(preflight)

    # Capture one representative replay for visual review, not a second
    # four-map benchmark. Preserve the replay command's output even on failure.
    replay_path = OUTPUT_DIR / "cold-chain-surge-replay.json"
    _, replay_code = run_command(
        [
            sys.executable,
            str(ROOT / "run.py"),
            "--scenario",
            REPLAY_SCENARIO,
            "--save-replay",
            str(replay_path),
            "--no-snapshots",
        ],
        OUTPUT_DIR / "phase1-replay-run.log",
    )

    replay_status: dict[str, Any] = {
        "scenario_id": REPLAY_SCENARIO,
        "command_exit_code": replay_code,
        "valid": False,
        "file_size_bytes": replay_path.stat().st_size if replay_path.is_file() else 0,
    }
    if replay_code == 0 and replay_path.is_file() and replay_path.stat().st_size > 0:
        try:
            replay_data = json.loads(replay_path.read_text(encoding="utf-8"))
            validate_replay(replay_data)
            replay_status["valid"] = True
        except (OSError, ValueError) as exc:
            replay_status["error"] = str(exc)
            print(f"[FAIL] Invalid Cold Chain replay: {exc}")

    report = write_reports(rows, global_checks, preflight_code, replay_status)

    print("\nPHASE 1 BENCHMARK SUMMARY")
    print(f"Status: {report['status'].upper()}")
    print(f"Public average: {report['public_aggregate']['average_score']}")
    print(f"Public minimum: {report['public_aggregate']['minimum_score']}")
    print(f"Public aggregate: {report['public_aggregate']['final_score']}")
    print(f"Evidence directory: {OUTPUT_DIR}")
    if report["status"] != "passed":
        print("[RESULT] Phase 1 has failures; inspect the preserved evidence.")
        return 1
    print("[RESULT] Phase 1 benchmark and replay evidence completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
