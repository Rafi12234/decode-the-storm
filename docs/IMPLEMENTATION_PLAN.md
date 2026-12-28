# Decode the Storm — 5-Phase Implementation Plan

**Target:** Build and validate one adaptive Python controller in 5 hours (300 minutes).  
**Submission:** One `.py` file defining `SkyFleetController`, plus a 3–5 minute explanatory video.

## Ground rules

- Implement the solution in **one controller file** (start with `bot.py`; keep helper functions/classes in that file).
- Do **not** modify `skyfleet/` or `scenarios/`; judging uses the organizers' engine and maps.
- Follow `docs/API_REFERENCE.md` exactly: `select_fleet(config)` is optional and stateless; `__init__(config)` receives the finalized fleet; `decide(state)` returns a **plain list** of valid action dictionaries, at most one action per drone per tick.
- Use only permitted imports/builtins. Keep the controller deterministic.
- Design for unseen maps. Do not hardcode the four public scenario IDs or their layouts.

## Phase 1 — Baseline, API and constraints (0:00–0:35 | 35 min)

**Status: COMPLETE**

**Measured result:** Public aggregate **151.51** (average 173.49, minimum 100.22). The original starter bot remains unchanged.

**Completed tasks**
- [x] Ran the untouched starter on all four public maps and preserved the measured scores.
- [x] Passed AST security, sandbox loading, fleet validation, timing and deterministic repeated-run checks on all four maps.
- [x] Reviewed API fields, all six action formats, scoring components, sandbox restrictions and Viewer v2 event inspection.
- [x] Recorded per-map scores, delivery/SLA/efficiency/safety, deliveries, crashes, NFZ violations, invalid actions, recon scans, fleet mix and runtime.
- [x] Generated and inspected the 240-frame Cold Chain replay.
- [x] Committed the permanent measured baseline to `benchmarks/phase1-baseline.json`.

**Single consolidated command**
```bash
py scripts/phase1_benchmark.py
```

**Evidence**
- [Phase 1 measured report](PHASE1_BASELINE.md)
- [Permanent baseline JSON](../benchmarks/phase1-baseline.json)
- [Successful GitHub Actions run #6](https://github.com/Rafi12234/decode-the-storm/actions/runs/52296664727)

No engine or scenario files were changed. Phase 1 is frozen; its benchmark script verifies the original starter bot hash so a later controller cannot accidentally overwrite the baseline.

## Phase 2 — Adaptive fleet and core task assignment (0:35–1:35 | 60 min)

**Status: COMPLETE — FOLLOW-UP BUG FIXES MERGED**

**Frozen Phase 2 reference:** Public aggregate **503.14**, up from the Phase 1 baseline of **151.51** (+351.63 points). This remains the unchanged Phase 2 reference used for Phase 3 regression comparisons.

**Follow-up verification from teammate PR #2:** The dispatch/blackout fixes recorded a 506.66 aggregate across the four public maps, with zero crashes, zero NFZ violations and zero invalid actions. The updated controller and regression tests are now included in the Phase 3 integration branch.

**Implemented**
- [x] Configuration-aware fleet drafting using budget, fleet-size limit, drone specifications, biome, recon requirements, hub pads and hub geometry.
- [x] Different Scout / Runner / Heavy compositions and hub placements without hardcoded public scenario IDs or map coordinates.
- [x] Fleet-wide deterministic task auction: evaluate drone/order pairs and select one-to-one assignments globally rather than letting the first drone claim the first attractive order.
- [x] Task valuation using priority-weighted reward, deadline feasibility/slack, perishable freshness, travel time, payload fit and energy cost.
- [x] Persistent assignments with reassignment only when the order becomes unavailable, expires or is no longer feasible.
- [x] Hard payload, expiry, round-trip energy, return-hub and battery-reserve checks before a new mission is assigned.
- [x] Cargo-first delivery and powered-hub return/recharge behavior.
- [x] Corrected loaded-leg planning when a drone is already inside a hub's docking radius; LOAD leaves it at its actual position.
- [x] Prevented docked drones from departing an outage hub unless a powered alternate is reachable with battery reserve.
- [x] Added regression coverage for both docked-position planning and blackout recovery.
- [x] Consolidated regression, Phase 1 comparison, weakest-map replay and evidence artifact.

**Measured public-map results**

| Map | Phase 1 | Phase 2 | Delivered | Crashes |
|---|---:|---:|---:|---:|
| Valley Ops | 200.95 | 510.34 | 74/145 | 0 |
| Gale Corridor | 176.90 | 537.11 | 92/155 | 0 |
| Cold Chain Surge | 215.88 | 558.41 | 95/160 | 0 |
| Frontier Relay | 100.22 | 467.60 | 53/145 | 0 |

**Evidence**
- [Phase 2 implementation and measured report](PHASE2_IMPLEMENTATION.md)
- [Permanent Phase 2 results JSON](../benchmarks/phase2-results.json)
- [Successful GitHub Actions run #2](https://github.com/Rafi12234/decode-the-storm/actions/runs/52299485287)
- [Phase 2 test artifact and weakest-map replay](https://github.com/Rafi12234/decode-the-storm/actions/runs/52299485287/artifacts/18051767903)

**Known gaps intentionally reserved for later phases**
- Cold Chain recon is 0/1; explicit sensor-aware recon dispatch is Phase 4.
- Full waypoint routing for wind, storms and NFZs is Phase 3.
- Multi-order batching and relay transfers are Phase 4.

The original Phase 1 baseline remains frozen and unchanged. Phase 3 can now begin.

## Phase 3 — Safe routing, battery and charging (1:35–2:35 | 60 min)

**Status: COMPLETE — INTEGRATED REGRESSION PASSED**

**Implementation branch:** `phase3/safe-routing-energy`

**Implementation**
- [x] Deterministic waypoint visibility graph for active/warned NFZs.
- [x] Conservative storm envelopes and storm-aware detours.
- [x] Wind-forecast-aware ETA and energy estimates, including drift, payload, storm drain and reserve.
- [x] Mission admission requires feasible pickup, loaded delivery, return-to-hub and battery reserve.
- [x] Return-hub selection accounts for arrival-time power, blackouts and charging-pad pressure.
- [x] Charging requests are coordinated against available hub pads.
- [x] Integrated teammate PR #2 fixes: actual post-LOAD position and reserve-safe outage recovery.
- [x] 16 focused Phase 3 routing/integration tests passed.
- [x] 64 combined Phase 1, Phase 2 and Phase 3 unit tests passed.
- [x] Four-map benchmark, determinism/timing checks and 240-frame weakest-map replay passed.

**Integrated validation evidence**
- GitHub Actions push run: [Phase 3 integrated regression](https://github.com/Rafi12234/decode-the-storm/actions/runs/52308031801)
- GitHub Actions PR run: [Phase 3 integrated regression](https://github.com/Rafi12234/decode-the-storm/actions/runs/52308024055)
- Frozen Phase 2 aggregate: **503.1355**
- Integrated Phase 3 aggregate: **523.8365** (**+20.7010**)

| Public map | Phase 2 | Phase 3 | Change |
|---|---:|---:|---:|
| Valley Ops | 510.34 | 561.06 | +50.72 |
| Gale Corridor | 537.11 | 532.30 | -4.81 |
| Cold Chain Surge | 558.41 | 569.91 | +11.50 |
| Frontier Relay | 467.60 | 490.03 | +22.43 |

- All four maps: **0 crashes, 0 NFZ violations, 0 invalid actions**.
- AST security, sandbox loading, repeated-run determinism, timing and replay validation: **PASS**.
- Highest per-scenario decision CPU: **15.02 seconds**, below the 30-second runner limit.

**Design record:** [Phase 3 implementation details](PHASE3_IMPLEMENTATION.md)

**Validation commands**
```bash
python -m unittest discover -s tests -v
python scripts/phase3_benchmark.py
```

Phase 3 supplemental audit fixes and the integrated Phase 4 controller are described in [the audit follow-up](PHASE3_IMPLEMENTATION.md#supplemental-audit-and-phase-4-integration).

## Phase 4 — High-value operations and fleet coordination (2:35–3:40 | 65 min)

**Status: COMPLETE — CONSOLIDATED ACCEPTANCE PASSED**

**Implementation**
- [x] Recon-zone definitions are retained from initial_recon_zones, including future activation windows.
- [x] Recon dispatch uses each drone's actual sensor_radius, not the zone's displayed radius.
- [x] Scouts are preferred; a different drone class is a safe fallback only when it can reach the zone and a powered return hub with reserve.
- [x] Future zones are staged near activation; active/expiry windows and return-energy feasibility are checked.
- [x] Newly revealed orders enter the normal deterministic auction on the next decision tick.
- [x] Perishable value is projected from the original first_loaded_tick, including after a relay; deadline slack, priority and expiry remain part of mission scoring.
- [x] Two-order same-hub batches compare both delivery sequences and require payload, expiry, freshness, powered return and battery reserve feasibility.
- [x] A batch is selected only when its combined trip is at least 8% faster than two independent sorties and its score rate exceeds the best single mission.
- [x] Relay candidates compare direct delivery against a powered-hub handoff, verify sender/receiver battery and return feasibility, and are rejected unless delivery time or reachability improves.
- [x] Same-tick relay UNLOAD/LOAD is emitted only when the unloading drone appears first in engine fleet order; otherwise the receiver loads on the next tick.
- [x] Existing single, batch, recon and relay assignments are revalidated against live orders, deadlines, weather, power and battery each tick.
- [x] Added focused regression coverage for recon windows/sensor radius, batching/payload, freshness continuity, relay benefit and fleet execution order.
- [x] Added one consolidated Phase 4 acceptance command. It runs the full Phase 1–4 regression suite, including the wind and dense-map tests, and one official four-map benchmark.

**Single consolidated command:** py scripts/phase4_benchmark.py

**Acceptance gates**
- Full Phase 1–4 regression suite passes.
- All four public maps pass sandbox, deterministic-run, timing, crash, NFZ, invalid-action and Phase 2 score-regression checks.
- Recon coverage is non-zero on every public map that contains a recon zone.
- The weakest-map replay contains exactly 240 ordered frames.
- Batch and relay mechanics are covered by deterministic synthetic tests.

**Design record:** [Phase 4 implementation details](PHASE4_IMPLEMENTATION.md)

**Integrated audit acceptance:** 169 tests passed; the four-map benchmark and recon/replay gates passed. Aggregate 537.07975. See [current evidence](../benchmarks/phase3-results.json).

**Original acceptance result (commit 8616ec83):** 50 focused tests passed; all four public maps passed security, sandbox, timing, determinism, safety and Phase 2 score-regression gates; recon scanned 1/1 zones on each map that has recon; the 240-frame weakest-map replay validated. Aggregate: 534.744 (+31.6085 versus Phase 2). Phase 5 is unblocked.

## Phase 5 — Regression, tuning and submission readiness (3:40–5:00 | 80 min)

**Controller acceptance passed locally.** See [verified scores and replay cues](PHASE5_IMPLEMENTATION.md). The team still needs to record the explanatory video and submit both items.

**Tasks**
1. Run all four public maps after each meaningful change; compare replays against the Phase 1 baseline.
2. Tune fleet mix, task-value weights, route safety margins, charging choices and recon timing. Fix the weakest map before polishing the strongest one.
3. Run the full pre-submission check and confirm deterministic repeated runs.
4. Verify runtime limits: `select_fleet + __init__ <= 5,000 ms CPU`, total `decide()` CPU across a scenario `<= 30,000 ms`, and each tick's wall time `<= 2,000 ms`.
5. Prepare the 3–5 minute explanatory video using real replays. Explain fleet choices, routing/safety, recon, perishables, coordination, generalization and known limitations. Use your own voice or captions; AI-generated voiceovers are prohibited.
6. Freeze the final single-file submission and keep a backup copy.

**Commands**
```powershell
py scripts/phase5_benchmark.py
py scripts/freeze_submission.py
```

**Final acceptance checklist**
- [x] All four public scenarios complete without exceptions.
- [x] Fleet draft is valid; every `decide()` result is a plain list.
- [x] Security, timing and determinism checks pass.
- [x] No avoidable crashes, NFZ violations or invalid actions.
- [x] Recon, deadlines, perishables, charging and hidden-map adaptation are handled.
- [x] Final controller does not depend on public map IDs or hardcoded layouts.
- [x] One Python controller file was frozen and checked after acceptance.
- [ ] Apply the assigned team filename, record the 3–5 minute video with human narration or captions, then submit both items.

## Score strategy

Each public/private map set is aggregated as **70% average scenario score + 30% worst scenario score**. The final round weights are **60% private maps (7 unseen), 10% public maps (4), and 30% explanatory video**. Therefore, prioritize robust performance across different map conditions—not a high score on only one public map. The private maps cannot be locally tested because their files are not provided; generalize from the configuration and live state supplied to the controller.

## Recommended implementation order

**Baseline → fleet/task assignment → safe routing/energy → recon and coordinated operations → regression/tuning/video.**

Do not start a later phase until the current phase's checkpoint is met. If time becomes tight, preserve a working, validated controller rather than adding an untested advanced feature.


See [PHASE5_IMPLEMENTATION.md](PHASE5_IMPLEMENTATION.md) for the final tuning details, acceptance command, submission freeze and video capture plan.
