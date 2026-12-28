"""Adversarial Phase 4 audit and dense coordination stress tests.

Exercises subtle cross-feature interactions (relay vs batch reservation clashes,
mid-approach relay reassessment, dock-edge batching, low-battery recon staging,
and high-load multi-feature runtime/safety limits).
"""

from __future__ import annotations

import random
import time
import unittest

from bot import SkyFleetController
from skyfleet.engine import SimulationEngine
from skyfleet.validator import validate_fleet_draft

if __package__:
    from .test_phase4_simulation import (
        Phase4EngineTestCase,
        drone,
        hidden_parcel,
        hub,
        nfz,
        parcel,
        recon_zone,
        world,
    )
else:  # unittest discover -s tests
    from test_phase4_simulation import (
        Phase4EngineTestCase,
        drone,
        hidden_parcel,
        hub,
        nfz,
        parcel,
        recon_zone,
        world,
    )


class Phase4AuditTests(Phase4EngineTestCase):
    def test_pending_relay_load_and_batch_assignment_never_double_claim_same_order(self):
        """A pending relay receiver and a stale batch reservation must never both LOAD the same order."""
        orders = [
            parcel("O1", x=240, y=500, weight=2.0),
            parcel("O2", x=300, y=500, weight=2.0),
        ]
        engine, bot = world(
            drones=[drone("D01_R", "RUNNER"), drone("D02_R", "RUNNER")],
            orders=orders,
        )
        bot.pending_relay_loads["O1"] = {"receiver_id": "D01_R", "hub_id": "H1"}
        bot.batch_assignments["D02_R"] = ("O1", "O2")

        acts = self.advance(engine, bot)
        claimed = [
            oid
            for act in acts.values()
            if act["type"] == "LOAD"
            for oid in act.get("order_ids", [])
        ]
        self.assertEqual(len(claimed), len(set(claimed)), f"Duplicate LOAD claims: {acts}")

    def test_relay_approach_aborts_if_receiver_drop_becomes_nfz_blocked_mid_flight(self):
        """If an active NFZ blocks the delivery drop while a sender approaches the relay hub,
        continuing the relay must not blindly unload into an infeasible handoff."""
        hlist = [hub("H1", 100, 500, 2), hub("H2", 360, 500, 2), hub("H3", 900, 500, 2)]
        order = parcel(
            "O_BLK", x=760, y=500, hub_id="H1", weight=2.0,
            priority="URGENT", deadline_tick=40, expire_tick=70, base_reward=180.0,
        )
        engine, bot = world(
            hubs=hlist,
            drones=[drone("D01_H", "HEAVY", home="H1"), drone("D02_S", "SCOUT", home="H2")],
            orders=[order],
            no_fly_zones=[nfz(760, 500, radius=70, start=2, end=120, name="DROP_BLOCK")],
        )
        # Load on Heavy at tick 0 and place at H2 on tick 1; tick 2 activates NFZ over drop.
        self.assertEqual(engine.step([
            dict(type="LOAD", drone_id="D01_H", hub_id="H1", order_ids=["O_BLK"])
        ]), [])
        engine._drone_map["D01_H"]["x"] = 330.0
        bot.relay_plans["D01_H"] = {"receiver_id": "D02_S", "order_id": "O_BLK", "hub_id": "H2"}

        # Step through NFZ activation and arrival; receiver must never take an infeasible load
        # or trigger an NFZ violation.
        for _ in range(15):
            self.advance(engine, bot)
        self.assertEqual(
            engine._drone_map["D02_S"]["cargo"], [],
            "Receiver should not LOAD an order whose drop is NFZ-blocked past expire_tick",
        )
        self.assertEqual(engine.nfz_violations, 0)
        self.assertEqual(engine.invalid_actions, 0)

    def test_dock_edge_batch_plans_leg_one_from_actual_drone_coordinates(self):
        """LOAD does not teleport a drone to hub center; batch leg 1 must use actual position."""
        orders = [
            parcel("O1", x=240, y=500, weight=2.0),
            parcel("O2", x=310, y=500, weight=2.0),
        ]
        # Drone sits 16u west of hub (100, 500) -> still within HUB_DOCK_RADIUS=18.
        engine, bot = world(drones=[drone("D01_R", "RUNNER", x=84.0, y=500.0)], orders=orders)
        obs = engine.get_observation()
        starts = []
        orig_route_plan = bot._route_plan

        def spy(start, goal, *args, **kwargs):
            starts.append((start, goal))
            return orig_route_plan(start, goal, *args, **kwargs)

        bot._route_plan = spy
        plan = bot._batch_plan(obs["drones"][0], obs["orders"], obs, {"H1": obs["hubs"][0]})
        self.assertIsNotNone(plan)
        delivery_starts = [s for s, g in starts if g in ((240.0, 500.0), (310.0, 500.0))]
        self.assertTrue(delivery_starts)
        self.assertIn((84.0, 500.0), delivery_starts)

    def test_low_battery_docked_scout_with_future_recon_charges_before_departure(self):
        """A low-battery docked Scout waiting for a future recon zone should charge rather than
        idling uncharged until departure or crashing."""
        rz = recon_zone("R_LATE", x=620, y=500, radius=12, active_tick=35, expire_tick=120)
        engine, bot = world(
            drones=[drone("D01_S", "SCOUT", battery=30.0)],
            recon_zones=[rz],
        )
        charged = False
        for _ in range(70):
            acts = self.advance(engine, bot)
            if acts["D01_S"]["type"] == "CHARGE":
                charged = True
            if engine.recon_zones[0]["scanned"] and engine.drones[0]["status"] in ("CHARGING", "DOCKED"):
                break
        self.assertTrue(charged)
        self.assertTrue(engine.recon_zones[0]["scanned"])

    def test_dense_phase4_coordination_respects_runtime_recon_and_safety(self):
        """Dense multi-feature scenario combining recon, batching, perishables, storms,
        NFZs, blackouts and wind shifts must stay well inside timing and safety gates."""
        rng = random.Random(4042)
        hubs = [
            hub("H0", 160, 160, 3),
            hub("H1", 840, 160, 3),
            hub("H2", 160, 840, 3),
            hub("H3", 840, 840, 3),
        ]
        orders = []
        # Include batchable clusters + perishables + mixed priorities.
        for i in range(140):
            spawn = 0 if i < 36 else rng.randrange(0, 175)
            h = rng.choice(hubs)
            if i % 4 == 0:
                ox = max(30, min(970, h["x"] + rng.randrange(-180, 181)))
                oy = max(30, min(970, h["y"] + rng.randrange(-180, 181)))
            else:
                ox = rng.randrange(30, 971)
                oy = rng.randrange(30, 971)
            perishable = i % 3 == 0
            orders.append(dict(
                id=f"O{i:03d}", hub_id=h["id"], x=ox, y=oy,
                weight=rng.choice([2.0, 3.0, 4.0, 6.0, 10.0]),
                priority=rng.choice(["CRITICAL", "URGENT", "STANDARD"]),
                spawn_tick=spawn, deadline_tick=spawn + 42, expire_tick=spawn + 78,
                base_reward=rng.randrange(85, 175),
                perishable=perishable, decay_rate=0.015 if perishable else 0.0,
            ))

        recon_zones = [
            recon_zone("RZ1", x=480, y=260, radius=18, active_tick=0, expire_tick=150),
            recon_zone("RZ2", x=520, y=760, radius=18, active_tick=35, expire_tick=190),
        ]
        hidden = [
            hidden_parcel("H01", "RZ1", x=380, y=260, hub_id="H0"),
            hidden_parcel("H02", "RZ2", x=640, y=760, hub_id="H3"),
        ]
        scenario = dict(
            id="phase4_dense_coordination",
            biome="coastal_gale",
            max_ticks=240,
            fleet_budget=1150,
            max_fleet_size=12,
            hubs=hubs,
            orders=orders,
            recon_zones=recon_zones,
            hidden_orders=hidden,
            storms=[
                dict(id="S1", x=360, y=420, vx=1.5, vy=1.0, radius=65),
                dict(id="S2", x=660, y=580, vx=-1.5, vy=-1.0, radius=65),
            ],
            no_fly_zones=[
                nfz(500, 500, radius=65, start=20, end=170, name="NFZ_CENTER"),
            ],
            hub_blackouts=[
                dict(id="BLK1", hub_id="H1", warn_tick=45, start_tick=60, end_tick=95),
            ],
            wind_schedule=[
                dict(tick=0, vx=8, vy=-4),
                dict(tick=80, vx=-10, vy=5),
                dict(tick=160, vx=4, vy=9),
            ],
        )

        cfg = SimulationEngine(scenario, record_replay=False).get_init_config()
        draft = SkyFleetController(cfg).select_fleet(cfg)
        self.assertTrue(draft)
        _, draft_errors = validate_fleet_draft(
            draft, cfg["fleet_budget"], cfg["max_fleet_size"], {h["id"] for h in cfg["hubs"]}
        )
        self.assertEqual(draft_errors, [])

        engine = SimulationEngine(scenario, record_replay=False, fleet_draft=draft)
        bot = SkyFleetController(engine.get_init_config())
        cpu_total = 0.0
        peak_wall = 0.0
        for _ in range(engine.max_ticks):
            obs = engine.get_observation()
            t_cpu = time.process_time()
            t_wall = time.perf_counter()
            actions = bot.decide(obs)
            peak_wall = max(peak_wall, time.perf_counter() - t_wall)
            cpu_total += time.process_time() - t_cpu
            self.assertIs(type(actions), list)
            ids = [a["drone_id"] for a in actions]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertEqual(engine.step(actions), [], f"tick {engine.tick - 1}: {actions}")

        stats = engine.get_score()["stats"]
        self.assertLessEqual(cpu_total, 30.0, f"decide() CPU {cpu_total:.2f}s exceeded 30s")
        self.assertLessEqual(peak_wall, 2.0, f"max tick wall {peak_wall:.3f}s exceeded 2s")
        self.assertEqual(stats["crashed_drones"], 0)
        self.assertEqual(stats["nfz_violations"], 0)
        self.assertEqual(stats["invalid_actions"], 0)
        self.assertEqual(stats["recon_scanned"], 2)
        self.assertGreater(stats["delivered_orders"], 40)


if __name__ == "__main__":
    unittest.main()
