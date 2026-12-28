# Phase 2 — Adaptive Fleet and Intelligent Task Assignment

**Goal:** Replace the starter's fixed fleet and per-drone greedy order choice with a deterministic, fleet-wide assignment policy. Preserve the one-file submission contract and the frozen Phase 1 baseline.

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

## Acceptance criteria

- [ ] Fleet draft is a plain list, within budget and fleet-size limits, using valid classes and real hub IDs.
- [ ] Fleet mix and home-hub distribution respond to configuration rather than scenario ID.
- [ ] Global matching prevents duplicate order claims and duplicate drone assignments.
- [ ] Every new mission passes payload, expiry, round-trip battery and return-hub feasibility checks.
- [ ] Cargo is delivered before new work is accepted.
- [ ] Orders are not repeatedly reassigned while a feasible assignment remains valid.
- [ ] Charging/return behavior handles hub power state without invalid actions.
- [ ] All four public scenarios pass security, sandbox, timing and deterministic checks.
- [ ] Phase 2 results are compared with the frozen Phase 1 baseline; score changes and remaining weaknesses are documented.
- [ ] The original Phase 1 benchmark and baseline artifact remain unchanged.

**Phase 3 begins only after this consolidated validation and report review.**
