#!/usr/bin/env python3
"""Generate adversarial "hidden-map" style scenarios designed to break the bot.

Two tiers are produced in stress/scenarios/:
  edge_*  - stay inside the published rules (240 ticks, STANDARD/URGENT/CRITICAL,
            valid hub refs, 145-205 orders where it matters). These model what the
            7 private maps could plausibly throw at the controller.
  x_*     - deliberately out-of-spec robustness probes (weird ids, unknown
            priorities, absurd sizes). A crash here means the bot is brittle,
            even if the official maps are unlikely to hit it.

Usage:  py stress/gen_stress_maps.py
"""

from __future__ import annotations

import json
import math
import random
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent / "scenarios"
PRIOS = ("STANDARD", "URGENT", "CRITICAL")


# --------------------------------------------------------------------------- helpers
def hub(hid, x, y, pads=2, name=None):
    return {"id": hid, "name": name or hid, "x": float(x), "y": float(y), "charge_pads": pads}


def clamp(v, lo=0.0, hi=1000.0):
    return max(lo, min(hi, v))


def make_orders(
    rng,
    hubs,
    n,
    *,
    prefix="O",
    spawn_range=(0, 220),
    weight_fn=None,
    prio_weights=(0.6, 0.28, 0.12),
    perishable_p=0.3,
    decay=(0.004, 0.02),
    deadline_slack=(25, 60),
    expire_extra=(15, 40),
    drop_fn=None,
    reward=(60.0, 220.0),
):
    out = []
    for i in range(n):
        h = rng.choice(hubs)
        if drop_fn:
            x, y = drop_fn(rng, h)
        else:
            ang = rng.uniform(0, 2 * math.pi)
            r = rng.uniform(60, 420)
            x, y = clamp(h["x"] + r * math.cos(ang)), clamp(h["y"] + r * math.sin(ang))
        w = weight_fn(rng) if weight_fn else round(rng.choice([rng.uniform(0.5, 4), rng.uniform(4, 7.5), rng.uniform(7.5, 15.5)]), 1)
        spawn = rng.randint(*spawn_range)
        dl = spawn + rng.randint(*deadline_slack)
        ex = dl + rng.randint(*expire_extra)
        per = rng.random() < perishable_p
        out.append(
            {
                "id": f"{prefix}{i + 1:04d}",
                "x": round(x, 1),
                "y": round(y, 1),
                "hub_id": h["id"],
                "origin_hub_id": h["id"],
                "weight": w,
                "priority": rng.choices(PRIOS, weights=prio_weights)[0],
                "spawn_tick": spawn,
                "deadline_tick": dl,
                "expire_tick": ex,
                "base_reward": round(rng.uniform(*reward), 1),
                "perishable": per,
                "decay_rate": round(rng.uniform(*decay), 4) if per else 0.0,
            }
        )
    out.sort(key=lambda o: (o["spawn_tick"], o["id"]))
    return out


def hidden(rng, zone, hubs, n, prefix, **kw):
    out = []
    for i in range(n):
        h = kw.get("hub") or rng.choice(hubs)
        ang = rng.uniform(0, 2 * math.pi)
        r = rng.uniform(0, zone["radius"])
        out.append(
            {
                "id": f"{prefix}{i + 1:03d}",
                "recon_zone_id": zone["id"],
                "x": round(clamp(zone["x"] + r * math.cos(ang)), 1),
                "y": round(clamp(zone["y"] + r * math.sin(ang)), 1),
                "hub_id": h["id"],
                "origin_hub_id": h["id"],
                "weight": kw.get("weight") or round(rng.uniform(0.8, 15.5), 1),
                "priority": kw.get("priority") or rng.choice(["URGENT", "CRITICAL"]),
                "rel_deadline": kw.get("rel_deadline", rng.randint(15, 35)),
                "rel_expire": kw.get("rel_expire", rng.randint(40, 70)),
                "base_reward": round(rng.uniform(150, 260), 1),
                "perishable": kw.get("perishable", rng.random() < 0.4),
                "decay_rate": kw.get("decay_rate", round(rng.uniform(0.005, 0.03), 4)),
            }
        )
    return out


def scenario(sid, name, hubs, orders, *, budget=1000, seed=None, biome="valley", default_fleet=None,
             storms=None, wind=None, nfz=None, blackouts=None, recon=None, hidden_orders=None,
             max_ticks=240, max_fleet=14, desc=""):
    if default_fleet is None:
        default_fleet = [{"drone_class": "RUNNER", "home_hub": hubs[0]["id"]}] if hubs else []
    return {
        "id": sid,
        "name": name,
        "biome": biome,
        "description": desc,
        "seed": seed if seed is not None else zlib.crc32(sid.encode()) % 10**6,
        "max_ticks": max_ticks,
        "fleet_budget": budget,
        "max_fleet_size": max_fleet,
        "default_fleet": default_fleet,
        "hubs": hubs,
        "storms": storms or [],
        "wind_schedule": wind or [{"tick": 0, "vx": 0.0, "vy": 0.0}],
        "no_fly_zones": nfz or [],
        "hub_blackouts": blackouts or [],
        "recon_zones": recon or [],
        "orders": orders,
        "hidden_orders": hidden_orders or [],
    }


# --------------------------------------------------------------------------- in-spec edge maps
def build_edge(rng_seed=7):
    maps = []
    R = lambda k: random.Random(rng_seed * 1000 + k)  # noqa: E731

    # 01 Starvation budget: only ~2 drones affordable, cargo almost all heavy, hubs spread out.
    r = R(1)
    hubs = [hub("H1", 120, 120, 1), hub("H2", 880, 140, 1), hub("H3", 500, 880, 1)]
    orders = make_orders(r, hubs, 170, weight_fn=lambda g: round(g.uniform(7.6, 15.9), 1),
                         prio_weights=(0.3, 0.4, 0.3))
    maps.append(scenario("edge_01_starvation_budget", "Starvation Budget", hubs, orders, budget=300,
                         biome="mountain_frontier",
                         storms=[{"id": "S1", "x": 500, "y": 500, "vx": 0, "vy": 0, "radius": 120,
                                  "surges": [{"warn_tick": 40, "start_tick": 50, "end_tick": 200, "surge_radius": 260}]}],
                         desc="Budget fits ~2 drones; 100% heavy (>7.5kg) cargo; single-pad hubs."))

    # 02 Single hub, single pad, rotating blackouts, 14 drones affordable -> pad starvation.
    r = R(2)
    hubs = [hub("H1", 500, 500, 1)]
    orders = make_orders(r, hubs, 190, prio_weights=(0.4, 0.35, 0.25))
    bos = [{"id": f"BO-{i}", "hub_id": "H1", "warn_tick": s - 15, "start_tick": s, "end_tick": s + 25}
           for i, s in enumerate((30, 80, 130, 180), 1)]
    maps.append(scenario("edge_02_single_pad_rotating_blackout", "One Pad Many Mouths", hubs, orders,
                         budget=1800, blackouts=bos, biome="urban_night",
                         desc="One hub, one pad, 4 blackouts, budget for 14 drones -> pad contention/crash risk."))

    # 03 Corner hubs + wind pushing into walls; drops on corners/edges.
    r = R(3)
    hubs = [hub("H1", 0, 0, 2), hub("H2", 1000, 1000, 2), hub("H3", 0, 1000, 2), hub("H4", 1000, 0, 1)]
    edge_pts = lambda g, h: g.choice([(0, g.uniform(0, 1000)), (1000, g.uniform(0, 1000)),  # noqa: E731
                                      (g.uniform(0, 1000), 0), (g.uniform(0, 1000), 1000),
                                      (0, 0), (1000, 1000), (0, 1000), (1000, 0), (500, 500)])
    orders = make_orders(r, hubs, 175, drop_fn=edge_pts)
    wind = [{"tick": t, "vx": (-1) ** (t // 30) * 30.0, "vy": (-1) ** (t // 45) * 25.0} for t in range(0, 240, 30)]
    maps.append(scenario("edge_03_corner_hubs_wall_wind", "Corner Pocket", hubs, orders, budget=1100,
                         wind=wind, biome="archipelago",
                         desc="Hubs exactly on map corners, drops on walls, strong wind into the walls (clamping)."))

    # 04 Hurricane wind: drift 0.35*50 = 17.5 u/t, nearly a Heavy's 22 u/t; flips every 12 ticks.
    r = R(4)
    hubs = [hub("H1", 200, 500, 3), hub("H2", 800, 500, 3), hub("H3", 500, 150, 2)]
    orders = make_orders(r, hubs, 180)
    wind = []
    for t in range(0, 240, 12):
        a = r.uniform(0, 2 * math.pi)
        wind.append({"tick": t, "vx": round(50 * math.cos(a), 2), "vy": round(50 * math.sin(a), 2)})
    maps.append(scenario("edge_04_hurricane_wind", "Hurricane Shear", hubs, orders, budget=1100,
                         wind=wind, biome="coastal_gale",
                         desc="Wind 50 u/t changing direction every 12 ticks; estimate_battery ignores wind."))

    # 05 Hub engulfed by a stationary storm that surges over two hubs.
    r = R(5)
    hubs = [hub("H1", 300, 300, 3), hub("H2", 700, 700, 2), hub("H3", 330, 330, 1)]
    storms = [
        {"id": "S1", "x": 310, "y": 310, "vx": 0, "vy": 0, "radius": 150,
         "surges": [{"warn_tick": 0, "start_tick": 0, "end_tick": 120, "surge_radius": 320},
                    {"warn_tick": 140, "start_tick": 150, "end_tick": 239, "surge_radius": 420}]},
        {"id": "S2", "x": 700, "y": 700, "vx": 0.5, "vy": -0.5, "radius": 60,
         "surges": [{"warn_tick": 60, "start_tick": 60, "end_tick": 200, "surge_radius": 200}]},
    ]
    orders = make_orders(r, hubs, 170)
    maps.append(scenario("edge_05_storm_engulfed_hubs", "Eye of the Hub", hubs, orders, budget=1050,
                         storms=storms, biome="coastal_gale",
                         desc="Drones spawn inside a surging storm (0.55x speed, 2.4x drain); zero-warning surges."))

    # 06 NFZ lock: NFZ centred on a hub, no warning, all game; second NFZ flickers.
    r = R(6)
    hubs = [hub("H1", 250, 500, 3), hub("H2", 750, 500, 2), hub("H3", 500, 850, 2)]
    nfz = [{"id": "NFZ-1", "x": 250, "y": 500, "radius": 90, "warn_tick": 0, "start_tick": 0, "end_tick": 239},
           {"id": "NFZ-2", "x": 500, "y": 500, "radius": 140, "warn_tick": 0, "start_tick": 0, "end_tick": 239}]
    for i, s in enumerate(range(20, 230, 30)):
        nfz.append({"id": f"NFZ-F{i}", "x": 750, "y": 620, "radius": 110, "warn_tick": s, "start_tick": s,
                    "end_tick": s + 10})
    orders = make_orders(r, hubs, 175)
    maps.append(scenario("edge_06_nfz_hub_lock", "Locked Down", hubs, orders, budget=1050, nfz=nfz,
                         default_fleet=[{"drone_class": "RUNNER", "home_hub": "H2"}],
                         desc="Home hub sits inside a permanently active NFZ (no warning) + flickering NFZs."))

    # 07 Grid blackout: every hub dark most of the game with zero warning.
    r = R(7)
    hubs = [hub("H1", 200, 200, 2), hub("H2", 800, 200, 2), hub("H3", 500, 800, 2)]
    bos = []
    for h in hubs:
        bos.append({"id": f"BO-{h['id']}-a", "hub_id": h["id"], "warn_tick": 0, "start_tick": 0, "end_tick": 100})
        bos.append({"id": f"BO-{h['id']}-b", "hub_id": h["id"], "warn_tick": 110, "start_tick": 110, "end_tick": 239})
    orders = make_orders(r, hubs, 170)
    maps.append(scenario("edge_07_grid_blackout", "Dark Grid", hubs, orders, budget=1100, blackouts=bos,
                         biome="urban_night",
                         desc="All hubs dark ticks 0-100 and 110-239 with zero warning: 9 ticks of charging total."))

    # 08 Recon flood: many large zones, odd timings, hidden heavy CRITICALs, zero-order zone.
    r = R(8)
    hubs = [hub("H1", 150, 500, 3), hub("H2", 850, 500, 3), hub("H3", 500, 120, 2)]
    zones = [
        {"id": "R1", "x": 500, "y": 500, "radius": 200, "active_tick": 0, "expire_tick": 3},
        {"id": "R2", "x": 990, "y": 990, "radius": 60, "active_tick": 0, "expire_tick": 239},
        {"id": "R3", "x": 150, "y": 500, "radius": 150, "active_tick": 10, "expire_tick": 60},
        {"id": "R4", "x": 500, "y": 900, "radius": 220, "active_tick": 200, "expire_tick": 239},
        {"id": "R5", "x": 20, "y": 20, "radius": 40, "active_tick": 50, "expire_tick": 55},
        {"id": "R6", "x": 700, "y": 300, "radius": 120, "active_tick": 30, "expire_tick": 200},
        {"id": "R7", "x": 300, "y": 750, "radius": 90, "active_tick": 100, "expire_tick": 140},
        {"id": "R8", "x": 850, "y": 500, "radius": 100, "active_tick": 239, "expire_tick": 239},
    ]
    hid = []
    hid += hidden(r, zones[0], hubs, 15, "HA", rel_deadline=3, rel_expire=6)
    hid += hidden(r, zones[1], hubs, 10, "HB", weight=15.9, priority="CRITICAL")
    hid += hidden(r, zones[2], hubs, 12, "HC", hub=hubs[0])
    hid += hidden(r, zones[3], hubs, 15, "HD", rel_deadline=1, rel_expire=2)
    hid += hidden(r, zones[4], hubs, 6, "HE")
    hid += hidden(r, zones[5], hubs, 0, "HF")
    hid += hidden(r, zones[6], hubs, 12, "HG", perishable=True, decay_rate=0.08)
    hid += hidden(r, zones[7], hubs, 5, "HH")
    orders = make_orders(r, hubs, 145)
    maps.append(scenario("edge_08_recon_flood", "Recon Flood", hubs, orders, budget=1150, recon=zones,
                         hidden_orders=hid, biome="archipelago",
                         desc="8 recon zones: tick-0 3-tick window, corner zone, zero-order zone, last-tick zone, rel_deadline=1."))

    # 09 Order avalanche: 205 orders all inside ticks 0-8, short deadlines, max fleet.
    r = R(9)
    hubs = [hub(f"H{i}", x, y, 2) for i, (x, y) in enumerate([(150, 150), (850, 150), (150, 850), (850, 850), (500, 500)], 1)]
    orders = make_orders(r, hubs, 205, spawn_range=(0, 8), deadline_slack=(10, 40), expire_extra=(5, 200),
                         prio_weights=(0.2, 0.4, 0.4))
    maps.append(scenario("edge_09_order_avalanche", "Avalanche", hubs, orders, budget=1900,
                         desc="All 205 orders spawn in ticks 0-8; 14 drones; stresses CPU and auction size."))

    # 10 Boundary values: exact payload limits, drops at hub, 20u radius edge, deadline==spawn.
    r = R(10)
    hubs = [hub("H1", 300, 300, 2), hub("H2", 700, 700, 2), hub("H3", 300, 700, 2)]
    orders = []
    specials = [4.0, 7.5, 16.0, 4.0001, 7.5001, 0.0, 0.01, 15.9999]
    for i in range(180):
        h = hubs[i % 3]
        mode = i % 6
        if mode == 0:
            x, y = h["x"], h["y"]                          # drop exactly at hub
        elif mode == 1:
            x, y = h["x"] + 20.0, h["y"]                   # exactly delivery radius
        elif mode == 2:
            x, y = h["x"] + 25.0, h["y"]                   # exactly dock radius
        else:
            x, y = clamp(h["x"] + r.uniform(-400, 400)), clamp(h["y"] + r.uniform(-400, 400))
        spawn = r.randint(0, 230)
        dl = spawn if i % 7 == 0 else spawn + r.randint(5, 40)
        ex = dl if i % 11 == 0 else dl + r.randint(1, 30)
        orders.append({
            "id": f"B{i:04d}", "x": round(x, 3), "y": round(y, 3), "hub_id": h["id"], "origin_hub_id": h["id"],
            "weight": specials[i % len(specials)], "priority": PRIOS[i % 3], "spawn_tick": spawn,
            "deadline_tick": dl, "expire_tick": ex, "base_reward": round(r.uniform(50, 250), 1),
            "perishable": i % 4 == 0, "decay_rate": 1.0 if i % 8 == 0 else (0.02 if i % 4 == 0 else 0.0)})
    orders.sort(key=lambda o: (o["spawn_tick"], o["id"]))
    maps.append(scenario("edge_10_boundary_values", "Off By Epsilon", hubs, orders, budget=1000,
                         desc="Weights at 4.0/7.5/16.0(+eps), weight 0, drops at hub / exactly 20u / 25u, deadline==spawn, expire==deadline, decay 1.0."))

    # 11 Hub-and-spoke relay: cargo originates at a far hub, drops near another; perishables decay fast.
    r = R(11)
    hubs = [hub("H1", 60, 500, 3), hub("H2", 500, 500, 1), hub("H3", 940, 500, 2)]
    far = lambda g, h: (clamp((1000 - h["x"]) + g.uniform(-60, 60)), clamp(h["y"] + g.uniform(-350, 350)))  # noqa: E731
    orders = make_orders(r, [hubs[0], hubs[2]], 185, drop_fn=far, perishable_p=0.6, decay=(0.02, 0.05),
                         weight_fn=lambda g: round(g.uniform(5, 15.5), 1), deadline_slack=(45, 80))
    storms = [{"id": "S1", "x": 500, "y": 250, "vx": 0, "vy": 3.0, "radius": 90,
               "surges": [{"warn_tick": 90, "start_tick": 100, "end_tick": 170, "surge_radius": 170}]}]
    bos = [{"id": "BO-1", "hub_id": "H2", "warn_tick": 45, "start_tick": 60, "end_tick": 200}]
    maps.append(scenario("edge_11_long_haul_relay", "Long Haul", hubs, orders, budget=1150, storms=storms,
                         blackouts=bos, biome="mountain_frontier",
                         desc="Every order needs ~880u heavy haul (beyond loaded Heavy range); relay hub blacks out."))

    # 12 Storm swarm: 9 fast bouncing storms with overlapping surges, one surge smaller than base.
    r = R(12)
    hubs = [hub("H1", 200, 200, 2), hub("H2", 800, 300, 2), hub("H3", 400, 800, 2), hub("H4", 850, 850, 1)]
    storms = []
    for i in range(9):
        storms.append({"id": f"S{i + 1}", "x": r.uniform(0, 1000), "y": r.uniform(0, 1000),
                       "vx": r.uniform(-25, 25), "vy": r.uniform(-25, 25), "radius": r.uniform(40, 110),
                       "surges": [{"warn_tick": s - r.randint(0, 10), "start_tick": s, "end_tick": s + r.randint(10, 60),
                                   "surge_radius": r.uniform(20, 220)} for s in sorted(r.sample(range(10, 230), 3))]})
    orders = make_orders(r, hubs, 180)
    wind = [{"tick": t, "vx": r.uniform(-20, 20), "vy": r.uniform(-20, 20)} for t in range(0, 240, 20)]
    maps.append(scenario("edge_12_storm_swarm", "Storm Swarm", hubs, orders, budget=1100, storms=storms,
                         wind=wind, biome="coastal_gale",
                         desc="9 storms moving up to 25 u/t, overlapping surges (some shrink below base radius)."))

    # 13 Everything at once (closest to a nasty private map).
    r = R(13)
    hubs = [hub("H1", 100, 900, 1), hub("H2", 500, 520, 1), hub("H3", 900, 100, 1), hub("H4", 150, 150, 0)]
    storms = [{"id": "S1", "x": 500, "y": 520, "vx": 2, "vy": -1, "radius": 80,
               "surges": [{"warn_tick": 30, "start_tick": 40, "end_tick": 110, "surge_radius": 190}]},
              {"id": "S2", "x": 800, "y": 800, "vx": -4, "vy": -4, "radius": 70,
               "surges": [{"warn_tick": 120, "start_tick": 130, "end_tick": 220, "surge_radius": 160}]}]
    nfz = [{"id": "NFZ-1", "x": 300, "y": 700, "radius": 110, "warn_tick": 15, "start_tick": 30, "end_tick": 200},
           {"id": "NFZ-2", "x": 700, "y": 300, "radius": 110, "warn_tick": 50, "start_tick": 65, "end_tick": 239}]
    bos = [{"id": f"BO-{h}", "hub_id": h, "warn_tick": s - 15, "start_tick": s, "end_tick": s + 45}
           for h, s in (("H1", 20), ("H2", 70), ("H3", 120), ("H1", 170), ("H2", 195))]
    zones = [{"id": "R1", "x": 850, "y": 850, "radius": 180, "active_tick": 0, "expire_tick": 120},
             {"id": "R2", "x": 150, "y": 500, "radius": 160, "active_tick": 90, "expire_tick": 200}]
    hid = hidden(r, zones[0], hubs[:3], 12, "HX") + hidden(r, zones[1], hubs[:3], 12, "HY")
    orders = make_orders(r, hubs[:3], 181, weight_fn=lambda g: round(g.choice([g.uniform(3, 7.5), g.uniform(7.5, 15.8)]), 1),
                         perishable_p=0.45)
    maps.append(scenario("edge_13_kitchen_sink", "Kitchen Sink", hubs, orders, budget=720, storms=storms, nfz=nfz,
                         blackouts=bos, recon=zones, hidden_orders=hid, biome="mountain_frontier",
                         desc="Tight budget, 1-pad hubs + a 0-pad hub, rotating blackouts, storms, NFZs, big recon zones, heavy cargo."))

    # 14 Zero-pad home hubs: only one hub can charge and it is far away.
    r = R(14)
    hubs = [hub("H1", 100, 100, 0), hub("H2", 900, 100, 0), hub("H3", 500, 950, 1)]
    orders = make_orders(r, hubs, 160)
    maps.append(scenario("edge_14_zero_pad_hubs", "Dry Docks", hubs, orders, budget=1100,
                         desc="Two of three hubs have 0 charge pads; the only pad is ~900u from them."))

    # 15 Budget exactly one Scout; heavy-only orders -> nothing deliverable by the only affordable drone.
    r = R(15)
    hubs = [hub("H1", 500, 500, 2), hub("H2", 200, 800, 2)]
    orders = make_orders(r, hubs, 150, weight_fn=lambda g: round(g.uniform(4.1, 7.4), 1))
    maps.append(scenario("edge_15_one_scout_budget", "Lone Scout", hubs, orders, budget=109,
                         desc="Budget 109 buys exactly one Scout, but every order weighs 4.1-7.4kg (Runner+)."))

    # 16-18 CPU bombs: the route planner cost scales with storms x NFZs x drones x orders.
    for k, (n_storms, n_nfz, n_orders) in enumerate(((16, 4, 205), (24, 6, 205), (12, 10, 205)), 16):
        r = R(k)
        hubs = [hub(f"H{i}", x, y, 2) for i, (x, y) in enumerate(
            [(120, 120), (880, 120), (120, 880), (880, 880), (500, 500)], 1)]
        storms = []
        for i in range(n_storms):
            storms.append({"id": f"S{i + 1}", "x": r.uniform(0, 1000), "y": r.uniform(0, 1000),
                           "vx": r.uniform(-20, 20), "vy": r.uniform(-20, 20), "radius": r.uniform(35, 90),
                           "surges": [{"warn_tick": s - 10, "start_tick": s, "end_tick": s + r.randint(15, 50),
                                       "surge_radius": r.uniform(90, 180)} for s in sorted(r.sample(range(10, 230), 4))]})
        nfz = []
        for i in range(n_nfz):
            s = r.randint(0, 150)
            nfz.append({"id": f"NFZ-{i + 1}", "x": r.uniform(150, 850), "y": r.uniform(150, 850),
                        "radius": r.uniform(50, 110), "warn_tick": max(0, s - 15), "start_tick": s,
                        "end_tick": s + r.randint(40, 89)})
        wind = [{"tick": t, "vx": r.uniform(-25, 25), "vy": r.uniform(-25, 25)} for t in range(0, 240, 10)]
        orders = make_orders(r, hubs, n_orders, spawn_range=(0, 200), prio_weights=(0.3, 0.4, 0.3))
        maps.append(scenario(f"edge_{k}_cpu_bomb_{n_storms}s_{n_nfz}n", f"CPU Bomb {n_storms}/{n_nfz}", hubs,
                             orders, budget=1900, storms=storms, nfz=nfz, wind=wind, biome="coastal_gale",
                             desc=f"{n_storms} fast storms + {n_nfz} NFZs + 14 drones + {n_orders} orders: CPU budget probe."))

    # 19 Crash amplifier: edge_05 layout but max fleet so more drones start inside the storm.
    r = R(19)
    hubs = [hub("H1", 300, 300, 3), hub("H2", 340, 340, 3), hub("H3", 260, 340, 3)]
    storms = [{"id": "S1", "x": 300, "y": 320, "vx": 0, "vy": 0, "radius": 200,
               "surges": [{"warn_tick": 0, "start_tick": 0, "end_tick": 239, "surge_radius": 460}]}]
    orders = make_orders(r, hubs, 180, drop_fn=lambda g, h: (clamp(h["x"] + g.uniform(250, 650)),
                                                             clamp(h["y"] + g.uniform(250, 650))))
    maps.append(scenario("edge_19_storm_prison", "Storm Prison", hubs, orders, budget=1900, storms=storms,
                         wind=[{"tick": t, "vx": (-1) ** (t // 20) * 30.0, "vy": 0} for t in range(0, 240, 20)],
                         desc="All hubs inside a 460u storm all game; every drop is outside it; wind flips every 20 ticks."))
    return maps


# --------------------------------------------------------------------------- out-of-spec probes
def build_x(rng_seed=11):
    maps = []
    R = lambda k: random.Random(rng_seed * 1000 + k)  # noqa: E731
    base_hubs = lambda: [hub("H1", 250, 250, 2), hub("H2", 750, 750, 2), hub("H3", 250, 750, 2)]  # noqa: E731

    r = R(1)
    hubs = base_hubs()
    orders = make_orders(r, hubs, 150)
    for i, o in enumerate(orders):
        o["priority"] = ["EMERGENCY", "urgent", "Critical", "LOW", "STANDARD"][i % 5]
    maps.append(scenario("x_01_unknown_priorities", "Unknown Priorities", hubs, orders,
                         desc="Priority strings outside the documented set / wrong case."))

    r = R(2)
    hubs = base_hubs()
    maps.append(scenario("x_02_no_orders", "Ghost Town", hubs, [], desc="Zero orders, zero hidden orders."))

    r = R(3)
    hubs = base_hubs()
    orders = make_orders(r, hubs, 150, weight_fn=lambda g: round(g.uniform(16.1, 40), 1))
    maps.append(scenario("x_03_all_overweight", "Too Heavy", hubs, orders,
                         desc="Every order exceeds Heavy payload (16kg)."))

    r = R(4)
    hubs = base_hubs()
    orders = make_orders(r, hubs, 300, spawn_range=(0, 580))
    maps.append(scenario("x_04_long_game", "Long Game", hubs, orders, max_ticks=600,
                         wind=[{"tick": t, "vx": 5.0, "vy": -5.0} for t in range(0, 600, 50)],
                         desc="max_ticks=600 (bot reads max_ticks from config)."))

    r = R(5)
    hubs = base_hubs()
    orders = make_orders(r, hubs, 60, spawn_range=(0, 25), deadline_slack=(5, 20))
    maps.append(scenario("x_05_short_game", "Sprint", hubs, orders, max_ticks=30, desc="max_ticks=30."))

    r = R(6)
    hubs = [hub(f"HUB-{i}", r.uniform(0, 1000), r.uniform(0, 1000), r.randint(0, 3)) for i in range(25)]
    orders = make_orders(r, hubs, 2000, spawn_range=(0, 230))
    maps.append(scenario("x_06_megamap_2000_orders", "Megamap", hubs, orders, budget=2500,
                         desc="25 hubs, 2000 orders: CPU/timeout probe (30s total, 2s/tick)."))

    r = R(7)
    hubs = [hub("0", 300, 300, 2), hub("H 1", 300, 300, 2), hub("h\u00e9b-\u2603", 700, 700, 1), hub("1", 700, 300, 2)]
    orders = make_orders(r, hubs, 150)
    maps.append(scenario("x_07_weird_hub_ids", "Weird IDs", hubs, orders,
                         default_fleet=[{"drone_class": "SCOUT", "home_hub": "0"}],
                         desc="Hub ids '0', 'H 1', unicode; two hubs at identical coordinates."))

    r = R(8)
    hubs = base_hubs()
    orders = make_orders(r, hubs, 150)
    maps.append(scenario("x_08_budget_below_scout", "Broke", hubs, orders, budget=50, max_fleet=1,
                         desc="Budget 50 (< cheapest drone), max_fleet_size 1 -> must fall back to default fleet."))

    r = R(9)
    hubs = base_hubs()
    zones = [{"id": "R1", "x": 500, "y": 500, "radius": 100, "active_tick": 100, "expire_tick": 50},
             {"id": "R2", "x": 500, "y": 500, "radius": 0, "active_tick": 0, "expire_tick": 239}]
    hid = hidden(r, zones[0], hubs, 5, "HA") + hidden(r, {"id": "NOPE", "x": 100, "y": 100, "radius": 50}, hubs, 5, "HN")
    orders = make_orders(r, hubs, 150)
    bos = [{"id": "BO-X", "hub_id": "H_MISSING", "warn_tick": 0, "start_tick": 10, "end_tick": 100}]
    nfz = [{"id": "NFZ-0", "x": 250, "y": 250, "radius": 0.0, "warn_tick": 0, "start_tick": 0, "end_tick": 239}]
    storms = [{"id": "S0", "x": 750, "y": 750, "vx": 0, "vy": 0, "radius": 0.0, "surges": []}]
    maps.append(scenario("x_09_dangling_refs", "Dangling Refs", hubs, orders, recon=zones, hidden_orders=hid,
                         blackouts=bos, nfz=nfz, storms=storms,
                         desc="Zone expire<active, radius-0 zone/NFZ/storm, blackout on unknown hub, hidden orders for unknown zone."))

    r = R(10)
    hubs = base_hubs()
    orders = make_orders(r, hubs, 150)
    wind = [{"tick": t, "vx": 60.0 * ((-1) ** t), "vy": 0.0} for t in range(100, 240)]
    maps.append(scenario("x_10_wind_every_tick", "Jitter Wind", hubs, orders, wind=wind,
                         desc="Wind schedule starts at tick 100, then flips 60 u/t every tick."))

    r = R(11)
    hubs = base_hubs()
    storms = [{"id": "S1", "x": 500, "y": 500, "vx": 0, "vy": 0, "radius": 1500, "surges": []}]
    orders = make_orders(r, hubs, 150)
    maps.append(scenario("x_11_storm_covers_map", "Whole-Map Storm", hubs, orders, storms=storms,
                         desc="Single storm radius 1500 covers the entire map all game."))

    r = R(12)
    hubs = base_hubs()
    orders = make_orders(r, hubs, 150)
    for o in orders[::3]:
        o["deadline_tick"] = o["spawn_tick"] - 5
        o["expire_tick"] = o["spawn_tick"]
    maps.append(scenario("x_12_past_deadlines", "Born Late", hubs, orders,
                         desc="A third of orders have deadline before spawn and expire on spawn tick."))
    return maps


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    all_maps = build_edge() + build_x()
    for m in all_maps:
        (OUT / f"{m['id']}.json").write_text(json.dumps(m, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {len(all_maps)} scenarios to {OUT}")


if __name__ == "__main__":
    main()
