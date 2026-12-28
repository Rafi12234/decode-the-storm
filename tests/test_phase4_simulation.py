"""Detailed Phase 4 simulator trips and boundary tests.

Exercises real SimulationEngine transitions for reconnaissance, perishable
freshness continuity, multi-order batching, relay handoffs, charging-pad
coordination, per-tick reassessment and determinism.
"""

from __future__ import annotations

import math
import unittest
from collections import Counter

from bot import SkyFleetController
from skyfleet.engine import SimulationEngine
from skyfleet.helpers import HUB_DOCK_RADIUS, PERISHABLE_MIN_FRESHNESS


def hub(name="H1", x=100, y=500, pads=2):
    return dict(id=name, x=x, y=y, charge_pads=pads)


def drone(name="D01_R", kind="RUNNER", home="H1", **changes):
    return dict(id=name, drone_class=kind, home_hub=home, **changes)


def parcel(oid="O1", x=300, y=500, hub_id="H1", **changes):
    order = dict(
        id=oid, hub_id=hub_id, x=x, y=y, weight=2.0,
        priority="STANDARD", spawn_tick=0, deadline_tick=100,
        expire_tick=150, base_reward=120.0, perishable=False, decay_rate=0.0,
    )
    order.update(changes)
    return order


def hidden_parcel(oid="HO1", recon_zone_id="R1", x=300, y=500, hub_id="H1", **changes):
    order = dict(
        id=oid, recon_zone_id=recon_zone_id, hub_id=hub_id, x=x, y=y,
        weight=2.0, priority="URGENT", rel_deadline=45, rel_expire=85,
        base_reward=160.0, perishable=False, decay_rate=0.0,
    )
    order.update(changes)
    return order


def recon_zone(zid="R1", x=450, y=500, radius=15, active_tick=0, expire_tick=120):
    return dict(
        id=zid, x=x, y=y, radius=radius,
        active_tick=active_tick, expire_tick=expire_tick,
    )


def nfz(x, y=500, radius=55, start=0, end=180, name="NFZ1"):
    return dict(
        id=name, x=x, y=y, radius=radius,
        warn_tick=max(0, start - 15), start_tick=start, end_tick=end,
    )


def outage(hub_id="H1", start=0, end=60, name="B1"):
    return dict(
        id=name, hub_id=hub_id, warn_tick=max(0, start - 15),
        start_tick=start, end_tick=end,
    )


def world(**changes):
    scenario = dict(
        id="phase4_fixture", max_ticks=240,
        hubs=[hub("H1", 100, 500, 2)],
        drones=[drone()],
        orders=[],
    )
    scenario.update(changes)
    engine = SimulationEngine(scenario, record_replay=False)
    return engine, SkyFleetController(engine.get_init_config())


class Phase4EngineTestCase(unittest.TestCase):
    """Base assertion harness verifying strict per-tick simulation invariants."""

    def advance(self, engine: SimulationEngine, controller: SkyFleetController) -> dict[str, dict]:
        tick = engine.tick
        actions = controller.decide(engine.get_observation())
        self.assertIs(type(actions), list, f"tick {tick}: decide() must return a plain list")
        ids = [a["drone_id"] for a in actions]
        self.assertEqual(len(ids), len(set(ids)), f"tick {tick}: duplicate drone actions {ids}")

        requests = Counter(a["hub_id"] for a in actions if a["type"] == "CHARGE")
        for h in engine.hubs:
            self.assertLessEqual(
                requests[h["id"]], h["charge_pads"],
                f"tick {tick}: charge requests exceeded pads ({requests})",
            )

        for action in actions:
            if action["type"] == "MOVE":
                for axis in ("x", "y"):
                    self.assertTrue(
                        0.0 <= float(action[axis]) <= 1000.0,
                        f"tick {tick}: out-of-bounds MOVE {action}",
                    )

        errors = engine.step(actions)
        self.assertEqual(errors, [], f"tick {tick}: engine errors {errors} for {actions}")
        self.assertEqual(engine.nfz_violations, 0, f"tick {tick}: NFZ violation {engine.events[-3:]}")
        self.assertFalse(
            any(d["crashed"] for d in engine.drones),
            f"tick {tick}: drone crash {engine.events[-3:]}",
        )
        return {a["drone_id"]: a for a in actions}


class ReconSimulationTests(Phase4EngineTestCase):
    def test_scout_scans_active_zone_using_sensor_radius_and_delivers_revealed_order(self):
        rz = recon_zone("R1", x=480, y=500, radius=10, active_tick=0, expire_tick=120)
        ho = hidden_parcel("HO1", "R1", x=280, y=500, hub_id="H1")
        engine, bot = world(
            drones=[drone("D01_S", "SCOUT")],
            recon_zones=[rz],
            hidden_orders=[ho],
        )
        max_x_before_scan = 0.0
        scanned_tick = None
        for _ in range(80):
            self.advance(engine, bot)
            d = engine.drones[0]
            if scanned_tick is None:
                max_x_before_scan = max(max_x_before_scan, d["x"])
                if engine.recon_zones[0]["scanned"]:
                    scanned_tick = engine.tick - 1
            if engine.get_score()["stats"]["delivered_orders"] == 1 and d["status"] in ("CHARGING", "DOCKED"):
                break

        self.assertIsNotNone(scanned_tick)
        # Scout sensor_radius is 160; it should scan near x=320 rather than flying to center x=480.
        self.assertLess(max_x_before_scan, 410.0)
        self.assertIn("R1", bot.recon_completed_zones)
        self.assertNotIn("D01_S", bot.recon_assignments)
        self.assertEqual(engine.get_score()["stats"]["recon_scanned"], 1)
        self.assertEqual(engine.get_score()["stats"]["delivered_orders"], 1)

    def test_future_recon_waits_stages_scans_at_activation_and_delivers(self):
        rz = recon_zone("R_FUT", x=460, y=500, radius=12, active_tick=25, expire_tick=90)
        ho = hidden_parcel("HO_FUT", "R_FUT", x=240, y=500, hub_id="H1")
        engine, bot = world(
            drones=[drone("D01_S", "SCOUT")],
            recon_zones=[rz],
            hidden_orders=[ho],
        )
        labels = []
        for _ in range(90):
            acts = self.advance(engine, bot)
            labels.append((engine.tick - 1, acts.get("D01_S", {}).get("debug_label")))
            if engine.get_score()["stats"]["delivered_orders"] == 1:
                break

        early_labels = [lbl for t, lbl in labels if t < 15]
        self.assertIn("recon_wait_window", early_labels)
        self.assertTrue(engine.recon_zones[0]["scanned"])
        self.assertGreaterEqual(engine.recon_zones[0]["scanned_tick"], 25)
        self.assertLessEqual(engine.recon_zones[0]["scanned_tick"], 32)
        self.assertEqual(engine.get_score()["stats"]["delivered_orders"], 1)

    def test_docked_scout_already_within_sensor_radius_scans_on_activation_tick(self):
        # Hub is at (100, 500), zone at (240, 500) -> distance 140 <= scout sensor_radius 160.
        rz = recon_zone("R_NEAR", x=240, y=500, radius=10, active_tick=10, expire_tick=60)
        engine, bot = world(drones=[drone("D01_S", "SCOUT")], recon_zones=[rz])
        for _ in range(12):
            self.advance(engine, bot)
        self.assertTrue(engine.recon_zones[0]["scanned"])
        self.assertEqual(engine.recon_zones[0]["scanned_tick"], 10)
        # Never needed to leave the dock to scan.
        self.assertAlmostEqual(engine.drones[0]["x"], 100.0)
        self.assertAlmostEqual(engine.drones[0]["battery"], 85.0)

    def test_scout_preferred_over_closer_runner_and_at_most_one_drone_per_zone(self):
        rz = recon_zone("R1", x=520, y=500, radius=15, active_tick=0, expire_tick=120)
        fleet = [
            drone("D01_R", "RUNNER", x=220, y=500),
            drone("D02_S", "SCOUT", x=100, y=500),
            drone("D03_S", "SCOUT", x=100, y=500),
        ]
        engine, bot = world(drones=fleet, recon_zones=[rz])
        acts = self.advance(engine, bot)
        self.assertEqual(len(bot.recon_assignments), 1)
        assigned_drone = next(iter(bot.recon_assignments))
        self.assertIn(assigned_drone, ("D02_S", "D03_S"))
        self.assertEqual(acts[assigned_drone]["debug_label"], "recon_dispatch")
        self.assertNotEqual(acts["D01_R"]["debug_label"], "recon_dispatch")

    def test_runner_fallback_scans_when_no_scout_is_available(self):
        rz = recon_zone("R1", x=360, y=500, radius=10, active_tick=0, expire_tick=100)
        engine, bot = world(drones=[drone("D01_R", "RUNNER")], recon_zones=[rz])
        for _ in range(40):
            self.advance(engine, bot)
            if engine.recon_zones[0]["scanned"] and engine.drones[0]["status"] in ("CHARGING", "DOCKED"):
                break
        self.assertTrue(engine.recon_zones[0]["scanned"])
        self.assertLessEqual(math.hypot(engine.drones[0]["x"] - 100, engine.drones[0]["y"] - 500), HUB_DOCK_RADIUS)

    def test_multiple_recon_zones_dispatch_distinct_drones_deterministically(self):
        zones = [
            recon_zone("R1", x=450, y=300, radius=12, active_tick=0, expire_tick=120),
            recon_zone("R2", x=450, y=700, radius=12, active_tick=0, expire_tick=120),
        ]
        assignments = []
        for order in (("D01_S", "D02_S"), ("D02_S", "D01_S")):
            engine, bot = world(
                drones=[drone(name, "SCOUT") for name in order],
                recon_zones=zones,
            )
            self.advance(engine, bot)
            assignments.append(dict(bot.recon_assignments))
            self.assertEqual(len(set(bot.recon_assignments.values())), 2)
            for _ in range(30):
                self.advance(engine, bot)
            self.assertEqual(engine.get_score()["stats"]["recon_scanned"], 2)
        self.assertEqual(assignments[0], assignments[1])

    def test_recon_rejection_boundaries_battery_hover_outage_and_expiry(self):
        # 1. Low battery cannot cover outbound + return + reserve
        engine, bot = world(
            drones=[drone("D01_S", "SCOUT", battery=20.0)],
            recon_zones=[recon_zone("R_FAR", x=750, y=500, active_tick=0, expire_tick=120)],
        )
        obs = engine.get_observation()
        self.assertIsNone(bot._recon_plan(obs["drones"][0], obs["recon_zones"][0], obs))

        # 2. Airborne hover staging cost pushes drone below reserve
        engine, bot = world(
            drones=[drone("D01_S", "SCOUT", x=300, y=500, battery=32.0)],
            recon_zones=[recon_zone("R_WAIT", x=470, y=500, active_tick=35, expire_tick=120)],
        )
        obs = engine.get_observation()
        self.assertIsNone(bot._recon_plan(obs["drones"][0], bot.recon_zone_defs["R_WAIT"], obs))

        # 3. Only return hub is in outage at return arrival
        engine, bot = world(
            drones=[drone("D01_S", "SCOUT")],
            hub_blackouts=[outage("H1", start=0, end=80)],
            recon_zones=[recon_zone("R_OUT", x=450, y=500, active_tick=0, expire_tick=120)],
        )
        obs = engine.get_observation()
        self.assertIsNone(bot._recon_plan(obs["drones"][0], obs["recon_zones"][0], obs))

        # 4. Zone expires before drone can arrive
        engine, bot = world(
            drones=[drone("D01_S", "SCOUT")],
            recon_zones=[recon_zone("R_EXP", x=900, y=500, active_tick=0, expire_tick=5)],
        )
        obs = engine.get_observation()
        self.assertIsNone(bot._recon_plan(obs["drones"][0], obs["recon_zones"][0], obs))

    def test_expired_recon_zone_marks_completed_and_releases_assignment(self):
        rz = recon_zone("R_SHORT", x=460, y=500, radius=10, active_tick=0, expire_tick=3)
        engine, bot = world(drones=[drone("D01_S", "SCOUT")], recon_zones=[rz])
        bot.recon_assignments["D01_S"] = "R_SHORT"
        for _ in range(5):
            self.advance(engine, bot)
        self.assertIn("R_SHORT", bot.recon_completed_zones)
        self.assertNotIn("D01_S", bot.recon_assignments)

    def test_recon_detours_around_active_nfz_without_violation(self):
        rz = recon_zone("R_NFZ", x=500, y=500, radius=12, active_tick=0, expire_tick=140)
        engine, bot = world(
            drones=[drone("D01_S", "SCOUT")],
            recon_zones=[rz],
            no_fly_zones=[nfz(260, 500, radius=55, start=0, end=200)],
        )
        trace_y = []
        for _ in range(55):
            self.advance(engine, bot)
            trace_y.append(engine.drones[0]["y"])
            if engine.recon_zones[0]["scanned"] and engine.drones[0]["status"] in ("CHARGING", "DOCKED"):
                break
        self.assertTrue(engine.recon_zones[0]["scanned"])
        self.assertTrue(any(abs(y - 500.0) > 55.0 for y in trace_y))
        self.assertEqual(engine.nfz_violations, 0)


class FreshnessAndValuationTests(Phase4EngineTestCase):
    def test_freshness_clamping_non_perishable_and_zero_decay(self):
        _, bot = world()
        non_perish = parcel("NP", perishable=False, decay_rate=0.05)
        zero_decay = parcel("ZD", perishable=True, decay_rate=0.0)
        perish = parcel("P1", perishable=True, decay_rate=0.04, first_loaded_tick=10)

        self.assertEqual(bot._freshness_at(non_perish, 50, 0), 1.0)
        self.assertEqual(bot._freshness_at(zero_decay, 50, 0), 1.0)
        # Delivery before origin clamps at 1.0
        self.assertEqual(bot._freshness_at(perish, 5, 10), 1.0)
        # Exact decay: 1 - 0.04 * (20 - 10) = 0.60
        self.assertAlmostEqual(bot._freshness_at(perish, 20, 15), 0.60)
        # Long transit clamps to PERISHABLE_MIN_FRESHNESS (0.35)
        self.assertAlmostEqual(bot._freshness_at(perish, 100, 15), PERISHABLE_MIN_FRESHNESS)

    def test_first_loaded_tick_zero_is_preserved_everywhere(self):
        _, bot = world()
        loaded_at_zero = parcel(
            "P0", perishable=True, decay_rate=0.02,
            first_loaded_tick=0, status="LOADED",
        )
        loaded_at_one = parcel(
            "P1", perishable=True, decay_rate=0.02,
            first_loaded_tick=1, status="LOADED",
        )
        # Must compute from tick 0, NOT fallback load_tick=15.
        self.assertAlmostEqual(bot._freshness_at(loaded_at_zero, 20, 15), 0.60)

        carrier = drone("D01_R", "RUNNER")
        carrier["cargo"] = ["P1", "P0"]
        target = bot._cargo_target(carrier, {"P0": loaded_at_zero, "P1": loaded_at_one}, tick=10)
        self.assertEqual(target["id"], "P0")

    def test_relayed_perishable_freshness_matches_engine_from_original_load(self):
        order = parcel("P_REL", x=220, y=500, perishable=True, decay_rate=0.03)
        engine, bot = world(
            drones=[drone("D01_H", "HEAVY"), drone("D02_R", "RUNNER")],
            orders=[order],
        )
        # Load at tick 0 on D01_H
        self.assertEqual(engine.step([
            dict(type="LOAD", drone_id="D01_H", hub_id="H1", order_ids=["P_REL"])
        ]), [])
        for _ in range(3):
            self.assertEqual(engine.step([]), [])
        # Unload at tick 4, load on D02_R in same tick
        self.assertEqual(engine.step([
            dict(type="UNLOAD", drone_id="D01_H", hub_id="H1", order_ids=["P_REL"]),
            dict(type="LOAD", drone_id="D02_R", hub_id="H1", order_ids=["P_REL"]),
        ]), [])
        # Fly D02_R to delivery and deliver
        for _ in range(15):
            self.advance(engine, bot)
            if engine._order_map["P_REL"]["status"] == "DELIVERED":
                break
        delivered = engine._order_map["P_REL"]
        self.assertEqual(delivered["status"], "DELIVERED")
        self.assertEqual(delivered["first_loaded_tick"], 0)
        expected = bot._freshness_at(delivered, delivered["delivered_tick"], load_tick=4)
        self.assertAlmostEqual(delivered["delivered_freshness"], expected, places=4)

    def test_projected_order_value_priority_deadline_cliff_and_early_incentive(self):
        _, bot = world()
        std = parcel("S", priority="STANDARD", deadline_tick=40, base_reward=100.0)
        urg = parcel("U", priority="URGENT", deadline_tick=40, base_reward=100.0)
        crit = parcel("C", priority="CRITICAL", deadline_tick=40, base_reward=100.0)

        # Priority ordering at exact deadline
        self.assertGreater(bot._projected_order_value(crit, 40, 0), bot._projected_order_value(urg, 40, 0))
        self.assertGreater(bot._projected_order_value(urg, 40, 0), bot._projected_order_value(std, 40, 0))

        # Exact deadline cliff (on-time vs 1 tick late loses SLA and half delivery value)
        self.assertAlmostEqual(bot._projected_order_value(std, 40, 0), 100.0)
        self.assertAlmostEqual(bot._projected_order_value(std, 41, 0), 100.0 * (225.0 / 700.0))

        # Early incentive applies to on-time URGENT/CRITICAL, not STANDARD
        self.assertEqual(bot._projected_order_value(std, 10, 0), bot._projected_order_value(std, 40, 0))
        self.assertGreater(bot._projected_order_value(urg, 10, 0), bot._projected_order_value(urg, 40, 0))
        self.assertGreater(bot._projected_order_value(crit, 10, 0), bot._projected_order_value(crit, 40, 0))

    def test_cargo_target_uses_explicit_sequence_prunes_and_falls_back_to_heuristic(self):
        _, bot = world()
        d = drone("D01_R", "RUNNER")
        d["cargo"] = ["O_STD", "O_CRIT", "O_PERISH"]
        orders = {
            "O_STD": parcel("O_STD", priority="STANDARD", deadline_tick=80, status="LOADED"),
            "O_CRIT": parcel("O_CRIT", priority="CRITICAL", deadline_tick=60, status="LOADED"),
            "O_PERISH": parcel("O_PERISH", priority="CRITICAL", deadline_tick=60, perishable=True, decay_rate=0.03, status="LOADED"),
        }

        # Explicit sequence wins even if non-critical comes first
        bot.cargo_sequences["D01_R"] = ("O_GONE", "O_STD", "O_CRIT")
        self.assertEqual(bot._cargo_target(d, orders, tick=5)["id"], "O_STD")

        # Stale sequence with no carried orders is cleared, falling back to heuristic
        bot.cargo_sequences["D01_R"] = ("O_GONE",)
        self.assertEqual(bot._cargo_target(d, orders, tick=5)["id"], "O_PERISH")
        self.assertNotIn("D01_R", bot.cargo_sequences)

        # Empty cargo clears sequence cleanly
        d["cargo"] = []
        bot.cargo_sequences["D01_R"] = ("O_STD",)
        self.assertIsNone(bot._cargo_target(d, orders, tick=5))
        self.assertNotIn("D01_R", bot.cargo_sequences)


class BatchingSimulationTests(Phase4EngineTestCase):
    def test_end_to_end_batch_loads_delivers_in_optimized_sequence_and_returns(self):
        # Put O_LATE before O_TIGHT in list; visiting O_TIGHT (deadline 10) first meets both
        # deadlines while visiting O_LATE first misses O_TIGHT's deadline.
        orders = [
            parcel("O_LATE", x=320, y=500, weight=2.5, priority="URGENT",
                   deadline_tick=35, expire_tick=80, base_reward=120.0),
            parcel("O_TIGHT", x=240, y=500, weight=2.5, priority="URGENT",
                   deadline_tick=10, expire_tick=80, base_reward=120.0),
        ]
        engine, bot = world(drones=[drone("D01_R", "RUNNER")], orders=orders)
        first = self.advance(engine, bot)
        self.assertEqual(first["D01_R"]["type"], "LOAD")
        self.assertEqual(first["D01_R"]["debug_label"], "batch_load")
        self.assertEqual(first["D01_R"]["order_ids"], ["O_TIGHT", "O_LATE"])

        delivered_order = []
        for _ in range(55):
            prev = len(engine.events)
            self.advance(engine, bot)
            for ev in engine.events[prev:]:
                if ev["type"] == "DELIVERY":
                    delivered_order.append(ev["order_id"])
            if len(delivered_order) == 2 and engine.drones[0]["status"] in ("CHARGING", "DOCKED"):
                break

        self.assertEqual(delivered_order, ["O_TIGHT", "O_LATE"])
        self.assertNotIn("D01_R", bot.cargo_sequences)
        self.assertEqual(engine.get_score()["stats"]["delivered_orders"], 2)
        self.assertIn(engine.drones[0]["status"], ("CHARGING", "DOCKED"))

    def test_batch_compatibility_and_feasibility_boundaries(self):
        def eval_batch(orders, *, hubs=None, drones=None, blackouts=None):
            engine, bot = world(
                hubs=hubs or [hub("H1", 100, 500, 2)],
                drones=drones or [drone("D01_R", "RUNNER")],
                orders=orders,
                hub_blackouts=blackouts or [],
            )
            obs = engine.get_observation()
            hmap = {h["id"]: h for h in obs["hubs"]}
            return bot._batch_plan(obs["drones"][0], obs["orders"], obs, hmap)

        # Baseline valid pair (sanity check)
        base = [parcel("O1", x=250, weight=3.5), parcel("O2", x=330, weight=3.5)]
        self.assertIsNotNone(eval_batch(base))

        # Exact payload boundary (7.5 allowed, 7.6 rejected)
        self.assertIsNotNone(eval_batch([parcel("O1", x=250, weight=3.75), parcel("O2", x=330, weight=3.75)]))
        self.assertIsNone(eval_batch([parcel("O1", x=250, weight=3.8), parcel("O2", x=330, weight=3.8)]))

        # Airborne drone (outside dock radius) cannot batch
        self.assertIsNone(eval_batch(base, drones=[drone("D01_R", "RUNNER", x=160, y=500)]))

        # Cross-hub orders cannot batch
        self.assertIsNone(eval_batch(
            [parcel("O1", x=250, hub_id="H1"), parcel("O2", x=330, hub_id="H2")],
            hubs=[hub("H1", 100, 500), hub("H2", 500, 500)],
        ))

        # Priority mismatch rejected
        self.assertIsNone(eval_batch([
            parcel("O1", x=250, priority="URGENT"),
            parcel("O2", x=330, priority="STANDARD"),
        ]))

        # Perishable mismatch rejected
        self.assertIsNone(eval_batch([
            parcel("O1", x=250, perishable=True, decay_rate=0.01),
            parcel("O2", x=330, perishable=False),
        ]))

        # Reward ratio boundary: 125/100 allowed, 126/100 rejected
        self.assertIsNotNone(eval_batch([
            parcel("O1", x=250, base_reward=100.0),
            parcel("O2", x=330, base_reward=125.0),
        ]))
        self.assertIsNone(eval_batch([
            parcel("O1", x=250, base_reward=100.0),
            parcel("O2", x=330, base_reward=126.0),
        ]))

        # Deadline spread boundary: 30 allowed, 31 rejected
        self.assertIsNotNone(eval_batch([
            parcel("O1", x=250, deadline_tick=70),
            parcel("O2", x=330, deadline_tick=100),
        ]))
        self.assertIsNone(eval_batch([
            parcel("O1", x=250, deadline_tick=69),
            parcel("O2", x=330, deadline_tick=100),
        ]))

        # Drop separation boundary: 120u allowed, 121u rejected
        self.assertIsNotNone(eval_batch([parcel("O1", x=240), parcel("O2", x=360)]))
        self.assertIsNone(eval_batch([parcel("O1", x=240), parcel("O2", x=361)]))

        # Opposite sides of hub (within 120u of each other, no >=8% speedup) rejected
        self.assertIsNone(eval_batch([parcel("O1", x=45, y=500), parcel("O2", x=155, y=500)]))

        # Second leg exceeds expire_tick even though each individual order fits
        self.assertIsNone(eval_batch([
            parcel("O1", x=340, deadline_tick=12, expire_tick=14),
            parcel("O2", x=440, deadline_tick=14, expire_tick=16),
        ]))

        # Battery sufficient for either single sortie + reserve (max ~103.6), but not combined 2-leg sortie (~112.2)
        far_pair = [parcel("O1", x=420, weight=3.5), parcel("O2", x=530, weight=3.5)]
        engine, bot = world(drones=[drone("D01_R", "RUNNER", battery=107.0)], orders=far_pair)
        obs = engine.get_observation()
        hmap = {h["id"]: h for h in obs["hubs"]}
        self.assertIsNotNone(bot._task_plan(obs["drones"][0], obs["orders"][0], obs, hmap))
        self.assertIsNotNone(bot._task_plan(obs["drones"][0], obs["orders"][1], obs, hmap))
        self.assertIsNone(bot._batch_plan(obs["drones"][0], obs["orders"], obs, hmap))

        # Only return hub in outage rejects batch
        self.assertIsNone(eval_batch(base, blackouts=[outage("H1", start=0, end=80)]))

    def test_parallel_free_docked_drones_dispatch_individually_instead_of_batching(self):
        orders = [
            parcel("O1", x=240, y=500, weight=2.5),
            parcel("O2", x=310, y=500, weight=2.5),
        ]
        engine, bot = world(
            drones=[drone("D01_R", "RUNNER"), drone("D02_R", "RUNNER")],
            orders=orders,
        )
        acts = self.advance(engine, bot)
        self.assertEqual(acts["D01_R"]["type"], "LOAD")
        self.assertEqual(acts["D02_R"]["type"], "LOAD")
        self.assertEqual(len(acts["D01_R"]["order_ids"]), 1)
        self.assertEqual(len(acts["D02_R"]["order_ids"]), 1)
        self.assertEqual(
            set(acts["D01_R"]["order_ids"]) | set(acts["D02_R"]["order_ids"]),
            {"O1", "O2"},
        )

    def test_batch_allowed_when_other_docked_drone_lacks_payload_or_is_busy_with_recon(self):
        # Subtest 1: Scout (4 kg cap) cannot carry 5 kg orders, so Heavy batches both.
        heavy_orders = [
            parcel("OH1", x=240, y=500, weight=5.0),
            parcel("OH2", x=310, y=500, weight=5.0),
        ]
        engine, bot = world(
            drones=[drone("D01_H", "HEAVY"), drone("D02_S", "SCOUT")],
            orders=heavy_orders,
        )
        acts = self.advance(engine, bot)
        self.assertEqual(acts["D01_H"]["type"], "LOAD")
        self.assertEqual(set(acts["D01_H"]["order_ids"]), {"OH1", "OH2"})

        # Subtest 2: Second Runner is busy scanning a recon zone, so first Runner batches.
        orders = [
            parcel("O1", x=240, y=500, weight=2.5),
            parcel("O2", x=310, y=500, weight=2.5),
        ]
        engine, bot = world(
            drones=[drone("D01_R", "RUNNER"), drone("D02_R", "RUNNER")],
            orders=orders,
            recon_zones=[recon_zone("R1", x=350, y=800, active_tick=0, expire_tick=100)],
        )
        acts = self.advance(engine, bot)
        batch_loaders = [a for a in acts.values() if a["type"] == "LOAD" and len(a["order_ids"]) == 2]
        recon_movers = [a for a in acts.values() if a.get("debug_label") == "recon_dispatch"]
        self.assertEqual(len(batch_loaders), 1)
        self.assertEqual(len(recon_movers), 1)

    def test_batch_sequence_prefers_dropping_heavier_payload_first_at_equal_geometry(self):
        # Both drops are equidistant from hub (100, 500) and 80u apart. Dropping heavy (10 kg)
        # first reduces payload on the inter-drop leg compared to carrying 14 kg on both legs.
        orders = [
            parcel("O_LIGHT", x=280, y=460, weight=4.0, base_reward=120.0),
            parcel("O_HEAVY", x=280, y=540, weight=10.0, base_reward=120.0),
        ]
        engine, bot = world(drones=[drone("D01_H", "HEAVY")], orders=orders)
        obs = engine.get_observation()
        plan = bot._batch_plan(obs["drones"][0], obs["orders"], obs, {"H1": obs["hubs"][0]})
        self.assertIsNotNone(plan)
        self.assertEqual(plan["sequence"][0], "O_HEAVY")

    def test_stale_batch_reservation_released_when_order_becomes_unavailable(self):
        orders = [parcel("O1", x=240), parcel("O2", x=310)]
        engine, bot = world(drones=[drone("D01_R", "RUNNER")], orders=orders)
        bot.batch_assignments["D01_R"] = ("O1", "O_MISSING")
        acts = self.advance(engine, bot)
        self.assertNotIn("O_MISSING", acts["D01_R"].get("order_ids", []))


class RelaySimulationTests(Phase4EngineTestCase):
    def _setup_loaded_relay(self, *, reverse=False, sender_x=100.0, sender_kind="HEAVY",
                            receiver_kind="RUNNER", sender_battery=None, receiver_battery=None,
                            order_x=800.0, order_weight=2.0, deadline=110, expire=160,
                            hubs=None, blackouts=None):
        hlist = hubs or [hub("H1", 100, 500, 2), hub("H2", 900, 500, 2)]
        sender = drone("D01_S" if sender_kind == "SCOUT" else "D01_H", sender_kind, home="H1",
                       x=100.0, y=500.0)
        receiver = drone("D02_R" if receiver_kind == "RUNNER" else f"D02_{receiver_kind[0]}",
                         receiver_kind, home="H1", x=100.0, y=500.0)
        if receiver_battery is not None:
            receiver["battery"] = receiver_battery
        fleet = [receiver, sender] if reverse else [sender, receiver]
        order = parcel(
            "O_REL", x=order_x, y=500.0, hub_id="H1", weight=order_weight,
            priority="URGENT", deadline_tick=deadline, expire_tick=expire, base_reward=180.0,
        )
        engine, bot = world(hubs=hlist, drones=fleet, orders=[order], hub_blackouts=blackouts or [])
        # Load onto sender at tick 0 using the real engine so cargo/origin/first_loaded_tick are authentic.
        self.assertEqual(engine.step([
            dict(type="LOAD", drone_id=sender["id"], hub_id="H1", order_ids=["O_REL"])
        ]), [])
        eng_sender = engine._drone_map[sender["id"]]
        eng_sender["x"] = sender_x
        if sender_battery is not None:
            eng_sender["battery"] = sender_battery
        return engine, bot, sender["id"], receiver["id"]

    def test_same_tick_relay_end_to_end_when_sender_precedes_receiver(self):
        engine, bot, sid, rid = self._setup_loaded_relay(reverse=False)
        handoff = self.advance(engine, bot)
        self.assertEqual(handoff[sid]["type"], "UNLOAD")
        self.assertEqual(handoff[rid]["type"], "LOAD")
        self.assertEqual(handoff[rid]["order_ids"], ["O_REL"])
        self.assertEqual(engine._drone_map[rid]["cargo"], ["O_REL"])
        self.assertEqual(engine._drone_map[sid]["cargo"], [])

        for _ in range(60):
            self.advance(engine, bot)
            if engine._order_map["O_REL"]["status"] == "DELIVERED":
                break
        self.assertEqual(engine._order_map["O_REL"]["status"], "DELIVERED")
        self.assertEqual(engine._order_map["O_REL"]["first_loaded_tick"], 0)
        self.assertEqual(engine._order_map["O_REL"]["origin_hub_id"], "H1")

    def test_deferred_two_tick_relay_end_to_end_when_receiver_precedes_sender(self):
        engine, bot, sid, rid = self._setup_loaded_relay(reverse=True)
        tick1 = self.advance(engine, bot)
        self.assertEqual(tick1[sid]["type"], "UNLOAD")
        self.assertEqual(tick1[rid]["type"], "IDLE")
        self.assertEqual(tick1[rid]["debug_label"], "relay_wait_order")
        self.assertIn("O_REL", bot.pending_relay_loads)

        tick2 = self.advance(engine, bot)
        self.assertEqual(tick2[rid]["type"], "LOAD")
        self.assertEqual(tick2[rid]["order_ids"], ["O_REL"])
        self.assertEqual(tick2[rid]["debug_label"], "relay_receive")
        self.assertNotIn("O_REL", bot.pending_relay_loads)

        for _ in range(60):
            self.advance(engine, bot)
            if engine._order_map["O_REL"]["status"] == "DELIVERED":
                break
        self.assertEqual(engine._order_map["O_REL"]["status"], "DELIVERED")
        self.assertEqual(engine._order_map["O_REL"]["first_loaded_tick"], 0)

    def test_airborne_sender_approaches_intermediate_hub_and_relays_to_docked_scout(self):
        hlist = [hub("H1", 100, 500, 2), hub("H2", 380, 500, 2), hub("H3", 900, 500, 2)]
        sender = drone("D01_H", "HEAVY", home="H1")
        receiver = drone("D02_S", "SCOUT", home="H2")
        order = parcel(
            "O_MID", x=820, y=500, hub_id="H1", weight=2.0,
            priority="URGENT", deadline_tick=40, expire_tick=90, base_reward=180.0,
        )
        engine, bot = world(hubs=hlist, drones=[sender, receiver], orders=[order])
        self.assertEqual(engine.step([
            dict(type="LOAD", drone_id="D01_H", hub_id="H1", order_ids=["O_MID"])
        ]), [])
        # Place sender airborne 70u west of H2 (within max_speed * 6 = 132u).
        engine._drone_map["D01_H"]["x"] = 310.0

        saw_approach = False
        saw_unload = False
        for _ in range(45):
            acts = self.advance(engine, bot)
            if acts["D01_H"].get("debug_label") == "relay_to_hub":
                saw_approach = True
                self.assertEqual(acts["D02_S"]["debug_label"], "relay_wait")
            if acts["D01_H"]["type"] == "UNLOAD":
                saw_unload = True
            if engine._order_map["O_MID"]["status"] == "DELIVERED":
                break
        self.assertTrue(saw_approach)
        self.assertTrue(saw_unload)
        self.assertEqual(engine._order_map["O_MID"]["status"], "DELIVERED")

    def test_relay_rescues_unreachable_direct_delivery_and_tight_deadline(self):
        # Subtest 1: Sender battery (35) cannot reach far drop (800) + return, fresh Runner can.
        engine, bot, sid, rid = self._setup_loaded_relay(sender_battery=35.0, order_x=800.0)
        acts = self.advance(engine, bot)
        self.assertEqual(acts[sid]["type"], "UNLOAD")
        self.assertEqual(acts[rid]["type"], "LOAD")

        # Subtest 2: Direct Heavy misses deadline 35 while Runner meets it (ontime_gain).
        engine, bot, sid, rid = self._setup_loaded_relay(deadline=35, expire=80, order_x=800.0)
        acts = self.advance(engine, bot)
        self.assertEqual(acts[sid]["type"], "UNLOAD")
        self.assertEqual(acts[rid]["type"], "LOAD")

    def test_relay_rejection_gates(self):
        # 1. Direct delivery already better (Scout carrying, Heavy docked)
        engine, bot, sid, rid = self._setup_loaded_relay(
            sender_kind="SCOUT", receiver_kind="HEAVY", order_x=700.0
        )
        acts = self.advance(engine, bot)
        self.assertNotEqual(acts[sid]["type"], "UNLOAD")

        # 2. Order exceeds receiver max_payload (5.0 kg -> Scout 4.0 kg)
        engine, bot, sid, rid = self._setup_loaded_relay(
            sender_kind="HEAVY", receiver_kind="SCOUT", order_weight=5.0, order_x=700.0
        )
        acts = self.advance(engine, bot)
        self.assertNotEqual(acts[sid]["type"], "UNLOAD")

        # 3. Receiver has insufficient battery for delivery + return + reserve
        engine, bot, sid, rid = self._setup_loaded_relay(
            receiver_battery=25.0, order_x=800.0
        )
        acts = self.advance(engine, bot)
        self.assertNotEqual(acts[sid]["type"], "UNLOAD")

        # 4. Relay hub in outage
        engine, bot, sid, rid = self._setup_loaded_relay(
            blackouts=[outage("H1", start=0, end=50)], order_x=800.0
        )
        acts = self.advance(engine, bot)
        self.assertNotEqual(acts[sid]["type"], "UNLOAD")

        # 5. Sender carrying 2 orders (batch) is excluded from relay
        orders = [parcel("O1", x=700, weight=2.0), parcel("O2", x=720, weight=2.0)]
        engine, bot = world(
            hubs=[hub("H1", 100, 500), hub("H2", 900, 500)],
            drones=[drone("D01_H", "HEAVY"), drone("D02_S", "SCOUT")],
            orders=orders,
        )
        self.assertEqual(engine.step([
            dict(type="LOAD", drone_id="D01_H", hub_id="H1", order_ids=["O1", "O2"])
        ]), [])
        acts = self.advance(engine, bot)
        self.assertNotEqual(acts["D01_H"]["type"], "UNLOAD")

    def test_relay_reassessment_aborts_on_hub_outage_and_clears_stale_pending_load(self):
        # Subtest 1: Active relay_plans aborted when relay hub enters outage on arrival tick.
        engine, bot, sid, rid = self._setup_loaded_relay(
            blackouts=[outage("H1", start=1, end=50)], order_x=800.0
        )
        bot.relay_plans[sid] = {"receiver_id": rid, "order_id": "O_REL", "hub_id": "H1"}
        acts = self.advance(engine, bot)
        self.assertNotEqual(acts[sid]["type"], "UNLOAD")
        self.assertNotIn(sid, bot.relay_plans)

        # Subtest 2: Pending relay load cleared cleanly if order expired/disappeared.
        engine, bot = world(drones=[drone("D01_R", "RUNNER")], orders=[])
        bot.pending_relay_loads["O_EXPIRED"] = {"receiver_id": "D01_R", "hub_id": "H1"}
        acts = self.advance(engine, bot)
        self.assertNotIn("O_EXPIRED", bot.pending_relay_loads)
        self.assertNotEqual(acts["D01_R"]["type"], "LOAD")


class CoordinationAndDeterminismTests(Phase4EngineTestCase):
    def test_reserved_drones_do_not_starve_charging_pads_and_occupied_pads_accounted(self):
        # Hub has 2 pads; D01_S is reserved for active recon, D02_R and D03_R need charging.
        # Even after a tick where occupied_pads=1, both unreserved low-battery drones should charge.
        fleet = [
            drone("D01_S", "SCOUT", battery=85.0),
            drone("D02_R", "RUNNER", battery=20.0),
            drone("D03_R", "RUNNER", battery=40.0),
        ]
        rz = recon_zone("R1", x=480, y=500, active_tick=0, expire_tick=120)
        engine, bot = world(hubs=[hub("H1", 100, 500, pads=2)], drones=fleet, recon_zones=[rz])
        engine.hubs[0]["occupied_pads"] = 1
        acts = self.advance(engine, bot)
        self.assertEqual(acts["D01_S"]["debug_label"], "recon_dispatch")
        self.assertEqual(acts["D02_R"]["type"], "CHARGE")
        self.assertEqual(acts["D03_R"]["type"], "CHARGE")

    def test_combined_phase4_operations_are_deterministic_and_safe(self):
        def run_once():
            scenario = dict(
                id="phase4_combined",
                max_ticks=90,
                hubs=[hub("H1", 120, 500, 2), hub("H2", 520, 500, 2), hub("H3", 880, 500, 2)],
                drones=[
                    drone("D01_S", "SCOUT", home="H1"),
                    drone("D02_H", "HEAVY", home="H1"),
                    drone("D03_R", "RUNNER", home="H2"),
                    drone("D04_R", "RUNNER", home="H1"),
                ],
                orders=[
                    parcel("O1", x=260, y=460, hub_id="H1", weight=2.5, priority="STANDARD"),
                    parcel("O2", x=310, y=520, hub_id="H1", weight=2.5, priority="STANDARD"),
                    parcel("O3", x=760, y=500, hub_id="H1", weight=3.0, priority="URGENT",
                           perishable=True, decay_rate=0.015, deadline_tick=45, expire_tick=80),
                ],
                recon_zones=[recon_zone("R1", x=450, y=220, radius=15, active_tick=10, expire_tick=70)],
                hidden_orders=[hidden_parcel("HO1", "R1", x=340, y=350, hub_id="H1")],
                no_fly_zones=[nfz(380, 620, radius=55, start=5, end=70)],
                wind_schedule=[dict(tick=0, vx=5, vy=-3), dict(tick=30, vx=-6, vy=4)],
            )
            engine = SimulationEngine(scenario, record_replay=False)
            bot = SkyFleetController(engine.get_init_config())
            trace = []
            for _ in range(scenario["max_ticks"]):
                acts = self.advance(engine, bot)
                trace.append(tuple(
                    (did, acts.get(did, {}).get("type"), round(d["x"], 2), round(d["y"], 2))
                    for d in engine.drones
                    for did in (d["id"],)
                ))
            return trace, engine.get_score()["stats"]

        first_trace, first_stats = run_once()
        second_trace, second_stats = run_once()
        self.assertEqual(first_trace, second_trace)
        self.assertEqual(first_stats, second_stats)
        self.assertEqual(first_stats["recon_scanned"], 1)
        self.assertGreaterEqual(first_stats["delivered_orders"], 3)


if __name__ == "__main__":
    unittest.main()
