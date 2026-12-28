# Phase 2 — Adaptive Fleet and Intelligent Task Assignment

**Status: COMPLETE.** Replace the starter's fixed fleet and per-drone greedy order choice with a deterministic, fleet-wide assignment policy. Preserve the one-file submission contract and the frozen Phase 1 baseline.

## Design decisions

### 1. Adaptive fleet composition
- Build a legal fleet from the supplied budget, maximum fleet size, drone specifications, hub geometry, pad capacity, biome and visible initial recon requirements.
- Maintain a balanced minimum of Scout, Runner and Heavy capabilities; increase Scout coverage when recon zones exist and Heavy capacity for mountain/archipelago-style environments.
- Fill remaining budget by role priority rather than repeating a fixed class cycle.
- Place drones using hub pad capacity and geometric centrality. Place Scouts with recon coverage in mind.
- Never hardcode scenario IDs, hub IDs, map coordinates or public-map order lists.

### 2. Fleet-wide task auction
- Evaluate every feasible (drone, order) pair.
- Rank pairs by priority-weighted reward, predicted deadline slack, perishable freshness, travel time, payload suitability and energy cost.
- Sort all candidate pairs deterministically, then greedily select a one-to-one matching: each drone receives at most one order and each order is reserved for at most one drone.
- Keep an assignment while it remains visible, available and feasible, avoiding tick-to-tick target oscillation.
- Re-evaluate assignments when an order expires, is loaded elsewhere, or becomes infeasible.

This is deliberately a fleet-wide auction, not the starter's "first drone gets the best order" loop. A later drone can win an order when it is materially better suited to it.

### 3. Battery-feasible dispatch gate
Before assigning an order, estimate the complete mission:
1. Current position → pickup hub (empty).
2. Pickup hub → delivery point (carrying the order).
3. Delivery point → a reachable return hub (empty).
4. Delivery action and a conservative battery reserve.

Use the engine helper's energy estimate, storm intersection information, active/warned NFZ visibility, wind-aware ETA estimate and a safety margin. Reject an assignment if its estimated delivery misses expiry, no return hub is feasible, or the battery cannot cover the round trip plus reserve.

This is a conservative direct-leg feasibility gate. Full waypoint routing, detailed wind/storm prediction and charging-pad coordination are Phase 3 work.

### 4. Delivery and recovery behavior
- Deliver cargo before accepting new work.
- Preserve one-order loading in Phase 2; batching and relay are intentionally deferred to Phase 4.
- After delivery or when no feasible job exists, return to a reachable hub and charge when power is available.
- Avoid charging at an outage hub when a powered alternative is reachable.
- Use stable tie-breaking and return a plain list of at most one action per drone.

## Phase 2 files

- `bot.py`: single-file competition controller implementation.
- `docs/PHASE2_IMPLEMENTATION.md`: design and acceptance record.
- `scripts/phase2_benchmark.py`: one-command consolidated regression, comparison with the frozen Phase 1 baseline, and representative replay capture.
- `.github/workflows/phase2-regression.yml`: runs the consolidated Phase 2 suite after the controller is pushed to `main`.

## One consolidated validation

Run only after the complete Phase 2 implementation is in place:

**Windows**
```powershell
py scripts/phase2_benchmark.py
```

**macOS / Linux**
```bash
python3 scripts/phase2_benchmark.py
```

The script runs the official `run.py --check --all` once (the checker repeats each scenario internally for determinism), records all four public-map scores and operational metrics, compares them with `benchmarks/phase1-baseline.json`, then saves one replay of the weakest Phase 2 map.

It produces `phase2-artifacts/phase2-preflight.log`, `phase2-results.json`, `phase2-report.md`, and the weakest-map replay. GitHub Actions uploads the same evidence.

## Measured Phase 2 results

<badge color="success">GitHub Actions run #2: SUCCESS</badge>

- Run: [Phase 2 consolidated regression](https://github.com/Rafi12234/decode-the-storm/actions/runs/52299485287)
- Controller commit: `86acc09d2e8c37756c843aca44cbe92421123af4`
- Evidence artifact: [Download Phase 2 logs and weakest-map replay](https://github.com/Rafi12234/decode-the-storm/actions/runs/52299485287/artifacts/18051767903)
- Permanent measured results: `benchmarks/phase2-results.json`

| Public map | Phase 1 score | Phase 2 score | Improvement | Delivered | Crashes |
|---|---:|---:|---:|---:|---:|
| Valley Ops | 200.95 | 510.34 | +309.39 | 74/145 | 0 |
| Gale Corridor | 176.90 | 537.11 | +360.21 | 92/155 | 0 |
| Cold Chain Surge | 215.88 | 558.41 | +342.53 | 95/160 | 0 |
| Frontier Relay | 100.22 | 467.60 | +367.38 | 53/145 | 0 |

**Public aggregate**
- Phase 1: **151.51**
- Phase 2: **503.14**
- Improvement: **+351.63 points** (approximately **232.1%**)

**All four maps passed:** AST security, sandbox loading, deterministic repeated runs, CPU/wall-clock limits, zero crashes, zero NFZ violations and zero invalid actions. The weakest-map replay was saved and validated.

### What improved

- Fleet safety reached **125/125 on every map**, compared with **0/125** in the starter baseline.
- The starter's 8–10 crashes per map were reduced to **zero crashes on all four maps**.
- Deliveries increased from 15–38 per map to 53–95 per map.
- The fleet is now configuration-aware: the measured drafts range from 8 to 9 drones and use different Scout/Runner/Heavy mixes across the maps.
- Total decision CPU stayed between **250.95 ms and 366.96 ms per scenario**, well below the 30,000 ms limit. Maximum tick wall time was **3.688 ms**, well below 2,000 ms.

### Known gaps intentionally deferred

- Cold Chain reconnaissance remains **0/1**. Phase 4 will add explicit sensor-radius-aware recon dispatch.
- The current battery gate evaluates conservative direct legs. Phase 3 will add waypoint routing around wind, storms and NFZs.
- Phase 2 loads one order per trip. Phase 4 will add safe batching and hub-to-hub relay.

The score gain is substantial, but the weakest map and unrevealed Cold Chain orders remain opportunities for later phases.

## Acceptance criteria

- [x] Fleet draft is a plain list, within budget and fleet-size limits, using valid classes and real hub IDs.
- [x] Fleet mix and home-hub distribution respond to configuration rather than scenario ID.
- [x] Global matching prevents duplicate order claims and duplicate drone assignments.
- [x] Every new mission passes payload, expiry, round-trip battery and return-hub feasibility checks.
- [x] Cargo is delivered before new work is accepted.
- [x] Orders are not repeatedly reassigned while a feasible assignment remains valid.
- [x] Charging/return behavior handles hub power state without invalid actions.
- [x] All four public scenarios pass security, sandbox, timing and deterministic checks.
- [x] Phase 2 results are compared with the frozen Phase 1 baseline; score changes and remaining weaknesses are documented.
- [x] The original Phase 1 benchmark and baseline artifact remain unchanged.

**Phase 2 is complete. Phase 3 can now begin.**
