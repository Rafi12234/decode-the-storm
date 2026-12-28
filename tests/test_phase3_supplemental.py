"""Regression coverage for the five supplemental Phase 3 findings."""
import unittest
from bot import SkyFleetController
from skyfleet.helpers import segment_intersects_circle, distance
from test_phase3_simulation import world, hub, drone, zone


class SupplementalTests(unittest.TestCase):
    def test_padding_ring_route_never_cuts_through_real_nfz(self):
        engine, bot = world(hubs=[hub(x=700)], drones=[drone(x=415)],
                            no_fly_zones=[zone(500, radius=80)])
        state = engine.get_observation()
        route = bot._route_plan((415, 500), (700, 500), "RUNNER", 0, state, 0)
        self.assertIsNotNone(route)
        for a, b in zip(route["path"], route["path"][1:]):
            self.assertFalse(segment_intersects_circle(*a, *b, 500, 500, 80))
        for _ in range(20):
            self.assertEqual(engine.step(bot.decide(engine.get_observation())), [])
        self.assertEqual(engine.nfz_violations, 0)

    def test_enclosed_drone_takes_outward_escape(self):
        e, bot = world(hubs=[hub(x=700)], drones=[drone(x=450)],
                       no_fly_zones=[zone(500, radius=80)])
        state = e.get_observation()
        self.assertTrue(bot._nfz_edge_status((450, 500), (700, 500), state, 0, 20)[0])
        route = bot._route_plan((450, 500), (700, 500), "RUNNER", 0, state, 0)
        self.assertIsNotNone(route)
        self.assertLess(route["path"][1][0], 450)
        for _ in range(4):
            d = e.drones[0]
            before = distance(d["x"], d["y"], 500, 500)
            if before > 80:
                break
            e.step(bot.decide(e.get_observation()))
            self.assertGreater(distance(d["x"], d["y"], 500, 500), before)
        self.assertGreater(distance(d["x"], d["y"], 500, 500), 80)

    def test_clipping_storm_does_not_charge_full_leg_multiplier(self):
        e, bot = world()
        state = e.get_observation()
        start, target = (100, 500), (900, 500)
        clear = bot._segment_info(start, target, "RUNNER", 0, state, 0)["energy"]
        state["storms"] = [dict(id="s", x=500, y=550, radius=45, vx=0, vy=0)]
        partial = bot._segment_info(start, target, "RUNNER", 0, state, 0)["energy"]
        self.assertGreater(partial, clear)
        self.assertLess(partial, clear * 1.35)
        state["storms"] = [dict(id="s", x=500, y=500, radius=600, vx=0, vy=0)]
        full = bot._segment_info(start, target, "RUNNER", 0, state, 0)["energy"]
        self.assertGreater(full, partial * 1.4)

    def test_offset_nfz_chain_has_a_real_corridor(self):
        zones = [zone(500, 500, 120), zone(500, 710, 70, name="top"),
                 zone(500, 290, 70, name="bottom")]
        e, bot = world(no_fly_zones=zones)
        route = bot._route_plan((100, 500), (900, 500), "RUNNER", 0, e.get_observation(), 0)
        self.assertIsNotNone(route)
        for a, b in zip(route["path"], route["path"][1:]):
            for z in zones:
                self.assertFalse(segment_intersects_circle(*a, *b, z["x"], z["y"], z["radius"]))

    def test_storm_prediction_matches_engine_at_bounce_and_wind_change(self):
        for x, vx, wind_schedule in [
            (990, 5, [dict(tick=0, vx=16, vy=0)]),
            (500, 0, [dict(tick=0, vx=0, vy=0), dict(tick=1, vx=20, vy=0)]),
            (5, -4, [dict(tick=0, vx=-16, vy=0), dict(tick=3, vx=12, vy=0)]),
        ]:
            with self.subTest(x=x, vx=vx):
                e, bot = world(storms=[dict(id="s", x=x, y=300, vx=vx, vy=0, radius=30)],
                               wind_schedule=wind_schedule)
                state = e.get_observation()
                for t in range(1, 16):
                    e.step([])
                    actual = e.get_observation()["storms"][0]
                    predicted = bot._predict_storm_position(state["storms"][0], state, t)
                    self.assertAlmostEqual(predicted[0], actual["x"], delta=0.01)
                    self.assertAlmostEqual(predicted[1], actual["y"], delta=0.01)
