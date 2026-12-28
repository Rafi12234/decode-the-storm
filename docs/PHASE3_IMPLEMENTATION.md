# Phase 3 — Safe Routing, Battery and Charging

**Status: IMPLEMENTED AND VALIDATED (2026-12-28).** Phase 3 includes the Phase 2 docked-position and blackout-recovery fixes from teammate PR #2. The integrated Phase 1/2/3 test suite and four-map Phase 3 benchmark both pass. The engine, scenarios, public scoring rules and single-file submission contract remain unchanged.

## Scope

Phase 3 implements only the routing, mission-energy and charging requirements in the implementation plan.

- Route around active and warned NFZs using deterministic intermediate waypoints.
- Prefer storm-avoiding paths when the detour is cheaper than the modeled storm exposure.
- Estimate travel time using current wind and the exposed wind forecast.
- Predict storm movement conservatively using storm velocity and wind coupling.
- Reject new missions unless pickup, loaded delivery, return to a viable hub and reserve all fit the current battery.
- Select return/charging hubs using route energy, arrival-time power availability, blackout windows and charging-pad pressure.
- Coordinate docked charging requests so no hub receives more CHARGE requests than its available pads.
- When a drone is already inside its pickup hub's docking radius, estimate the loaded leg from the drone's actual coordinates because LOAD does not move it to the hub centre.
- When a docked hub is in outage, move only if a powered alternate hub is reachable with the mandatory battery reserve; otherwise remain docked and wait for power.

Phase 4 remains responsible for explicit reconnaissance dispatch, multi-order batching and relay transfers.

## Routing design

bot.py uses a deterministic visibility graph for each leg:

1. Test the direct leg first.
2. Build conservative hazard envelopes for relevant NFZs and moving/surging storms.
3. Generate candidate waypoints around nearby hazard boundaries, keeping intermediate points inside the map.
4. Search the small graph with deterministic Dijkstra ordering.
5. Reject graph edges that intersect an NFZ during the edge's estimated travel interval. A drone already inside an active NFZ may take an outward escape edge; the planner does not deliberately route into one.
6. Add a cost to storm-intersecting edges so a safe detour is preferred when practical.
7. Recompute from the live drone position each tick and command only the next waypoint.

The route planner uses only observations available to the participant controller. It does not read private scenario files or hardcode public map IDs.

## Energy and time model

For every route segment, the planner estimates:

- Movement ticks using drone speed, the direction and magnitude of forecast wind, storm slowdown when starting inside a storm, and NFZ slowdown for an unavoidable escape.
- Actual movement distance with an additional wind-drift allowance.
- Base, distance and payload battery drain.
- The engine's storm battery multiplier when the segment intersects a conservative storm envelope.
- Extra NFZ drain for an unavoidable escape from a zone already containing the drone.

The route estimate is then given an additional safety margin. A new task is accepted only if the predicted pickup + loaded delivery + return-to-hub energy plus a reserve fits the drone's current battery. The return-hub search considers all reachable hubs and selects a hub that actually fits the mission reserve; it does not choose a blocked or battery-infeasible fallback.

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

## Verified results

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
- If all routes to every hub are blocked or exceed the remaining battery, the controller avoids inventing an unsafe fallback. That situation must be visible in replay inspection and addressed through safer mission admission or fleet placement.

The integrated Phase 3 acceptance checkpoint has passed. Phase 4 is now unblocked.
