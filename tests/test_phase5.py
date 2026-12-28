"""Focused Phase 5 tests for score alignment and adaptive final tuning."""

import unittest

from bot import SkyFleetController


def controller(config=None):
    return SkyFleetController(config or {
        "map_size": 1000.0,
        "max_ticks": 240,
        "wind_forecast_horizon": 20,
        "hubs": [
            {"id": "H1", "x": 100.0, "y": 100.0, "charge_pads": 2},
            {"id": "H2", "x": 900.0, "y": 900.0, "charge_pads": 2},
        ],
    })


def hub(hub_id, x, y, pads=2, power="ONLINE", blackout_end=None):
    return {
        "id": hub_id, "x": x, "y": y, "charge_pads": pads,
        "occupied_pads": 0, "waiting_orders": 0,
        "power_status": power, "blackout_in": None,
        "blackout_end": blackout_end,
    }


def drone(drone_id, kind, x, y, battery, max_battery, payload, speed):
    return {
        "id": drone_id, "drone_class": kind, "x": x, "y": y,
        "battery": battery, "max_battery": max_battery,
        "max_payload": payload, "max_speed": speed,
        "sensor_radius": {"SCOUT": 160.0, "RUNNER": 100.0, "HEAVY": 80.0}[kind],
        "payload_weight": 0.0, "cargo": [], "crashed": False,
    }


def state(drones, orders=None, hubs=None, wind=None, forecast=None):
    return {
        "tick": 0, "max_ticks": 240, "map_size": 1000.0,
        "wind": wind or {"vx": 0.0, "vy": 0.0},
        "wind_forecast": forecast or [],
        "storms": [], "no_fly_zones": [], "hub_blackouts": [],
        "hubs": hubs or [hub("H1", 100.0, 100.0), hub("H2", 900.0, 900.0)],
        "drones": drones, "orders": orders or [], "recon_zones": [],
    }


class ScoreAlignmentTests(unittest.TestCase):
    def test_on_time_value_matches_delivery_plus_sla_weights(self):
        bot = controller()
        order = {
            "priority": "STANDARD", "base_reward": 100.0,
            "deadline_tick": 100, "spawn_tick": 0,
            "perishable": False,
        }
        self.assertAlmostEqual(bot._projected_order_value(order, 50, 0), 100.0)

    def test_late_value_matches_half_delivery_points_and_zero_sla(self):
        bot = controller()
        order = {
            "priority": "URGENT", "base_reward": 100.0,
            "deadline_tick": 100, "spawn_tick": 0,
            "perishable": False,
        }
        expected = 100.0 * 2.0 * (225.0 / 700.0)
        self.assertAlmostEqual(bot._projected_order_value(order, 101, 0), expected)

    def test_early_bonus_matches_public_sixty_over_seven_hundred_weight(self):
        bot = controller()
        order = {
            "priority": "CRITICAL", "base_reward": 100.0,
            "deadline_tick": 100, "spawn_tick": 0,
            "perishable": False,
        }
        expected = 100.0 * 4.0 * (1.0 + (60.0 / 700.0) * 0.5)
        self.assertAlmostEqual(bot._projected_order_value(order, 50, 0), expected)

    def test_perishable_freshness_is_applied_before_score_contribution(self):
        bot = controller()
        order = {
            "priority": "URGENT", "base_reward": 100.0,
            "deadline_tick": 100, "spawn_tick": 0,
            "perishable": True, "decay_rate": 0.02,
            "first_loaded_tick": 0,
        }
        expected = 100.0 * 2.0 * 0.35 * (1.0 + (60.0 / 700.0) * 0.5)
        self.assertAlmostEqual(bot._projected_order_value(order, 50, 0), expected)


class AdaptiveSearchTests(unittest.TestCase):
    def test_candidate_shortlists_scale_with_visible_order_volume_and_stay_bounded(self):
        bot = controller()
        self.assertEqual(bot._candidate_limits(0), (36, 12))
        self.assertEqual(bot._candidate_limits(149), (43, 14))
        self.assertEqual(bot._candidate_limits(500), (61, 20))
        self.assertEqual(bot._candidate_limits(1000), (64, 20))


class RouteMarginTests(unittest.TestCase):
    def test_clear_short_route_uses_calibrated_base_margin(self):
        bot = controller()
        weather = {"wind": {"vx": 0.0, "vy": 0.0}, "wind_forecast": []}
        self.assertAlmostEqual(
            bot._route_energy_multiplier(weather, 0, 10, [{"storm_penalty": 0.0}]),
            1.18,
        )

    def test_long_route_adds_forecast_horizon_uncertainty(self):
        bot = controller()
        weather = {"wind": {"vx": 0.0, "vy": 0.0}, "wind_forecast": []}
        self.assertAlmostEqual(
            bot._route_energy_multiplier(weather, 0, 30, [{"storm_penalty": 0.0}]),
            1.20,
        )

    def test_weather_variability_adds_energy_margin(self):
        bot = controller()
        weather = {
            "wind": {"vx": 0.0, "vy": 0.0},
            "wind_forecast": [{"tick": 8, "vx": 5.0, "vy": 0.0}],
        }
        self.assertAlmostEqual(
            bot._route_energy_multiplier(weather, 0, 12, [{"storm_penalty": 0.0}]),
            1.20,
        )

    def test_storm_exposure_and_forced_nfz_escape_add_margin(self):
        bot = controller()
        weather = {"wind": {"vx": 0.0, "vy": 0.0}, "wind_forecast": []}
        self.assertAlmostEqual(
            bot._route_energy_multiplier(
                weather, 0, 10,
                [{"storm_penalty": 1.0, "forced_nfz": True}],
            ),
            1.26,
        )


    def test_engine_adjusted_storm_and_nfz_energy_are_not_counted_twice(self):
        bot = controller()
        weather = {"wind": {"vx": 0.0, "vy": 0.0}, "wind_forecast": []}
        self.assertAlmostEqual(
            bot._route_energy_multiplier(
                weather, 0, 10,
                [{
                    "storm_penalty": 1.0,
                    "forced_nfz": True,
                    "storm_energy_adjusted": True,
                    "forced_nfz_energy_adjusted": True,
                }],
            ),
            1.18,
        )

    def test_route_energy_margin_is_bounded_under_combined_uncertainty(self):
        bot = controller()
        weather = {
            "wind": {"vx": 0.0, "vy": 0.0},
            "wind_forecast": [{"tick": 8, "vx": 5.0, "vy": 0.0}],
        }
        self.assertAlmostEqual(
            bot._route_energy_multiplier(
                weather, 0, 30,
                [{"storm_penalty": 1.0, "forced_nfz": True}],
            ),
            1.28,
        )

class FleetPlacementTests(unittest.TestCase):
    def config(self):
        return {
            "map_size": 1000.0, "max_ticks": 240,
            "biome": "valley", "fleet_budget": 1000, "max_fleet_size": 14,
            "drone_specs": {
                "SCOUT": {"cost": 80, "max_speed": 42.0, "max_payload": 4.0,
                          "max_battery": 85.0, "sensor_radius": 160.0},
                "RUNNER": {"cost": 110, "max_speed": 32.0, "max_payload": 7.5,
                           "max_battery": 115.0, "sensor_radius": 100.0},
                "HEAVY": {"cost": 150, "max_speed": 22.0, "max_payload": 16.0,
                          "max_battery": 155.0, "sensor_radius": 80.0},
            },
            "hubs": [
                {"id": "H1", "x": 100.0, "y": 100.0, "charge_pads": 2},
                {"id": "H2", "x": 900.0, "y": 900.0, "charge_pads": 2},
            ],
            "initial_recon_zones": [],
        }

    def test_two_recon_zones_reserve_three_scouts(self):
        config = self.config()
        config["initial_recon_zones"] = [
            {"id": "R1", "x": 200.0, "y": 200.0},
            {"id": "R2", "x": 800.0, "y": 800.0},
        ]
        draft = controller(config).select_fleet(config)
        self.assertEqual(sum(item["drone_class"] == "SCOUT" for item in draft), 3)

    def test_non_overlapping_recon_windows_reserve_only_two_scouts_without_spare_budget(self):
        config = self.config()
        config["fleet_budget"] = 790
        config["initial_recon_zones"] = [
            {"id": "R1", "x": 200.0, "y": 200.0, "active_tick": 10, "expire_tick": 50},
            {"id": "R2", "x": 800.0, "y": 800.0, "active_tick": 60, "expire_tick": 120},
        ]
        draft = controller(config).select_fleet(config)
        self.assertEqual(sum(item["drone_class"] == "SCOUT" for item in draft), 2)

    def test_spare_budget_can_add_one_general_purpose_scout(self):
        config = self.config()
        config["initial_recon_zones"] = [
            {"id": "R1", "x": 200.0, "y": 200.0},
        ]
        draft = controller(config).select_fleet(config)
        self.assertEqual(sum(item["drone_class"] == "SCOUT" for item in draft), 3)

    def test_fleet_placement_avoids_early_storm_exposed_hub(self):
        config = self.config()
        config["initial_storms"] = [{
            "id": "S1", "x": 100.0, "y": 100.0, "radius": 180.0,
            "base_radius": 180.0, "target_radius": 180.0,
            "surge_status": "CALM",
        }]
        draft = controller(config).select_fleet(config)
        counts = {
            hub_id: sum(item["home_hub"] == hub_id for item in draft)
            for hub_id in ("H1", "H2")
        }
        self.assertGreater(counts["H2"], counts["H1"])

    def test_fleet_placement_avoids_early_blackout_hub(self):
        config = self.config()
        config["initial_hub_blackouts"] = [{
            "id": "B1", "hub_id": "H1",
            "warn_tick": 2, "start_tick": 10, "end_tick": 80,
        }]
        draft = controller(config).select_fleet(config)
        counts = {
            hub_id: sum(item["home_hub"] == hub_id for item in draft)
            for hub_id in ("H1", "H2")
        }
        self.assertGreater(counts["H2"], counts["H1"])


class ReconAndChargingTests(unittest.TestCase):
    def test_recon_staging_margin_expands_with_forecast_wind(self):
        bot = controller()
        calm = {"wind": {"vx": 0.0, "vy": 0.0}, "wind_forecast": []}
        windy = {
            "wind": {"vx": 0.0, "vy": 0.0},
            "wind_forecast": [{"tick": 10, "vx": 10.0, "vy": 0.0}],
        }
        self.assertAlmostEqual(bot._recon_stage_margin(calm), 18.0)
        self.assertAlmostEqual(bot._recon_stage_margin(windy), 25.0)

    def test_powered_return_hub_is_preferred_to_nearer_unpowered_hub(self):
        bot = controller()
        world = state(
            drones=[],
            hubs=[
                hub("H1", 510.0, 500.0, power="OUTAGE", blackout_end=200),
                hub("H2", 600.0, 500.0, power="ONLINE"),
            ],
        )
        aircraft = drone("D01_H", "HEAVY", 500.0, 500.0, 155.0, 155.0, 16.0, 22.0)
        chosen = bot._choose_return_hub(aircraft, world)
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen["id"], "H2")

    def test_power_recovery_does_not_choose_a_hub_without_full_reserve(self):
        bot = controller()
        world = state(
            drones=[],
            hubs=[hub("H1", 600.0, 500.0, power="ONLINE")],
        )
        aircraft = drone("D01_H", "HEAVY", 500.0, 500.0, 15.0, 155.0, 16.0, 22.0)
        bot._route_plan = lambda *args, **kwargs: {
            "path": [(500.0, 500.0), (600.0, 500.0)],
            "eta": 5,
            "energy": 10.0,
            "distance": 100.0,
        }
        chosen = bot._choose_return_hub(aircraft, world, seeking_power=True)
        self.assertIsNone(chosen)

    def test_high_payload_waiting_demand_breaks_charging_pad_ties(self):
        bot = controller()
        heavy = drone("D01_H", "HEAVY", 100.0, 100.0, 46.5, 155.0, 16.0, 22.0)
        runner = drone("D02_R", "RUNNER", 100.0, 100.0, 34.5, 115.0, 7.5, 32.0)
        waiting = {
            "id": "O_HEAVY", "x": 500.0, "y": 100.0, "hub_id": "H1",
            "origin_hub_id": "H1", "weight": 10.0, "priority": "URGENT",
            "spawn_tick": 0, "deadline_tick": 100, "expire_tick": 150,
            "base_reward": 100.0, "perishable": False, "decay_rate": 0.0,
            "first_loaded_tick": None, "status": "AVAILABLE", "assigned_drone": None,
        }
        world = state(
            [heavy, runner], [waiting],
            [hub("H1", 100.0, 100.0, pads=1), hub("H2", 900.0, 900.0)],
        )
        actions = {item["drone_id"]: item for item in bot.decide(world)}
        self.assertEqual(actions["D01_H"]["type"], "CHARGE")
        self.assertEqual(actions["D02_R"]["type"], "IDLE")
        self.assertEqual(actions["D02_R"]["debug_label"], "wait_for_pad")


if __name__ == "__main__":
    unittest.main()
