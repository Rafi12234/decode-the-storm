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

**Tasks**
1. Implement the controller structure: `select_fleet()`, `__init__()`, and `decide()`.
2. Draft a legal fleet using the available budget, fleet-size limit, drone specs, hub locations/pads and reconnaissance needs. Balance Scout sensing, Runner speed and Heavy payload; do not use a fixed fleet pattern for every map.
3. Build a task-value function using priority, reward, deadline slack, estimated travel time, payload fit and perishable status.
4. Add a conservative battery-feasibility gate before dispatch: estimate energy to reach the pickup hub, complete the delivery and reach a viable hub with reserve. This is a hard assignment constraint; full wind/storm/NFZ-aware routing follows in Phase 3.
5. Assign each available order to at most one drone per tick; avoid duplicate claims and respect cargo already onboard.
6. Prefer feasible, high-value work over simply choosing the highest-priority order.

**Deliverable / checkpoint**
- A valid, deterministic fleet draft on all four maps.
- Every tick returns a plain list; no duplicate order assignments or runtime exceptions.
- Basic delivery decisions work before advanced routing is added.
- No drone is assigned an obviously energy-infeasible mission; detailed hazard-aware route and charging estimates remain Phase 3 work.

## Phase 3 — Safe routing, battery and charging (1:35–2:35 | 60 min)

**Tasks**
1. Add route/waypoint evaluation for storms, active and warned NFZs, map boundaries and the available wind forecast.
2. Account for wind drift and the engine's storm/NFZ movement effects. Use `skyfleet.helpers` utilities where appropriate, but add conservative safety margins rather than trusting a rough battery estimate alone.
3. Estimate the energy needed to reach the target and then reach a viable charging hub. Do not load or launch a job when the return reserve is unsafe.
4. Choose charging hubs by distance, power status, blackout forecast and charging-pad availability.
5. Coordinate charging requests so the fleet does not unnecessarily crowd one hub.

**Deliverable / checkpoint**
- No avoidable low-battery missions; crashes and NFZ violations are reduced.
- Drones can reroute around hazards and choose a powered hub.
- No increase in invalid actions.

## Phase 4 — High-value operations and fleet coordination (2:35–3:40 | 65 min)

**Tasks**
1. **Reconnaissance:** Send suitable Scouts toward active recon-zone centers. Use each drone's `sensor_radius` and the zone's active/expiry window; the displayed zone radius is not the scanning radius. Re-plan when hidden orders are revealed.
2. **Perishables and deadlines:** Prioritize Critical/Urgent orders with achievable deadlines; account for freshness decay from the first load, including after a relay.
3. **Multi-order batching:** Load multiple orders only when total payload, delivery sequence, deadlines, freshness and battery reserve make the combined trip worthwhile.
4. **Relay transfers:** Add `UNLOAD`/`LOAD` only when a hub transfer genuinely improves delivery time or reachability. Respect fleet execution order: an unloading drone must execute before the receiving drone for a same-tick relay.
5. Reassess assignments every tick as orders spawn, expire, get delivered or become available after a scan.

**Deliverable / checkpoint**
- Recon scans unlock hidden work where possible.
- Batch and relay decisions are feasible and score-positive.
- No cargo is stranded by an unsafe route or avoidable charging/blackout decision.

## Phase 5 — Regression, tuning and submission readiness (3:40–5:00 | 80 min)

**Tasks**
1. Run all four public maps after each meaningful change; compare replays against the Phase 1 baseline.
2. Tune fleet mix, task-value weights, route safety margins, charging choices and recon timing. Fix the weakest map before polishing the strongest one.
3. Run the full pre-submission check and confirm deterministic repeated runs.
4. Verify runtime limits: `select_fleet + __init__ <= 5,000 ms CPU`, total `decide()` CPU across a scenario `<= 30,000 ms`, and each tick's wall time `<= 2,000 ms`.
5. Prepare the 3–5 minute explanatory video using real replays. Explain fleet choices, routing/safety, recon, perishables, coordination, generalization and known limitations. Use your own voice or captions; AI-generated voiceovers are prohibited.
6. Freeze the final single-file submission and keep a backup copy.

**Commands**
```bash
py run.py --all
py run.py --check --all
py run.py --scenario pub_02_gale_corridor --view
py run.py --scenario pub_01_valley_ops --save-replay viewer/final_baseline.json
```

**Final acceptance checklist**
- [ ] All four public scenarios complete without exceptions.
- [ ] Fleet draft is valid; every `decide()` result is a plain list.
- [ ] Security, timing and determinism checks pass.
- [ ] No avoidable crashes, NFZ violations or invalid actions.
- [ ] Recon, deadlines, perishables, charging and hidden-map adaptation are handled.
- [ ] Final controller does not depend on public map IDs or hardcoded layouts.
- [ ] One Python controller file and a 3–5 minute video are ready.

## Score strategy

Each public/private map set is aggregated as **70% average scenario score + 30% worst scenario score**. The final round weights are **60% private maps (7 unseen), 10% public maps (4), and 30% explanatory video**. Therefore, prioritize robust performance across different map conditions—not a high score on only one public map. The private maps cannot be locally tested because their files are not provided; generalize from the configuration and live state supplied to the controller.

## Recommended implementation order

**Baseline → fleet/task assignment → safe routing/energy → recon and coordinated operations → regression/tuning/video.**

Do not start a later phase until the current phase's checkpoint is met. If time becomes tight, preserve a working, validated controller rather than adding an untested advanced feature.
