"""Run the 40 deferred Phase 2 cases against the current controller.

From the repo root: python -m unittest discover -s tests -p "test_phase3_wind.py" -v
Each case simulates all 240 ticks. Only the in-memory wind schedule changes.
"""

import json
import unittest
from pathlib import Path

if __package__:
    from .stress_phase2_wind import simulate, variants
else:  # unittest discover -s tests
    from stress_phase2_wind import simulate, variants


SCENARIOS = Path(__file__).resolve().parents[1] / "scenarios"
MAPS = (
    "pub_01_valley_ops",
    "pub_02_gale_corridor",
    "pub_03_cold_chain_surge",
    "pub_04_frontier_relay",
)
MODES = (
    "inverted", "rotate_ccw", "rotate_cw", "hold_initial", "mirror_x",
    "west", "east", "north", "south", "swap_axes",
)


class WindSafetyTests(unittest.TestCase):
    """Run each combination separately, including the 12 prior incident cases."""


def wind_case(map_id, mode):
    def test(self):
        scenario = json.loads((SCENARIOS / (map_id + ".json")).read_text(encoding="utf-8"))
        self.assertEqual(scenario["id"], map_id)
        self.assertEqual(scenario["max_ticks"], 240)
        schedule = scenario["wind_schedule"]
        first = schedule[0]["vx"], schedule[0]["vy"]
        for entry in schedule:
            x, y = variants(entry["vx"], entry["vy"], first)[mode]
            entry.update(vx=x, vy=y)
        stats = simulate(scenario)
        incidents = {k: stats[k] for k in ("crashed_drones", "nfz_violations", "invalid_actions")}
        self.assertFalse(any(incidents.values()), incidents)
        # A fleet that never takes off cannot satisfy the safety test by doing nothing.
        self.assertGreater(stats["delivered_orders"], 0)
    return test


for scenario_id in MAPS:
    for wind_mode in MODES:
        name = f"test_{scenario_id}_{wind_mode}"
        setattr(WindSafetyTests, name, wind_case(scenario_id, wind_mode))
