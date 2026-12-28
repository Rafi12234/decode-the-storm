"""Focused Phase 3 tests for routing, energy safety and charging coordination."""

import unittest

from bot import SkyFleetController
from skyfleet.helpers import segment_intersects_circle


def make_controller():
    return SkyFleetController({
        "map_size": 1000.0,
        "max_ticks": 240,
        "hubs": [
            {"id": "H1", "x": 100.0, "y": 100.0, "charge_pads": 2},
            {"id": "H2", "x": 900.0, "y": 900.0, "charge_pads": 2},
        ],
    })


def make_state(**overrides):
    state = {
        "tick": 0,
        "max_ticks": 240,
        "map_size": 1000.0,
        "wind": {"vx": 0.0, "vy": 0.0},
        "wind_forecast": [],
        "storms": [],
        "no_fly_zones": [],
        "hub_blackouts": [],
        "hubs": [
            {
                "id": "H1", "x": 100.0, "y": 100.0,
                "charge_pads": 2, "occupied_pads": 0,
                "waiting_orders": 0, "power_status": "ONLINE",
                "blackout_in": None, "blackout_end": None,
            },
            {
                "id": "H2", "x": 900.0, "y": 900.0,
                "charge_pads": 2, "occupied_pads": 0,
                "waiting_orders": 0, "power_status": "ONLINE",
                "blackout_in": None, "blackout_end": None,
            },
        ],
        "drones": [],
        "orders": [],
    }
    state.update(overrides)
    return state


def make_drone(
    drone_id="D01_R", x=100.0, y=100.0, battery=115.0,
    max_battery=115.0, drone_class="RUNNER",
):
    spec = {
        "SCOUT": (42.0, 4.0, 85.0),
        "RUNNER": (32.0, 7.5, 115.0),
        "HEAVY": (22.0, 16.0, 155.0),
    }[drone_class]
    return {
        "id": drone_id,
        "drone_class": drone_class,
        "x": x,
        "y": y,
        "battery": battery,
        "max_battery": max_battery,
        "max_speed": spec[0],
        "max_payload": spec[1],
        "sensor_radius": 100.0,
        "payload_weight": 0.0,
        "cargo": [],
        "crashed": False,
    }


class Phase3RoutingTests(unittest.TestCase):
    def test_direct_route_without_hazards(self):
        controller = make_controller()
        state = make_state()
        route = controller._route_plan(
            (100.0, 500.0), (400.0, 500.0), "RUNNER", 0.0, state, 0
        )
        self.assertIsNotNone(route)
        self.assertEqual(len(route["path"]), 2)
        self.assertGreater(route["eta"], 0)
        self.assertGreater(route["energy"], 0.0)

    def test_direct_route_reuses_its_initial_segment_estimate(self):
        controller = make_controller()
        state = make_state()
        original = controller._segment_info
        calls = 0

        def counted_segment(*args, **kwargs):
            nonlocal calls
            calls += 1
            return original(*args, **kwargs)

        controller._segment_info = counted_segment
        first = controller._route_plan(
            (100.0, 500.0), (400.0, 500.0), "RUNNER", 0.0, state, 0
        )
        second = controller._route_plan(
            (100.0, 500.0), (400.0, 500.0), "RUNNER", 0.0, state, 0
        )
        self.assertIsNotNone(first)
        self.assertEqual(first, second)
        self.assertEqual(calls, 1, "Direct route must not repeat segment weather/hazard checks")

    def test_active_nfz_is_routed_around(self):
        controller = make_controller()
        zone = {
            "id": "NFZ1", "x": 500.0, "y": 500.0, "radius": 100.0,
            "start_tick": 0, "end_tick": 200, "status": "ACTIVE",
        }
        state = make_state(no_fly_zones=[zone])
        route = controller._route_plan(
            (100.0, 500.0), (900.0, 500.0), "RUNNER", 0.0, state, 0
        )
        self.assertIsNotNone(route)
        self.assertGreater(len(route["path"]), 2)
        for start, end in zip(route["path"], route["path"][1:]):
            self.assertFalse(segment_intersects_circle(
                start[0], start[1], end[0], end[1],
                zone["x"], zone["y"], zone["radius"] + 12.0,
            ))

    def test_future_nfz_after_arrival_does_not_force_detour(self):
        controller = make_controller()
        zone = {
            "id": "NFZ1", "x": 250.0, "y": 500.0, "radius": 80.0,
            "start_tick": 100, "end_tick": 180, "status": "WARNING",
        }
        state = make_state(no_fly_zones=[zone])
        route = controller._route_plan(
            (100.0, 500.0), (400.0, 500.0), "RUNNER", 0.0, state, 0
        )
        self.assertIsNotNone(route)
        self.assertEqual(len(route["path"]), 2)

    def test_warning_nfz_that_activates_during_travel_is_avoided(self):
        controller = make_controller()
        zone = {
            "id": "NFZ1", "x": 500.0, "y": 500.0, "radius": 90.0,
            "start_tick": 10, "end_tick": 180, "status": "WARNING",
        }
        state = make_state(no_fly_zones=[zone])
        route = controller._route_plan(
            (100.0, 500.0), (900.0, 500.0), "RUNNER", 0.0, state, 0
        )
        self.assertIsNotNone(route)
        self.assertGreater(len(route["path"]), 2)

    def test_storm_exposure_prefers_a_detour(self):
        controller = make_controller()
        storm = {
            "id": "S1", "x": 500.0, "y": 500.0, "vx": 0.0, "vy": 0.0,
            "radius": 90.0, "base_radius": 90.0,
            "target_radius": 90.0, "surge_status": "CALM",
        }
        state = make_state(storms=[storm])
        route = controller._route_plan(
            (100.0, 500.0), (900.0, 500.0), "RUNNER", 0.0, state, 0
        )
        self.assertIsNotNone(route)
        self.assertGreater(len(route["path"]), 2)

    def test_wind_forecast_changes_route_eta(self):
        # Reuse one controller to ensure route caches cannot leak across weather states.
        controller = make_controller()
        tailwind = make_state(wind_forecast=[{"tick": 0, "vx": 8.0, "vy": 0.0}])
        headwind = make_state(wind_forecast=[{"tick": 0, "vx": -8.0, "vy": 0.0}])
        tail_route = controller._route_plan(
            (100.0, 100.0), (500.0, 100.0), "RUNNER", 0.0, tailwind, 0
        )
        head_route = controller._route_plan(
            (100.0, 100.0), (500.0, 100.0), "RUNNER", 0.0, headwind, 0
        )
        self.assertLess(tail_route["eta"], head_route["eta"])

    def test_route_planning_is_deterministic(self):
        zone = {
            "id": "NFZ1", "x": 500.0, "y": 500.0, "radius": 100.0,
            "start_tick": 0, "end_tick": 200, "status": "ACTIVE",
        }
        state = make_state(no_fly_zones=[zone])
        first = make_controller()._route_plan(
            (100.0, 500.0), (900.0, 500.0), "RUNNER", 0.0, state, 0
        )
        second = make_controller()._route_plan(
            (100.0, 500.0), (900.0, 500.0), "RUNNER", 0.0, state, 0
        )
        self.assertEqual(first["path"], second["path"])
        self.assertEqual(first["eta"], second["eta"])

    def test_drone_can_escape_an_active_nfz(self):
        controller = make_controller()
        zone = {
            "id": "NFZ1", "x": 500.0, "y": 500.0, "radius": 100.0,
            "start_tick": 0, "end_tick": 200, "status": "ACTIVE",
        }
        state = make_state(no_fly_zones=[zone])
        route = controller._route_plan(
            (500.0, 500.0), (900.0, 500.0), "RUNNER", 0.0, state, 0
        )
        self.assertIsNotNone(route)
        self.assertEqual(route["path"][-1], (900.0, 500.0))

    def test_return_hub_selection_uses_power_forecast(self):
        controller = make_controller()
        drone = make_drone(x=100.0, y=100.0, battery=115.0)
        state = make_state(hubs=[
            {
                "id": "H1", "x": 500.0, "y": 100.0, "charge_pads": 2,
                "occupied_pads": 0, "waiting_orders": 0,
                "power_status": "WARNING", "blackout_in": 3, "blackout_end": 60,
            },
            {
                "id": "H2", "x": 500.0, "y": 300.0, "charge_pads": 2,
                "occupied_pads": 0, "waiting_orders": 0,
                "power_status": "ONLINE", "blackout_in": None, "blackout_end": None,
            },
        ])
        chosen = controller._choose_return_hub(drone, state)
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["id"], "H2")

    def test_no_unsafe_fallback_when_every_hub_is_inside_an_active_nfz(self):
        controller = make_controller()
        drone = make_drone(x=100.0, y=500.0, battery=115.0)
        zone = {
            "id": "NFZ1", "x": 500.0, "y": 500.0, "radius": 900.0,
            "start_tick": 0, "end_tick": 200, "status": "ACTIVE",
        }
        state = make_state(
            no_fly_zones=[zone],
            hubs=[{
                "id": "H1", "x": 900.0, "y": 900.0, "charge_pads": 2,
                "occupied_pads": 0, "waiting_orders": 0,
                "power_status": "ONLINE", "blackout_in": None, "blackout_end": None,
            }],
        )
        self.assertIsNone(controller._choose_return_hub(drone, state))

    def test_mission_is_rejected_if_return_reserve_cannot_be_preserved(self):
        controller = make_controller()
        drone = make_drone(x=100.0, y=100.0, battery=20.0)
        state = make_state()
        order = {
            "id": "O1", "status": "AVAILABLE", "assigned_drone": None,
            "hub_id": "H1", "x": 850.0, "y": 850.0, "weight": 6.0,
            "priority": "URGENT", "base_reward": 120.0,
            "spawn_tick": 0, "deadline_tick": 120, "expire_tick": 180,
            "perishable": False, "decay_rate": 0.0,
        }
        plan = controller._task_plan(drone, order, state, {hub["id"]: hub for hub in state["hubs"]})
        self.assertIsNone(plan)

    def test_charging_requests_do_not_exceed_pad_capacity(self):
        controller = make_controller()
        hub = {
            "id": "H1", "x": 100.0, "y": 100.0, "charge_pads": 1,
            "occupied_pads": 0, "waiting_orders": 0,
            "power_status": "ONLINE", "blackout_in": None, "blackout_end": None,
        }
        low = make_drone("D01_R", 100.0, 100.0, battery=20.0)
        high = make_drone("D02_R", 100.0, 100.0, battery=70.0)
        state = make_state(hubs=[hub], drones=[low, high])
        actions = {action["drone_id"]: action for action in controller.decide(state)}
        self.assertEqual(actions["D01_R"]["type"], "CHARGE")
        self.assertEqual(actions["D02_R"]["type"], "IDLE")

    def test_map_waypoints_remain_inside_safe_map_bounds(self):
        controller = make_controller()
        zone = {
            "id": "NFZ1", "x": 70.0, "y": 500.0, "radius": 70.0,
            "start_tick": 0, "end_tick": 200, "status": "ACTIVE",
        }
        state = make_state(no_fly_zones=[zone])
        route = controller._route_plan(
            (10.0, 500.0), (400.0, 500.0), "RUNNER", 0.0, state, 0
        )
        self.assertIsNotNone(route)
        for x, y in route["path"]:
            self.assertGreaterEqual(x, 0.0)
            self.assertLessEqual(x, 1000.0)
            self.assertGreaterEqual(y, 0.0)
            self.assertLessEqual(y, 1000.0)


class Phase3IntegrationRegressionTests(unittest.TestCase):
    def test_docked_pickup_delivery_leg_starts_from_actual_position(self):
        controller = make_controller()
        drone = make_drone(x=110.0, y=100.0, battery=115.0)
        order = {
            "id": "O_DOCKED", "status": "AVAILABLE", "assigned_drone": None,
            "hub_id": "H1", "x": 180.0, "y": 100.0, "weight": 1.0,
            "priority": "STANDARD", "base_reward": 100.0,
            "spawn_tick": 0, "deadline_tick": 120, "expire_tick": 180,
            "perishable": False, "decay_rate": 0.0,
        }
        state = make_state(drones=[drone], orders=[order])
        original_route_plan = controller._route_plan
        starts = []

        def record_route_start(start, goal, *args, **kwargs):
            starts.append(start)
            return original_route_plan(start, goal, *args, **kwargs)

        controller._route_plan = record_route_start
        plan = controller._task_plan(
            drone, order, state, {hub["id"]: hub for hub in state["hubs"]}
        )
        self.assertIsNotNone(plan)
        self.assertGreaterEqual(len(starts), 3)
        self.assertEqual(starts[1], (110.0, 100.0))

    def test_docked_drone_only_leaves_outage_for_powered_hub_with_reserve(self):
        controller = make_controller()
        hubs = [
            {
                "id": "H1", "x": 100.0, "y": 100.0, "charge_pads": 2,
                "occupied_pads": 0, "waiting_orders": 0,
                "power_status": "OUTAGE", "blackout_in": None, "blackout_end": 60,
            },
            {
                "id": "H2", "x": 300.0, "y": 100.0, "charge_pads": 2,
                "occupied_pads": 0, "waiting_orders": 0,
                "power_status": "ONLINE", "blackout_in": None, "blackout_end": None,
            },
        ]
        drone = make_drone(x=100.0, y=100.0, battery=100.0)
        actions = controller.decide(make_state(hubs=hubs, drones=[drone]))
        self.assertEqual(actions[0]["type"], "MOVE")
        self.assertEqual(actions[0]["debug_label"], "seek_power")

    def test_docked_drone_waits_when_no_powered_hub_is_reachable_with_reserve(self):
        controller = make_controller()
        hubs = [
            {
                "id": "H1", "x": 100.0, "y": 100.0, "charge_pads": 2,
                "occupied_pads": 0, "waiting_orders": 0,
                "power_status": "OUTAGE", "blackout_in": None, "blackout_end": 60,
            },
            {
                "id": "H2", "x": 300.0, "y": 100.0, "charge_pads": 2,
                "occupied_pads": 0, "waiting_orders": 0,
                "power_status": "ONLINE", "blackout_in": None, "blackout_end": None,
            },
        ]
        drone = make_drone(x=100.0, y=100.0, battery=5.0)
        actions = controller.decide(make_state(hubs=hubs, drones=[drone]))
        self.assertEqual(actions[0]["type"], "IDLE")
        self.assertEqual(actions[0]["debug_label"], "wait_power")


if __name__ == "__main__":
    unittest.main()
