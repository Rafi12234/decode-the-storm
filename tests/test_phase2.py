"""Phase 2 checks. Run python -m unittest discover -s tests -p "test_phase2*.py" -v.

Use real engine observations for small, isolated situations and every public
tick. All fixtures are in memory. No organizer or benchmark files are changed.
"""

import json
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path

from bot import SkyFleetController
from skyfleet.engine import SimulationEngine
from skyfleet.helpers import DRONE_SPECS
from skyfleet.validator import validate_fleet_draft


ROOT = Path(__file__).resolve().parents[1]


def hub(name="base", x=100, y=300, pads=2):
    return dict(id=name, x=x, y=y, charge_pads=pads)


def drone(name="R", kind="RUNNER", **kwargs):
    return dict(id=name, drone_class=kind, home_hub="base", **kwargs)


def order(name="parcel", x=200, **changes):
    data = dict(id=name, x=x, y=300, hub_id="base", priority="STANDARD",
                weight=2, spawn_tick=0, deadline_tick=50, expire_tick=80,
                base_reward=100, perishable=False, decay_rate=0)
    data.update(changes)
    return data


def setup_world(**changes):
    scenario = dict(id="synthetic", hubs=[hub()], drones=[drone()], orders=[])
    scenario.update(changes)
    engine = SimulationEngine(scenario, record_replay=False)
    return engine, SkyFleetController(engine.get_init_config())


def plan(bot, state):
    # These tests deliberately mutate weather/battery at the same tick.
    # The controller clears these caches at the start of each decide() call.
    bot.task_plan_cache = {}
    bot.route_cache = {}
    hubs = {h["id"]: h for h in state["hubs"]}
    return bot._task_plan(state["drones"][0], state["orders"][0], state, hubs)


def advance(engine, bot):
    actions = bot.decide(engine.get_observation())
    errors = engine.step(actions)
    if errors:
        raise AssertionError(errors)
    return actions


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.bot = setup_world(hubs=[hub(), hub("east", 800)])
        self.config = self.engine.get_init_config()

    def draft(self, **changes):
        config = dict(self.config, **changes)
        before = deepcopy(config)
        draft = self.bot.select_fleet(config)
        self.assertEqual(config, before)
        self.assertIs(type(draft), list)
        _, errors = validate_fleet_draft(draft, config["fleet_budget"],
                                         config["max_fleet_size"], {h["id"] for h in config["hubs"]})
        self.assertEqual(errors, [])
        return draft

    def test_budget_and_size_boundaries(self):
        # 340 is exactly one of each class. Smaller budgets can legally use None.
        for budget in (340, 341, 500, 800, 1000, 1050, 1100, 1500):
            for limit in (3, 5, 8, 14):
                with self.subTest(budget=budget, limit=limit):
                    draft = self.draft(fleet_budget=budget, max_fleet_size=limit)
                    self.assertEqual({d["drone_class"] for d in draft}, set(DRONE_SPECS))

    def test_small_budget_legal_fallback(self):
        config = dict(self.config, fleet_budget=110, max_fleet_size=1)
        draft = self.bot.select_fleet(config)
        if draft is None:
            draft = config["default_fleet"]
        _, errors = validate_fleet_draft(draft, 110, 1, {"base", "east"})
        self.assertEqual(errors, [])

    def test_deterministic_and_independent_of_map_id(self):
        first = self.draft()
        self.assertEqual(first, self.draft(scenario_id="unseen-7"))
        self.assertEqual(first, self.draft(hubs=self.config["hubs"][::-1]))

    def test_biome_affects_heavy_capacity(self):
        def heavy(biome):
            return sum(d["drone_class"] == "HEAVY" for d in self.draft(biome=biome, fleet_budget=1100))
        self.assertGreater(heavy("mountain_frontier"), heavy("valley"))

    def test_recon_affects_scout_count_and_home(self):
        zones = [dict(id="zone", x=830, y=310, radius=60, active_tick=10, expire_tick=120)]
        scouts = [d for d in self.draft(initial_recon_zones=zones) if d["drone_class"] == "SCOUT"]
        self.assertGreater(len(scouts), sum(d["drone_class"] == "SCOUT" for d in self.draft()))
        self.assertEqual(scouts[0]["home_hub"], "east")

    def test_pad_capacity_changes_distribution(self):
        for bigger in ("base", "east"):
            hubs = [dict(h, charge_pads=4 if h["id"] == bigger else 1) for h in self.config["hubs"]]
            counts = Counter(d["home_hub"] for d in self.draft(hubs=hubs))
            self.assertGreater(counts[bigger], sum(counts.values()) / 2)


class AuctionTests(unittest.TestCase):
    def test_later_drone_can_win_without_duplicate_claims(self):
        engine, bot = setup_world(drones=[drone("far", x=440), drone("near")], orders=[order()])
        actions = advance(engine, bot)
        self.assertEqual([a["drone_id"] for a in actions if a["type"] == "LOAD"], ["near"])
        self.assertEqual(bot.assignments, {})

    def test_tie_breaking_is_independent_of_order_and_drone_iteration(self):
        drones = [drone("A"), drone("B")]
        orders = [order("a"), order("b")]
        for ds in (drones, drones[::-1]):
            for jobs in (orders, orders[::-1]):
                engine, bot = setup_world(drones=ds, orders=jobs)
                loads = {a["drone_id"]: a["order_ids"] for a in advance(engine, bot)}
                self.assertEqual(loads, {"A": ["a"], "B": ["b"]})

    def test_priority_reward_deadline_distance_and_freshness(self):
        for label, change in (
            ("priority", dict(priority="URGENT")),
            ("reward", dict(base_reward=150)),
            ("travel", dict(x=150)),
            ("deadline", dict(deadline_tick=1)),
            ("decay", dict(perishable=True, decay_rate=.05)),
        ):
            with self.subTest(factor=label):
                expected = "original" if label in ("deadline", "decay") else "changed"
                # Give the lower-valued job the lexicographically earlier ID.
                jobs = [order("original"), order("changed", **change)]
                for job in jobs:
                    job["id"] = "z" if job["id"] == expected else "a"
                engine, bot = setup_world(orders=jobs)
                self.assertEqual(advance(engine, bot)[0]["order_ids"], ["z"])

    def test_high_reward_cannot_override_payload(self):
        engine, bot = setup_world(orders=[order("large", priority="CRITICAL", weight=8),
                                          order("small", weight=1)])
        self.assertEqual(advance(engine, bot)[0]["order_ids"], ["small"])

    def test_assignment_survives_new_competition(self):
        engine, bot = setup_world(drones=[drone(x=360)], orders=[
            order("first"), order("better", spawn_tick=1, priority="CRITICAL")])
        advance(engine, bot)
        self.assertEqual(bot.assignments, {"R": "first"})
        advance(engine, bot)
        self.assertEqual(bot.assignments, {"R": "first"})

    def test_lost_or_infeasible_reservations_are_released(self):
        for reason in ("disappeared", "expired", "claimed", "crashed", "too_heavy", "battery"):
            with self.subTest(reason=reason):
                engine, bot = setup_world(drones=[drone(x=360)], orders=[order()])
                advance(engine, bot)
                self.assertEqual(bot.assignments, {"R": "parcel"})
                state = engine.get_observation()
                d, o = state["drones"][0], state["orders"][0]
                if reason == "disappeared":
                    state["orders"].clear()
                elif reason == "expired":
                    o["expire_tick"] = state["tick"]
                elif reason == "claimed":
                    o.update(status="LOADED", assigned_drone="other")
                elif reason == "crashed":
                    d["crashed"] = True
                elif reason == "too_heavy":
                    o["weight"] = 12
                else:
                    d["battery"] = 2
                actions = bot.decide(state)
                self.assertEqual(bot.assignments, {})
                if reason == "crashed":
                    self.assertEqual(actions, [])

    def test_cargo_before_new_work(self):
        engine, bot = setup_world(orders=[order("first", x=115),
                                          order("new", spawn_tick=1, priority="CRITICAL")])
        self.assertEqual(advance(engine, bot)[0]["order_ids"], ["first"])
        action = advance(engine, bot)[0]
        self.assertEqual((action["type"], action["order_id"]), ("DELIVER", "first"))
        self.assertEqual(advance(engine, bot)[0]["order_ids"], ["new"])


class DispatchTests(unittest.TestCase):
    def test_payload_boundaries_for_all_classes(self):
        for kind, spec in DRONE_SPECS.items():
            for extra in (0, .001):
                with self.subTest(kind=kind, extra=extra):
                    engine, bot = setup_world(drones=[drone(kind=kind)],
                                              orders=[order(weight=spec["max_payload"] + extra)])
                    self.assertEqual(advance(engine, bot)[0]["type"] == "LOAD", extra == 0)

    def test_energy_includes_pickup_payload_return_and_reserve(self):
        # Runner at x=221, pickup x=100, destination x=248. The direct legs
        # to the relevant radii are 96, 128 and 123 units at speed 32.
        engine, bot = setup_world(drones=[drone(x=221)], orders=[order(x=248, weight=5)])
        state = engine.get_observation()
        initial_plan = plan(bot, state)
        self.assertIsNotNone(initial_plan)
        required = initial_plan["energy_required"]
        self.assertGreater(required, 0.0)
        # The exact Phase 3 estimate includes route waypoints and safety
        # margins; test the admission boundary instead of Phase 2's old formula.
        state["drones"][0]["battery"] = required - .001
        self.assertIsNone(plan(bot, state))
        state["drones"][0]["battery"] = required
        self.assertIsNotNone(plan(bot, state))

    def test_outbound_only_battery_is_rejected(self):
        engine, bot = setup_world(drones=[drone(battery=40)], orders=[order(x=500)])
        self.assertEqual(advance(engine, bot)[0]["type"], "CHARGE")

    def test_expired_and_unreturnable_jobs_are_rejected(self):
        for kwargs in (dict(orders=[order(x=350, deadline_tick=2, expire_tick=3)]),
                       dict(orders=[order(x=350)], max_ticks=15)):
            with self.subTest(kwargs=kwargs):
                engine, bot = setup_world(**kwargs)
                self.assertIsNone(plan(bot, engine.get_observation()))

    def test_visible_nfz_allows_a_feasible_rerouted_mission(self):
        for start in (0, 4, 9):
            # Phase 3 should keep a mission feasible when its loaded/return
            # legs can be safely routed around a visible or upcoming NFZ.
            zone = dict(id="zone", x=170, y=300, radius=15, warn_tick=0, start_tick=start, end_tick=40)
            engine, bot = setup_world(orders=[order(x=240)], no_fly_zones=[zone])
            with self.subTest(start=start):
                self.assertIsNotNone(plan(bot, engine.get_observation()))

    def test_storm_energy_and_headwind_eta(self):
        engine, bot = setup_world(orders=[order(x=350)])
        state = engine.get_observation()
        calm_state = dict(state, wind=dict(vx=0.0, vy=0.0), wind_forecast=[])
        headwind_state = dict(state, wind=dict(vx=-18.0, vy=0.0), wind_forecast=[])
        calm = plan(bot, calm_state)
        wind = plan(bot, headwind_state)
        self.assertGreater(wind["delivery_tick"], calm["delivery_tick"])
        storm = dict(x=200, y=300, radius=30)
        storm_state = dict(
            state, wind=dict(vx=0.0, vy=0.0), wind_forecast=[],
            storms=[storm],
        )
        storm_state["drones"][0]["battery"] = calm["energy_required"] + 1
        self.assertIsNone(plan(bot, storm_state))

    def test_pickup_at_dock_edge_must_still_allow_delivery_before_expiry(self):
        # At tick 40 a Heavy is docked 24 units left of the hub. The drop is
        # 20 units right. LOAD + two 22-unit MOVEs + DELIVER needs four ticks.
        engine, bot = setup_world(drones=[drone(kind="HEAVY", x=76)],
                                  orders=[order(x=120, weight=10, deadline_tick=32, expire_tick=42)])
        for _ in range(40):
            engine.step([])
        self.assertNotEqual(advance(engine, bot)[0]["type"], "LOAD",
                            "Latest legal delivery is tick 42, earliest possible is tick 43")


class RecoveryTests(unittest.TestCase):
    def blackout(self, battery):
        outage = dict(id="off", hub_id="base", warn_tick=0, start_tick=15, end_tick=45)
        engine, bot = setup_world(hubs=[hub(), hub("east", 260)], drones=[drone(battery=battery)],
                                  hub_blackouts=[outage])
        for _ in range(15):
            engine.step([])
        return engine, bot

    def test_powered_alternative_when_reachable(self):
        engine, bot = self.blackout(50)
        for _ in range(6):
            advance(engine, bot)
        self.assertEqual(engine.drones[0]["status"], "CHARGING")
        self.assertGreater(engine.drones[0]["battery"], 45)

    def test_docked_drone_should_wait_if_alternative_is_unreachable(self):
        engine, bot = self.blackout(4)
        # IDLE at a dock is free. The online hub is five moves away.
        for _ in range(4):
            advance(engine, bot)
        self.assertFalse(engine.drones[0]["crashed"], engine.events)
        self.assertEqual(engine.drones[0]["battery"], 4)

    def test_docked_drone_resumes_charging_when_power_returns(self):
        engine, bot = self.blackout(4)
        for _ in range(31):
            engine.step([])
        self.assertEqual(advance(engine, bot)[0]["type"], "CHARGE")
        self.assertEqual(engine.drones[0]["battery"], 13)


class PublicMapTests(unittest.TestCase):
    def test_every_tick_has_unique_claims_valid_actions_and_safe_fleet(self):
        paths = sorted((ROOT / "scenarios").glob("pub_*.json"))
        self.assertEqual(len(paths), 4)
        for path in paths:
            with self.subTest(scenario=path.stem):
                data = json.loads(path.read_text(encoding="utf-8"))
                config = SimulationEngine(data, record_replay=False).get_init_config()
                draft = SkyFleetController(config).select_fleet(config)
                self.assertIs(type(draft), list)
                engine = SimulationEngine(data, record_replay=False, fleet_draft=draft)
                bot = SkyFleetController(engine.get_init_config())
                loaded, delivered = set(), set()
                for tick in range(240):
                    before = engine.get_observation()
                    actions = advance(engine, bot)
                    self.assertIs(type(actions), list)
                    ids = [a["drone_id"] for a in actions]
                    self.assertEqual(len(ids), len(set(ids)), tick)
                    claims = list(bot.assignments.values())
                    claims.extend(oid for sequence in bot.batch_assignments.values() for oid in sequence)
                    weights = {o["id"]: o["weight"] for o in before["orders"]}
                    capacities = {d["id"]: d["max_payload"] for d in before["drones"]}
                    for action in actions:
                        if action["type"] == "LOAD":
                            # Phase 4 permits two-order batches and same-tick relays.
                            # Both parcels must be distinct and fit the drone's capacity.
                            self.assertIn(len(action["order_ids"]), (1, 2))
                            self.assertLessEqual(
                                sum(weights[oid] for oid in action["order_ids"]),
                                capacities[action["drone_id"]] + 1e-6,
                            )
                            claims.extend(action["order_ids"])
                            loaded.update(action["order_ids"])
                        elif action["type"] == "DELIVER":
                            delivered.add(action["order_id"])
                    self.assertEqual(len(claims), len(set(claims)), tick)
                self.assertTrue(delivered)
                self.assertEqual(loaded, delivered)
                stats = engine.get_score()["stats"]
                for metric in ("crashed_drones", "nfz_violations", "invalid_actions"):
                    self.assertEqual(stats[metric], 0, metric)
