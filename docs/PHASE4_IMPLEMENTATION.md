# Phase 4 — High-value operations and fleet coordination

## Scope

Phase 4 adds explicit reconnaissance, transit-aware perishables/deadlines, safe multi-order batching, hub relay transfers and per-tick reassessment. It stays inside bot.py; engine and scenario files are not modified.

## Reconnaissance

- The initial recon-zone definitions are retained at controller initialization so future zones can be prepared before activation.
- Each candidate uses the drone's sensor_radius; the zone's visual radius is never used as the scan distance.
- A Scout receives the strongest preference. Runner/Heavy are fallback scanners only when their route, active window, battery reserve and powered return are feasible.
- Future zones are approached close to the sensor boundary and held until the activation window; active zones are scanned by moving through or idling inside the actual sensor radius.
- Once the zone disappears from the live observation after a scan, the reservation is released. Newly revealed orders flow through the regular auction on the next tick.

## Freshness and deadline valuation

- The freshness helper uses first_loaded_tick when present; a relayed order therefore does not receive a fresh timer.
- For a never-loaded available order, the projected load tick is used.
- Projected order value combines priority, projected freshness, deadline outcome and the existing early-delivery incentive.
- Cargo delivery order prioritizes Critical/Urgent work, deadline slack and perishable decay while preserving an explicit batch sequence.

## Multi-order batching

- The controller considers two orders from the same pickup hub.
- The drone must already be docked at that hub, have sufficient combined payload capacity, and have both individual missions feasible.
- Both delivery orders are evaluated. Each leg uses the remaining payload weight; each delivery must be before expiry.
- The complete batch must return to a powered hub with the mandatory battery reserve.
- Batching is accepted only when the combined route is at least 8% faster than two independent sorties and its reward/energy score rate is better than the best single-order mission.
- A stored delivery sequence is followed after LOAD; it is pruned as deliveries complete.

## Relay transfers

- Relay is considered only for a drone carrying one order and an empty receiver already docked at a candidate hub.
- The sender must reach the hub with reserve and the hub must be powered on arrival.
- The receiver must be able to deliver the order before expiry and return to a powered hub with reserve.
- The projected relay delivery must improve delivery time/value or make an otherwise infeasible direct delivery reachable.
- The engine processes drones in fleet order. If sender precedes receiver, UNLOAD then LOAD may happen in one tick. Otherwise the controller records a pending receiver and performs LOAD on the next tick.
- Pending handoffs are revalidated before loading; invalid or stale handoffs are released.

## Reassessment and runtime bounds

- Single and batch reservations are checked against current order status, payload, deadline and route feasibility every tick.
- Recon reservations are released after scan, expiry or loss of feasibility.
- Relay approaches and pending loads are revalidated against live drone/hub/order state.
- Batching examines a bounded deterministic shortlist (up to four pairs per drone). Relay checks only the nearest two candidate hubs and the two fastest eligible docked receivers per hub.
- Every drone receives at most one action per tick; all MOVE actions continue through the Phase 3 safety route planner.

## One consolidated acceptance

Run the single command: py scripts/phase4_benchmark.py

Following the supplemental Phase 3 audit integration, this command runs the full Phase 1–4 suite (including the all-tick simulation, dense fixture, wind variants and benchmark evidence tests), then one consolidated four-public-map Phase 3 regression benchmark with Phase 2 score guard and a weakest-map 240-frame replay. It additionally requires at least one recon scan on each public map that has a recon zone.

The Phase 4 acceptance is not considered complete until the consolidated command passes.


## Final acceptance result

**PASSED** on main commit 8616ec83d6710cfcc6db60e7f457f900507df927.

- Focused Phase 2/3/4 tests: 50 passed, 0 failures, 0 errors.
- Four-map benchmark: passed.
- Aggregate score: 534.744 (Phase 2 reference: 503.1355; improvement: +31.6085).
- Public map scores:
  - Valley Ops: 561.06
  - Gale Corridor: 547.79
  - Cold Chain Surge: 559.45
  - Frontier Relay: 511.14
- Recon: 1/1 scanned on Gale Corridor, Cold Chain Surge and Frontier Relay; Valley Ops has no recon zone (0/0).
- All four maps: zero crashes, zero NFZ violations and zero invalid actions.
- Determinism, runtime, AST security, sandbox loading and Phase 2 score-regression guard: passed.
- Weakest-map replay: valid, 240 frames.

GitHub Actions evidence: https://github.com/Rafi12234/decode-the-storm/actions/runs/52320866281

The original acceptance run excluded the duplicate full-map unit test. The integrated acceptance command now runs the full discovered regression suite, including the batch-aware public-map test.

The supplemental audit integration passed 169 tests and the four-map benchmark locally, with aggregate 537.07975. See the [Phase 3 supplemental audit follow-up](PHASE3_IMPLEMENTATION.md#supplemental-audit-and-phase-4-integration).
