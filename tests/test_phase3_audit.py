"""Regression cases for the Phase 3 audit. Exercise actual engine transitions."""

import unittest
from unittest.mock import patch

from bot import SkyFleetController
from skyfleet.engine import SimulationEngine
from skyfleet.validator import validate_fleet_draft

if __package__:
    from .test_phase3_simulation import drone, hub, parcel, world, zone
else:
    from test_phase3_simulation import drone, hub, parcel, world, zone


class AuditTests(unittest.TestCase):
    def step(self, engine, bot):
        actions = bot.decide(engine.get_observation())
        self.assertEqual(engine.step(actions), [], actions)
        self.assertFalse(any(d["crashed"] for d in engine.drones))
        self.assertEqual(engine.nfz_violations, 0)
        return actions

    def test_compact_fleets_can_actually_deliver_heavy_orders(self):
        for budget, slots in [(300, 3), (1000, 2), (150, 1)]:
            with self.subTest(budget=budget, slots=slots):
                scenario = dict(id="compact", max_ticks=240, hubs=[hub()],
                                drones=[drone(kind="SCOUT")], orders=[parcel(220, 12)],
                                fleet_budget=budget, max_fleet_size=slots)
                cfg = SimulationEngine(scenario, record_replay=False).get_init_config()
                draft = SkyFleetController(cfg).select_fleet(cfg)
                self.assertTrue(draft)
                _, errors = validate_fleet_draft(draft, budget, slots, {"home"})
                self.assertEqual(errors, [])
                engine = SimulationEngine(scenario, record_replay=False, fleet_draft=draft)
                bot = SkyFleetController(engine.get_init_config())
                for _ in range(30):
                    self.step(engine, bot)
                self.assertEqual(engine.get_score()["stats"]["delivered_orders"], 1)

    def test_draft_uses_affordable_slots_and_skips_depot(self):
        engine, bot = world(hubs=[hub(), hub("depot", 250, pads=0)])
        config = engine.get_init_config()
        for budget, slots, size in [(80, 1, 1), (110, 1, 1), (2100, 14, 14)]:
            draft = bot.select_fleet(dict(config, fleet_budget=budget, max_fleet_size=slots))
            self.assertEqual(len(draft), size)
            self.assertEqual({d["home_hub"] for d in draft}, {"home"})
            _, errors = validate_fleet_draft(draft, budget, slots, {"home", "depot"})
            self.assertEqual(errors, [])

    def test_zero_pad_depot_is_never_a_charging_destination(self):
        engine, bot = world(hubs=[hub(pads=0), hub("powered", 230)],
                            drones=[drone(battery=38)])
        action, = self.step(engine, bot)
        self.assertEqual((action["type"], action["x"]), ("MOVE", 230))
        for _ in range(6):
            action, = self.step(engine, bot)
            if action["type"] == "CHARGE":
                break
        self.assertEqual(action.get("hub_id"), "powered")
        self.assertEqual(action["type"], "CHARGE")

    def test_return_can_start_even_if_padded_eta_exceeds_tick_limit(self):
        engine, bot = world(drones=[drone(x=250, battery=12)])
        engine.tick = 236
        action, = self.step(engine, bot)
        self.assertEqual((action["type"], action["x"]), ("MOVE", 100))
        for _ in range(3):
            self.step(engine, bot)
        self.assertTrue(bot._at_hub(engine.drones[0], engine.hubs[0]))

    def test_loaded_scout_diverts_in_headwind_and_charges_with_cargo(self):
        engine, bot = world(hubs=[hub(x=250)], drones=[drone(kind="SCOUT")],
                            orders=[parcel(900, 2)], wind_schedule=[
                                dict(tick=0, vx=0, vy=0), dict(tick=1, vx=-18, vy=0)])
        self.assertEqual(engine.step([dict(type="LOAD", drone_id="R", hub_id="home",
                                           order_ids=["box"])]), [])
        engine.drones[0].update(x=400, battery=14)
        action, = self.step(engine, bot)
        self.assertEqual((action["type"], action["x"]), ("MOVE", 250))
        for _ in range(6):
            action, = self.step(engine, bot)
            if action["type"] == "CHARGE":
                break
        self.assertEqual(action["type"], "CHARGE")
        self.assertEqual(engine.drones[0]["cargo"], ["box"])

    def test_airborne_last_resort_does_not_claim_energy_feasibility(self):
        engine, bot = world(hubs=[hub(), hub("closer", 550)], drones=[drone(x=750, battery=5)])
        state = engine.get_observation()
        self.assertIsNone(bot._choose_return_hub(state["drones"][0], state))
        action, = self.step(engine, bot)
        self.assertEqual((action["type"], action["x"]), ("MOVE", 550))

    def test_short_waypoint_is_kept_on_last_active_tick(self):
        engine, bot = world(no_fly_zones=[zone(170, end=8)])
        engine.tick = 8
        state = engine.get_observation()
        route = {"path": [(100, 500), (100, 505), (300, 500)]}
        with patch.object(bot, "_route_plan", return_value=route):
            action = bot._route_move_action(state["drones"][0], 300, 500, state, "test", 0, 0)
        self.assertEqual((action["x"], action["y"]), (100, 505))
        self.assertEqual(engine.step([action]), [])
        self.assertEqual(engine.nfz_violations, 0)

    def test_tailwind_cannot_push_short_step_through_active_boundary(self):
        engine, bot = world(no_fly_zones=[zone(160)], wind_schedule=[dict(tick=0, vx=18, vy=0)])
        state = engine.get_observation()
        # The aimed point is outside the circle. Uncorrected drift reaches x=111.3.
        action = bot._route_move_action(state["drones"][0], 105, 500, state, "test", 0, 0)
        self.assertEqual(engine.step([action]), [])
        self.assertEqual(engine.nfz_violations, 0)

    def test_spare_scout_scans_without_an_order_and_returns(self):
        engine, bot = world(drones=[drone(kind="SCOUT")], recon_zones=[
            dict(id="scan", x=420, y=500, radius=60, active_tick=1, expire_tick=20)])
        for _ in range(25):
            self.step(engine, bot)
        self.assertEqual(engine.get_score()["stats"]["recon_scanned"], 1)
        self.assertTrue(bot._at_hub(engine.drones[0], engine.hubs[0]))

    def test_headwind_cannot_pin_drone_at_the_same_short_waypoint(self):
        engine, bot = world(wind_schedule=[dict(tick=0, vx=-18, vy=0)])
        state = engine.get_observation()
        # The first waypoint is exactly one tick of wind drift away.
        route = {"path": [(100, 500), (106.3, 500), (300, 500)]}
        with patch.object(bot, "_route_plan", return_value=route):
            action = bot._route_move_action(state["drones"][0], 300, 500, state, "test", 0, 0)
        self.assertEqual(engine.step([action]), [])
        self.assertAlmostEqual(engine.drones[0]["x"], 106.3)
