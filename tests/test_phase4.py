"""Phase 4 tests for reconnaissance, batching, perishables and relay coordination."""

import unittest

from bot import SkyFleetController


def make_controller(recon_zones=None):
    return SkyFleetController({
        "map_size": 1000.0,
        "max_ticks": 240,
        "hubs": [
            {"id": "H1", "x": 100.0, "y": 100.0, "charge_pads": 2},
            {"id": "H2", "x": 900.0, "y": 100.0, "charge_pads": 2},
        ],
        "initial_recon_zones": recon_zones or [],
    })


def make_hub(hub_id="H1", x=100.0, y=100.0, pads=2):
    return {
        "id": hub_id, "x": x, "y": y, "charge_pads": pads,
        "occupied_pads": 0, "waiting_orders": 0,
        "power_status": "ONLINE", "blackout_in": None, "blackout_end": None,
    }


def make_drone(
    drone_id="D01_R", drone_class="RUNNER", x=100.0, y=100.0,
    battery=None, max_payload=None, sensor_radius=None,
):
    defaults = {
        "SCOUT": (42.0, 4.0, 85.0, 160.0),
        "RUNNER": (32.0, 7.5, 115.0, 100.0),
        "HEAVY": (22.0, 16.0, 155.0, 80.0),
    }
    speed, payload, max_battery, sensor = defaults[drone_class]
    return {
        "id": drone_id,
        "drone_class": drone_class,
        "x": x,
        "y": y,
        "battery": max_battery if battery is None else battery,
        "max_battery": max_battery,
        "max_speed": speed,
        "max_payload": payload if max_payload is None else max_payload,
        "sensor_radius": sensor if sensor_radius is None else sensor_radius,
        "payload_weight": 0.0,
        "cargo": [],
        "crashed": False,
    }


def make_order(order_id, x, y=100.0, **changes):
    order = {
        "id": order_id, "x": x, "y": y, "hub_id": "H1",
        "origin_hub_id": "H1", "weight": 2.0, "priority": "STANDARD",
        "spawn_tick": 0, "deadline_tick": 100, "expire_tick": 150,
        "base_reward": 100.0, "perishable": False, "decay_rate": 0.0,
        "first_loaded_tick": None, "status": "AVAILABLE", "assigned_drone": None,
    }
    order.update(changes)
    return order


def make_state(drones, orders=None, recon_zones=None, tick=0, hubs=None):
    return {
        "tick": tick,
        "max_ticks": 240,
        "map_size": 1000.0,
        "wind": {"vx": 0.0, "vy": 0.0},
        "wind_forecast": [],
        "storms": [],
        "no_fly_zones": [],
        "hub_blackouts": [],
        "hubs": hubs or [make_hub(), make_hub("H2", 900.0, 100.0)],
        "drones": drones,
        "orders": orders or [],
        "recon_zones": recon_zones or [],
    }


class Phase4ReconTests(unittest.TestCase):
    def test_scout_is_dispatched_using_sensor_radius_not_zone_radius(self):
        zone = {
            "id": "R1", "x": 500.0, "y": 100.0, "radius": 12.0,
            "active_tick": 0, "expire_tick": 200, "hidden_order_count": 4,
        }
        bot = make_controller([zone])
        scout = make_drone("D01_S", "SCOUT")
        state = make_state([scout], recon_zones=[dict(zone, scanned=False)])
        actions = {a["drone_id"]: a for a in bot.decide(state)}
        self.assertEqual(actions["D01_S"]["type"], "MOVE")
        self.assertEqual(actions["D01_S"]["debug_label"], "recon_dispatch")
        self.assertEqual((actions["D01_S"]["x"], actions["D01_S"]["y"]), (500.0, 100.0))
        self.assertEqual(bot.recon_assignments["D01_S"], "R1")

    def test_future_recon_window_is_reserved_without_early_sensor_scan(self):
        zone = {
            "id": "R2", "x": 500.0, "y": 100.0, "radius": 10.0,
            "active_tick": 20, "expire_tick": 200, "hidden_order_count": 3,
        }
        bot = make_controller([zone])
        scout = make_drone("D01_S", "SCOUT")
        state = make_state([scout], recon_zones=[], tick=0)
        actions = {a["drone_id"]: a for a in bot.decide(state)}
        self.assertEqual(bot.recon_assignments["D01_S"], "R2")
        self.assertEqual(actions["D01_S"]["type"], "IDLE")
        self.assertEqual(actions["D01_S"]["debug_label"], "recon_wait_window")


class Phase4BatchTests(unittest.TestCase):
    def test_compatible_orders_are_loaded_as_one_safe_batch(self):
        bot = make_controller()
        drone = make_drone("D01_R", "RUNNER")
        orders = [
            make_order("O1", 200.0, base_reward=120.0),
            make_order("O2", 260.0, base_reward=120.0),
        ]
        state = make_state([drone], orders)
        actions = {a["drone_id"]: a for a in bot.decide(state)}
        self.assertEqual(actions["D01_R"]["type"], "LOAD")
        self.assertEqual(set(actions["D01_R"]["order_ids"]), {"O1", "O2"})
        self.assertEqual(actions["D01_R"]["debug_label"], "batch_load")

    def test_overweight_pair_is_not_batched(self):
        bot = make_controller()
        drone = make_drone("D01_R", "RUNNER")
        orders = [
            make_order("O1", 200.0, weight=4.2),
            make_order("O2", 260.0, weight=4.2),
        ]
        state = make_state([drone], orders)
        actions = {a["drone_id"]: a for a in bot.decide(state)}
        self.assertEqual(actions["D01_R"]["type"], "LOAD")
        self.assertEqual(len(actions["D01_R"]["order_ids"]), 1)


class Phase4PerishableTests(unittest.TestCase):
    def test_relay_freshness_uses_original_first_load_tick(self):
        bot = make_controller()
        order = make_order(
            "P1", 300.0, perishable=True, decay_rate=0.02,
            first_loaded_tick=5, status="AVAILABLE",
        )
        self.assertAlmostEqual(bot._freshness_at(order, 30, 20), 0.5)

    def test_perishable_projected_value_decreases_with_full_transit_time(self):
        bot = make_controller()
        order = make_order(
            "P1", 300.0, perishable=True, decay_rate=0.02,
            first_loaded_tick=5,
        )
        early = bot._projected_order_value(order, 20, 5)
        late = bot._projected_order_value(order, 30, 5)
        self.assertGreater(early, late)


class Phase4RelayTests(unittest.TestCase):
    def relay_world(self, reverse=False):
        bot = make_controller()
        sender = make_drone("D01_H", "HEAVY", x=100.0, y=100.0)
        receiver = make_drone("D02_R", "RUNNER", x=100.0, y=100.0)
        if reverse:
            drones = [receiver, sender]
        else:
            drones = [sender, receiver]
        order = make_order(
            "O_RELAY", 800.0, 100.0, weight=2.0, priority="URGENT",
            deadline_tick=110, expire_tick=160, base_reward=180.0,
            first_loaded_tick=0, status="LOADED", assigned_drone="D01_H",
        )
        sender["cargo"] = ["O_RELAY"]
        sender["payload_weight"] = 2.0
        return bot, make_state(drones, [order]), order

    def test_faster_receiver_gets_same_tick_ordered_relay(self):
        bot, state, order = self.relay_world()
        actions = {a["drone_id"]: a for a in bot.decide(state)}
        self.assertEqual(actions["D01_H"]["type"], "UNLOAD")
        self.assertEqual(actions["D02_R"]["type"], "LOAD")
        self.assertEqual(actions["D02_R"]["order_ids"], ["O_RELAY"])

    def test_relay_load_is_deferred_when_receiver_executes_first(self):
        bot, state, order = self.relay_world(reverse=True)
        first = {a["drone_id"]: a for a in bot.decide(state)}
        self.assertEqual(first["D01_H"]["type"], "UNLOAD")
        self.assertEqual(first["D02_R"]["type"], "IDLE")
        self.assertIn("O_RELAY", bot.pending_relay_loads)

        order["status"] = "AVAILABLE"
        order["assigned_drone"] = None
        order["hub_id"] = "H1"
        state["tick"] = 1
        state["drones"][1]["cargo"] = []
        state["drones"][1]["payload_weight"] = 0.0
        second = {a["drone_id"]: a for a in bot.decide(state)}
        self.assertEqual(second["D02_R"]["type"], "LOAD")
        self.assertEqual(second["D02_R"]["order_ids"], ["O_RELAY"])

    def test_relay_is_not_used_when_direct_delivery_is_better(self):
        bot = make_controller()
        sender = make_drone("D01_S", "SCOUT", x=100.0, y=100.0)
        receiver = make_drone("D02_H", "HEAVY", x=100.0, y=100.0)
        order = make_order(
            "O_DIRECT", 800.0, 100.0, weight=2.0,
            first_loaded_tick=0, status="LOADED", assigned_drone="D01_S",
        )
        sender["cargo"] = ["O_DIRECT"]
        sender["payload_weight"] = 2.0
        state = make_state([sender, receiver], [order])
        actions = {a["drone_id"]: a for a in bot.decide(state)}
        self.assertNotEqual(actions["D01_S"]["type"], "UNLOAD")


class Phase4ChargingTests(unittest.TestCase):
    def test_current_pad_occupants_are_reissued_charge_requests(self):
        bot = make_controller()
        first = make_drone("D01_R", "RUNNER", battery=20.0)
        second = make_drone("D02_R", "RUNNER", battery=30.0)
        first["status"] = "CHARGING"
        second["status"] = "DOCKED"
        hubs = [make_hub(pads=2), make_hub("H2", 900.0, 100.0)]
        hubs[0]["occupied_pads"] = 1
        state = make_state([first, second], hubs=hubs)
        actions = {a["drone_id"]: a for a in bot.decide(state)}
        self.assertEqual(actions["D01_R"]["type"], "CHARGE")
        self.assertEqual(actions["D02_R"]["type"], "CHARGE")
