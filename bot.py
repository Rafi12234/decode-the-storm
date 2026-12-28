"""Adaptive fleet and battery-feasible task auction for Decode the Storm."""

from __future__ import annotations

import math

from skyfleet.helpers import (
    DELIVERY_RADIUS,
    DRONE_SPECS,
    HUB_DOCK_RADIUS,
    distance,
    estimate_battery,
    eta_ticks,
    intersects_storm,
    segment_intersects_circle,
)

PRIORITY_WEIGHT = {"CRITICAL": 4.0, "URGENT": 2.0, "STANDARD": 1.0}


class SkyFleetController:
    """Configuration-aware fleet with deterministic global task matching."""

    def __init__(self, config: dict) -> None:
        self.hubs = {h["id"]: dict(h) for h in config.get("hubs", [])}
        raw_specs = config.get("drone_specs") or DRONE_SPECS
        self.specs = {name: dict(spec) for name, spec in raw_specs.items()}
        self.dock_radius = float(config.get("hub_dock_radius", HUB_DOCK_RADIUS))
        self.delivery_radius = float(config.get("delivery_radius", DELIVERY_RADIUS))
        self.map_size = float(config.get("map_size", 1000.0))
        self.max_ticks = int(config.get("max_ticks", 240))
        self.assignments: dict[str, str] = {}

    def select_fleet(self, config: dict) -> list[dict] | None:
        """Draft a budget-aware fleet and distribute it across useful hub locations."""
        hubs = list(config.get("hubs", []))
        if not hubs:
            return None

        specs = config.get("drone_specs") or DRONE_SPECS
        budget = int(config.get("fleet_budget", 0))
        max_size = int(config.get("max_fleet_size", 14))
        biome = str(config.get("biome", "valley"))
        recon_zones = list(config.get("initial_recon_zones", []))
        recon_count = len(recon_zones)
        mountain_or_island = biome in ("mountain_frontier", "archipelago")
        high_payload_biome = biome in ("coastal_gale", "mountain_frontier", "archipelago")

        scout_count = 2 if recon_count else 1
        runner_count = 3
        heavy_count = 3 if high_payload_biome else 2
        scout_cap = 3 if recon_count else 1
        runner_cap = 5
        heavy_cap = 4 if mountain_or_island else 3

        def total_cost() -> int:
            return (
                scout_count * int(specs["SCOUT"]["cost"])
                + runner_count * int(specs["RUNNER"]["cost"])
                + heavy_count * int(specs["HEAVY"]["cost"])
            )

        # If a small/private scenario has a tighter budget or fleet limit,
        # reduce the draft while preserving at least one of each core role.
        while scout_count + runner_count + heavy_count > max_size or total_cost() > budget:
            if runner_count > 2:
                runner_count -= 1
            elif heavy_count > 2:
                heavy_count -= 1
            elif scout_count > 1:
                scout_count -= 1
            elif heavy_count > 1:
                heavy_count -= 1
            elif runner_count > 1:
                runner_count -= 1
            else:
                return None

        # Spend remaining budget on the role with the greatest scenario-level
        # need. The order depends on biome/recon signals, never a public map ID.
        if mountain_or_island:
            fill_order = ("HEAVY", "RUNNER", "SCOUT")
        elif recon_count:
            fill_order = ("RUNNER", "SCOUT", "HEAVY")
        else:
            fill_order = ("RUNNER", "HEAVY", "SCOUT")

        counts = {
            "SCOUT": scout_count,
            "RUNNER": runner_count,
            "HEAVY": heavy_count,
        }
        caps = {
            "SCOUT": scout_cap,
            "RUNNER": runner_cap,
            "HEAVY": heavy_cap,
        }
        while sum(counts.values()) < max_size:
            added = False
            for dclass in fill_order:
                cost = int(specs[dclass]["cost"])
                if counts[dclass] >= caps[dclass] or total_cost() + cost > budget:
                    continue
                if dclass == "SCOUT":
                    scout_count += 1
                elif dclass == "RUNNER":
                    runner_count += 1
                else:
                    heavy_count += 1
                counts[dclass] += 1
                added = True
                break
            if not added:
                break

        classes = (
            ["SCOUT"] * scout_count
            + ["RUNNER"] * runner_count
            + ["HEAVY"] * heavy_count
        )
        hub_counts = {str(h["id"]): 0 for h in hubs}
        map_size = float(config.get("map_size", 1000.0))

        def home_hub_for(dclass: str) -> dict:
            if dclass == "SCOUT" and recon_zones:
                sensor = float(specs["SCOUT"]["sensor_radius"])

                def scout_score(hub: dict) -> tuple[float, str]:
                    zone_distance = min(
                        distance(hub["x"], hub["y"], zone["x"], zone["y"])
                        for zone in recon_zones
                    )
                    occupied = hub_counts[str(hub["id"])]
                    score = zone_distance - sensor + occupied * 125.0 - int(hub.get("charge_pads", 1)) * 8.0
                    return score, str(hub["id"])

                return min(hubs, key=scout_score)

            def hub_score(hub: dict) -> tuple[float, str]:
                others = [other for other in hubs if other["id"] != hub["id"]]
                if others:
                    average_distance = sum(
                        distance(hub["x"], hub["y"], other["x"], other["y"])
                        for other in others
                    ) / len(others)
                else:
                    average_distance = 0.0
                centrality = 1.0 - min(1.0, average_distance / max(1.0, map_size))
                pads = float(hub.get("charge_pads", 1))
                occupied = hub_counts[str(hub["id"])]
                capacity_score = (pads + 0.25 + 0.25 * centrality) / ((1.0 + occupied) ** 1.35)
                return -capacity_score, str(hub["id"])

            return min(hubs, key=hub_score)

        draft: list[dict] = []
        for dclass in classes:
            home = home_hub_for(dclass)
            draft.append(
                {
                    "drone_class": dclass,
                    "home_hub": str(home["id"]),
                }
            )
            hub_counts[str(home["id"])] += 1

        return draft if draft else None

    def _at_hub(self, drone: dict, hub: dict) -> bool:
        return distance(drone["x"], drone["y"], hub["x"], hub["y"]) <= self.dock_radius

    def _docked_hub(self, drone: dict, hubs: list[dict]) -> dict | None:
        for hub in hubs:
            if self._at_hub(drone, hub):
                return hub
        return None

    def _blocked_by_nfz(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        no_fly_zones: list[dict],
        depart_tick: int,
        arrival_tick: int,
    ) -> bool:
        """Conservatively reject a direct leg crossing an active/upcoming NFZ."""
        for zone in no_fly_zones:
            radius = float(zone["radius"]) + 8.0
            if not segment_intersects_circle(
                x1, y1, x2, y2, zone["x"], zone["y"], radius
            ):
                continue
            status = zone.get("status", "ACTIVE")
            zone_start = int(zone.get("start_tick", depart_tick))
            zone_end = int(zone.get("end_tick", arrival_tick))
            if status == "ACTIVE" and zone_end >= depart_tick:
                return True
            if status == "WARNING" and zone_start <= arrival_tick and zone_end >= depart_tick:
                return True
        return False

    def _leg_eta(
        self,
        dclass: str,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        stop_radius: float,
        wind: dict,
        storms: list[dict],
        no_fly_zones: list[dict],
    ) -> int:
        leg_distance = distance(x1, y1, x2, y2)
        if leg_distance <= stop_radius:
            return 0
        travel_distance = leg_distance - stop_radius
        ratio = travel_distance / leg_distance
        target_x = x1 + (x2 - x1) * ratio
        target_y = y1 + (y2 - y1) * ratio
        virtual_drone = {
            "drone_class": dclass,
            "max_speed": float(self.specs[dclass]["max_speed"]),
            "x": x1,
            "y": y1,
        }
        raw_eta = eta_ticks(
            virtual_drone,
            target_x,
            target_y,
            wind=wind,
            storms=storms,
            no_fly_zones=no_fly_zones,
        )
        return max(1, int(math.ceil(raw_eta * 1.15)))

    def _leg_energy(
        self,
        dclass: str,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        stop_radius: float,
        payload_weight: float,
        storms: list[dict],
    ) -> float:
        leg_distance = max(
            0.0,
            distance(x1, y1, x2, y2) - stop_radius,
        )
        if leg_distance <= 1e-6:
            return 0.0
        through_storm = intersects_storm(x1, y1, x2, y2, storms)
        return float(
            estimate_battery(
                dclass,
                leg_distance,
                payload_weight,
                through_storm=through_storm,
                through_nfz=False,
            )
        )

    def _task_plan(
        self,
        drone: dict,
        order: dict,
        state: dict,
        hub_by_id: dict,
    ) -> dict | None:
        """Estimate pickup, loaded delivery and safe return before bidding."""
        if order.get("status") != "AVAILABLE":
            return None
        if order.get("assigned_drone") not in (None, ""):
            return None
        if drone.get("cargo"):
            return None

        dclass = str(drone["drone_class"])
        if dclass not in self.specs:
            return None
        source = hub_by_id.get(order.get("hub_id"))
        if source is None:
            return None

        tick = int(state["tick"])
        wind = state.get("wind", {"vx": 0.0, "vy": 0.0})
        storms = state.get("storms", [])
        no_fly_zones = state.get("no_fly_zones", [])
        dx = float(drone["x"])
        dy = float(drone["y"])
        sx = float(source["x"])
        sy = float(source["y"])
        ox = float(order["x"])
        oy = float(order["y"])
        weight = float(order["weight"])
        if weight > float(drone["max_payload"]) + 1e-6:
            return None

        # LOAD leaves a docked drone in place. Re-plan from its actual
        # pickup position before committing to the loaded leg.
        if self._at_hub(drone, source):
            sx, sy = dx, dy

        pickup_eta = self._leg_eta(
            dclass, dx, dy, sx, sy, self.dock_radius, wind, storms, no_fly_zones
        )
        if self._blocked_by_nfz(
            dx, dy, sx, sy, no_fly_zones, tick, tick + pickup_eta
        ):
            return None
        pickup_energy = self._leg_energy(
            dclass, dx, dy, sx, sy, self.dock_radius, 0.0, storms
        )

        delivery_eta = self._leg_eta(
            dclass, sx, sy, ox, oy, self.delivery_radius, wind, storms, no_fly_zones
        )
        delivery_departure = tick + pickup_eta + 1
        if self._blocked_by_nfz(
            sx,
            sy,
            ox,
            oy,
            no_fly_zones,
            delivery_departure,
            delivery_departure + delivery_eta,
        ):
            return None
        delivery_energy = self._leg_energy(
            dclass,
            sx,
            sy,
            ox,
            oy,
            self.delivery_radius,
            weight,
            storms,
        )

        estimated_delivery_tick = delivery_departure + delivery_eta + 1
        expire_tick = int(order.get("expire_tick", order.get("deadline_tick", tick)))
        if estimated_delivery_tick > expire_tick:
            return None

        best_return: dict | None = None
        best_return_cost = float("inf")
        for hub in state.get("hubs", []):
            hx = float(hub["x"])
            hy = float(hub["y"])
            return_eta = self._leg_eta(
                dclass,
                ox,
                oy,
                hx,
                hy,
                self.dock_radius,
                wind,
                storms,
                no_fly_zones,
            )
            return_departure = estimated_delivery_tick
            if self._blocked_by_nfz(
                ox,
                oy,
                hx,
                hy,
                no_fly_zones,
                return_departure,
                return_departure + return_eta,
            ):
                continue
            return_energy = self._leg_energy(
                dclass,
                ox,
                oy,
                hx,
                hy,
                self.dock_radius,
                0.0,
                storms,
            )
            power_status = hub.get("power_status", "ONLINE")
            power_penalty = 0.0
            if power_status == "OUTAGE":
                power_penalty = 24.0
            elif power_status == "WARNING":
                blackout_in = hub.get("blackout_in")
                if blackout_in is not None and int(blackout_in) <= return_eta:
                    power_penalty = 8.0
            pad_load = float(hub.get("occupied_pads", 0)) / max(
                1.0, float(hub.get("charge_pads", 1))
            )
            route_cost = return_energy + return_eta * 0.08 + power_penalty + pad_load * 3.0
            if route_cost < best_return_cost:
                best_return_cost = route_cost
                best_return = {
                    "hub_id": hub["id"],
                    "energy": return_energy,
                    "eta": return_eta,
                }

        if best_return is None:
            return None
        if estimated_delivery_tick + int(best_return["eta"]) >= self.max_ticks:
            return None

        max_battery = float(drone["max_battery"])
        battery = float(drone["battery"])
        reserve = max(10.0, max_battery * 0.18)
        estimated_energy = (
            pickup_energy
            + delivery_energy
            + float(best_return["energy"])
            + 0.5
        ) * 1.15 + reserve
        if battery + 1e-6 < estimated_energy:
            return None

        deadline_tick = int(order.get("deadline_tick", expire_tick))
        on_time = estimated_delivery_tick <= deadline_tick
        priority = str(order.get("priority", "STANDARD"))
        priority_value = PRIORITY_WEIGHT.get(priority, 1.0)
        freshness = 1.0
        if order.get("perishable", False):
            decay = float(order.get("decay_rate", 0.0))
            freshness = max(0.35, 1.0 - decay * (delivery_eta + 1))
        late_factor = 1.0 if on_time else 0.45
        early_factor = 1.0
        if on_time and priority in ("CRITICAL", "URGENT"):
            span = max(1, deadline_tick - int(order.get("spawn_tick", tick)))
            slack = max(0, deadline_tick - estimated_delivery_tick)
            early_factor += 0.18 * min(1.0, slack / span)

        reward = float(order["base_reward"]) * priority_value * freshness
        travel_ticks = max(
            1,
            pickup_eta + delivery_eta + int(best_return["eta"]) + 2,
        )
        energy_factor = 1.0 + estimated_energy / max(1.0, max_battery) * 0.25
        payload_fit = 0.96 + 0.08 * min(
            1.0,
            weight / max(1.0, float(drone["max_payload"])),
        )
        score = reward * late_factor * early_factor * payload_fit
        score /= travel_ticks * energy_factor

        return {
            "score": score,
            "delivery_tick": estimated_delivery_tick,
            "return_hub_id": best_return["hub_id"],
            "energy_required": estimated_energy,
        }

    def _choose_return_hub(
        self, drone: dict, state: dict, *, seeking_power: bool = False
    ) -> dict | None:
        """Only airborne drones need a fallback if no safe hub is reachable."""
        hubs = state.get("hubs", [])
        if not hubs:
            return None
        dclass = str(drone["drone_class"])
        tick = int(state["tick"])
        wind = state.get("wind", {"vx": 0.0, "vy": 0.0})
        storms = state.get("storms", [])
        no_fly_zones = state.get("no_fly_zones", [])
        max_battery = float(drone["max_battery"])
        battery = float(drone["battery"])
        reserve = max(5.0, max_battery * 0.08)
        best_feasible = None
        best_feasible_score = float("inf")
        best_fallback = None
        best_fallback_score = float("inf")

        for hub in hubs:
            if seeking_power and hub.get("power_status") == "OUTAGE":
                continue
            hx = float(hub["x"])
            hy = float(hub["y"])
            eta = self._leg_eta(
                dclass,
                float(drone["x"]),
                float(drone["y"]),
                hx,
                hy,
                self.dock_radius,
                wind,
                storms,
                no_fly_zones,
            )
            blocked = self._blocked_by_nfz(
                float(drone["x"]),
                float(drone["y"]),
                hx,
                hy,
                no_fly_zones,
                tick,
                tick + eta,
            )
            energy = self._leg_energy(
                dclass,
                float(drone["x"]),
                float(drone["y"]),
                hx,
                hy,
                self.dock_radius,
                float(drone.get("payload_weight", 0.0)),
                storms,
            )
            power_status = hub.get("power_status", "ONLINE")
            power_penalty = 0.0
            if power_status == "OUTAGE":
                power_penalty = max(24.0, max_battery * 0.30)
            elif power_status == "WARNING":
                blackout_in = hub.get("blackout_in")
                if blackout_in is not None and int(blackout_in) <= eta:
                    power_penalty = 8.0
            pad_load = float(hub.get("occupied_pads", 0)) / max(
                1.0, float(hub.get("charge_pads", 1))
            )
            score = energy + eta * 0.08 + power_penalty + pad_load * 3.0
            if not seeking_power and score < best_fallback_score:
                best_fallback_score = score
                best_fallback = hub
            if not blocked and battery + 1e-6 >= energy + reserve and score < best_feasible_score:
                best_feasible_score = score
                best_feasible = hub

        return best_feasible if best_feasible is not None else best_fallback

    def _cargo_target(self, drone: dict, order_by_id: dict) -> dict | None:
        carried = [
            order_by_id[oid]
            for oid in drone.get("cargo", [])
            if oid in order_by_id and order_by_id[oid].get("status") == "LOADED"
        ]
        if not carried:
            return None
        return min(
            carried,
            key=lambda order: (
                -PRIORITY_WEIGHT.get(order.get("priority", "STANDARD"), 1.0),
                int(order.get("deadline_tick", self.max_ticks)),
                0 if order.get("perishable", False) else 1,
                str(order["id"]),
            ),
        )

    def decide(self, state: dict) -> list[dict]:
        """Reserve feasible work fleet-wide, then issue one deterministic action per drone."""
        actions: list[dict] = []
        tick = int(state["tick"])
        drones = state.get("drones", [])
        orders = state.get("orders", [])
        hubs = state.get("hubs", [])
        drone_by_id = {drone["id"]: drone for drone in drones}
        order_by_id = {order["id"]: order for order in orders}
        hub_by_id = {hub["id"]: hub for hub in hubs}

        # Keep only assignments that still refer to a visible, available order
        # and remain battery-feasible from the drone's current position.
        reserved_orders: set[str] = set()
        for drone_id in sorted(list(self.assignments.keys())):
            drone = drone_by_id.get(drone_id)
            order_id = self.assignments.get(drone_id)
            order = order_by_id.get(order_id)
            valid = (
                drone is not None
                and not drone.get("crashed", False)
                and not drone.get("cargo")
                and order is not None
                and order.get("status") == "AVAILABLE"
                and order.get("assigned_drone") in (None, "")
                and order_id not in reserved_orders
            )
            if valid and self._task_plan(drone, order, state, hub_by_id) is not None:
                reserved_orders.add(order_id)
            else:
                self.assignments.pop(drone_id, None)

        # Fleet-wide auction: rank all feasible drone/order pairs before
        # matching. This avoids order-of-drone greedy bias and duplicate claims.
        bids: list[tuple[float, str, str]] = []
        available_orders = [
            order
            for order in orders
            if order.get("status") == "AVAILABLE"
            and order.get("assigned_drone") in (None, "")
            and order["id"] not in reserved_orders
        ]
        busy_drones = set(self.assignments.keys())
        for drone in drones:
            drone_id = str(drone["id"])
            if drone.get("crashed", False) or drone.get("cargo") or drone_id in busy_drones:
                continue
            for order in available_orders:
                plan = self._task_plan(drone, order, state, hub_by_id)
                if plan is not None:
                    bids.append((-float(plan["score"]), drone_id, str(order["id"])))

        bids.sort(key=lambda bid: (bid[0], bid[1], bid[2]))
        for negative_score, drone_id, order_id in bids:
            if drone_id in self.assignments or order_id in reserved_orders:
                continue
            self.assignments[drone_id] = order_id
            reserved_orders.add(order_id)

        # Execute retained assignments and recover idle drones.
        for drone in drones:
            if drone.get("crashed", False):
                self.assignments.pop(str(drone["id"]), None)
                continue

            drone_id = str(drone["id"])
            battery = float(drone["battery"])
            max_battery = float(drone["max_battery"])
            cargo_target = self._cargo_target(drone, order_by_id)

            if cargo_target is not None:
                self.assignments.pop(drone_id, None)
                if distance(
                    drone["x"], drone["y"], cargo_target["x"], cargo_target["y"]
                ) <= self.delivery_radius:
                    actions.append(
                        {
                            "type": "DELIVER",
                            "drone_id": drone_id,
                            "order_id": cargo_target["id"],
                            "debug_label": "deliver_priority",
                        }
                    )
                else:
                    actions.append(
                        {
                            "type": "MOVE",
                            "drone_id": drone_id,
                            "x": float(cargo_target["x"]),
                            "y": float(cargo_target["y"]),
                            "debug_label": "to_delivery",
                        }
                    )
                continue

            assigned_order_id = self.assignments.get(drone_id)
            assigned_order = order_by_id.get(assigned_order_id)
            if (
                assigned_order is not None
                and assigned_order.get("status") == "AVAILABLE"
                and assigned_order.get("assigned_drone") in (None, "")
            ):
                source = hub_by_id.get(assigned_order.get("hub_id"))
                if source is not None:
                    if self._at_hub(drone, source):
                        actions.append(
                            {
                                "type": "LOAD",
                                "drone_id": drone_id,
                                "hub_id": source["id"],
                                "order_ids": [assigned_order["id"]],
                                "debug_label": "auction_load",
                            }
                        )
                        self.assignments.pop(drone_id, None)
                    else:
                        actions.append(
                            {
                                "type": "MOVE",
                                "drone_id": drone_id,
                                "x": float(source["x"]),
                                "y": float(source["y"]),
                                "debug_label": "to_pickup_hub",
                            }
                        )
                    continue
            self.assignments.pop(drone_id, None)

            docked = self._docked_hub(drone, hubs)
            if docked is not None:
                if battery < max_battery - 1.0:
                    if docked.get("power_status", "ONLINE") != "OUTAGE":
                        actions.append(
                            {
                                "type": "CHARGE",
                                "drone_id": drone_id,
                                "hub_id": docked["id"],
                                "debug_label": "recharge",
                            }
                        )
                    else:
                        alternate = self._choose_return_hub(drone, state, seeking_power=True)
                        if alternate is not None and alternate["id"] != docked["id"]:
                            actions.append(
                                {
                                    "type": "MOVE",
                                    "drone_id": drone_id,
                                    "x": float(alternate["x"]),
                                    "y": float(alternate["y"]),
                                    "debug_label": "seek_power",
                                }
                            )
                        else:
                            actions.append(
                                {
                                    "type": "IDLE",
                                    "drone_id": drone_id,
                                    "debug_label": "wait_power",
                                }
                            )
                else:
                    actions.append(
                        {
                            "type": "IDLE",
                            "drone_id": drone_id,
                            "debug_label": "ready",
                        }
                    )
                continue

            return_hub = self._choose_return_hub(drone, state)
            if return_hub is not None:
                if self._at_hub(drone, return_hub):
                    if return_hub.get("power_status", "ONLINE") != "OUTAGE" and battery < max_battery - 1.0:
                        actions.append(
                            {
                                "type": "CHARGE",
                                "drone_id": drone_id,
                                "hub_id": return_hub["id"],
                                "debug_label": "recharge",
                            }
                        )
                    else:
                        actions.append(
                            {
                                "type": "IDLE",
                                "drone_id": drone_id,
                                "debug_label": "dock_idle",
                            }
                        )
                else:
                    actions.append(
                        {
                            "type": "MOVE",
                            "drone_id": drone_id,
                            "x": float(return_hub["x"]),
                            "y": float(return_hub["y"]),
                            "debug_label": "return_hub",
                        }
                    )
            else:
                actions.append(
                    {
                        "type": "IDLE",
                        "drone_id": drone_id,
                        "debug_label": "no_safe_hub",
                    }
                )

        return actions
