# Phase 3 — Safe Routing, Battery and Charging

**Status: IMPLEMENTED AND VALIDATED (2026-12-28).** Phase 3 includes the Phase 2 docked-position and blackout-recovery fixes from teammate PR #2. The integrated Phase 1/2/3 test suite and four-map Phase 3 benchmark both pass. The engine, scenarios, public scoring rules and single-file submission contract remain unchanged.

## Scope

Phase 3 covers routing, mission energy and charging. The audit follow-up also handles constrained fleet drafts and idle Scout recon.

- Route around active and warned NFZs using deterministic intermediate waypoints.
- Prefer storm-avoiding paths when the detour is cheaper than the modeled storm exposure.
- Estimate travel time using current wind and the exposed wind forecast.
- Predict storm movement conservatively using storm velocity and wind coupling.
- Reject new missions unless pickup, loaded delivery, return to a viable hub and reserve all fit the current battery.
- Select return/charging hubs using route energy, arrival-time power availability, blackout windows and charging-pad pressure.
- Coordinate docked charging requests so no hub receives more CHARGE requests than its available pads.
- When a drone is already inside its pickup hub's docking radius, estimate the loaded leg from the drone's actual coordinates because LOAD does not move it to the hub centre.
- When a docked hub is in outage, move only if a powered alternate hub is reachable with the mandatory battery reserve; otherwise remain docked and wait for power.

When core roles exceed the budget or fleet cap, the draft prioritizes a Heavy if affordable, then a Runner or Scout. The planner spends spare budget beyond the usual role targets when more slots are available. A hub with zero charging pads can serve as a landing refuge. The planner excludes it from charging and mission return options.

PR #4 used spare Scouts for nearby active-zone scans. The integrated controller retains the Phase 4 recon-window scheduler, sensor-aware dispatch, batching and relay planners.

## Routing design

bot.py uses a deterministic visibility graph for each leg:

1. Test the direct leg first.
2. Build conservative hazard envelopes for relevant NFZs and moving/surging storms.
3. Generate candidate waypoints around nearby hazard boundaries, keeping intermediate points inside the map.
4. Use deterministic A* with straight-line distance to the goal. A clear direct edge bypasses graph construction. Skip edges that cannot improve an existing route.
5. Reject graph edges that intersect an NFZ during the edge's estimated travel interval. A drone already inside an active NFZ may take an outward escape edge; the planner does not deliberately route into one.
6. Add a cost to storm-intersecting edges so a safe detour is preferred when practical.
7. Keep the first waypoint even when it is close. Check the next actual segment using movement speed, weather slowdown, drift and map bounds through the inclusive NFZ closing tick. If drift cancels a short step, compensate the aim. If a segment would enter a zone, try a safe alternative or wait outside.

The auction evaluates up to 36 bids per drone, falling to 12 at three visible hazards and six at five. This bounds expensive path searches while keeping selection deterministic. Route, forecast and departure-speed caches expire at the next observation.

The route planner uses only observations available to the participant controller. It does not read private scenario files or hardcode public map IDs.

## Energy and time model

For every route segment, the planner estimates:

- Movement ticks using drone speed, the direction and magnitude of forecast wind, storm slowdown when starting inside a storm, and NFZ slowdown for an unavoidable escape.
- Actual movement distance with an additional wind-drift allowance.
- Base, distance and payload battery drain.
- The engine's storm battery multiplier when the segment intersects a conservative storm envelope.
- Extra NFZ drain for an unavoidable escape from a zone already containing the drone.

The route estimate is then given an additional safety margin. A new task is accepted only if the predicted pickup + loaded delivery + return-to-hub energy plus a reserve fits the drone's current battery. Loaded drones recheck the delivery and return legs every tick. A diversion continues to a dock to avoid alternating between delivery and recovery. The drone can recharge with cargo or unload when even a full battery cannot complete the job.

A docked drone seeking power needs a powered destination and a safe reserve. An airborne drone can return near the end of the round even when its padded ETA extends beyond the last tick. If no fully padded route fits, it can use the travel energy estimate before contingency margins. When every estimate exceeds the remaining charge, the least-energy routable diversion is a last resort.

This is intentionally conservative. The participant API exposes forecasts and hazard state, not a guarantee of future conditions. The controller replans every tick as new observations arrive.

## Charging and hub choice

A hub is scored using:

- Route energy and arrival time.
- Whether it will have power when the drone arrives, including warning/outage end times.
- Current occupied charging pads and arrivals already planned by this controller.
- Waiting-order load as a small secondary preference.

At a dock, the controller sorts eligible drones by battery ratio and drone ID, matching the engine's pad-allocation order, and issues no more than the hub's available number of CHARGE actions. Other docked drones use IDLE while waiting for a slot.

## Validation

The Phase 3 workflow runs:

1. The integrated Phase 2/Phase 3 unit suite, including docked pickup-position and outage-recovery regressions.
2. Focused Phase 3 tests for direct routes, active/warned NFZs, storm detours, wind forecasts, deterministic paths, escape behavior, hub power selection, reserve gating and charging-pad coordination.
3. The official run.py --check --all suite on all four public maps.
4. A comparison against benchmarks/phase2-results.json.
5. A full-frame replay validation for the weakest Phase 3 map.

The acceptance gates are zero crashes, zero NFZ violations, zero invalid actions, passing security/sandbox/timing/determinism checks, a valid 240-tick replay, and no more than a 10-point aggregate / 15-point per-map regression from Phase 2.

## Original PR #4 audit rerun

On 28 December 2026, local verification of controller commit `87833ec` passed all 154 tests, including 40 full-length wind variants. The four public maps also passed the official repeated-run checks with zero crashes, NFZ violations or invalid actions. The following table records that historical controller; the saved benchmark now tracks the integrated revision.

| Public map | Audited `76cedb3` | After fixes | Recon | Decision CPU (ms) |
|---|---:|---:|---:|---:|
| Valley Ops | 561.06 | 558.15 | 0/0 | 743.50 |
| Gale Corridor | 530.23 | 562.45 | 1/1 | 1113.79 |
| Cold Chain Surge | 588.45 | 568.02 | 1/1 | 490.20 |
| Frontier Relay | 491.91 | 478.62 | 1/1 | 1004.33 |

The public aggregate was **522.8530**, down 4.7588 from the scores in the audit and up 19.7175 from the frozen Phase 2 reference. Frontier Relay was the weakest map. Its newly exported replay contained 240 ordered frames and matched its score of 478.62. Duplicate or missing reference rows, stale exports, truncated replays and mismatched scores now fail validation.

The original dense scenario was unavailable. The seeded fixture in `tests/test_phase3_dense.py` uses 12 drones, 205 orders, three moving storms and three NFZs. On this machine, decision CPU fell from 76.26 to 8.20 seconds with 77 deliveries in both runs. The revised controller used 82.23 ms on its slowest tick and had zero safety incidents. The same fixture with a 14-slot cap drafted 13 drones within budget and used 9.03 seconds of decision CPU. Hardware and map layout affect timing. No private competition maps were available.

Run both checks from the repository root.

```bash
python3 -m unittest discover -s tests -v
python3 scripts/phase3_benchmark.py
```

## Original integration results before the audit

The integrated GitHub Actions Phase 3 regression passed all stages:

- **64 combined Phase 1, Phase 2 and Phase 3 unit tests passed**, including all 16 focused Phase 3 tests.
- AST security and sandbox loading passed.
- All four public maps passed repeated-run determinism and timing checks.
- Zero crashes, zero NFZ violations and zero invalid actions on every map.
- The weakest-map replay contains all 240 frames and passed structural validation.
- Maximum scenario decision CPU was 15.02 seconds, below the runner's 30-second limit.

| Public map | Phase 2 score | Integrated Phase 3 score | Change |
|---|---:|---:|---:|
| Valley Ops | 510.34 | 561.06 | +50.72 |
| Gale Corridor | 537.11 | 532.30 | -4.81 |
| Cold Chain Surge | 558.41 | 569.91 | +11.50 |
| Frontier Relay | 467.60 | 490.03 | +22.43 |

The integrated aggregate improved from 503.1355 to 523.8365 (+20.7010). All four maps had zero crashes, zero NFZ violations and zero invalid actions. The weakest-map replay was generated and validated with all 240 frames in order, and its final score matched the benchmark result. Storm proximity can still occur when a destination is within a storm or a moving storm later passes over a docked hub; route detours are preferred when feasible, but storms are not hard no-entry zones in the simulation.

Integrated workflow evidence:
- https://github.com/Rafi12234/decode-the-storm/actions/runs/52308031801
- https://github.com/Rafi12234/decode-the-storm/actions/runs/52308024055

## Known approximation and follow-up

- Storm movement is represented by a conservative swept envelope over the exposed forecast horizon; it is not a guarantee against unknown future wind changes.
- Wind and battery costs are estimated from the available observation and physics constants. The planner adds margins and replans every tick rather than assuming the estimate is exact.
- An airborne diversion cannot guarantee survival if the remaining charge is physically insufficient. If every route is blocked, the controller waits and replans.

## Supplemental audit and Phase 4 integration

The supplemental report reproduced four controller bugs on the PR #4 snapshot. Five focused regression methods cover the new cases.

- NFZ edges distinguish the true restricted radius from the planning buffer. An enclosed drone may only exit along an outward chord; the immediate wind-displaced action checks the same radial condition.
- Storm drain is estimated from the travelled length inside conservative storm envelopes, allowing for slow storm travel and an extra boundary tick. Overlapping exposure is capped at the full storm multiplier.
- Corridor pruning transitively includes offset NFZs whose padded circles can obstruct an included waypoint ring.
- Storm predictions cache the complete 40-tick trajectory with forecast wind applied at the next environment tick, using the engine's reflection rule for intrinsic velocity.
- Phase 4 recon, batching, freshness and relay coordination stay intact. Cargo recovery accounts for remaining payload after the next delivery, and zero-pad depots cannot serve as powered return hubs.
- Automatic validation now uses the consolidated Phase 4 workflow on pushes and pull requests, including test-only changes. The Phase 3 workflow remains available manually. Both artifact directories are ignored.

The integrated controller uses the same unchanged engine and public maps. The seeded dense fixture used 13.72 seconds of decision CPU and 181.66 ms peak tick wall time on the local machine, with 73 deliveries and no crashes, NFZ violations or invalid actions. The original audit fixture and private judging maps were unavailable.

All 169 discovered tests passed, including all 40 wind variants and the ten Phase 4 feature tests. The current [benchmark evidence](../benchmarks/phase3-results.json) records this integrated controller. The original Phase 2 reference remains frozen.

| Map | Phase 4 before integration | Integrated score | Decision CPU (ms) |
|---|---:|---:|---:|
| Valley Ops | 561.06 | 566.29 | 553.46 |
| Gale Corridor | 547.79 | 577.18 | 1237.73 |
| Cold Chain Surge | 559.45 | 556.58 | 648.76 |
| Frontier Relay | 511.14 | 504.36 | 1309.39 |

Aggregate: **537.07975** (+2.33575 versus the original Phase 4 acceptance and +33.94425 versus Phase 2). Recon coverage passed, all four maps had zero safety incidents, and the weakest-map replay matched the score and contained 240 frames.
