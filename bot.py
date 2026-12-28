"""Adaptive fleet and battery-feasible task auction for Decode the Storm."""

from __future__ import annotations

import heapq
import math

from skyfleet.helpers import (
    DELIVERY_RADIUS,
    DIST_DRAIN_COEFF,
    DRONE_SPECS,
    HUB_DOCK_RADIUS,
    NFZ_EXTRA_DRAIN,
    NFZ_SPEED_MULT,
    STORM_BATTERY_MULT,
    STORM_SPEED_MULT,
    STORM_WIND_COUPLING,
    WEIGHT_DRAIN_COEFF,
    WIND_DRIFT_FACTOR,
    distance,
    estimate_battery,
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
        self.wind_forecast_horizon = int(config.get("wind_forecast_horizon", 20))
        self.assignments: dict[str, str] = {}
        self.batch_assignments: dict[str, tuple[str, ...]] = {}
        self.cargo_sequences: dict[str, tuple[str, ...]] = {}
        self.recon_zone_defs = {
            str(zone["id"]): dict(zone)
            for zone in config.get("initial_recon_zones", [])
            if zone.get("id") is not None
        }
        self.recon_assignments: dict[str, str] = {}
        self.recon_completed_zones: set[str] = set()
        self.relocations: dict[str, str] = {}
        self.transfer_stops: dict[str, str] = {}
        self.relay_plans: dict[str, dict] = {}
        self.pending_relay_loads: dict[str, dict] = {}
        self.charge_rate = max(1.0, float(config.get("charge_rate", 9.0)))
        self.wind_drift = float(config.get("wind_drift_factor", WIND_DRIFT_FACTOR))
        self.storm_wind_coupling = float(config.get("storm_wind_coupling", STORM_WIND_COUPLING))
        self._live_state = None
        self.recovering = set()
        self.search_edges = 0
        self.bidding = False
        self.route_cache: dict[tuple, dict | None] = {}
        self.task_plan_cache: dict[tuple[str, str], dict | None] = {}
        self.planned_hub_arrivals: dict[str, int] = {}
        self.wind_average_cache: dict[tuple, dict] = {}
        self.storm_position_cache: dict[tuple, list[tuple[float, float]]] = {}
        self.storm_envelope_cache: dict[tuple, list[dict]] = {}


    def select_fleet(self, config: dict) -> list[dict] | None:
        """Draft a budget-aware fleet and distribute it across useful hub locations."""
        hubs = list(config.get("hubs", []))
        if not hubs:
            return None

        hubs = [h for h in hubs if h.get("charge_pads", 1) > 0] or hubs
        specs = config.get("drone_specs") or DRONE_SPECS
        budget = int(config.get("fleet_budget", 0))
        max_size = min(14, int(config.get("max_fleet_size", 14)))
        biome = str(config.get("biome", "valley"))
        recon_zones = list(config.get("initial_recon_zones", []))
        recon_count = len(recon_zones)
        horizon = int(config.get("max_ticks", 240))
        recon_events = []
        for zone in recon_zones:
            start_tick = int(zone.get("active_tick", 0))
            end_tick = int(zone.get("expire_tick", horizon))
            if end_tick >= start_tick:
                recon_events.append((start_tick, 1))
                recon_events.append((end_tick + 1, -1))
        active_recon_zones = 0
        max_concurrent_recon_zones = 0
        for _, delta in sorted(recon_events, key=lambda event: (event[0], event[1])):
            active_recon_zones += delta
            max_concurrent_recon_zones = max(max_concurrent_recon_zones, active_recon_zones)

        initial_storms = list(config.get("initial_storms", []))
        initial_blackouts = list(config.get("initial_hub_blackouts", []))
        mountain_or_island = biome in ("mountain_frontier", "archipelago")
        high_payload_biome = biome in ("coastal_gale", "mountain_frontier", "archipelago")

        # One Scout is the baseline; add one for each concurrently active
        # recon zone, up to three, while preserving budget and fleet-size checks.
        scout_count = min(3, 1 + min(2, max_concurrent_recon_zones))
        runner_count = 3
        heavy_count = 3 if high_payload_biome else 2
        scout_cap = min(3, 1 + min(2, max_concurrent_recon_zones)) if recon_count else 1
        runner_cap = 5
        heavy_cap = 4 if mountain_or_island else 3

        def hub_risk(hub: dict) -> float:
            """Estimate early hub exposure from only tick-0 public configuration."""
            risk = 0.0
            for storm in initial_storms:
                radius = max(
                    float(storm.get("radius", 0.0)),
                    float(storm.get("base_radius", 0.0)),
                )
                if storm.get("surge_status") in ("WARNING", "SURGE"):
                    radius = max(radius, float(storm.get("target_radius", radius)))
                buffer_radius = radius + 70.0
                separation = distance(
                    float(hub["x"]), float(hub["y"]),
                    float(storm.get("x", 0.0)), float(storm.get("y", 0.0)),
                )
                if separation < buffer_radius:
                    risk += 0.65 * (buffer_radius - separation) / max(1.0, buffer_radius)

            for blackout in initial_blackouts:
                if str(blackout.get("hub_id")) != str(hub.get("id")):
                    continue
                start_tick = int(blackout.get("start_tick", 0))
                end_tick = int(blackout.get("end_tick", horizon))
                if start_tick <= 60 and end_tick >= 0:
                    overlap = max(0, min(60, end_tick) - max(0, start_tick) + 1)
                    if overlap > 0:
                        risk += 0.35 + 0.45 * min(1.0, overlap / 61.0)
            return min(1.75, risk)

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
                scout_count = runner_count = heavy_count = 0
                break

        # Preserve freight capacity even if a budget cannot fit all three roles.
        if total_cost() == 0 or (mountain_or_island and not recon_count):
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

        # An additional scout can cover another hub if we can still
        # keep three runners for mid-weight orders.
        if (not recon_count and len(hubs) >= 3 and runner_count >= 4 and sum(counts.values()) < max_size
                and total_cost() - specs["RUNNER"]["cost"] + 2 * specs["SCOUT"]["cost"] <= budget
                and total_cost() + specs["SCOUT"]["cost"] > budget):
            runner_count -= 1
            scout_count += 2

        # Larger unseen budgets can exceed the initial role targets.
        while scout_count + runner_count + heavy_count < max_size:
            remaining = budget - total_cost()
            if remaining >= specs["HEAVY"]["cost"] and heavy_count < len(hubs):
                heavy_count += 1
            elif remaining >= specs["RUNNER"]["cost"]:
                runner_count += 1
            elif remaining >= specs["SCOUT"]["cost"] and scout_count < 3:
                scout_count += 1
            else:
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
                    score = (
                        zone_distance - sensor
                        + occupied * 125.0
                        - int(hub.get("charge_pads", 1)) * 8.0
                        + hub_risk(hub) * 90.0
                    )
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
                reliability = 1.0 / (1.0 + hub_risk(hub))
                capacity_score = (
                    (pads + 0.25 + 0.25 * centrality)
                    * reliability
                    / ((1.0 + occupied) ** 1.35)
                )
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

        # Place scouts first for sensor coverage, then execute heavy carriers
        # before faster receivers so hub handoffs can complete in one tick.
        return list(reversed(draft)) if draft else None

    def _at_hub(self, drone: dict, hub: dict) -> bool:
        # Drone coordinates in the observation are rounded to three decimals.
        return distance(drone["x"], drone["y"], hub["x"], hub["y"]) <= self.dock_radius - 0.001

    def _docked_hub(self, drone: dict, hubs: list[dict]) -> dict | None:
        for hub in hubs:
            if self._at_hub(drone, hub):
                return hub
        return None

    def _point_segment_distance(
        self, x: float, y: float, x1: float, y1: float, x2: float, y2: float
    ) -> float:
        dx = x2 - x1
        dy = y2 - y1
        length_sq = dx * dx + dy * dy
        if length_sq <= 1e-12:
            return distance(x, y, x1, y1)
        t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / length_sq))
        return distance(x, y, x1 + t * dx, y1 + t * dy)

    def _segment_circle_length(
        self, x1: float, y1: float, x2: float, y2: float,
        cx: float, cy: float, radius: float,
    ) -> float:
        dx = x2 - x1
        dy = y2 - y1
        length = math.hypot(dx, dy)
        if length <= 1e-9 or radius <= 0.0:
            return 0.0
        t_center = ((cx - x1) * dx + (cy - y1) * dy) / (length * length)
        closest_x = x1 + t_center * dx
        closest_y = y1 + t_center * dy
        perpendicular = distance(cx, cy, closest_x, closest_y)
        if perpendicular >= radius:
            return 0.0
        half_chord = math.sqrt(max(0.0, radius * radius - perpendicular * perpendicular))
        t0 = max(0.0, t_center - half_chord / length)
        t1 = min(1.0, t_center + half_chord / length)
        return max(0.0, (t1 - t0) * length)

    def _weather_key(self, state: dict) -> tuple:
        # decide() owns one immutable observation and discards caches each tick.
        # Standalone route calls can also compare different forecasts at one tick.
        if state is self._live_state:
            return ()
        return (tuple(state.get("wind", {}).items()),
                tuple(tuple(item.items()) for key in ("wind_forecast", "storms", "no_fly_zones")
                      for item in state.get(key, [])))

    def _wind_for_tick(self, state: dict, absolute_tick: int) -> dict:
        current = state.get("wind", {"vx": 0.0, "vy": 0.0})
        selected = {"vx": float(current.get("vx", 0.0)), "vy": float(current.get("vy", 0.0))}
        # The engine exposes wind forecast entries in tick order.
        for entry in state.get("wind_forecast", []):
            if int(entry.get("tick", -1)) <= absolute_tick:
                selected = {
                    "vx": float(entry.get("vx", selected["vx"])),
                    "vy": float(entry.get("vy", selected["vy"])),
                }
            else:
                break
        return selected

    def _average_wind(self, state: dict, depart_tick: int, duration: int) -> dict:
        # Integrate piecewise-constant forecast intervals instead of sampling
        # every tick; route graph expansion calls this for many candidate edges.
        span = max(1, min(20, int(duration)))
        cache_key = (
            int(state.get("tick", 0)), int(depart_tick), span,
            self._weather_key(state),
        )
        cached = self.wind_average_cache.get(cache_key)
        if cached is not None:
            return cached
        end_tick = depart_tick + span
        cursor = depart_tick
        wind = self._wind_for_tick(state, depart_tick)
        total_vx = 0.0
        total_vy = 0.0
        for entry in state.get("wind_forecast", []):
            change_tick = int(entry.get("tick", -1))
            if change_tick <= cursor:
                continue
            if change_tick >= end_tick:
                break
            elapsed = change_tick - cursor
            total_vx += wind["vx"] * elapsed
            total_vy += wind["vy"] * elapsed
            cursor = change_tick
            wind = {
                "vx": float(entry.get("vx", wind["vx"])),
                "vy": float(entry.get("vy", wind["vy"])),
            }
        remaining = end_tick - cursor
        total_vx += wind["vx"] * remaining
        total_vy += wind["vy"] * remaining
        result = {"vx": total_vx / span, "vy": total_vy / span}
        self.wind_average_cache[cache_key] = result
        return result

    def _predict_storm_position(
        self, storm: dict, state: dict, absolute_tick: int
    ) -> tuple[float, float]:
        current_tick = int(state.get("tick", 0))
        # Cache the whole 40-tick trajectory once per storm/observation.
        key = (current_tick, storm.get("id"))
        if self._live_state is not state or not storm.get("id"):
            key += (storm.get("x"), storm.get("y"), storm.get("vx"),
                    storm.get("vy"), self._weather_key(state))
        trajectory = self.storm_position_cache.get(key)
        if trajectory is None:
            x, y = float(storm["x"]), float(storm["y"])
            vx, vy = float(storm.get("vx", 0)), float(storm.get("vy", 0))
            trajectory = [(x, y)]
            for tick in range(current_tick + 1, current_tick + 41):
                wind = self._wind_for_tick(state, tick)
                x += vx + self.storm_wind_coupling * wind["vx"]
                y += vy + self.storm_wind_coupling * wind["vy"]
                if x < 0:
                    x, vx = -x, abs(vx)
                elif x > self.map_size:
                    x, vx = 2 * self.map_size - x, -abs(vx)
                if y < 0:
                    y, vy = -y, abs(vy)
                elif y > self.map_size:
                    y, vy = 2 * self.map_size - y, -abs(vy)
                x = max(0.0, min(self.map_size, x))
                y = max(0.0, min(self.map_size, y))
                trajectory.append((x, y))
            self.storm_position_cache[key] = trajectory
        return trajectory[max(0, min(40, absolute_tick - current_tick))]

    def _storm_envelopes(self, state: dict, depart_tick: int, duration: int) -> list[dict]:
        cache_key = (state.get("tick", 0), depart_tick, duration, self._weather_key(state))
        cached = self.storm_envelope_cache.get(cache_key)
        if cached is not None:
            return cached
        envelopes: list[dict] = []
        horizon = max(1, min(20, int(duration)))
        for storm in state.get("storms", []):
            sx, sy = self._predict_storm_position(storm, state, depart_tick)
            ex, ey = self._predict_storm_position(storm, state, depart_tick + horizon)
            status = storm.get("surge_status", "CALM")
            base_radius = float(storm.get("base_radius", storm.get("radius", 0.0)))
            current_radius = float(storm.get("radius", base_radius))
            target_radius = float(storm.get("target_radius", current_radius))
            radius = max(current_radius, base_radius)
            if status in ("WARNING", "SURGE"):
                radius = max(radius, target_radius)
            drift_radius = distance(sx, sy, ex, ey) * 0.5
            envelopes.append({
                "x": (sx + ex) * 0.5,
                "y": (sy + ey) * 0.5,
                "radius": radius + drift_radius + 10.0,
                "physical_radius": radius,
            })
        self.storm_envelope_cache[cache_key] = envelopes
        return envelopes

    def _nfz_edge_status(
        self, start: tuple[float, float], end: tuple[float, float],
        state: dict, depart_tick: int, arrival_tick: int,
    ) -> tuple[bool, bool]:
        forced_exit = False
        for zone in state.get("no_fly_zones", []):
            status = zone.get("status", "ACTIVE")
            zone_start = int(zone.get("start_tick", depart_tick if status == "ACTIVE" else depart_tick + 1))
            zone_end = int(zone.get("end_tick", self.max_ticks))
            # Allow a drop and an exit before a warned zone closes.
            if arrival_tick + 8 < zone_start or depart_tick > zone_end:
                continue
            real_radius = float(zone.get("radius", 0.0))
            cx, cy = float(zone["x"]), float(zone["y"])
            start_distance = distance(*start, cx, cy)
            end_distance = distance(*end, cx, cy)
            radial_dot = ((end[0] - start[0]) * (start[0] - cx)
                          + (end[1] - start[1]) * (start[1] - cy))
            if start_distance <= real_radius:
                if radial_dot >= -1e-9 and end_distance > real_radius + 12.0:
                    forced_exit = forced_exit or status == "ACTIVE"
                    continue
                return True, False
            # A drone in the safety buffer can exit along any chord that
            # stays outside the actual restricted circle.
            radius = real_radius + (0.002 if start_distance <= real_radius + 12.0 else 12.0)
            if segment_intersects_circle(*start, *end, cx, cy, radius):
                return True, False
        return False, forced_exit

    def _segment_info(
        self, start: tuple[float, float], end: tuple[float, float],
        dclass: str, payload_weight: float, state: dict, depart_tick: int,
        stop_radius: float = 0.0,
    ) -> dict:
        full_distance = distance(start[0], start[1], end[0], end[1])
        travel_distance = max(0.0, full_distance - max(0.0, stop_radius))
        if travel_distance <= 1e-6:
            return {
                "blocked": False, "eta": 0, "energy": 0.0, "distance": 0.0,
                "storm_penalty": 0.0, "forced_nfz": False,
            }

        spec = self.specs[dclass]
        max_speed = float(spec["max_speed"])
        wind = self._average_wind(state, depart_tick, max(1, int(math.ceil(travel_distance / max(4.0, max_speed)))))
        ux = (end[0] - start[0]) / max(1e-9, full_distance)
        uy = (end[1] - start[1]) / max(1e-9, full_distance)

        # Cancel the crosswind component with part of the available airspeed.
        # Estimate slowdown over the exposed portion of the segment.
        def ground_speed(speed: float) -> float:
            along = self.wind_drift * (wind["vx"] * ux + wind["vy"] * uy)
            across = self.wind_drift * (wind["vx"] * uy - wind["vy"] * ux)
            return max(3.0, math.sqrt(max(0.0, speed * speed - across * across)) + along)

        speed = ground_speed(max_speed)
        eta = max(1, math.ceil(travel_distance / speed))
        if state.get("wind_forecast"):
            wind = self._average_wind(state, depart_tick, eta)
            speed = ground_speed(max_speed)
            eta = max(1, math.ceil(travel_distance / speed))
        blocked, forced_exit = self._nfz_edge_status(start, end, state, depart_tick, depart_tick + eta)
        if blocked:
            return {"blocked": True, "eta": eta}
        exposed = 0.0
        for storm in self._storm_envelopes(state, depart_tick, eta):
            exposed += self._segment_circle_length(
                start[0], start[1], end[0], end[1],
                storm["x"], storm["y"], storm["radius"],
            )
        exposed = min(travel_distance, exposed)
        storm_ticks = 0
        if exposed > 0.0:
            storm_speed = ground_speed(max_speed * STORM_SPEED_MULT)
            eta = math.ceil((travel_distance - exposed) / speed + exposed / storm_speed)
            storm_ticks = min(eta, math.ceil(exposed / storm_speed) + 1)
            blocked, forced_exit = self._nfz_edge_status(start, end, state, depart_tick, depart_tick + eta)
            if blocked:
                return {"blocked": True, "eta": eta}
        if forced_exit:
            eta = math.ceil(eta / NFZ_SPEED_MULT)
        fixed = float(spec["base_drain"]) + WEIGHT_DRAIN_COEFF * max(0.0, payload_weight)
        raw_energy = fixed * eta + DIST_DRAIN_COEFF * travel_distance
        if storm_ticks:
            raw_energy += (STORM_BATTERY_MULT - 1) * (
                fixed * storm_ticks + DIST_DRAIN_COEFF * min(travel_distance, exposed + max_speed)
            )
        if forced_exit:
            raw_energy += NFZ_EXTRA_DRAIN * min(eta, 3)
        return {
            "blocked": False, "eta": eta, "energy": raw_energy,
            "distance": full_distance, "storm_penalty": exposed * 2.2,
            "forced_nfz": forced_exit,
            "storm_energy_adjusted": exposed > 0,
            "forced_nfz_energy_adjusted": forced_exit,
        }

    def _route_energy_multiplier(
        self, state: dict, depart_tick: int, duration: int, route_infos: list[dict]
    ) -> float:
        """Apply a bounded energy margin based on route/weather uncertainty."""
        margin = 1.18
        if int(duration) > self.wind_forecast_horizon:
            margin += 0.02

        winds = [self._wind_for_tick(state, depart_tick)]
        end_tick = depart_tick + max(1, int(duration))
        for entry in state.get("wind_forecast", []):
            entry_tick = int(entry.get("tick", -1))
            if depart_tick < entry_tick <= end_tick:
                winds.append({
                    "vx": float(entry.get("vx", 0.0)),
                    "vy": float(entry.get("vy", 0.0)),
                })
        if len(winds) > 1:
            vx_spread = max(w["vx"] for w in winds) - min(w["vx"] for w in winds)
            vy_spread = max(w["vy"] for w in winds) - min(w["vy"] for w in winds)
            if math.hypot(vx_spread, vy_spread) >= 4.0:
                margin += 0.02

        if any(
            float(info.get("storm_penalty", 0.0)) > 0.0
            and not bool(info.get("storm_energy_adjusted", False))
            for info in route_infos
        ):
            margin += 0.04
        if any(
            bool(info.get("forced_nfz", False))
            and not bool(info.get("forced_nfz_energy_adjusted", False))
            for info in route_infos
        ):
            margin += 0.04
        return min(1.28, margin)

    def _route_plan(
        self, start: tuple[float, float], goal: tuple[float, float],
        dclass: str, payload_weight: float, state: dict, depart_tick: int,
        stop_radius: float = 0.0,
    ) -> dict | None:
        start = (float(start[0]), float(start[1]))
        goal = (float(goal[0]), float(goal[1]))
        cache_key = (start, goal, dclass, payload_weight, state.get("tick", 0),
                     depart_tick, stop_radius, self._weather_key(state))
        if cache_key in self.route_cache:
            return self.route_cache[cache_key]

        direct_distance = distance(start[0], start[1], goal[0], goal[1])
        if direct_distance <= max(0.0, stop_radius):
            result = {"path": [start, goal], "eta": 0, "energy": 0.0,
                      "travel_energy": 0.0, "distance": 0.0}
            self.route_cache[cache_key] = result
            return result

        direct_info = self._segment_info(
            start, goal, dclass, payload_weight, state, depart_tick, stop_radius
        )
        direct_eta = max(1, direct_info["eta"])
        if not direct_info["blocked"] and not direct_info["storm_penalty"]:
            result = self._route_result([start, goal], [direct_info], state, depart_tick)
            self.route_cache[cache_key] = result
            return result

        relevant_nfzs = []
        for zone in state.get("no_fly_zones", []):
            status = zone.get("status", "ACTIVE")
            zone_start = int(zone.get("start_tick", depart_tick if status == "ACTIVE" else depart_tick + 1))
            zone_end = int(zone.get("end_tick", self.max_ticks))
            if zone_end < depart_tick or zone_start > depart_tick + max(35, direct_eta + 20):
                continue
            relevant_nfzs.append(zone)

        storm_envelopes = self._storm_envelopes(state, depart_tick, direct_eta)
        hazards: list[dict] = []
        for zone in relevant_nfzs:
            zone_radius = float(zone.get("radius", 0.0)) + 12.0
            # Only create waypoint rings for zones near the direct corridor.
            # Every candidate edge is still checked against every relevant NFZ.
            if self._point_segment_distance(
                float(zone["x"]), float(zone["y"]),
                start[0], start[1], goal[0], goal[1],
            ) <= zone_radius + 80.0:
                hazards.append({
                    "kind": "nfz",
                    "x": float(zone["x"]),
                    "y": float(zone["y"]),
                    "radius": zone_radius,
                })
        for storm in storm_envelopes:
            if self._point_segment_distance(
                storm["x"], storm["y"], start[0], start[1], goal[0], goal[1]
            ) <= storm["radius"] + 55.0:
                hazards.append({
                    "kind": "storm",
                    "x": storm["x"],
                    "y": storm["y"],
                    "radius": storm["radius"],
                })

        included = {(h["x"], h["y"], h["radius"]) for h in hazards if h["kind"] == "nfz"}
        for hazard in hazards:
            for zone in relevant_nfzs:
                key = (float(zone["x"]), float(zone["y"]), float(zone["radius"]) + 12.0)
                if key in included:
                    continue
                if distance(hazard["x"], hazard["y"], key[0], key[1]) <= hazard["radius"] + 20.0 + key[2]:
                    hazards.append(dict(kind="nfz", x=key[0], y=key[1], radius=key[2]))
                    included.add(key)

        # Keep speculative searches bounded without caching a degraded route.
        if self.bidding and self.search_edges >= 1250:
            return None if direct_info["blocked"] else self._route_result(
                [start, goal], [direct_info], state, depart_tick
            )
        if not hazards:
            self.route_cache[cache_key] = None
            return None
        nodes: list[tuple[float, float]] = [start, goal]
        # All edges still test every circle, even those without waypoints.
        for hazard in hazards[:3 if self.bidding else 5]:
            waypoint_radius = hazard["radius"] + 20.0
            for index in range(8):
                angle = (2.0 * math.pi * index) / 8.0
                px = max(8.0, min(self.map_size - 8.0, hazard["x"] + math.cos(angle) * waypoint_radius))
                py = max(8.0, min(self.map_size - 8.0, hazard["y"] + math.sin(angle) * waypoint_radius))
                candidate = (px, py)
                if any(distance(px, py, existing[0], existing[1]) < 5.0 for existing in nodes):
                    continue
                inside_nfz = False
                for zone in relevant_nfzs:
                    if distance(px, py, float(zone["x"]), float(zone["y"])) <= float(zone.get("radius", 0.0)) + 12.0:
                        inside_nfz = True
                        break
                if not inside_nfz:
                    nodes.append(candidate)

        count = len(nodes)
        best_cost = [float("inf")] * count
        elapsed = [0] * count
        parent = [-1] * count
        parent_info: list[dict | None] = [None] * count
        best_cost[0] = 0.0

        # A* uses straight-line distance as an admissible heuristic:
        # every graph edge costs at least its Euclidean length. Seed the
        # goal with the already-checked direct edge when it is feasible,
        # giving the search an immediate upper bound for safe pruning.
        to_goal = [distance(*point, *goal) for point in nodes]
        frontier = [(to_goal[0], 0.0, 0)]
        if not direct_info["blocked"]:
            direct_cost = (
                float(direct_info["distance"])
                + float(direct_info["storm_penalty"])
                + int(direct_info["eta"]) * 0.12
            )
            best_cost[1] = direct_cost
            elapsed[1] = int(direct_info["eta"])
            parent[1] = 0
            parent_info[1] = direct_info
            heapq.heappush(frontier, (direct_cost, direct_cost, 1))

        while frontier:
            _, cost_so_far, node_index = heapq.heappop(frontier)
            if cost_so_far > best_cost[node_index] + 1e-9:
                continue
            if node_index == 1:
                break

            node = nodes[node_index]
            remaining_lower_bound = to_goal[node_index]
            if cost_so_far + remaining_lower_bound >= best_cost[1] - 1e-9:
                continue

            for next_index in range(count):
                if next_index == node_index:
                    continue
                next_node = nodes[next_index]
                # Any route through next_node must cover at least these
                # two straight-line distances. Skip expensive hazard,
                # storm and wind evaluation if it cannot beat the best
                # known complete route.
                via = cost_so_far + distance(*node, *next_node)
                if via >= best_cost[next_index] - 1e-9:
                    continue
                if via + to_goal[next_index] >= best_cost[1] - 1e-9:
                    continue

                stop = stop_radius if next_index == 1 else 0.0
                if node_index == 0 and next_index == 1:
                    info = direct_info
                else:
                    self.search_edges += 1
                    info = self._segment_info(
                        node, next_node, dclass, payload_weight, state,
                        depart_tick + elapsed[node_index], stop,
                    )
                if info["blocked"]:
                    continue

                edge_cost = (
                    float(info["distance"])
                    + float(info["storm_penalty"])
                    + int(info["eta"]) * 0.12
                )
                new_cost = cost_so_far + edge_cost
                if new_cost + 1e-9 < best_cost[next_index]:
                    best_cost[next_index] = new_cost
                    elapsed[next_index] = elapsed[node_index] + int(info["eta"])
                    parent[next_index] = node_index
                    parent_info[next_index] = info
                    heapq.heappush(
                        frontier,
                        (new_cost + to_goal[next_index], new_cost, next_index),
                    )

        if not math.isfinite(best_cost[1]):
            self.route_cache[cache_key] = None
            return None
        route_indices = []
        route_infos = []
        cursor = 1
        while cursor >= 0:
            route_indices.append(cursor)
            if cursor == 0:
                break
            info = parent_info[cursor]
            if info is None:
                self.route_cache[cache_key] = None
                return None
            route_infos.append(info)
            cursor = parent[cursor]
        if not route_indices or route_indices[-1] != 0:
            self.route_cache[cache_key] = None
            return None
        path = [nodes[index] for index in reversed(route_indices)]

        result = self._route_result(path, route_infos, state, depart_tick)
        self.route_cache[cache_key] = result
        return result

    def _route_result(self, path, infos, state, depart_tick):
        ticks = sum(info["eta"] for info in infos)
        margin = self._route_energy_multiplier(state, depart_tick, ticks, infos)
        energy = sum(info["energy"] for info in infos)
        return {
            "path": path, "eta": ticks,
            "travel_energy": energy,
            "energy": energy * margin + max(0.5, ticks * 0.025),
            "distance": sum(info["distance"] for info in infos),
        }

    def _arrival_position(self, route, radius):
        """Predict the start of the next leg at the near edge of the target."""
        prev, goal = route["path"][-2:]
        length = distance(*prev, *goal)
        if length <= radius:
            return prev
        fraction = max(0.0, radius - 0.5) / length
        return (goal[0] + (prev[0] - goal[0]) * fraction,
                goal[1] + (prev[1] - goal[1]) * fraction)

    def _safe_step(self, drone, target, state, speed, wx, wy):
        x, y = drone["x"], drone["y"]
        tick = state["tick"]
        zones = [z for z in state.get("no_fly_zones", [])
                 if z.get("start_tick", tick) <= tick + 1 and z.get("end_tick", tick) >= tick]
        def clear(aim):
            scale = min(1.0, speed / max(1e-6, distance(x, y, *aim)))
            nx = min(self.map_size, max(0.0, x + (aim[0] - x) * scale + wx))
            ny = min(self.map_size, max(0.0, y + (aim[1] - y) * scale + wy))
            for z in zones:
                cx, cy, r = z["x"], z["y"], z["radius"]
                # An already enclosed drone must be able to escape.
                if (distance(x, y, cx, cy) <= r
                        and (nx - x) * (x - cx) + (ny - y) * (y - cy) >= -1e-9
                        and distance(nx, ny, cx, cy) > distance(x, y, cx, cy)):
                    continue
                if segment_intersects_circle(x, y, nx, ny, cx, cy, r + 0.002):
                    return False
            return True

        if clear(target):
            return target
        # Counter drift on the next step, then try either side of the hazard.
        angle = math.atan2(target[1] - y, target[0] - x)
        for turn in (0.0, 0.55, -0.55, 1.15, -1.15, 1.75, -1.75, math.pi):
            tx = x + speed * math.cos(angle + turn) - wx
            ty = y + speed * math.sin(angle + turn) - wy
            aim = (max(0.0, min(self.map_size, tx)), max(0.0, min(self.map_size, ty)))
            if clear(aim):
                return aim
        return None

    def _route_move_action(
        self, drone: dict, goal_x: float, goal_y: float, state: dict,
        debug_label: str, payload_weight: float, stop_radius: float,
    ) -> dict:
        start = (float(drone["x"]), float(drone["y"]))
        goal = (float(goal_x), float(goal_y))
        route = self._route_plan(
            start, goal, str(drone["drone_class"]), payload_weight,
            state, int(state["tick"]), stop_radius,
        )
        if route is None or (self._docked_hub(drone, state.get("hubs", [])) is not None and any(
            z.get("status", "ACTIVE") == "ACTIVE" and distance(*start, z["x"], z["y"]) <= z["radius"] + 0.01
            for z in state.get("no_fly_zones", [])
        )):
            return {
                "type": "IDLE", "drone_id": str(drone["id"]),
                "debug_label": "route_wait",
            }
        path = route["path"]
        waypoint = path[1]
        dx, dy = waypoint[0] - start[0], waypoint[1] - start[1]
        length = math.hypot(dx, dy)
        wind = state.get("wind", {})
        wx = self.wind_drift * wind.get("vx", 0.0)
        wy = self.wind_drift * wind.get("vy", 0.0)
        speed = drone["max_speed"]
        if any(distance(*start, s["x"], s["y"]) <= s["radius"] for s in state.get("storms", [])):
            speed *= STORM_SPEED_MULT
        if any(z.get("status") == "ACTIVE" and distance(*start, z["x"], z["y"]) <= z["radius"]
               for z in state.get("no_fly_zones", [])):
            speed *= NFZ_SPEED_MULT
        if length > 1e-6:
            ux, uy = dx / length, dy / length
            sideways = wx * uy - wy * ux
            forward = math.sqrt(max(0.0, speed * speed - sideways * sideways)) + wx * ux + wy * uy
            remaining = length
            if waypoint == goal:
                remaining = max(0.2, length - max(0.0, stop_radius - 0.5))
            step = min(remaining, max(0.2, forward))
            # Preserve the original bearing on full straight steps. At the
            # destination, stop just inside the legal action radius.
            if step >= remaining - 1e-6 or abs(sideways) > 1e-6 or forward <= 0:
                waypoint = (max(0.0, min(self.map_size, start[0] + step * ux - wx)),
                            max(0.0, min(self.map_size, start[1] + step * uy - wy)))
        if state.get("no_fly_zones"):
            waypoint = self._safe_step(drone, waypoint, state, speed, wx, wy)
            if waypoint is None:
                return {"type": "IDLE", "drone_id": drone["id"], "debug_label": "wait_clear"}
        return {
            "type": "MOVE", "drone_id": str(drone["id"]),
            "x": float(waypoint[0]), "y": float(waypoint[1]), "debug_label": debug_label,
        }

    def _hub_power_available_at(self, hub: dict, arrival_tick: int, state: dict) -> bool:
        if int(hub.get("charge_pads", 1)) <= 0:
            return False
        tick = int(state.get("tick", 0))
        status = hub.get("power_status", "ONLINE")
        blackout_end = hub.get("blackout_end")
        if status == "OUTAGE":
            if blackout_end is None or arrival_tick <= int(blackout_end):
                return False
        elif status == "WARNING":
            blackout_in = hub.get("blackout_in")
            start_tick = tick + int(blackout_in) if blackout_in is not None else tick
            if start_tick <= arrival_tick and (
                blackout_end is None or arrival_tick <= int(blackout_end)
            ):
                return False
        for blackout in state.get("hub_blackouts", []):
            if str(blackout.get("hub_id")) != str(hub.get("id")):
                continue
            start_tick = int(blackout.get("start_tick", tick))
            end_tick = int(blackout.get("end_tick", self.max_ticks))
            if start_tick <= arrival_tick <= end_tick:
                return False
        return True

    def _choose_return_hub(
        self, drone: dict, state: dict, *, seeking_power: bool = False, last_resort: bool = False
    ) -> dict | None:
        """Prefer a powered, reserve-safe hub; relax only for an airborne last resort."""
        hubs = state.get("hubs", [])
        if not hubs:
            return None
        dclass = str(drone["drone_class"])
        start = (float(drone["x"]), float(drone["y"]))
        payload = float(drone.get("payload_weight", 0.0))
        battery = float(drone["battery"])
        max_battery = float(drone["max_battery"])
        reserve = max(5.0, max_battery * 0.08)
        powered_candidates = []
        unpowered_candidates = []
        emergency_powered = []
        emergency_unpowered = []
        refuges = []
        diversions = []
        tick = int(state["tick"])
        for hub in hubs:
            goal = (float(hub["x"]), float(hub["y"]))
            route = self._route_plan(
                start, goal, dclass, payload, state, tick, self.dock_radius
            )
            if route is None:
                continue
            if seeking_power and tick + int(route["eta"]) >= self.max_ticks:
                continue
            if float(route["energy"]) > battery + 1e-6:
                if seeking_power:
                    continue
                if float(route.get("travel_energy", float("inf"))) > battery + 1e-6:
                    if last_resort:
                        diversions.append((float(route["travel_energy"]), str(hub["id"]), hub))
                    continue
            arrival_tick = tick + int(route["eta"])
            powered = self._hub_power_available_at(hub, arrival_tick, state)
            if seeking_power and not powered:
                continue
            pads = float(hub.get("charge_pads", 1))
            if pads <= 0:
                if not seeking_power:
                    refuges.append((float(route["energy"]), str(hub["id"]), hub))
                continue
            pressure = (
                float(hub.get("occupied_pads", 0))
                + float(self.planned_hub_arrivals.get(str(hub["id"]), 0))
            ) / pads
            power_penalty = 0.0 if powered else max(24.0, max_battery * 0.32)
            score = (
                float(route["energy"])
                + float(route["eta"]) * 0.22
                + power_penalty
                + pressure * 12.0
                + float(hub.get("waiting_orders", 0)) * 0.015
            )
            choice = dict(hub)
            choice["_route"] = route
            choice["_safe_reserve"] = battery >= float(route["energy"]) + reserve
            if choice["_safe_reserve"]:
                bucket = powered_candidates if powered else unpowered_candidates
            else:
                bucket = emergency_powered if powered else emergency_unpowered
            bucket.append((score, str(hub["id"]), choice))
        if seeking_power:
            selected = powered_candidates
        else:
            selected = (
                powered_candidates
                or unpowered_candidates
                or emergency_powered
                or emergency_unpowered
                or refuges
                or diversions
            )
        if not selected:
            return None
        selected.sort(key=lambda item: (item[0], item[1]))
        return selected[0][2]

    def _quick_task_score(
        self, drone: dict, order: dict, state: dict, hub_by_id: dict
    ) -> float | None:
        source = hub_by_id.get(order.get("hub_id"))
        if source is None or float(order.get("weight", 0.0)) > float(drone["max_payload"]) + 1e-6:
            return None
        dclass = str(drone["drone_class"])
        # Optimistic wind allowance keeps the shortlist from discarding a
        # genuinely feasible job before the full forecast-aware route check.
        speed = max(4.0, float(drone["max_speed"]) + 6.0)
        pickup = max(0.0, distance(
            float(drone["x"]), float(drone["y"]),
            float(source["x"]), float(source["y"]),
        ) - self.dock_radius)
        delivery = max(0.0, distance(
            float(source["x"]), float(source["y"]),
            float(order["x"]), float(order["y"]),
        ) - self.delivery_radius)
        return_distance = min(
            (
                max(0.0, distance(
                    float(order["x"]), float(order["y"]),
                    float(hub["x"]), float(hub["y"]),
                ) - self.dock_radius)
                for hub in state.get("hubs", [])
            ),
            default=0.0,
        )
        pickup_eta = int(math.ceil(pickup / speed))
        delivery_eta = int(math.ceil(delivery / speed))
        return_eta = int(math.ceil(return_distance / speed))
        estimated_delivery = int(state["tick"]) + pickup_eta + delivery_eta + 1
        expire_tick = int(order.get("expire_tick", order.get("deadline_tick", self.max_ticks)))
        if estimated_delivery > expire_tick or estimated_delivery >= self.max_ticks:
            return None
        weight = float(order.get("weight", 0.0))
        direct_energy = (
            estimate_battery(dclass, pickup, 0.0)
            + estimate_battery(dclass, delivery, weight)
            + estimate_battery(dclass, return_distance, 0.0)
        )
        max_battery = float(drone["max_battery"])
        if state["tick"] >= 0.8 * self.max_ticks:
            direct_energy -= estimate_battery(dclass, return_distance, 0.0)
        if float(drone["battery"]) + 1e-6 < direct_energy + max(8.0, max_battery * 0.10):
            if pickup or delivery < 350 or len(state["hubs"]) < 2 or drone["battery"] < 30:
                return None
        load_tick = (
            int(order["first_loaded_tick"])
            if order.get("first_loaded_tick") is not None
            else int(state["tick"]) + pickup_eta
        )
        reward = self._projected_order_value(order, estimated_delivery, load_tick)
        travel_ticks = max(1, pickup_eta + delivery_eta + return_eta + 2)
        return reward / (travel_ticks * (1.0 + direct_energy / max(1.0, max_battery) * 0.25))

    def _task_plan(
        self, drone: dict, order: dict, state: dict, hub_by_id: dict
    ) -> dict | None:
        cache_key = (str(drone["id"]), str(order["id"]))
        if cache_key in self.task_plan_cache:
            return self.task_plan_cache[cache_key]

        result = self._build_task_plan(drone, order, state, hub_by_id)
        if result is None and order.get("first_loaded_tick") is None and not drone.get("cargo"):
            result = self._transfer_plan(drone, order, state, hub_by_id)
        self.task_plan_cache[cache_key] = result
        return result

    def _transfer_plan(self, drone, order, state, hubs):
        """Stage a long order at a hub where a fresh drone could finish it."""
        source = hubs.get(order.get("hub_id"))
        if (source is None or not self._at_hub(drone, source) or drone.get("crashed")
                or order.get("assigned_drone") not in (None, "") or order.get("status") != "AVAILABLE" or order["weight"] > drone["max_payload"]):
            return None
        origin = (drone["x"], drone["y"])
        target = (order["x"], order["y"])
        direct = distance(*origin, *target)
        if direct < 480 or order["priority"] == "STANDARD":
            return None
        tick = state["tick"]
        kind = drone["drone_class"]
        reserve = max(12.0, drone["max_battery"] * 0.20)
        best = None
        for hub in hubs.values():
            spot = (hub["x"], hub["y"])
            remaining = distance(*spot, *target)
            if (hub == source or remaining > direct * 0.75
                    or distance(*origin, *spot) + remaining > direct * 1.36):
                continue
            first = self._route_plan(origin, spot, kind, order["weight"], state,
                                     tick + 1, self.dock_radius)
            if first is None or first["energy"] + reserve > drone["battery"]:
                continue
            arrival = tick + 1 + first["eta"]
            if (not self._hub_power_available_at(hub, arrival, state)
                    or not self._hub_power_available_at(hub, arrival + 5, state)):
                continue
            # Price in a potential handoff and verify a recharge is enough
            # even if the original drone has to finish the trip alone.
            unload = self._arrival_position(first, self.dock_radius)
            tail = self._route_plan(unload, target, kind, order["weight"], state,
                                    arrival + 2, self.delivery_radius)
            if tail is None:
                continue
            delivery = arrival + 2 + tail["eta"]
            if delivery + 3 > min(order["deadline_tick"], self.max_ticks - 1):
                continue
            drop = self._arrival_position(tail, self.delivery_radius)
            back = self._route_plan(drop, spot, kind, 0.0, state, delivery + 1, self.dock_radius)
            if back is None or tail["energy"] + back["energy"] + reserve + 0.72 > drone["max_battery"]:
                continue
            refill = math.ceil(max(0.0, first["energy"] + tail["energy"] + back["energy"]
                                   + reserve + 0.72 - drone["battery"]) / self.charge_rate)
            if delivery + refill > min(order["deadline_tick"], self.max_ticks - 1):
                continue
            delivery += refill
            duration = delivery - tick + 1 + back["eta"]
            value = self._projected_order_value(order, delivery, tick)
            score = 0.75 * value / (duration ** 0.85)
            if best is None or score > best["score"]:
                best = {"score": score, "transfer": hub["id"], "delivery_tick": delivery,
                        "energy_required": first["energy"] + reserve, "return_hub_id": hub["id"]}
        return best

    def _build_task_plan(
        self, drone: dict, order: dict, state: dict, hub_by_id: dict
    ) -> dict | None:
        if order.get("status") != "AVAILABLE" or order.get("assigned_drone") not in (None, ""):
            return None
        if drone.get("cargo") or drone.get("crashed", False):
            return None
        dclass = str(drone["drone_class"])
        if dclass not in self.specs:
            return None
        source = hub_by_id.get(order.get("hub_id"))
        if source is None:
            return None

        tick = int(state["tick"])
        start = (float(drone["x"]), float(drone["y"]))
        pickup_goal = (float(source["x"]), float(source["y"]))
        delivery_goal = (float(order["x"]), float(order["y"]))
        weight = float(order["weight"])
        if weight > float(drone["max_payload"]) + 1e-6:
            return None

        # LOAD cannot move the drone. Do not commit to a closed drop
        # based on a padded ETA that merely predicts the zone will expire.
        if self._at_hub(drone, source):
            for zone in state.get("no_fly_zones", []):
                if (zone.get("status") == "ACTIVE"
                        and distance(*delivery_goal, zone["x"], zone["y"]) <= zone["radius"]):
                    return None

        pickup_route = self._route_plan(
            start, pickup_goal, dclass, 0.0, state, tick, self.dock_radius
        )
        if pickup_route is None:
            return None
        delivery_departure = tick + int(pickup_route["eta"]) + 1
        # LOAD leaves a docked drone at its actual coordinates; it does not
        # teleport it to the hub centre. Plan the loaded leg from that position.
        delivery_start = self._arrival_position(pickup_route, self.dock_radius)
        delivery_route = self._route_plan(
            delivery_start, delivery_goal, dclass, weight, state,
            delivery_departure, self.delivery_radius,
        )
        if delivery_route is None:
            return None

        estimated_delivery_tick = delivery_departure + int(delivery_route["eta"])
        expire_tick = int(order.get("expire_tick", order.get("deadline_tick", tick)))
        if estimated_delivery_tick > expire_tick or estimated_delivery_tick >= self.max_ticks:
            return None

        max_battery = float(drone["max_battery"])
        battery = float(drone["battery"])
        reserve = max(12.0, max_battery * 0.20)
        prefix_energy = float(pickup_route["energy"]) + float(delivery_route["energy"]) + 0.72
        final_sortie = tick >= self.max_ticks * 0.8
        if prefix_energy + (5.0 if final_sortie else reserve) > battery + 1e-6:
            return None
        best_return = None
        best_return_cost = float("inf")
        best_return_powered = False
        landing = self._arrival_position(delivery_route, self.delivery_radius)
        for hub in sorted(state.get("hubs", []), key=lambda h: distance(*delivery_goal, h["x"], h["y"])):
            if hub.get("charge_pads", 1) <= 0:
                continue
            length = max(0.0, distance(*landing, hub["x"], hub["y"]) - self.dock_radius)
            lower = length * DIST_DRAIN_COEFF * 1.18
            if (best_return_powered and lower >= best_return_cost) or prefix_energy + lower + reserve > battery + 1e-6:
                continue
            return_route = self._route_plan(
                landing,
                (float(hub["x"]), float(hub["y"])),
                dclass, 0.0, state, estimated_delivery_tick + 1, self.dock_radius,
            )
            if return_route is None:
                continue
            if estimated_delivery_tick + 1 + int(return_route["eta"]) >= self.max_ticks:
                if tick < self.max_ticks * 0.8:
                    continue
            # Consider only return hubs that leave the mandatory reserve intact.
            if battery + 1e-6 < prefix_energy + float(return_route["energy"]) + reserve:
                continue
            arrival_tick = estimated_delivery_tick + 1 + int(return_route["eta"])
            powered = self._hub_power_available_at(hub, arrival_tick, state)
            pads = max(1.0, float(hub.get("charge_pads", 1)))
            pad_pressure = float(hub.get("occupied_pads", 0)) / pads
            power_penalty = 0.0 if powered else max(20.0, max_battery * 0.28)
            cost = (
                float(return_route["energy"])
                + float(return_route["eta"]) * 0.20
                + power_penalty
                + pad_pressure * 10.0
            )
            if (
                (powered and not best_return_powered)
                or (powered == best_return_powered and cost < best_return_cost)
            ):
                best_return_cost = cost
                best_return_powered = powered
                best_return = {
                    "hub_id": hub["id"],
                    "energy": float(return_route["energy"]),
                    "eta": int(return_route["eta"]),
                }

        if final_sortie:
            # Only consider hovering during the last forecast window. Cover
            # storm drain on every remaining tick and keep an escape margin.
            remaining = self.max_ticks - estimated_delivery_tick - 1
            hover = remaining * 0.6 * STORM_BATTERY_MULT
            clear = all(distance(*landing, zone["x"], zone["y"]) > zone["radius"] + 12
                        for zone in state.get("no_fly_zones", []))
            if (remaining <= 14 and clear and prefix_energy + hover + 5.0 <= battery
                    and (best_return is None or remaining <= best_return["eta"])):
                reserve = 5.0
                best_return = {"hub_id": None, "energy": hover, "eta": 0}

        if best_return is None:
            return None

        estimated_energy = prefix_energy + float(best_return["energy"]) + reserve
        if battery + 1e-6 < estimated_energy:
            return None

        reward = self._projected_order_value(
            order, estimated_delivery_tick, tick + int(pickup_route["eta"])
        )
        travel_ticks = max(
            1,
            int(pickup_route["eta"]) + int(delivery_route["eta"])
            + int(best_return["eta"]) + 2,
        )
        energy_factor = 1.0 + estimated_energy / max(1.0, max_battery) * 0.25
        payload_fit = 0.96 + 0.08 * min(1.0, weight / max(1.0, float(drone["max_payload"])))
        score = reward * payload_fit
        # Top up instead of launching a low-return late mission that could
        # leave the drone unavailable for new critical work.
        if (estimated_delivery_tick > order.get("deadline_tick", expire_tick) and not final_sortie
                and battery < 0.70 * max_battery and self._at_hub(drone, source)):
            return None
        if dclass == "HEAVY" and weight > self.specs["RUNNER"]["max_payload"]:
            score *= 1.35
        score /= (travel_ticks ** 0.85) * energy_factor
        return {
            "score": score,
            "delivery_tick": estimated_delivery_tick,
            "return_hub_id": best_return["hub_id"],
            "energy_required": estimated_energy,
            "route_eta": {
                "pickup": int(pickup_route["eta"]),
                "delivery": int(delivery_route["eta"]),
                "return": int(best_return["eta"]),
            },
        }

    def _trip_fits(self, drone, goal, payload, state, reserve, stop_radius, return_payload=0.0):
        """Re-evaluate a live trip and its escape leg using the latest weather."""
        start = (drone["x"], drone["y"])
        kind = drone["drone_class"]
        tick = state["tick"]
        leg = self._route_plan(start, goal, kind, payload, state, tick, stop_radius)
        if leg is None:
            return False
        remaining = drone["battery"] - leg["energy"] - reserve - 0.75
        if remaining < 0:
            return False
        arrival = tick + leg["eta"] + 1
        landing = self._arrival_position(leg, stop_radius)
        if (tick >= self.max_ticks * 0.8 and 0 <= self.max_ticks - arrival <= 14
                and remaining >= (self.max_ticks - arrival) * 0.6 * STORM_BATTERY_MULT
                and all(distance(*landing, z["x"], z["y"]) > z["radius"] + 12
                        for z in state.get("no_fly_zones", []))):
            return True
        for h in sorted(state["hubs"], key=lambda h: distance(*goal, h["x"], h["y"])):
            if h.get("charge_pads", 1) <= 0:
                continue
            home = self._route_plan(landing, (h["x"], h["y"]), kind, return_payload,
                                    state, arrival, self.dock_radius)
            if home is not None and home["energy"] <= remaining:
                return True
        return False

    def _cargo_recovery(self, drone, order, state):
        """Once diverted, finish the return instead of oscillating on each forecast."""
        did = drone["id"]
        goal = (order["x"], order["y"])
        if distance(drone["x"], drone["y"], *goal) <= self.delivery_radius:
            return False
        dock = self._docked_hub(drone, state["hubs"])
        if did in self.recovering and dock is None:
            return True
        return not self._trip_fits(
            drone, goal, drone["payload_weight"], state, 2.0, self.delivery_radius,
            max(0.0, drone["payload_weight"] - float(order.get("weight", 0.0))),
        )

    def _freshness_at(self, order: dict, delivery_tick: int, load_tick: int) -> float:
        if not order.get("perishable", False):
            return 1.0
        decay = float(order.get("decay_rate", 0.0))
        if decay <= 0.0:
            return 1.0
        first_loaded = order.get("first_loaded_tick")
        origin_tick = int(first_loaded) if first_loaded is not None else int(load_tick)
        transit = max(0, int(delivery_tick) - origin_tick)
        return max(0.35, min(1.0, 1.0 - decay * transit))

    def _projected_order_value(self, order: dict, delivery_tick: int, load_tick: int) -> float:
        """Estimate the exact relative score contribution of a delivery.

        The public scorer awards 450 delivery points and 250 SLA points for
        on-time weighted value, 50% of delivery value for a late delivery,
        and up to 60 early-bonus points for Critical/Urgent work.
        """
        priority = str(order.get("priority", "STANDARD"))
        priority_value = PRIORITY_WEIGHT.get(priority, 1.0)
        deadline_tick = int(order.get("deadline_tick", order.get("expire_tick", self.max_ticks)))
        on_time = int(delivery_tick) <= deadline_tick
        freshness = self._freshness_at(order, delivery_tick, load_tick)

        if on_time:
            value_factor = (450.0 + 250.0) / 700.0
            if priority in ("CRITICAL", "URGENT"):
                spawn_tick = int(order.get("spawn_tick") or 0)
                span = max(1, deadline_tick - spawn_tick)
                slack_fraction = max(
                    0.0,
                    min(1.0, (deadline_tick - int(delivery_tick)) / span),
                )
                value_factor += (60.0 / 700.0) * slack_fraction
        else:
            value_factor = (450.0 * 0.5) / 700.0

        return (
            float(order.get("base_reward", 0.0))
            * priority_value
            * freshness
            * value_factor
        )

    def _batch_plan(
        self, drone: dict, orders: list[dict], state: dict, hub_by_id: dict
    ) -> dict | None:
        if len(orders) != 2 or drone.get("cargo") or drone.get("crashed", False):
            return None
        if any(
            order.get("status") != "AVAILABLE"
            or order.get("assigned_drone") not in (None, "")
            for order in orders
        ):
            return None
        hub_id = str(orders[0].get("hub_id"))
        if any(str(order.get("hub_id")) != hub_id for order in orders):
            return None
        first, second = orders
        if str(first.get("priority", "STANDARD")) != str(second.get("priority", "STANDARD")):
            return None
        if bool(first.get("perishable", False)) != bool(second.get("perishable", False)):
            return None
        reward_high = max(float(first.get("base_reward", 0.0)), float(second.get("base_reward", 0.0)))
        reward_low = min(float(first.get("base_reward", 0.0)), float(second.get("base_reward", 0.0)))
        if reward_high > max(1.0, reward_low) * 1.25:
            return None
        first_deadline = int(first.get("deadline_tick", self.max_ticks))
        second_deadline = int(second.get("deadline_tick", self.max_ticks))
        if abs(first_deadline - second_deadline) > 30:
            return None
        if min(distance(drone["x"], drone["y"], o["x"], o["y"]) for o in orders) < 75.0:
            return None
        if distance(
            float(first["x"]), float(first["y"]),
            float(second["x"]), float(second["y"]),
        ) > 205.0:
            return None
        source = hub_by_id.get(hub_id)
        if source is None or not self._at_hub(drone, source):
            return None
        total_weight = sum(float(order.get("weight", 0.0)) for order in orders)
        max_payload = float(drone.get("max_payload", 0.0))
        if total_weight > max_payload + 1e-6:
            return None

        single_plans = [
            self._task_plan(drone, order, state, hub_by_id)
            for order in orders
        ]
        if any(plan is None or "transfer" in plan for plan in single_plans):
            return None
        separate_ticks = sum(
            int(plan["route_eta"]["pickup"])
            + int(plan["route_eta"]["delivery"])
            + int(plan["route_eta"]["return"])
            + 2
            for plan in single_plans
        )
        if separate_ticks <= 0:
            return None

        tick = int(state["tick"])
        start = (float(drone["x"]), float(drone["y"]))
        pickup_goal = (float(source["x"]), float(source["y"]))
        pickup_route = self._route_plan(
            start, pickup_goal, str(drone["drone_class"]), 0.0,
            state, tick, self.dock_radius,
        )
        if pickup_route is None:
            return None
        load_tick = tick + int(pickup_route["eta"])
        departure_tick = load_tick + 1
        delivery_start = self._arrival_position(pickup_route, self.dock_radius)
        max_battery = float(drone["max_battery"])
        battery = float(drone["battery"])
        reserve = max(12.0, max_battery * 0.20)
        best = None

        for sequence in (orders, list(reversed(orders))):
            current = delivery_start
            payload_remaining = total_weight
            elapsed = departure_tick
            energy_used = float(pickup_route["energy"])
            total_value = 0.0
            delivery_ticks = []
            valid = True
            for order in sequence:
                target = (float(order["x"]), float(order["y"]))
                route = self._route_plan(
                    current, target, str(drone["drone_class"]),
                    payload_remaining, state, elapsed, self.delivery_radius,
                )
                if route is None:
                    valid = False
                    break
                delivery_tick = elapsed + int(route["eta"])
                expire_tick = int(order.get("expire_tick", order.get("deadline_tick", tick)))
                if delivery_tick > expire_tick or delivery_tick >= self.max_ticks:
                    valid = False
                    break
                total_value += self._projected_order_value(order, delivery_tick, load_tick)
                energy_used += float(route["energy"]) + 0.72
                delivery_ticks.append(delivery_tick)
                payload_remaining = max(0.0, payload_remaining - float(order["weight"]))
                current = self._arrival_position(route, self.delivery_radius)
                elapsed = delivery_tick + 1
            if not valid:
                continue

            best_return = None
            best_return_cost = float("inf")
            for hub in state.get("hubs", []):
                return_route = self._route_plan(
                    current, (float(hub["x"]), float(hub["y"])),
                    str(drone["drone_class"]), 0.0, state, elapsed, self.dock_radius,
                )
                if return_route is None:
                    continue
                arrival_tick = elapsed + int(return_route["eta"])
                if arrival_tick >= self.max_ticks:
                    continue
                required = energy_used + float(return_route["energy"]) + reserve
                if battery + 1e-6 < required:
                    continue
                if not self._hub_power_available_at(hub, arrival_tick, state):
                    continue
                pads = max(1.0, float(hub.get("charge_pads", 1)))
                pressure = float(hub.get("occupied_pads", 0)) / pads
                cost = (
                    float(return_route["energy"])
                    + int(return_route["eta"]) * 0.20
                    + pressure * 10.0
                    + float(hub.get("waiting_orders", 0)) * 0.015
                )
                if cost < best_return_cost:
                    best_return_cost = cost
                    best_return = {
                        "hub_id": str(hub["id"]),
                        "eta": int(return_route["eta"]),
                        "energy": float(return_route["energy"]),
                        "arrival_tick": arrival_tick,
                    }
            if best_return is None:
                continue

            travel_ticks = max(1, int(best_return["arrival_tick"]) - tick)
            if travel_ticks >= separate_ticks * 0.92:
                continue
            required_energy = energy_used + float(best_return["energy"]) + reserve
            energy_factor = 1.0 + required_energy / max(1.0, max_battery) * 0.25
            payload_fit = 0.96 + 0.08 * min(1.0, total_weight / max(1.0, max_payload))
            score = total_value * payload_fit / ((travel_ticks ** 0.85) * energy_factor)
            if best is None or score > best["score"]:
                best = {
                    "score": score,
                    "sequence": tuple(str(order["id"]) for order in sequence),
                    "order_ids": tuple(str(order["id"]) for order in orders),
                    "source_hub_id": hub_id,
                    "delivery_ticks": tuple(delivery_ticks),
                    "travel_ticks": travel_ticks,
                    "separate_ticks": separate_ticks,
                    "energy_required": required_energy,
                    "return_hub_id": best_return["hub_id"],
                }
        return best

    def _recon_stage_margin(self, state: dict) -> float:
        """Keep a future recon target outside sensor range despite wind drift."""
        winds = [state.get("wind", {"vx": 0.0, "vy": 0.0})]
        winds.extend(state.get("wind_forecast", []))
        peak_wind = max(
            (math.hypot(float(w.get("vx", 0.0)), float(w.get("vy", 0.0))) for w in winds),
            default=0.0,
        )
        return 18.0 + min(12.0, self.wind_drift * peak_wind * 2.0)

    def _recon_plan(self, drone: dict, zone: dict, state: dict) -> dict | None:
        if drone.get("crashed", False) or drone.get("cargo"):
            return None
        dclass = str(drone.get("drone_class", ""))
        sensor_radius = float(
            drone.get("sensor_radius", self.specs.get(dclass, {}).get("sensor_radius", 0.0))
        )
        if sensor_radius <= 0.0:
            return None
        tick = int(state["tick"])
        active_tick = int(zone.get("active_tick", tick))
        expire_tick = int(zone.get("expire_tick", self.max_ticks))
        if tick > expire_tick:
            return None
        start = (float(drone["x"]), float(drone["y"]))
        center = (float(zone["x"]), float(zone["y"]))
        stage_margin = self._recon_stage_margin(state)
        stage_radius = sensor_radius if tick >= active_tick else sensor_radius + stage_margin
        route = self._route_plan(start, center, dclass, 0.0, state, tick, stage_radius)
        scan_goal = center
        if route is None:
            # The centre can be inside an NFZ while the near edge of the sensor
            # footprint is safe. Keep a small margin for observation rounding.
            span = distance(*start, *center)
            scale = min(1.0, (stage_radius - 2.0) / max(1.0, span))
            scan_goal = (center[0] + (start[0] - center[0]) * scale,
                         center[1] + (start[1] - center[1]) * scale)
            stage_radius = 0.0
            route = self._route_plan(start, scan_goal, dclass, 0.0, state, tick)
            if route is None:
                return None
        arrival_tick = tick + int(route["eta"])
        scan_tick = max(active_tick, arrival_tick)
        if scan_tick > expire_tick:
            return None
        wait_until = tick
        if tick < active_tick:
            wait_until = max(tick, active_tick - int(route["eta"]) - 2)

        max_battery = float(drone["max_battery"])
        reserve = max(12.0, max_battery * 0.20)
        battery = float(drone["battery"])
        wait_ticks = max(0, scan_tick - arrival_tick)
        wait_energy = 0.0
        if wait_ticks > 0 and (
            int(route["eta"]) > 0 or self._docked_hub(drone, state.get("hubs", [])) is None
        ):
            wait_energy = 0.6 * wait_ticks
        best_return_cost = float("inf")
        best_return = None
        for hub in state.get("hubs", []):
            return_route = self._route_plan(
                self._arrival_position(route, sensor_radius if scan_goal == center else 0.0), (float(hub["x"]), float(hub["y"])), dclass, 0.0,
                state, scan_tick + 1, self.dock_radius,
            )
            if return_route is None:
                continue
            return_arrival = scan_tick + 1 + int(return_route["eta"])
            if return_arrival >= self.max_ticks:
                continue
            if battery + 1e-6 < float(route["energy"]) + wait_energy + float(return_route["energy"]) + reserve:
                continue
            if not self._hub_power_available_at(hub, return_arrival, state):
                continue
            pads = max(1.0, float(hub.get("charge_pads", 1)))
            pressure = float(hub.get("occupied_pads", 0)) / pads
            cost = float(return_route["energy"]) + int(return_route["eta"]) * 0.20 + pressure * 10.0
            if cost < best_return_cost:
                best_return_cost = cost
                best_return = hub
        if best_return is None:
            return None

        hidden_count = max(1, int(zone.get("hidden_order_count", 1)))
        role_bonus = 2.0 if dclass == "SCOUT" else (0.85 if dclass == "RUNNER" else 0.50)
        delay = max(0, wait_until - tick)
        score = hidden_count * role_bonus / (int(route["eta"]) + delay + 5.0)
        return {
            "eta": int(route["eta"]),
            "scan_tick": scan_tick,
            "wait_until": wait_until,
            "sensor_radius": sensor_radius,
            "stage_radius": stage_radius, "scan_goal": scan_goal,
            "score": score,
            "return_hub_id": str(best_return["id"]),
        }

    def _relay_candidate(
        self, sender: dict, order: dict, receiver: dict, hub: dict,
        state: dict, drone_order: dict,
    ) -> dict | None:
        if (
            sender.get("crashed", False)
            or receiver.get("crashed", False)
            or len(sender.get("cargo", [])) != 1
            or receiver.get("cargo")
            or float(order.get("weight", 0.0)) > float(receiver.get("max_payload", 0.0)) + 1e-6
            or not self._at_hub(receiver, hub)
            or order.get("status") != "LOADED"
            or str(order.get("assigned_drone")) != str(sender["id"])
        ):
            return None

        tick = int(state["tick"])
        sender_start = (float(sender["x"]), float(sender["y"]))
        hub_point = (float(hub["x"]), float(hub["y"]))
        sender_route = self._route_plan(
            sender_start, hub_point, str(sender["drone_class"]),
            float(sender.get("payload_weight", order["weight"])),
            state, tick, self.dock_radius,
        )
        if sender_route is None:
            return None
        sender_reserve = max(12.0, float(sender["max_battery"]) * 0.20)
        if float(sender["battery"]) + 1e-6 < float(sender_route["energy"]) + sender_reserve:
            return None
        hub_arrival = tick + int(sender_route["eta"])
        if hub_arrival >= self.max_ticks or not self._hub_power_available_at(hub, hub_arrival, state):
            return None

        same_tick = drone_order[str(sender["id"])] < drone_order[str(receiver["id"])]
        receiver_load_tick = hub_arrival if same_tick else hub_arrival + 1
        delivery_departure = receiver_load_tick + 1
        receiver_route = self._route_plan(
            (float(receiver["x"]), float(receiver["y"])),
            (float(order["x"]), float(order["y"])),
            str(receiver["drone_class"]), float(order["weight"]),
            state, delivery_departure, self.delivery_radius,
        )
        if receiver_route is None:
            return None
        delivery_tick = delivery_departure + int(receiver_route["eta"])
        expire_tick = int(order.get("expire_tick", self.max_ticks))
        if delivery_tick > expire_tick or delivery_tick >= self.max_ticks:
            return None

        return_departure = delivery_tick + 1
        receiver_reserve = max(12.0, float(receiver["max_battery"]) * 0.20)
        best_return = None
        best_return_cost = float("inf")
        for return_hub in state.get("hubs", []):
            return_route = self._route_plan(
                (float(order["x"]), float(order["y"])),
                (float(return_hub["x"]), float(return_hub["y"])),
                str(receiver["drone_class"]), 0.0,
                state, return_departure, self.dock_radius,
            )
            if return_route is None:
                continue
            arrival_tick = return_departure + int(return_route["eta"])
            if arrival_tick >= self.max_ticks:
                continue
            required = float(receiver_route["energy"]) + float(return_route["energy"]) + receiver_reserve
            if float(receiver["battery"]) + 1e-6 < required:
                continue
            if not self._hub_power_available_at(return_hub, arrival_tick, state):
                continue
            pads = max(1.0, float(return_hub.get("charge_pads", 1)))
            pressure = float(return_hub.get("occupied_pads", 0)) / pads
            cost = float(return_route["energy"]) + int(return_route["eta"]) * 0.20 + pressure * 10.0
            if cost < best_return_cost:
                best_return_cost = cost
                best_return = return_hub
        if best_return is None:
            return None

        direct_route = self._route_plan(
            sender_start, (float(order["x"]), float(order["y"])),
            str(sender["drone_class"]), float(sender.get("payload_weight", order["weight"])),
            state, tick, self.delivery_radius,
        )
        direct_delivery_tick = tick + int(direct_route["eta"]) if direct_route is not None else None
        direct_feasible = False
        if direct_delivery_tick is not None and direct_delivery_tick <= expire_tick:
            if (receiver["max_speed"] <= sender["max_speed"]
                    and direct_route["energy"] + 5.0 < sender["battery"]):
                return None
            for direct_hub in state.get("hubs", []):
                direct_return = self._route_plan(
                    (float(order["x"]), float(order["y"])),
                    (float(direct_hub["x"]), float(direct_hub["y"])),
                    str(sender["drone_class"]), 0.0,
                    state, direct_delivery_tick + 1, self.dock_radius,
                )
                if direct_return is None:
                    continue
                direct_arrival = direct_delivery_tick + 1 + int(direct_return["eta"])
                if (
                    direct_arrival < self.max_ticks
                    and self._hub_power_available_at(direct_hub, direct_arrival, state)
                    and float(sender["battery"]) + 1e-6
                    >= float(direct_route["energy"]) + float(direct_return["energy"]) + sender_reserve
                ):
                    direct_feasible = True
                    break
        load_origin = int(order["first_loaded_tick"]) if order.get("first_loaded_tick") is not None else tick
        relay_value = self._projected_order_value(order, delivery_tick, load_origin)
        saved_ticks = 1000
        if direct_feasible:
            direct_value = self._projected_order_value(order, direct_delivery_tick, load_origin)
            deadline = int(order.get("deadline_tick", expire_tick))
            ontime_gain = direct_delivery_tick > deadline and delivery_tick <= deadline
            saved_ticks = direct_delivery_tick - delivery_tick
            if saved_ticks <= 0 or (saved_ticks < 2 and not ontime_gain):
                return None
            if relay_value <= direct_value + 1e-6:
                return None

        mission_ticks = max(1, delivery_tick - tick)
        relay_score = relay_value / (
            mission_ticks
            * (1.0 + (float(receiver_route["energy"]) + best_return_cost)
               / max(1.0, float(receiver["max_battery"])) * 0.25)
        )
        return {
            "sender_id": str(sender["id"]),
            "receiver_id": str(receiver["id"]),
            "order_id": str(order["id"]),
            "hub_id": str(hub["id"]),
            "saved_ticks": saved_ticks,
            "score": relay_score,
            "same_tick": same_tick,
            "hub_arrival": hub_arrival,
            "delivery_tick": delivery_tick,
        }

    def _cargo_target(self, drone: dict, order_by_id: dict, tick: int = 0) -> dict | None:
        carried = [
            order_by_id[oid]
            for oid in drone.get("cargo", [])
            if oid in order_by_id and order_by_id[oid].get("status") == "LOADED"
        ]
        if not carried:
            self.cargo_sequences.pop(str(drone["id"]), None)
            return None
        sequence = self.cargo_sequences.get(str(drone["id"]), ())
        for order_id in sequence:
            for order in carried:
                if str(order["id"]) == str(order_id):
                    return order
        if sequence:
            remaining = tuple(
                order_id for order_id in sequence
                if any(str(order["id"]) == str(order_id) for order in carried)
            )
            if remaining:
                self.cargo_sequences[str(drone["id"])] = remaining
            else:
                self.cargo_sequences.pop(str(drone["id"]), None)
        return min(
            carried,
            key=lambda order: (
                -PRIORITY_WEIGHT.get(str(order.get("priority", "STANDARD")), 1.0),
                int(order.get("deadline_tick", self.max_ticks)) - int(tick),
                0 if order.get("perishable", False) else 1,
                -float(order.get("decay_rate", 0.0)),
                int(order["first_loaded_tick"]) if order.get("first_loaded_tick") is not None else int(tick),
                str(order["id"]),
            ),
        )

    def _candidate_limits(self, available_order_count: int) -> tuple[int, int]:
        """Scale task and batch shortlists with visible work, keeping hard CPU bounds."""
        count = max(0, int(available_order_count))
        task_limit = min(64, 36 + count // 20)
        batch_limit = min(20, 12 + count // 50)
        return task_limit, batch_limit

    def decide(self, state: dict) -> list[dict]:
        """Run the fleet auction, then route every move through the safety planner."""
        self._live_state = state
        try:
            return self._decide_tick(state)
        finally:
            self._live_state = None

    def _decide_tick(self, state: dict) -> list[dict]:
        """Coordinate recon, safe batching, relay handoffs and the route-aware task auction."""
        self.search_edges = 0
        self.bidding = False
        self.route_cache = {}
        self.task_plan_cache = {}
        self.planned_hub_arrivals = {}
        self.wind_average_cache = {}
        self.storm_position_cache = {}
        self.storm_envelope_cache = {}

        tick = int(state.get("tick", 0))
        drones = state.get("drones", [])
        orders = state.get("orders", [])
        hubs = state.get("hubs", [])
        drone_by_id = {str(drone["id"]): drone for drone in drones}
        order_by_id = {str(order["id"]): order for order in orders}
        hub_by_id = {str(hub["id"]): hub for hub in hubs}
        drone_order = {str(drone["id"]): index for index, drone in enumerate(drones)}

        actions: list[dict] = []
        planned_actions: dict[str, dict] = {}
        reserved_orders: set[str] = set()
        relay_reserved: set[str] = set()
        recon_reserved: set[str] = set()

        # Finish relay handoffs that had to wait one tick for fleet execution order.
        for order_id, pending in list(self.pending_relay_loads.items()):
            order = order_by_id.get(str(order_id))
            receiver = drone_by_id.get(str(pending.get("receiver_id")))
            hub = hub_by_id.get(str(pending.get("hub_id")))
            valid = (
                order is not None
                and order.get("status") == "AVAILABLE"
                and str(order.get("hub_id")) == str(pending.get("hub_id"))
                and receiver is not None
                and not receiver.get("crashed", False)
                and not receiver.get("cargo")
                and hub is not None
                and self._at_hub(receiver, hub)
            )
            if valid and self._build_task_plan(receiver, order, state, hub_by_id) is not None:
                receiver_id = str(receiver["id"])
                planned_actions[receiver_id] = {
                    "type": "LOAD",
                    "drone_id": receiver_id,
                    "hub_id": str(hub["id"]),
                    "order_ids": [str(order["id"])],
                    "debug_label": "relay_receive",
                }
                relay_reserved.add(receiver_id)
                reserved_orders.add(str(order["id"]))
            self.pending_relay_loads.pop(str(order_id), None)

        # Preserve valid batch reservations before opening the task auction.
        for drone_id, sequence in sorted(list(self.batch_assignments.items())):
            drone = drone_by_id.get(drone_id)
            batch_orders = [order_by_id.get(str(order_id)) for order_id in sequence]
            valid = (
                drone is not None
                and not drone.get("crashed", False)
                and not drone.get("cargo")
                and len(batch_orders) == 2
                and all(order is not None for order in batch_orders)
                and all(
                    order.get("status") == "AVAILABLE"
                    and order.get("assigned_drone") in (None, "")
                    for order in batch_orders
                )
            )
            plan = self._batch_plan(drone, batch_orders, state, hub_by_id) if valid else None
            if plan is not None:
                self.batch_assignments[drone_id] = tuple(plan["sequence"])
                reserved_orders.update(str(order_id) for order_id in sequence)
            else:
                self.batch_assignments.pop(drone_id, None)

        # Reassess every persistent single-order reservation against live state.
        for drone_id in sorted(list(self.assignments.keys())):
            if drone_id in self.batch_assignments:
                self.assignments.pop(drone_id, None)
                continue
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
                reserved_orders.add(str(order_id))
            else:
                self.assignments.pop(drone_id, None)

        # Route to a planned recharge stop. Keep the original cold-chain
        # clock and let normal relay/recovery logic take over on arrival.
        for drone in drones:
            if drone.get("crashed") or len(drone["cargo"]) != 1:
                continue
            oid = drone["cargo"][0]
            hub = hub_by_id.get(self.transfer_stops.get(oid))
            if hub is None:
                continue
            if not self._at_hub(drone, hub):
                route = self._route_plan((drone["x"], drone["y"]), (hub["x"], hub["y"]),
                                         drone["drone_class"], drone["payload_weight"],
                                         state, tick, self.dock_radius)
                if route is not None and route["travel_energy"] <= drone["battery"]:
                    planned_actions[drone["id"]] = self._route_move_action(
                        drone, hub["x"], hub["y"], state, "stage_to_hub",
                        drone["payload_weight"], self.dock_radius,
                    )
                    continue
            self.transfer_stops.pop(oid, None)

        # Continue safe relay approaches selected on previous ticks.
        for sender_id, relay in sorted(list(self.relay_plans.items())):
            sender = drone_by_id.get(sender_id)
            receiver_id = str(relay.get("receiver_id"))
            receiver = drone_by_id.get(receiver_id)
            order = order_by_id.get(str(relay.get("order_id")))
            hub = hub_by_id.get(str(relay.get("hub_id")))
            valid = (
                sender is not None
                and receiver is not None
                and order is not None
                and hub is not None
                and not sender.get("crashed", False)
                and not receiver.get("crashed", False)
                and list(sender.get("cargo", [])) == [str(order["id"])]
                and order.get("status") == "LOADED"
                and not receiver.get("cargo")
                and self._at_hub(receiver, hub)
                and sender_id not in planned_actions and receiver_id not in planned_actions
                and sender_id not in self.assignments
                and sender_id not in self.batch_assignments
                and receiver_id not in self.assignments
                and receiver_id not in self.batch_assignments
            )
            if not valid:
                self.relay_plans.pop(sender_id, None)
                continue
            relay_reserved.update((sender_id, receiver_id))
            if self._at_hub(sender, hub):
                if self._relay_candidate(sender, order, receiver, hub, state, drone_order) is None:
                    self.relay_plans.pop(sender_id, None)
                    relay_reserved.discard(sender_id)
                    relay_reserved.discard(receiver_id)
                    continue
                planned_actions[sender_id] = {
                    "type": "UNLOAD",
                    "drone_id": sender_id,
                    "hub_id": str(hub["id"]),
                    "order_ids": [str(order["id"])],
                    "debug_label": "relay_unload",
                }
                if drone_order[sender_id] < drone_order[receiver_id]:
                    planned_actions[receiver_id] = {
                        "type": "LOAD",
                        "drone_id": receiver_id,
                        "hub_id": str(hub["id"]),
                        "order_ids": [str(order["id"])],
                        "debug_label": "relay_receive",
                    }
                else:
                    planned_actions[receiver_id] = {
                        "type": "IDLE",
                        "drone_id": receiver_id,
                        "debug_label": "relay_wait_order",
                    }
                    self.pending_relay_loads[str(order["id"])] = {
                        "receiver_id": receiver_id,
                        "hub_id": str(hub["id"]),
                    }
                self.cargo_sequences.pop(sender_id, None)
                self.relay_plans.pop(sender_id, None)
            else:
                route = self._route_plan(
                    (float(sender["x"]), float(sender["y"])),
                    (float(hub["x"]), float(hub["y"])),
                    str(sender["drone_class"]), float(sender.get("payload_weight", 0.0)),
                    state, tick, self.dock_radius,
                )
                reserve = max(12.0, float(sender["max_battery"]) * 0.20)
                if (
                    route is None
                    or float(sender["battery"]) + 1e-6 < float(route["energy"]) + reserve
                    or not self._hub_power_available_at(hub, tick + int(route["eta"]), state)
                ):
                    self.relay_plans.pop(sender_id, None)
                    relay_reserved.discard(sender_id)
                    relay_reserved.discard(receiver_id)
                    continue
                planned_actions[sender_id] = self._route_move_action(
                    sender, float(hub["x"]), float(hub["y"]), state,
                    "relay_to_hub", float(sender.get("payload_weight", 0.0)), self.dock_radius,
                )
                planned_actions[receiver_id] = {
                    "type": "IDLE", "drone_id": receiver_id, "debug_label": "relay_wait"
                }

        # Merge static zone definitions with live observations. A zone disappears
        # from state after scanning; the static config lets us track future zones.
        visible_zone_ids = set()
        for zone in state.get("recon_zones", []):
            zone_id = str(zone["id"])
            visible_zone_ids.add(zone_id)
            self.recon_zone_defs[zone_id] = dict(zone)
        for zone_id, zone in self.recon_zone_defs.items():
            if tick > int(zone.get("expire_tick", self.max_ticks)):
                self.recon_completed_zones.add(zone_id)
            elif tick >= int(zone.get("active_tick", 0)) and zone_id not in visible_zone_ids:
                self.recon_completed_zones.add(zone_id)

        for drone_id, zone_id in list(self.recon_assignments.items()):
            drone = drone_by_id.get(drone_id)
            zone = self.recon_zone_defs.get(zone_id)
            valid = (
                drone is not None
                and zone is not None
                and zone_id not in self.recon_completed_zones
                and tick <= int(zone.get("expire_tick", self.max_ticks))
                and not drone.get("crashed", False)
                and not drone.get("cargo")
                and drone_id not in self.assignments
                and drone_id not in self.batch_assignments
                and drone_id not in relay_reserved
                and drone_id not in planned_actions
            )
            if valid and self._recon_plan(drone, zone, state) is not None:
                recon_reserved.add(drone_id)
            else:
                self.recon_assignments.pop(drone_id, None)

        # Dispatch at most one drone to each zone; Scouts are strongly preferred.
        zone_reserved = set(self.recon_assignments.values())
        recon_candidates = []
        for drone in drones:
            drone_id = str(drone["id"])
            if (
                drone.get("crashed", False)
                or drone.get("cargo")
                or drone_id in self.assignments
                or drone_id in self.batch_assignments
                or drone_id in relay_reserved
                or drone_id in recon_reserved
                or drone_id in planned_actions
            ):
                continue
            for zone_id, zone in sorted(self.recon_zone_defs.items()):
                if zone_id in self.recon_completed_zones or zone_id in zone_reserved:
                    continue
                if tick > int(zone.get("expire_tick", self.max_ticks)):
                    continue
                # Do not occupy a useful drone for an entire future window.
                if int(zone.get("active_tick", tick)) > tick + 24:
                    continue
                plan = self._recon_plan(drone, zone, state)
                if plan is not None:
                    recon_candidates.append((-float(plan["score"]), drone_id, zone_id))
        recon_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
        for negative_score, drone_id, zone_id in recon_candidates:
            if drone_id in recon_reserved or zone_id in zone_reserved:
                continue
            self.recon_assignments[drone_id] = zone_id
            recon_reserved.add(drone_id)
            zone_reserved.add(zone_id)

        # Find relay handoffs only when the receiver can safely deliver earlier
        # (or can make a delivery reachable that the current carrier cannot).
        relay_candidates = []
        for sender in drones:
            sender_id = str(sender["id"])
            if (
                sender.get("crashed", False)
                or len(sender.get("cargo", [])) != 1
                or sender_id in relay_reserved
                or sender_id in planned_actions
                or sender_id in self.assignments
                or sender_id in self.batch_assignments
            ):
                continue
            order = order_by_id.get(str(sender["cargo"][0]))
            if order is None or order.get("status") != "LOADED":
                continue
            nearest_hubs = sorted(
                hubs,
                key=lambda hub: (
                    distance(float(sender["x"]), float(sender["y"]), float(hub["x"]), float(hub["y"])),
                    str(hub["id"]),
                ),
            )[:3]
            for hub in nearest_hubs[:2]:
                receivers = sorted(
                    (
                        receiver for receiver in drones
                        if str(receiver["id"]) != sender_id
                        and not receiver.get("crashed", False)
                        and not receiver.get("cargo")
                        and receiver["max_payload"] >= order["weight"]
                        and str(receiver["id"]) not in relay_reserved
                        and str(receiver["id"]) not in recon_reserved
                        and str(receiver["id"]) not in planned_actions
                        and str(receiver["id"]) not in self.assignments
                        and str(receiver["id"]) not in self.batch_assignments
                        and self._at_hub(receiver, hub)
                    ),
                    key=lambda item: (-float(item.get("max_speed", 0.0)), str(item["id"])),
                )[:2]
                for receiver in receivers:
                    receiver_id = str(receiver["id"])
                    if distance(
                        float(sender["x"]), float(sender["y"]),
                        float(hub["x"]), float(hub["y"]),
                    ) > float(sender["max_speed"]) * 6.0:
                        continue
                    plan = self._relay_candidate(sender, order, receiver, hub, state, drone_order)
                    if plan is not None:
                        relay_candidates.append((
                            -int(plan["saved_ticks"]),
                            -float(plan["score"]),
                            sender_id,
                            receiver_id,
                            str(hub["id"]),
                        ))
        relay_candidates.sort()
        for negative_saved, negative_score, sender_id, receiver_id, hub_id in relay_candidates:
            if sender_id in relay_reserved or receiver_id in relay_reserved:
                continue
            if sender_id in planned_actions or receiver_id in planned_actions:
                continue
            sender = drone_by_id[sender_id]
            receiver = drone_by_id[receiver_id]
            order_id = str(sender["cargo"][0])
            hub = hub_by_id[hub_id]
            relay_reserved.update((sender_id, receiver_id))
            if self._at_hub(sender, hub):
                planned_actions[sender_id] = {
                    "type": "UNLOAD", "drone_id": sender_id, "hub_id": hub_id,
                    "order_ids": [order_id], "debug_label": "relay_unload",
                }
                if drone_order[sender_id] < drone_order[receiver_id]:
                    planned_actions[receiver_id] = {
                        "type": "LOAD", "drone_id": receiver_id, "hub_id": hub_id,
                        "order_ids": [order_id], "debug_label": "relay_receive",
                    }
                else:
                    planned_actions[receiver_id] = {
                        "type": "IDLE", "drone_id": receiver_id, "debug_label": "relay_wait_order"
                    }
                    self.pending_relay_loads[order_id] = {
                        "receiver_id": receiver_id, "hub_id": hub_id
                    }
                self.cargo_sequences.pop(sender_id, None)
            else:
                self.relay_plans[sender_id] = {
                    "receiver_id": receiver_id, "order_id": order_id, "hub_id": hub_id
                }
                planned_actions[sender_id] = self._route_move_action(
                    sender, float(hub["x"]), float(hub["y"]), state,
                    "relay_to_hub", float(sender.get("payload_weight", 0.0)), self.dock_radius,
                )
                planned_actions[receiver_id] = {
                    "type": "IDLE", "drone_id": receiver_id, "debug_label": "relay_wait"
                }

        available_orders = [
            order for order in orders
            if order.get("status") == "AVAILABLE"
            and order.get("assigned_drone") in (None, "")
            and str(order["id"]) not in reserved_orders
        ]
        task_candidate_limit, batch_candidate_limit = self._candidate_limits(len(available_orders))
        busy_drones = (
            set(self.assignments.keys())
            | set(self.batch_assignments.keys())
            | relay_reserved
            | recon_reserved
            | set(planned_actions.keys())
        )
        self.bidding = True
        # Tighten the shortlist as the number of interacting hazards rises.
        hazards = len(state.get("no_fly_zones", [])) + len(state.get("storms", []))
        limit = 6 if hazards >= 5 else 12 if hazards >= 3 else 64
        task_candidate_limit = min(task_candidate_limit, limit)
        batch_candidate_limit = min(batch_candidate_limit, limit)
        bids = []
        for drone in drones:
            drone_id = str(drone["id"])
            if drone.get("crashed", False) or drone.get("cargo") or drone_id in busy_drones:
                continue
            quick_candidates = []
            for order in available_orders:
                quick_score = self._quick_task_score(drone, order, state, hub_by_id)
                if quick_score is not None:
                    quick_candidates.append((-quick_score, str(order["id"]), order))
            quick_candidates.sort(key=lambda item: (item[0], item[1]))

            single_scores = {}
            for negative_quick_score, order_id, order in quick_candidates[:task_candidate_limit]:
                if len(single_scores) >= 6:
                    break
                plan = self._task_plan(drone, order, state, hub_by_id)
                if plan is not None:
                    single_scores[order_id] = float(plan["score"])
                    bids.append((-float(plan["score"]), drone_id, (order_id,), "single", None))

            docked_for_batch = self._docked_hub(drone, hubs)
            if docked_for_batch is not None:
                groups: dict[str, list[dict]] = {}
                for negative_quick_score, order_id, order in quick_candidates[:batch_candidate_limit]:
                    if str(order.get("hub_id")) == str(docked_for_batch["id"]):
                        groups.setdefault(str(order.get("hub_id")), []).append(order)
                group = groups.get(str(docked_for_batch["id"]), [])[:5]
                # Keep independent short jobs parallel if two drones can serve
                # them immediately. Under backlog, compare pairs in the auction.
                if len(group) <= 2 and any(
                    other["id"] != drone_id and not other.get("crashed") and not other.get("cargo")
                    and other["id"] not in busy_drones and self._at_hub(other, docked_for_batch)
                    and other["battery"] >= 0.60 * other["max_battery"]
                    and other["max_payload"] >= max((o["weight"] for o in group), default=float("inf"))
                    for other in drones
                ):
                    group = []
                evaluated_pairs = 0
                for first_index in range(len(group)):
                    for second_index in range(first_index + 1, len(group)):
                        if evaluated_pairs >= 8:
                            break
                        evaluated_pairs += 1
                        pair = [group[first_index], group[second_index]]
                        batch_plan = self._batch_plan(drone, pair, state, hub_by_id)
                        if batch_plan is None:
                            continue
                        individual_best = max(
                            single_scores.get(str(pair[0]["id"]), 0.0),
                            single_scores.get(str(pair[1]["id"]), 0.0),
                        )
                        if float(batch_plan["score"]) > individual_best * 1.02:
                            bids.append((
                                -float(batch_plan["score"]), drone_id,
                                tuple(batch_plan["sequence"]), "batch", batch_plan,
                            ))

        self.bidding = False
        bids.sort(key=lambda bid: (bid[0], bid[1], bid[2]))
        for negative_score, drone_id, order_ids, kind, plan in bids:
            if (
                drone_id in self.assignments
                or drone_id in self.batch_assignments
                or drone_id in relay_reserved
                or drone_id in recon_reserved
                or drone_id in planned_actions
                or any(order_id in reserved_orders for order_id in order_ids)
            ):
                continue
            if kind == "batch" and plan is not None:
                self.batch_assignments[drone_id] = tuple(plan["sequence"])
            else:
                self.assignments[drone_id] = str(order_ids[0])
            reserved_orders.update(str(order_id) for order_id in order_ids)

        for did, hid in list(self.relocations.items()):
            drone, hub = drone_by_id.get(did), hub_by_id.get(hid)
            if (did in busy_drones or did in self.assignments or did in self.batch_assignments
                    or not drone or not hub or drone["crashed"] or drone["cargo"] or self._at_hub(drone, hub)):
                self.relocations.pop(did)
                continue
            hop = self._route_plan((drone["x"], drone["y"]), (hub["x"], hub["y"]),
                                   drone["drone_class"], 0.0, state, tick, self.dock_radius)
            if (hop is None or hop["energy"] + 5 > drone["battery"]
                    or not self._hub_power_available_at(hub, tick + hop["eta"], state)):
                self.relocations.pop(did)
                continue
            self.planned_hub_arrivals[hid] = 1
            planned_actions[did] = self._route_move_action(
                drone, hub["x"], hub["y"], state, "reposition", 0.0, self.dock_radius
            )

        # An idle drone may reach a busy pickup hub with enough energy to dock,
        # but need a charge there before loading. Relocate one per hub and
        # keep the order available to faster competitors.
        for drone in drones:
            did = drone["id"]
            if (did in busy_drones or did in self.assignments or did in self.batch_assignments
                    or did in planned_actions or drone["crashed"] or drone["cargo"] or drone["battery"] < drone["max_battery"] - 1):
                continue
            dock = self._docked_hub(drone, hubs)
            if dock is None:
                continue
            kind = drone["drone_class"]
            best = None
            for hub in hubs:
                hid = hub["id"]
                if hid == dock["id"] or hid in self.planned_hub_arrivals:
                    continue
                candidates = [o for o in available_orders if o["hub_id"] == hid and o["id"] not in reserved_orders
                              and o["priority"] != "STANDARD" and o["weight"] <= drone["max_payload"]]
                if not candidates:
                    continue
                hop = self._route_plan((drone["x"], drone["y"]), (hub["x"], hub["y"]),
                                       kind, 0.0, state, tick, self.dock_radius)
                if not hop or hop["energy"] + 0.20 * drone["max_battery"] > drone["battery"]:
                    continue
                ready = tick + hop["eta"] + math.ceil(hop["energy"] / self.charge_rate)
                if not self._hub_power_available_at(hub, ready, state):
                    continue
                for order in candidates:
                    trip = distance(hub["x"], hub["y"], order["x"], order["y"])
                    eta = ready + 1 + math.ceil(trip / drone["max_speed"])
                    if eta > min(order["deadline_tick"], self.max_ticks - 1):
                        continue
                    value = self._projected_order_value(order, eta, ready) / (eta - tick)
                    if best is None or value > best[0]:
                        best = (value, hub)
            if best is not None:
                hub = best[1]
                self.relocations[did] = hub["id"]
                self.planned_hub_arrivals[hub["id"]] = 1
                planned_actions[did] = self._route_move_action(
                    drone, hub["x"], hub["y"], state, "reposition", 0.0, self.dock_radius
                )

        # A valid relay already reserved by the planner has a checked escape leg.
        # For all other loaded drones, recheck energy with remaining payload.
        self.recovering = {
            d["id"] for d in drones
            if not d.get("crashed") and d.get("cargo") and d["id"] not in planned_actions
            and (target := self._cargo_target(d, order_by_id, tick)) is not None
            and self._cargo_recovery(d, target, state)
        }

        # The engine reassigns pads from scratch on every tick.
        charge_groups: dict[str, list[dict]] = {}
        for drone in drones:
            drone_id = str(drone["id"])
            if (
                drone.get("crashed", False)
                or (drone.get("cargo") and drone_id not in self.recovering)
                or drone_id in self.assignments
                or drone_id in self.batch_assignments
                or drone_id in recon_reserved
                or drone_id in relay_reserved
                or drone_id in planned_actions
            ):
                continue
            docked = self._docked_hub(drone, hubs)
            if docked is None or docked.get("power_status", "ONLINE") == "OUTAGE":
                continue
            if float(drone["battery"]) < float(drone["max_battery"]) - 1.0:
                charge_groups.setdefault(str(docked["id"]), []).append(drone)

        charge_slots: set[str] = set()
        for hub_id, group in charge_groups.items():
            hub = hub_by_id.get(hub_id, {})
            slots = max(0, int(hub.get("charge_pads", 1)))
            hub_orders = [
                order for order in available_orders
                if str(order.get("hub_id")) == str(hub_id)
            ]

            def charge_priority(item: dict) -> tuple[float, float, str]:
                battery_ratio = float(item["battery"]) / max(1.0, float(item["max_battery"]))
                compatible_value = sum(sorted(
                    float(order.get("base_reward", 0.0))
                    * PRIORITY_WEIGHT.get(str(order.get("priority", "STANDARD")), 1.0)
                    for order in hub_orders
                    if float(order.get("weight", 0.0)) <= float(item.get("max_payload", 0.0)) + 1e-6
                ))
                demand_bonus = min(0.06, compatible_value / 1000.0 * 0.06)
                return battery_ratio - demand_bonus, battery_ratio, str(item["id"])

            group.sort(key=charge_priority)
            for drone in group[:slots]:
                charge_slots.add(str(drone["id"]))

        # Engine actions execute in fleet order. Same-tick relay loads are only
        # emitted when the unloading drone appears before the receiving drone.
        for drone in drones:
            drone_id = str(drone["id"])
            if drone.get("crashed", False):
                self.assignments.pop(drone_id, None)
                self.batch_assignments.pop(drone_id, None)
                self.recon_assignments.pop(drone_id, None)
                self.cargo_sequences.pop(drone_id, None)
                continue
            if drone_id in planned_actions:
                actions.append(planned_actions[drone_id])
                continue

            zone_id = self.recon_assignments.get(drone_id)
            zone = self.recon_zone_defs.get(zone_id) if zone_id is not None else None
            if zone is not None:
                sensor = float(
                    drone.get("sensor_radius", self.specs.get(str(drone.get("drone_class")), {}).get("sensor_radius", 0.0))
                )
                target_distance = distance(
                    float(drone["x"]), float(drone["y"]),
                    float(zone["x"]), float(zone["y"]),
                )
                stage_margin = self._recon_stage_margin(state)
                plan = self._recon_plan(drone, zone, state)
                if plan is None:
                    self.recon_assignments.pop(drone_id, None)
                elif tick < int(plan["wait_until"]):
                    actions.append({
                        "type": "IDLE", "drone_id": drone_id,
                        "debug_label": "recon_wait_window",
                    })
                    continue
                elif target_distance <= sensor + 1e-6:
                    actions.append({
                        "type": "IDLE", "drone_id": drone_id,
                        "debug_label": "recon_scan_wait",
                    })
                    continue
                elif tick < int(zone.get("active_tick", tick)) and target_distance <= sensor + stage_margin:
                    actions.append({
                        "type": "IDLE", "drone_id": drone_id,
                        "debug_label": "recon_stage_wait",
                    })
                    continue
                else:
                    actions.append(self._route_move_action(
                        drone, *plan["scan_goal"], state,
                        "recon_dispatch", 0.0, plan["stage_radius"],
                    ))
                    continue

            batch_sequence = self.batch_assignments.get(drone_id)
            if batch_sequence:
                batch_orders = [order_by_id.get(order_id) for order_id in batch_sequence]
                if all(order is not None and order.get("status") == "AVAILABLE" for order in batch_orders):
                    source = hub_by_id.get(str(batch_orders[0].get("hub_id")))
                    if source is not None and all(
                        str(order.get("hub_id")) == str(source["id"])
                        for order in batch_orders
                    ):
                        if self._at_hub(drone, source):
                            actions.append({
                                "type": "LOAD",
                                "drone_id": drone_id,
                                "hub_id": str(source["id"]),
                                "order_ids": list(batch_sequence),
                                "debug_label": "batch_load",
                            })
                            self.cargo_sequences[drone_id] = tuple(batch_sequence)
                            self.batch_assignments.pop(drone_id, None)
                        else:
                            actions.append(self._route_move_action(
                                drone, float(source["x"]), float(source["y"]),
                                state, "batch_to_hub", 0.0, self.dock_radius,
                            ))
                        continue
                self.batch_assignments.pop(drone_id, None)

            battery = float(drone["battery"])
            max_battery = float(drone["max_battery"])
            payload = float(drone.get("payload_weight", 0.0))
            cargo_target = self._cargo_target(drone, order_by_id, tick)
            if cargo_target is not None and drone_id not in self.recovering:
                self.assignments.pop(drone_id, None)
                if distance(
                    float(drone["x"]), float(drone["y"]),
                    float(cargo_target["x"]), float(cargo_target["y"]),
                ) <= self.delivery_radius - 0.001:
                    actions.append({
                        "type": "DELIVER",
                        "drone_id": drone_id,
                        "order_id": cargo_target["id"],
                        "debug_label": "deliver_priority",
                    })
                    sequence = self.cargo_sequences.get(drone_id, ())
                    remaining = tuple(
                        order_id for order_id in sequence
                        if str(order_id) != str(cargo_target["id"])
                    )
                    if remaining:
                        self.cargo_sequences[drone_id] = remaining
                    else:
                        self.cargo_sequences.pop(drone_id, None)
                else:
                    actions.append(self._route_move_action(
                        drone, float(cargo_target["x"]), float(cargo_target["y"]),
                        state, "to_delivery", payload, self.delivery_radius,
                    ))
                continue

            assigned_order_id = self.assignments.get(drone_id)
            assigned_order = order_by_id.get(assigned_order_id)
            if (
                assigned_order is not None
                and assigned_order.get("status") == "AVAILABLE"
                and assigned_order.get("assigned_drone") in (None, "")
            ):
                source = hub_by_id.get(str(assigned_order.get("hub_id")))
                if source is not None:
                    if self._at_hub(drone, source):
                        task = self._task_plan(drone, assigned_order, state, hub_by_id)
                        if task is not None and "transfer" in task:
                            self.transfer_stops[assigned_order_id] = task["transfer"]
                        actions.append({
                            "type": "LOAD",
                            "drone_id": drone_id,
                            "hub_id": source["id"],
                            "order_ids": [assigned_order["id"]],
                            "debug_label": "auction_load",
                        })
                        self.assignments.pop(drone_id, None)
                    else:
                        actions.append(self._route_move_action(
                            drone, float(source["x"]), float(source["y"]),
                            state, "to_pickup_hub", 0.0, self.dock_radius,
                        ))
                    continue
            self.assignments.pop(drone_id, None)

            docked = self._docked_hub(drone, hubs)
            if docked is not None:
                if drone_id in self.recovering and battery >= max_battery - 1.0:
                    actions.append({"type": "UNLOAD", "drone_id": drone_id,
                                    "hub_id": docked["id"], "order_ids": list(drone["cargo"]),
                                    "debug_label": "unsafe_cargo"})
                    self.cargo_sequences.pop(drone_id, None)
                    continue
                if battery < max_battery - 1.0:
                    if self._hub_power_available_at(docked, tick, state):
                        if drone_id in charge_slots:
                            actions.append({
                                "type": "CHARGE",
                                "drone_id": drone_id,
                                "hub_id": docked["id"],
                                "debug_label": "charge_coordinated",
                            })
                        else:
                            actions.append({
                                "type": "IDLE",
                                "drone_id": drone_id,
                                "debug_label": "wait_for_pad",
                            })
                    else:
                        alternate = self._choose_return_hub(drone, state, seeking_power=True)
                        if alternate is not None and str(alternate["id"]) != str(docked["id"]):
                            self.planned_hub_arrivals[str(alternate["id"])] = (
                                self.planned_hub_arrivals.get(str(alternate["id"]), 0) + 1
                            )
                            actions.append(self._route_move_action(
                                drone, float(alternate["x"]), float(alternate["y"]),
                                state, "seek_power", payload, self.dock_radius,
                            ))
                        else:
                            actions.append({
                                "type": "IDLE",
                                "drone_id": drone_id,
                                "debug_label": "wait_power",
                            })
                else:
                    actions.append({
                        "type": "IDLE",
                        "drone_id": drone_id,
                        "debug_label": "ready",
                    })
                continue

            # Avoid spending more than the final hover allowance on an
            # unfinished return, unless a warned zone requires evacuation.
            left = self.max_ticks - tick
            if (left <= 14 and battery > left * 0.6 * STORM_BATTERY_MULT + 1
                    and all(distance(drone["x"], drone["y"], z["x"], z["y"]) > z["radius"] + 12
                            for z in state.get("no_fly_zones", []))
                    and all(distance(drone["x"], drone["y"], h["x"], h["y"]) - self.dock_radius
                            > left * drone["max_speed"] for h in hubs)):
                actions.append({"type": "IDLE", "drone_id": drone_id, "debug_label": "final_hover"})
                continue
            return_hub = self._choose_return_hub(drone, state, last_resort=True)
            if return_hub is not None:
                hub_id = str(return_hub["id"])
                self.planned_hub_arrivals[hub_id] = self.planned_hub_arrivals.get(hub_id, 0) + 1
                actions.append(self._route_move_action(
                    drone, float(return_hub["x"]), float(return_hub["y"]),
                    state, "return_hub", payload, self.dock_radius,
                ))
            else:
                actions.append({
                    "type": "IDLE",
                    "drone_id": drone_id,
                    "debug_label": "no_safe_hub",
                })

        return actions
