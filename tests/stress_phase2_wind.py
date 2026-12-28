"""Optional sensitivity check. Run python -m tests.stress_phase2_wind from the repo root.

These cases change only the wind in memory. They are not private maps or a
representative sample of them. Exit nonzero if any safety incident occurs.
"""

import json
from collections import Counter
from pathlib import Path

from bot import SkyFleetController
from skyfleet.engine import SimulationEngine


def variants(x, y, first):
    return {
        "inverted": (-x, -y),
        "rotate_ccw": (-y, x),
        "rotate_cw": (y, -x),
        "hold_initial": first,
        "mirror_x": (-x, y),
        "west": (-18, 0),
        "east": (18, 0),
        "north": (0, -18),
        "south": (0, 18),
        "swap_axes": (y, x),
    }


def simulate(scenario):
    config = SimulationEngine(scenario, record_replay=False).get_init_config()
    draft = SkyFleetController(config).select_fleet(config)
    engine = SimulationEngine(scenario, record_replay=False, fleet_draft=draft)
    bot = SkyFleetController(engine.get_init_config())
    for _ in range(engine.max_ticks):
        engine.step(bot.decide(engine.get_observation()))
    return engine.get_score()["stats"]


def main():
    paths = sorted((Path(__file__).resolve().parents[1] / "scenarios").glob("pub_*.json"))
    if len(paths) != 4:
        raise RuntimeError("Expected all four public scenarios.")
    runs = incidents = 0
    totals = Counter()
    affected = Counter()
    print("scenario,wind,crashes,nfz_violations,invalid_actions")
    for path in paths:
        base = json.loads(path.read_text(encoding="utf-8"))
        wind = base["wind_schedule"]
        first = wind[0]["vx"], wind[0]["vy"]
        for mode in variants(*first, first):
            schedule = []
            for step in wind:
                x, y = variants(step["vx"], step["vy"], first)[mode]
                schedule.append(dict(step, vx=x, vy=y))
            stats = simulate(dict(base, wind_schedule=schedule))
            counts = {k: stats[k] for k in ("crashed_drones", "nfz_violations", "invalid_actions")}
            runs += 1
            incidents += int(any(counts.values()))
            totals.update(counts)
            affected.update(k for k, n in counts.items() if n)
            print(base["id"], mode, *counts.values(), sep=",", flush=True)
    print(f"{incidents}/{runs} runs with incidents")
    for key, count in totals.items():
        print(f"{count} {key} across {affected[key]} runs")
    return int(incidents > 0)


if __name__ == "__main__":
    raise SystemExit(main())
