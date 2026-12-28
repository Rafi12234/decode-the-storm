"""Phase 3 simulator trips, hazard forecasts, return energy and pad contention."""

import math
import unittest
from collections import Counter

from bot import SkyFleetController
from skyfleet.engine import SimulationEngine
from skyfleet.helpers import HUB_DOCK_RADIUS, segment_intersects_circle


def hub(name="home", x=100, pads=1):
    return dict(id=name, x=x, y=500, charge_pads=pads)


def drone(name="R", kind="RUNNER", **changes):
    return dict(id=name, drone_class=kind, home_hub="home", **changes)


def parcel(x=450, weight=3):
    return dict(id="box", hub_id="home", x=x, y=500, weight=weight,
                priority="URGENT", spawn_tick=0, deadline_tick=55,
                expire_tick=85, base_reward=120)


def world(**changes):
    scenario = dict(id="phase3_fixture", max_ticks=240, hubs=[hub()],
                    drones=[drone()], orders=[])
    scenario.update(changes)
    engine = SimulationEngine(scenario, record_replay=False)
    return engine, SkyFleetController(engine.get_init_config())


def zone(x, y=500, radius=50, start=0, end=180, name="restricted"):
    return dict(id=name, x=x, y=y, radius=radius, warn_tick=max(0, start - 15),
                start_tick=start, end_tick=end)


def outage(name="home", start=15, end=32):
    return dict(id="blackout", hub_id=name, warn_tick=max(0, start - 15),
                start_tick=start, end_tick=end)


class FlightTests(unittest.TestCase):
    def advance(self, engine, controller):
        tick = engine.tick
        actions = controller.decide(engine.get_observation())
        self.assertIs(type(actions), list)
        ids = [a["drone_id"] for a in actions]
        self.assertEqual(len(ids), len(set(ids)), tick)
        requests = Counter(a["hub_id"] for a in actions if a["type"] == "CHARGE")
        for h in engine.hubs:
            self.assertLessEqual(requests[h["id"]], h["charge_pads"], (tick, requests))
        for action in actions:
            if action["type"] == "MOVE":
                for axis in ("x", "y"):
                    self.assertTrue(0 <= action[axis] <= 1000, (tick, action))
        self.assertEqual(engine.step(actions), [], (tick, actions))
        self.assertEqual(engine.nfz_violations, 0, (tick, engine.events[-3:]))
        self.assertFalse(any(d["crashed"] for d in engine.drones), (tick, engine.events[-3:]))
        return {a["drone_id"]: a for a in actions}

    def complete_trip(self, **changes):
        engine, bot = world(orders=[parcel()], **changes)
        trace = []
        for _ in range(100):
            actions = self.advance(engine, bot)
            d = engine.drones[0]
            trace.append((actions.get("R", {}).get("type", "IDLE"), d["x"], d["y"]))
            if d["status"] == "CHARGING" and engine.get_score()["stats"]["delivered_orders"]:
                break
        self.assertEqual(engine.get_score()["stats"]["delivered_orders"], 1, trace[-6:])
        self.assertEqual(d["status"], "CHARGING", trace[-6:])
        self.assertLessEqual(math.hypot(d["x"] - 100, d["y"] - 500), HUB_DOCK_RADIUS)
        return trace

    def test_real_detour_delivers_and_returns_around_active_zone(self):
        trace = self.complete_trip(no_fly_zones=[zone(275)])
        self.assertTrue(any(abs(y - 500) > 50 for _, _, y in trace))

    def test_warning_becomes_active_during_trip(self):
        self.complete_trip(no_fly_zones=[zone(300, start=6)])

    def test_crosswind_change_midflight_is_safe_and_repeatable(self):
        schedule = [dict(tick=0, vx=0, vy=12), dict(tick=6, vx=-8, vy=-14),
                    dict(tick=15, vx=10, vy=5)]
        first = self.complete_trip(wind_schedule=schedule)
        self.assertEqual(first, self.complete_trip(wind_schedule=schedule))

    def test_stationary_storm_does_not_prevent_attainable_delivery(self):
        self.complete_trip(storms=[dict(id="storm", x=275, y=500, radius=48)])

    def test_blocked_drop_becomes_available_after_closure(self):
        engine, bot = world(orders=[parcel(x=260)], no_fly_zones=[zone(260, end=8)])
        for _ in range(9):
            self.advance(engine, bot)
            self.assertEqual(engine.drones[0]["cargo"], [])
        for _ in range(25):
            self.advance(engine, bot)
        self.assertEqual(engine.get_score()["stats"]["delivered_orders"], 1)

    def test_unsafe_mission_charges_before_loading_then_completes(self):
        engine, bot = world(orders=[parcel()], drones=[drone(battery=19)])
        first = self.advance(engine, bot)
        self.assertEqual(first["R"]["type"], "CHARGE")
        for _ in range(60):
            self.advance(engine, bot)
        self.assertEqual(engine.get_score()["stats"]["delivered_orders"], 1)

    def test_lowest_ratio_wins_even_with_more_absolute_energy(self):
        engine, bot = world(drones=[drone("scout", "SCOUT", battery=25),
                                    drone("heavy", "HEAVY", battery=31)])
        actions = self.advance(engine, bot)
        self.assertEqual(actions["heavy"]["type"], "CHARGE")
        self.assertEqual(actions["scout"]["type"], "IDLE")
        self.assertEqual(engine.drones[1]["battery"], 40)

    def test_tied_pad_requests_use_id_then_rebalance_next_tick(self):
        for order in (("B", "A"), ("A", "B")):
            with self.subTest(order=order):
                engine, bot = world(drones=[drone(name, battery=35) for name in order])
                self.assertEqual(self.advance(engine, bot)["A"]["type"], "CHARGE")
                self.assertEqual(self.advance(engine, bot)["B"]["type"], "CHARGE")

    def test_pad_capacity_is_enforced_independently_at_two_hubs(self):
        fleet = [drone(str(i), x=100 if i < 2 else 800, battery=15 + i) for i in range(5)]
        engine, bot = world(hubs=[hub(), hub("far", 800, 2)], drones=fleet)
        actions = self.advance(engine, bot)
        charged = {key for key, action in actions.items() if action["type"] == "CHARGE"}
        self.assertEqual(charged, {"0", "2", "3"})

    def test_arriving_drones_split_equivalent_single_pad_hubs(self):
        engine, bot = world(hubs=[hub(), hub("east", 900)],
                            drones=[drone("one", x=500), drone("two", x=500)])
        actions = self.advance(engine, bot)
        self.assertEqual({a["x"] for a in actions.values() if a["type"] == "MOVE"}, {100, 900})

    def test_wait_through_outage_and_resume_on_first_powered_tick(self):
        engine, bot = world(hubs=[hub(), hub("east", 900)], hub_blackouts=[outage()],
                            drones=[drone(battery=4)])
        # The test starts with the drone docked at the onset of the outage.
        for _ in range(15):
            engine.step([])
        while engine.tick <= 32:
            self.assertEqual(self.advance(engine, bot)["R"]["type"], "IDLE")
            self.assertEqual(engine.drones[0]["battery"], 4)
        self.assertEqual(self.advance(engine, bot)["R"]["type"], "CHARGE")
        self.assertEqual(engine.drones[0]["battery"], 13)


class PlanningBoundaryTests(unittest.TestCase):
    def test_warning_and_restoration_boundaries_match_live_hub_state(self):
        engine, bot = world(hub_blackouts=[outage()])
        state = engine.get_observation()
        h = state["hubs"][0]
        for tick in range(34):
            actual = engine.get_observation()["hubs"][0]["power_status"] != "OUTAGE"
            self.assertEqual(bot._hub_power_available_at(h, tick, state), actual, tick)
            engine.step([])

    def test_power_warning_at_one_hub_does_not_disable_another(self):
        engine, bot = world(hubs=[hub(), hub("other", 900)], hub_blackouts=[outage()])
        state = engine.get_observation()
        self.assertTrue(bot._hub_power_available_at(state["hubs"][1], 20, state))

    def test_unreachable_powered_hub_is_not_an_airborne_fallback(self):
        engine, bot = world(drones=[drone(x=750, battery=5)])
        state = engine.get_observation()
        self.assertIsNone(bot._choose_return_hub(state["drones"][0], state))

    def test_storm_prediction_tracks_engine_drift_and_reflection(self):
        for x, vx, wind in ((300, 3, 10), (995, 3, 0)):
            with self.subTest(x=x):
                engine, bot = world(storms=[dict(id="cell", x=x, y=300, vx=vx, vy=2, radius=30)],
                                    wind_schedule=[dict(tick=0, vx=wind, vy=0)])
                state = engine.get_observation()
                for tick in range(1, 11):
                    engine.step([])
                    observed = engine.get_observation()["storms"][0]
                    px, py = bot._predict_storm_position(state["storms"][0], state, tick)
                    self.assertAlmostEqual(px, observed["x"], places=3)
                    self.assertAlmostEqual(py, observed["y"], places=3)

    def test_warned_surge_envelope_contains_future_storm_footprint(self):
        storm = dict(id="cell", x=400, y=300, radius=25, vx=2, vy=-1,
                     surges=[dict(warn_tick=0, start_tick=10, end_tick=30, surge_radius=95)])
        engine, bot = world(storms=[storm])
        state = engine.get_observation()
        envelope = bot._storm_envelopes(state, 0, 20)[0]
        for _ in range(20):
            engine.step([])
            actual = engine.get_observation()["storms"][0]
            offset = math.hypot(actual["x"] - envelope["x"], actual["y"] - envelope["y"])
            self.assertLessEqual(offset + actual["radius"], envelope["radius"] + 1e-6, engine.tick)

    def test_wind_changes_take_effect_at_the_forecast_tick(self):
        schedule = [dict(tick=0, vx=4, vy=2), dict(tick=5, vx=-12, vy=0),
                    dict(tick=20, vx=2, vy=-7)]
        engine, bot = world(wind_schedule=schedule)
        state = engine.get_observation()
        for tick in range(21):
            self.assertEqual(bot._wind_for_tick(state, tick), engine.get_observation()["wind"], tick)
            engine.step([])

    def test_routes_remain_safe_after_zone_appears_then_expires(self):
        engine, bot = world(no_fly_zones=[zone(350, start=20, end=40)])
        for tick in range(42):
            if tick in (0, 20, 41):
                state = engine.get_observation()
                route = bot._route_plan((100, 500), (600, 500), "RUNNER", 0, state, tick)
                self.assertIsNotNone(route)
                if tick == 20:
                    for a, b in zip(route["path"], route["path"][1:]):
                        self.assertFalse(segment_intersects_circle(*a, *b, 350, 500, 50))
                else:
                    self.assertEqual(len(route["path"]), 2)
            engine.step([])

    def test_multiple_active_zones_clear_every_edge(self):
        zones = [zone(315, 480, 65), zone(590, 520, 65, name="second")]
        engine, bot = world(no_fly_zones=zones)
        route = bot._route_plan((100, 500), (800, 500), "RUNNER", 0, engine.get_observation(), 0)
        self.assertIsNotNone(route)
        for a, b in zip(route["path"], route["path"][1:]):
            for z in zones:
                self.assertFalse(segment_intersects_circle(*a, *b, z["x"], z["y"], z["radius"]))

    def test_energy_estimate_distinguishes_payload_and_drone_class(self):
        engine, bot = world()
        state = engine.get_observation()
        for kind, payload in (("SCOUT", 4), ("RUNNER", 7.5), ("HEAVY", 16)):
            with self.subTest(kind=kind):
                empty = bot._route_plan((100, 500), (380, 500), kind, 0, state, 0)
                loaded = bot._route_plan((100, 500), (380, 500), kind, payload, state, 0)
                self.assertGreater(loaded["energy"], empty["energy"])
                self.assertEqual(loaded["eta"], empty["eta"])

    def test_exact_docking_radius_needs_no_movement(self):
        engine, bot = world()
        state = engine.get_observation()
        for delta in (0, 1):
            start = (100 + HUB_DOCK_RADIUS + delta, 500)
            route = bot._route_plan(start, (100, 500), "RUNNER", 0, state, 0, HUB_DOCK_RADIUS)
            self.assertEqual(route["eta"] == 0, delta == 0)
            self.assertEqual(route["energy"] == 0, delta == 0)
