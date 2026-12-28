"""Deterministic, in-memory challenges for the unmodified participant engine.

Run python tests/stress_maps.py [seed]. Nothing here is an official private map.
"""
from __future__ import annotations

import random
import sys
import time
from math import dist
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bot import SkyFleetController
from skyfleet.engine import SimulationEngine
from skyfleet.validator import validate_fleet_draft


def scenarios(seed=0):
    # Name, budget, hubs, orders (including recon), storms, NFZs, scans.
    profiles = [
        ("shoestring", 590, 3, 145, 1, 1, 1),
        ("freight", 980, 4, 183, 1, 2, 1),
        ("single_pad", 1110, 2, 190, 2, 1, 0),
        ("rotating_power", 950, 4, 175, 2, 2, 1),
        ("spokes", 1050, 5, 190, 1, 2, 1),
        ("survey", 1000, 3, 165, 2, 2, 3),
        ("crosswinds", 1140, 5, 205, 3, 3, 2),
    ]
    for index, (name, budget, count, total, fronts, zones, scans) in enumerate(profiles):
        rng = random.Random(seed * 100 + index)
        sites = [(505, 505)] if name == "spokes" else []
        while len(sites) < count:
            p = (rng.randint(70, 930), rng.randint(70, 930))
            if all(dist(p, q) >= 315 for q in sites):
                sites.append(p)
        hubs = [dict(id=f"depot-{i+7}", x=x, y=y,
                     charge_pads=1 if name == "single_pad" else rng.randint(1, 3))
                for i, (x, y) in enumerate(sites)]
        blackouts = []
        if name in ("rotating_power", "spokes", "crosswinds"):
            for i, start in enumerate(range(28, 220, 37)):
                blackouts.append(dict(id=f"out-{i}", hub_id=hubs[i % count]["id"],
                                      warn_tick=start-15, start_tick=start, end_tick=start+50))
        storms = []
        for i in range(fronts):
            start = 44 + i*45
            storms.append(dict(id=f"front-{i}", x=rng.randint(150, 850), y=rng.randint(150, 850),
                               vx=rng.uniform(-3, 3), vy=rng.uniform(-3, 3), radius=78,
                               surges=[dict(warn_tick=start-10, start_tick=start,
                                            end_tick=start+65, surge_radius=123)]))
        nfzs = []
        while len(nfzs) < zones:
            p = (rng.randint(150, 850), rng.randint(150, 850))
            if min(dist(p, q) for q in sites) < 140:
                continue
            start = 31 + len(nfzs)*48
            nfzs.append(dict(id=f"closed-{start}", x=p[0], y=p[1], radius=rng.randint(65, 104),
                             warn_tick=start-15, start_tick=start, end_tick=start+90))
        recon = [dict(id=f"scan-{i}", x=rng.randint(50, 950), y=rng.randint(50, 950),
                      radius=135, active_tick=10+i*35, expire_tick=118+i*35) for i in range(scans)]
        wind = 22 if name == "crosswinds" else 15
        winds = [dict(tick=t, vx=rng.uniform(-wind, wind), vy=rng.uniform(-wind, wind))
                 for t in range(0, 240, 25 if name == "crosswinds" else 49)]
        orders, hidden = [], []
        for i in range(total):
            x, y = rng.randint(30, 970), rng.randint(30, 970)
            near = min(range(count), key=lambda k: dist(sites[k], (x, y)))
            source = near if rng.random() < 0.65 else rng.randrange(count)
            if name == "spokes" and rng.random() < 0.55:
                source = 0
            heavy = rng.random() < (0.65 if name == "freight" else 0.25)
            weight = round(rng.uniform(7.6, 15.9) if heavy else rng.uniform(0.6, 7.5), 1)
            parcel = dict(id=f"pack-{i}", x=x, y=y, hub_id=hubs[source]["id"], weight=weight,
                          priority=rng.choice(["CRITICAL", "URGENT", "URGENT", "STANDARD", "STANDARD"]),
                          base_reward=round(65 + 4*weight + 0.12*dist(sites[source], (x, y)), 1),
                          perishable=rng.random() < 0.35, decay_rate=rng.choice([0.01, 0.02, 0.03]))
            window = rng.randint(18, 49)
            if i < 7*scans:
                hidden.append(dict(parcel, recon_zone_id=recon[i % scans]["id"],
                                   rel_deadline=window, rel_expire=window+23))
            else:
                tick = max(0, rng.randint(-24, 220))
                orders.append(dict(parcel, spawn_tick=tick, deadline_tick=tick+window,
                                   expire_tick=tick+window+23))
        yield dict(id=name, biome="archipelago" if name == "freight" else "unfamiliar",
                   hubs=hubs, fleet_budget=budget, max_fleet_size=14, max_ticks=240,
                   default_fleet=[dict(drone_class="RUNNER", home_hub=hubs[0]["id"])],
                   orders=orders, hidden_orders=hidden, storms=storms, no_fly_zones=nfzs,
                   hub_blackouts=blackouts, recon_zones=recon, wind_schedule=winds)


def run(scenario):
    cfg = SimulationEngine(scenario, record_replay=False).get_init_config()
    draft = SkyFleetController(cfg).select_fleet(cfg)
    fleet, errors = validate_fleet_draft(draft, cfg["fleet_budget"], cfg["max_fleet_size"],
                                         {h["id"] for h in cfg["hubs"]})
    if errors:
        raise ValueError(errors)
    engine = SimulationEngine(scenario, record_replay=False, fleet_draft=fleet)
    bot = SkyFleetController(engine.get_init_config())
    cpu, peak = 0.0, 0.0
    for _ in range(engine.max_ticks):
        obs = engine.get_observation()
        start_cpu, start_wall = time.process_time(), time.perf_counter()
        actions = bot.decide(obs)
        cpu += time.process_time() - start_cpu
        peak = max(peak, time.perf_counter() - start_wall)
        engine.step(actions)
    result = engine.get_score()
    stats = result["stats"]
    incidents = [stats[k] for k in ("crashed_drones", "nfz_violations", "invalid_actions")]
    print(f"{scenario['id']:16} {result['total_score']:7.2f}  "
          f"{stats['delivered_orders']:3}/{stats['total_orders']}  "
          f"{stats['recon_scanned']}/{stats['recon_total']}  "
          f"{incidents}  {cpu:.2f}s  {peak*1000:.1f}ms", flush=True)
    return result["total_score"], not any(incidents) and cpu <= 30 and peak <= 2


if __name__ == "__main__":
    print("Synthetic map      Score  Delivered  Scans  [Crash, NFZ, Invalid]  CPU  Peak tick")
    results = [run(s) for s in scenarios(int(sys.argv[1]) if len(sys.argv) > 1 else 0)]
    scores = [r[0] for r in results]
    print(f"Weighted synthetic score: {0.7*sum(scores)/len(scores) + 0.3*min(scores):.4f}")
    raise SystemExit(int(not all(ok for _, ok in results)))
