#!/usr/bin/env python3
"""Run the complete Phase 1 baseline once and preserve reproducible evidence.

This script is development tooling only. It does not change the submitted bot,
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
EXPECTED_SCENARIOS = (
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


def run_command(command: list[str], log_path: Path) -> str:
    """Run one stage, preserve its complete output, and echo it to the CI log."""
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
    if result.returncode != 0:
        raise SystemExit(result.returncode)
    return output


def parse_baseline(output: str) -> list[dict[str, Any]]:
    """Extract one scored, timed, deterministic result per public scenario."""
    if "[PASS] AST security & import check passed." not in output:
        raise RuntimeError("AST security validation did not report PASS.")
    if "[PASS] SkyFleetController loaded in sandbox successfully." not in output:
        raise RuntimeError("Sandbox controller loading did not report PASS.")
    if output.count("[PASS] 100% deterministic across repeated runs.") != 4:
        raise RuntimeError("Expected four deterministic repeated-run checks to pass.")

    rows: list[dict[str, Any]] = []
    for match in BLOCK_RE.finditer(output):
        scenario_id = Path(match.group("file")).stem
        body = match.group("body")
        score = SCORE_RE.search(body)
        ops = OPS_RE.search(body)
        timing = TIMING_RE.search(body)
        fleet = re.search(r"^\s*Fleet: (.+)$", body, re.MULTILINE)

        if not score or not ops or not timing or not fleet:
            raise RuntimeError(
                f"Incomplete benchmark metrics for {scenario_id}; "
                "the runner output format may have changed."
            )

        rows.append(
            {
                "scenario_id": scenario_id,
                "score": float(score.group("total")),
                "components": {
                    "delivery_value": float(score.group("value")),
                    "ontime_sla": float(score.group("sla")),
                    "energy_efficiency": float(score.group("eff")),
                    "fleet_safety": float(score.group("safe")),
                    "early_bonus": float(score.group("early")),
                },
                "operations": {
                    "delivered_orders": int(ops.group("delivered")),
                    "total_orders": int(ops.group(2)),
                    "recon_scanned": int(ops.group("recon")),
                    "recon_total": int(ops.group(4)),
                    "crashes": int(ops.group("crashes")),
                    "nfz_violations": int(ops.group("nfz")),
                    "invalid_actions": int(ops.group("invalid")),
                },
                "fleet": fleet.group(1).strip(),
                "runtime_ms": {
                    "init_cpu": float(timing.group("init")),
                    "decide_cpu_total": float(timing.group("cpu")),
                    "average_tick_wall": float(timing.group("avg")),
                    "max_tick_wall": float(timing.group("max")),
                },
                "checks": {
                    "security": True,
                    "sandbox_load": True,
                    "timing": True,
                    "determinism": True,
                },
            }
        )

    actual = {row["scenario_id"] for row in rows}
    if actual != set(EXPECTED_SCENARIOS) or len(rows) != 4:
        raise RuntimeError(
            "Expected exactly the four public scenarios. "
            f"Found: {sorted(actual)}"
        )
    return sorted(rows, key=lambda row: EXPECTED_SCENARIOS.index(row["scenario_id"]))


def write_reports(rows: list[dict[str, Any]]) -> dict[str, Any]:
    scores = [row["score"] for row in rows]
    average = sum(scores) / len(scores)
    minimum = min(scores)
    aggregate = 0.70 * average + 0.30 * minimum

    report: dict[str, Any] = {
        "phase": 1,
        "baseline_controller": "bot.py (untouched starter)",
        "engine_version": "2.1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": os.environ.get("GITHUB_SHA", "local"),
        "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
        "scenario_results": rows,
        "public_aggregate": {
            "formula": "0.70 * average + 0.30 * minimum",
            "average_score": round(average, 4),
            "minimum_score": round(minimum, 4),
            "final_score": round(aggregate, 4),
        },
    }

    json_path = OUTPUT_DIR / "phase1-baseline.json"
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    table = [
        "| Scenario | Total | Delivery | SLA | Efficiency | Safety | Early | Delivered | Recon | Crashes | NFZ | Invalid | Decide CPU ms |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        c = row["components"]
        o = row["operations"]
        t = row["runtime_ms"]
        table.append(
            f"| {row['scenario_id']} | {row['score']:.2f} | "
            f"{c['delivery_value']:.1f} | {c['ontime_sla']:.1f} | "
            f"{c['energy_efficiency']:.1f} | {c['fleet_safety']:.1f} | "
            f"+{c['early_bonus']:.1f} | "
            f"{o['delivered_orders']}/{o['total_orders']} | "
            f"{o['recon_scanned']}/{o['recon_total']} | "
            f"{o['crashes']} | {o['nfz_violations']} | "
            f"{o['invalid_actions']} | {t['decide_cpu_total']:.1f} |"
        )

    markdown = "\n".join(
        [
            "# Phase 1 — Measured Starter Baseline",
            "",
            f"- Engine: Decode the Storm {report['engine_version']}",
            "- Controller: unchanged starter bot.py",
            f"- Commit: {report['git_commit']}",
            f"- Generated: {report['generated_at_utc']}",
            "",
            *table,
            "",
            f"- Average score: **{average:.2f}**",
            f"- Minimum score: **{minimum:.2f}**",
            f"- Public aggregate (70% average + 30% minimum): **{aggregate:.2f}**",
            "",
            "All four maps passed AST security, sandbox loading, runtime, and repeated-run determinism checks.",
            "",
            "See phase1-preflight.log for full runner output and phase1-replay-run.log plus cold-chain-surge-replay.json for replay evidence.",
            "",
        ]
    )
    (OUTPUT_DIR / "phase1-baseline.md").write_text(markdown, encoding="utf-8")
    return report


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # One authoritative suite: each map is run twice by --check to verify
    # determinism; the first run also supplies the score and runtime baseline.
    preflight = run_command(
        [sys.executable, str(ROOT / "run.py"), "--check", "--all"],
        OUTPUT_DIR / "phase1-preflight.log",
    )
    rows = parse_baseline(preflight)
    report = write_reports(rows)

    # One replay artifact is retained for visual review; this is evidence
    # capture, not a second full-suite benchmark.
    replay_path = OUTPUT_DIR / "cold-chain-surge-replay.json"
    run_command(
        [
            sys.executable,
            str(ROOT / "run.py"),
            "--scenario",
            "pub_03_cold_chain_surge",
            "--save-replay",
            str(replay_path),
            "--no-snapshots",
        ],
        OUTPUT_DIR / "phase1-replay-run.log",
    )
    if not replay_path.is_file() or replay_path.stat().st_size == 0:
        raise RuntimeError("Cold Chain replay was not created.")

    # Validate the replay is parseable JSON before publishing the artifact.
    replay = json.loads(replay_path.read_text(encoding="utf-8"))
    if not isinstance(replay, dict) or not replay:
        raise RuntimeError("Cold Chain replay JSON is empty or malformed.")

    print("\nPHASE 1 BENCHMARK SUMMARY")
    print(f"Public average: {report['public_aggregate']['average_score']:.2f}")
    print(f"Public minimum: {report['public_aggregate']['minimum_score']:.2f}")
    print(f"Public aggregate: {report['public_aggregate']['final_score']:.2f}")
    print(f"Evidence directory: {OUTPUT_DIR}")
    print("[RESULT] Phase 1 benchmark and replay evidence completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
