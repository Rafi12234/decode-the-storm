# Phase 5 — Final optimization, regression and submission readiness

**Status: IMPLEMENTED — FINAL ACCEPTANCE PENDING.** The owner requested to pull and test all five phases together, so this implementation commit intentionally does not execute tests or benchmarks.

## Goals

Phase 5 improves score selection and robustness without changing the engine, scenarios, public scoring rules or participant API. All decisions use the tick-0 configuration and current visible observations; there are no public map ID checks or private-map assumptions.

## Final tuning changes

### 1. Score-aligned task valuation

The task auction now estimates each order's actual relative score contribution using the public scoring weights:

- On-time weighted delivery: 450 delivery + 250 SLA points.
- Late delivery within the grace window: 50% of delivery value, or 225 points; no SLA or early bonus.
- Critical/Urgent early delivery: up to 60 additional points, scaled by actual deadline slack.
- Perishable freshness is applied to the weighted contribution using the original first-loaded tick.

This replaces the earlier approximate late and early multipliers. It makes the auction prioritize the same value components that the scoring engine rewards.

### 2. Configuration-aware fleet and hub placement

- Required Scout count scales with the maximum number of overlapping recon windows: one baseline Scout plus one per additional concurrent zone, capped at three and subject to the actual budget and fleet-size validator.
- When a recon map has spare budget after higher-capacity roles are filled, one additional general-purpose Scout may be added for light-cargo throughput; this does not reserve extra Scouts for non-overlapping scan windows.
- Initial storm exposure and scheduled early hub blackouts contribute a reliability penalty to home-hub placement.
- Recon-capable Scouts still prefer hubs close to scan zones, but avoid hubs with materially worse early environmental risk.
- Hub pad capacity, geometric centrality and fleet congestion remain part of placement.
- The policy uses biome and environment features, never scenario IDs.

### 3. Adaptive bounded task search

The task and batch shortlists now expand with the number of currently visible unreserved orders:

- Task candidates: `min(64, 36 + visible_orders // 20)`.
- Batch candidates: `min(20, 12 + visible_orders // 50)`.

This improves coverage when a hidden map exposes a larger order queue while keeping a deterministic hard upper bound on per-tick planning work.

### 4. Weather-aware route-energy margin

The route planner now uses a bounded adaptive energy multiplier:

- Predictable short route: 1.18 (preserves the validated Phase 4 minimum).
- Add 0.02 beyond the configured wind-forecast horizon.
- Add 0.02 when forecast wind vectors vary materially during the route.
- Add 0.04 for selected route segments exposed to storm envelopes.
- Add 0.04 when a route must escape an active NFZ.
- Maximum multiplier: 1.28.

The existing 8% ETA allowance, route re-planning each tick and 20% (minimum 12-unit) mission reserve remain in place. The energy margin never falls below the Phase 4 value; it increases modestly under uncertainty or unavoidable hazards.

### 5. Charging and power-aware return choices

- If a powered safe return hub is feasible, it is preferred over an unpowered hub; an unpowered hub remains a fallback for ordinary returns only when no powered option is feasible. During outage recovery, the drone remains docked unless a powered hub is reachable with the full reserve.
- At a charging-pad tie, battery fraction remains the primary signal. A small bounded demand bonus prioritizes a drone that can carry valuable orders waiting at that same hub.
- The demand bonus is capped at six percentage points, so a high-demand role cannot override a materially lower battery state.

### 6. Recon staging

Future recon staging distance now adapts to the strongest exposed wind vector. It keeps the drone outside its actual sensor radius until the activation window while preserving the same sensor-radius scan requirement. The staging margin is bounded between 18 and 30 map units.

## Safety and generalization invariants retained

- No direct movement bypasses the Phase 3 route planner.
- Battery feasibility still includes pickup, loaded delivery, return and reserve.
- A mission still requires a reachable return hub.
- Recon, batching and relay reservations are revalidated against live observations.
- The controller returns deterministic plain Python action lists.
- No map-specific ID, coordinate layout or hidden scenario data is used.
- The public engine, scenarios and scoring implementation are unchanged.

## Final acceptance

Run the one consolidated command after pulling:

```powershell
py scripts/phase5_benchmark.py
```

It verifies the frozen Phase 1 baseline, Phase 2 reference chain and Phase 4 score snapshot, runs the focused Phase 2–5 regression tests, and executes one consolidated four-public-map preflight. It retains the Phase 2 regression gate and adds a Phase 4 comparison:

- Aggregate may not regress by more than 10 points from 534.744.
- No public map may regress by more than 15 points from its Phase 4 score.
- Security, sandbox, timing, determinism, zero-crash, zero-NFZ, zero-invalid-action, recon coverage and weakest-map replay remain hard gates.

The expensive frozen Phase 1 test class is not rerun because it launches a second full baseline simulation; the committed Phase 1 results are integrity-checked against the Phase 2 reference. The duplicate all-ticks public-map unit test is excluded from the focused suite because the consolidated preflight already runs all four maps end-to-end. No duplicate per-phase CI workflow is started automatically.

## Submission freeze

After the consolidated acceptance passes, create the final single-file snapshot:

```powershell
py scripts/freeze_submission.py
```

This requires a passing `phase5-artifacts/phase5-results.json` whose recorded controller SHA-256 matches the current root `bot.py`. It then writes `submission/bot.py` as a byte-for-byte copy and creates `submission/SHA256SUMS.txt` for integrity verification; if the controller changed after acceptance, re-run the benchmark first. Keep the repository's root `bot.py` as the source of truth.

## 3–5 minute explanatory video plan

Use a real replay from the final validated run and record your own narration or use captions. **AI-generated voiceovers are prohibited by the problem statement.**

1. **0:00–0:25 — Problem and objective:** explain autonomous drone fleet dispatch under storms, NFZs, battery limits and deadlines.
2. **0:25–1:05 — Fleet selection:** show class mix, budget and hub placement; explain how environment and recon requirements shape the fleet.
3. **1:05–1:55 — Safe mission planning:** show route waypoints, wind/storm/NFZ avoidance, pickup-delivery-return energy feasibility and reserve.
4. **1:55–2:45 — High-value operations:** show priority/freshness-aware dispatch, recon scan, compatible batching and relay handoff.
5. **2:45–3:35 — Robustness:** show a second public map or a different weather condition; explain that decisions use live observations and not hardcoded map IDs.
6. **3:35–4:10 — Results and limitations:** show the final score breakdown, zero safety violations if confirmed by the final run, and acknowledge that seven private maps cannot be locally inspected.
7. **4:10–4:30 — Closing:** summarize the generalizable strategy and submission readiness.

Do not claim a score, scan, safety result or feature demonstration that is not visible in the final validated replay.
