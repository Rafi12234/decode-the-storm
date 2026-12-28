"""Online controller regressions using the official engine and in-memory maps."""
import unittest

from skyfleet.helpers import distance
from skyfleet.validator import validate_fleet_draft

if __package__:
    from .test_phase3_simulation import drone, hub, parcel, world, zone
else:
    from test_phase3_simulation import drone, hub, parcel, world, zone


class GeneralizationTests(unittest.TestCase):
    def advance(self, engine, bot):
        actions = bot.decide(engine.get_observation())
        self.assertEqual(engine.step(actions), [], actions)
        self.assertEqual(engine.nfz_violations, 0)
        self.assertFalse(any(d["crashed"] for d in engine.drones))
        return actions

    def test_compact_and_large_drafts_are_valid_without_default(self):
        engine, bot = world(hubs=[hub(), hub("remote", 850), hub("mid", 500)])
        config = engine.get_init_config()
        for budget in (80, 110, 149, 150, 230, 260, 339, 340, 590, 930, 1000, 1700, 2100):
            for size in (1, 2, 3, 6, 12, 14):
                with self.subTest(budget=budget, size=size):
                    draft = bot.select_fleet(dict(config, fleet_budget=budget,
                                                  max_fleet_size=size, default_fleet=[]))
                    _, errors = validate_fleet_draft(draft, budget, size, {"home", "remote", "mid"})
                    self.assertEqual(errors, [])

    def test_first_legal_delivery_tick_is_not_counted_twice(self):
        engine, bot = world(orders=[dict(parcel(x=150), deadline_tick=2, expire_tick=2)])
        for _ in range(3):
            self.advance(engine, bot)
        self.assertEqual(engine.get_score()["stats"]["ontime_orders"], 1)

    def test_crosswind_compensation_and_early_stop(self):
        engine, bot = world(orders=[parcel(x=190)],
                            wind_schedule=[dict(tick=0, vx=0, vy=18)])
        for _ in range(4):
            self.advance(engine, bot)
        aircraft = engine.drones[0]
        self.assertAlmostEqual(aircraft["y"], 500, delta=0.01)
        self.assertGreater(distance(aircraft["x"], aircraft["y"], 190, 500), 18)
        self.assertEqual(self.advance(engine, bot)[0]["type"], "DELIVER")

    def test_recon_sensor_can_reach_a_closed_center(self):
        engine, bot = world(drones=[drone(kind="SCOUT")],
                            no_fly_zones=[zone(440, radius=88)],
                            recon_zones=[dict(id="search", x=440, y=500, radius=120,
                                              active_tick=0, expire_tick=20)])
        for _ in range(22):
            self.advance(engine, bot)
        self.assertEqual(engine.get_score()["stats"]["recon_scanned"], 1)

    def test_long_haul_recharges_at_intermediate_hub(self):
        engine, bot = world(hubs=[hub(), hub("middle", 550)],
                            orders=[dict(parcel(x=945, weight=6), deadline_tick=65)])
        labels = set()
        for _ in range(85):
            actions = self.advance(engine, bot)
            labels.update(a.get("debug_label") for a in actions)
        self.assertIn("stage_to_hub", labels)
        self.assertIn("charge_coordinated", labels)
        self.assertEqual(engine.get_score()["stats"]["ontime_orders"], 1)

    def test_endgame_covers_remaining_ticks_without_a_round_trip(self):
        engine, bot = world(orders=[dict(parcel(x=350), spawn_tick=230,
                                        deadline_tick=239, expire_tick=239)])
        for _ in range(230):
            engine.step([])
        while engine.tick < 240:
            self.advance(engine, bot)
        self.assertEqual(engine.get_score()["stats"]["ontime_orders"], 1)
