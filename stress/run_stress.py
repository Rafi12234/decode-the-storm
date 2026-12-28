#!/usr/bin/env python3
"""Run a bot against every stress scenario and flag anything that would lose points.

Each scenario runs in its own subprocess (so a hang or hard crash cannot take the
whole sweep down). A scenario is marked FAIL when the official runner would score
it 0 (exception, invalid draft, non-list return, CPU / wall limits) and WARN when
the bot survives but loses drones, hits NFZs, or emits invalid actions.

Usage:
  py stress/run_stress.py                 # all stress maps, bot.py
  py stress/run_stress.py --bot other.py --only edge_04
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCEN_DIR = Path(__file__).resolve().parent / "scenarios"
sys.path.insert(0, str(ROOT))


def run_one(bot: Path, scen: Path) -> dict:
    import run as runner  # official runner helpers

    out = {"scenario": scen.stem, "status": "OK", "reasons": []}
    try:
        cls, _, mod, load_ms = runner._load_controller_class(bot)
        t0 = time.perf_counter()
        res = runner._run_single_scenario(cls, scen, bot_mod=mod, load_cpu_ms=load_ms, suppress_output=True)
        out["wall_s"] = round(time.perf_counter() - t0, 2)
    except runner.FleetDraftError as exc:
        out.update(status="FAIL", reasons=[f"DRAFT_INVALID: {exc}"])
        return out
    except BaseException as exc:  # noqa: BLE001
        tb = traceback.extract_tb(exc.__traceback__)
        bot_frames = [f for f in tb if Path(f.filename).name == bot.name]
        where = f"{bot.name}:{bot_frames[-1].lineno} in {bot_frames[-1].name}" if bot_frames else (
            f"{Path(tb[-1].filename).name}:{tb[-1].lineno}" if tb else "?")
        out.update(status="FAIL", reasons=[f"EXCEPTION {type(exc).__name__}: {exc} @ {where}"])
        return out

    sc = res["score"]
    st = sc["stats"]
    out.update(
        score=round(sc["total_score"], 1),
        delivered=f"{st.get('delivered_orders')}/{st.get('total_orders')}",
        crashes=st.get("crashed_drones", 0),
        nfz=st.get("nfz_violations", 0),
        invalid=st.get("invalid_actions", 0),
        init_cpu_ms=res["init_cpu_ms"],
        cpu_total_ms=res["cpu_total_ms"],
        max_tick_ms=res["max_tick_ms"],
        fleet=runner._format_fleet(res["fleet_summary"]),
        errors_sample=res["errors_sample"][:3],
    )
    if res["init_cpu_ms"] > runner.MAX_INIT_CPU_MS:
        out["reasons"].append(f"INIT_CPU {res['init_cpu_ms']:.0f}ms > 5000")
    if res["cpu_total_ms"] > runner.MAX_TOTAL_CPU_MS:
        out["reasons"].append(f"TOTAL_CPU {res['cpu_total_ms']:.0f}ms > 30000")
    if res["max_tick_ms"] > runner.MAX_TICK_WALL_MS:
        out["reasons"].append(f"TICK_WALL {res['max_tick_ms']:.0f}ms > 2000")
    if out["reasons"]:
        out["status"] = "FAIL"
    else:
        warn = []
        if out["crashes"]:
            warn.append(f"{out['crashes']} crash(es)")
        if out["nfz"]:
            warn.append(f"{out['nfz']} NFZ hit(s)")
        if out["invalid"]:
            warn.append(f"{out['invalid']} invalid action(s)")
        if st.get("delivered_orders", 0) == 0 and st.get("total_orders", 0) > 0:
            warn.append("zero deliveries")
        if warn:
            out.update(status="WARN", reasons=warn)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bot", default=str(ROOT / "bot.py"))
    ap.add_argument("--only", default=None, help="substring filter on scenario id")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--_one", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args()
    bot = Path(args.bot).resolve()

    if args._one:
        print("@@RESULT@@" + json.dumps(run_one(bot, Path(args._one))))
        return 0

    scens = sorted(SCEN_DIR.glob("*.json"))
    if args.only:
        scens = [s for s in scens if args.only in s.stem]
    results = []
    for s in scens:
        print(f"-> {s.stem} ...", flush=True)
        try:
            cp = subprocess.run([sys.executable, __file__, "--bot", str(bot), "--_one", str(s)],
                                capture_output=True, text=True, timeout=args.timeout, cwd=str(ROOT))
            line = next((l for l in cp.stdout.splitlines() if l.startswith("@@RESULT@@")), None)
            r = json.loads(line[10:]) if line else {"scenario": s.stem, "status": "FAIL",
                                                     "reasons": [f"subprocess died rc={cp.returncode}: {cp.stderr[-400:]}"]}
        except subprocess.TimeoutExpired:
            r = {"scenario": s.stem, "status": "FAIL", "reasons": [f"HUNG > {args.timeout}s wall"]}
        results.append(r)
        print(f"   {r['status']:4} score={r.get('score', '-')} deliv={r.get('delivered', '-')} "
              f"cpu={r.get('cpu_total_ms', '-')}ms maxtick={r.get('max_tick_ms', '-')}ms {'; '.join(r['reasons'])}",
              flush=True)

    (Path(__file__).resolve().parent / "last_results.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    fails = sum(r["status"] == "FAIL" for r in results)
    warns = sum(r["status"] == "WARN" for r in results)
    print(f"\n{len(results)} maps: {fails} FAIL, {warns} WARN, {len(results) - fails - warns} OK")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
