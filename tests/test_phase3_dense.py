"""Reproducible high-load analogue of the audit map, not a private scenario."""

import random
import time
import unittest

from bot import SkyFleetController
from skyfleet.engine import SimulationEngine
from skyfleet.validator import validate_fleet_draft


def dense_scenario(limit=12):
    rng = random.Random(3118)
    hubs = [dict(id=f"H{i}", x=x, y=y, charge_pads=3)
            for i, (x, y) in enumerate(((150, 150), (850, 150), (150, 850), (850, 850)))]
    jobs = []
    for i in range(205):
        start = rng.randrange(0, 174) if i >= 50 else 0
        jobs.append(dict(id=f"order{i}", hub_id=rng.choice(hubs)["id"], spawn_tick=start,
                         x=rng.randrange(20, 981), y=rng.randrange(20, 981),
                         weight=rng.choice([2, 3, 4, 6, 12]), base_reward=rng.randrange(75, 180),
                         priority=rng.choice(["CRITICAL", "URGENT", "STANDARD"]),
                         deadline_tick=start + 40, expire_tick=start + 75))
    storms = [dict(id=f"storm{i}", x=x, y=y, vx=vx, vy=vy, radius=80)
              for i, (x, y, vx, vy) in enumerate(((330, 240, 1, 2), (690, 620, -2, 1),
                                                  (320, 800, 1, -2)))]
    zones = [dict(id=f"nfz{i}", x=x, y=y, radius=85, warn_tick=0, start_tick=15, end_tick=200)
             for i, (x, y) in enumerate(((500, 200), (430, 510), (740, 700)))]
    return dict(id="dense", biome="mountain_frontier", max_ticks=240,
                fleet_budget=1500, max_fleet_size=limit, hubs=hubs, orders=jobs,
                storms=storms, no_fly_zones=zones,
                recon_zones=[dict(id="zone", x=450, y=850, radius=65, active_tick=25, expire_tick=190)],
                wind_schedule=[dict(tick=0, vx=12, vy=-5), dict(tick=90, vx=-18, vy=2),
                               dict(tick=160, vx=4, vy=12)])


def measure(scenario):
    config = SimulationEngine(scenario, record_replay=False).get_init_config()
    draft = SkyFleetController(config).select_fleet(config)
    _, errors = validate_fleet_draft(draft, config["fleet_budget"], config["max_fleet_size"],
                                     {h["id"] for h in config["hubs"]})
    if errors:
        raise AssertionError(errors)
    engine = SimulationEngine(scenario, record_replay=False, fleet_draft=draft)
    controller = SkyFleetController(engine.get_init_config())
    cpu = peak_wall = 0.0
    for _ in range(engine.max_ticks):
        state = engine.get_observation()
        start = time.process_time()
        wall = time.perf_counter()
        actions = controller.decide(state)
        peak_wall = max(peak_wall, time.perf_counter() - wall)
        cpu += time.process_time() - start
        errors = engine.step(actions)
        if errors:
            raise AssertionError(errors)
    return len(draft), cpu, peak_wall, engine.get_score()["stats"]


class DenseScenarioTests(unittest.TestCase):
    def test_dense_map_respects_cpu_wall_and_safety_limits(self):
        size, cpu, wall, stats = measure(dense_scenario())
        self.assertEqual(size, 12)
        self.assertLessEqual(cpu, 30.0)
        self.assertLessEqual(wall, 2.0)
        self.assertGreater(stats["delivered_orders"], 0)
        for metric in ("crashed_drones", "nfz_violations", "invalid_actions"):
            self.assertEqual(stats[metric], 0, metric)
