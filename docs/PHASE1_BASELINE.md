# Phase 1 — Baseline and API Audit

**Status:** Source/API audit complete; runtime baseline pending local or manually triggered GitHub Actions execution.  
**Baseline controller:** Unmodified starter `bot.py`  
**Engine:** Decode the Storm 2.1.0

> No baseline score or runtime number is recorded here until it has been produced by the official local runner. This avoids treating estimates as test results.

## 1. Public benchmark set

| Scenario | Map | Expected local test |
|---|---|---|
| `pub_01_valley_ops` | Valley Ops | Pending |
| `pub_02_gale_corridor` | Gale Corridor | Pending |
| `pub_03_cold_chain_surge` | Cold Chain Surge | Pending |
| `pub_04_frontier_relay` | Frontier Relay | Pending |

The seven private maps are not in this repository. They cannot be included in local baseline runs; the controller must generalize to them.

## 2. Exact baseline commands

Run these from the **repository root** (the directory containing `run.py`, `bot.py`, `skyfleet/`, and `scenarios/`). The runner resolves the scenario directory relative to `run.py`.

**Windows**
```powershell
py run.py --all --no-snapshots
py run.py --check --all
py run.py --scenario pub_03_cold_chain_surge --view
```

**macOS / Linux**
```bash
python3 run.py --all --no-snapshots
python3 run.py --check --all
python3 run.py --scenario pub_03_cold_chain_surge --view
```

- First command: scores the unchanged starter on all four public scenarios.
- Second command: checks AST security/import rules, sandbox loading, fleet validity, CPU/wall-clock limits and determinism (two runs per scenario).
- Third command: opens a representative Cold Chain replay for visual inspection.

## 3. Metrics to capture

The runner reports these values. Preserve the complete terminal output or the GitHub Actions artifact.

| Metric | Why it matters |
|---|---|
| Total score | Overall per-map performance |
| Delivery value / 450 | Value and freshness-adjusted reward captured |
| On-time SLA / 250 | Deadline performance |
| Energy efficiency / 175 | Useful delivery work per battery consumed |
| Fleet safety / 125 | Crashes, NFZ violations and invalid actions |
| Early bonus / 60 | Fast on-time Critical/Urgent deliveries |
| Deliveries, on-time and late | Work completed and deadline quality |
| Recon scans | Hidden-order discovery |
| Crashes / NFZ / invalid actions | Safety and action correctness |
| Fleet mix and cost | Draft quality and budget use |
| Init CPU / total decision CPU / average and max tick wall time | Runtime headroom |

### Results table — fill only from actual runner output

| Scenario | Total | Delivery | SLA | Efficiency | Safety | Early | Delivered | Recon | Crashes | NFZ | Invalid | Decision CPU ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Valley Ops | — | — | — | — | — | — | — | — | — | — | — | — |
| Gale Corridor | — | — | — | — | — | — | — | — | — | — | — | — |
| Cold Chain Surge | — | — | — | — | — | — | — | — | — | — | — | — |
| Frontier Relay | — | — | — | — | — | — | — | — | — | — | — | — |

The four-map public aggregate is `0.70 × average score + 0.30 × minimum score`. The weakest map therefore matters materially; do not optimize only for the highest-scoring map.

## 4. Starter bot — static code audit

These findings come from reading the current `bot.py`; they are **not yet runtime measurements**.

| Area | Existing behavior | Limitation to address in later phases |
|---|---|---|
| Fleet draft | Fixed RUNNER/SCOUT/HEAVY cycle with SCOUT fallback | Not optimized for each map's order weights, hub geometry or recon needs |
| Assignment | Greedy priority/reward selection | Does not estimate deadline feasibility or full trip value |
| Loading | One order per load | No payload-aware multi-order batching |
| Battery | Fixed 40% return threshold | No route-specific delivery + return reserve check |
| Routing | Direct movement to order/hub coordinates | No explicit storm, NFZ or wind-aware waypoint planning |
| Perishables | No freshness/decay calculation | Time-sensitive value can be lost |
| Recon | No recon-zone targeting | Hidden orders can remain undiscovered |
| Charging | Requests nearest-hub charging/top-up | No blackout-aware hub choice or fleet pad coordination |
| Relay | No `UNLOAD` strategy | Cannot exploit hub-to-hub transfer opportunities |

**Do not change the starter during baseline capture.** Keep it as the comparison point for every later controller version.

## 5. Non-negotiable API and sandbox constraints

- Submission is one Python file defining `SkyFleetController`.
- Optional `select_fleet(config)` runs before initialization and must be stateless. `__init__(config)` receives a fresh instance and the finalized fleet.
- Fleet draft: plain list of dictionaries, 1–14 drones, valid class and existing home hub, total cost within budget. Return `None` to use the default fleet.
- `decide(state)` runs for each tick (0–239) and must return a **plain list** of action dictionaries, at most one action per drone. A tuple is fatal.
- Valid action types: `MOVE`, `LOAD`, `UNLOAD`, `DELIVER`, `CHARGE`, `IDLE`.
- Actions execute in fleet order. Same-tick relay requires the unloading drone to appear before the receiving drone.
- Only documented imports are allowed; no file/network/process access or blocked builtins. Keep deterministic behavior.
- Runtime ceilings: `select_fleet + __init__ <= 5,000 ms CPU`; total `decide()` CPU per scenario `<= 30,000 ms`; single-tick wall time `<= 2,000 ms`.
- Do not modify `skyfleet/` or `scenarios/`; judging uses the organizer's copy.

See `docs/API_REFERENCE.md` and `docs/RULES_AND_SCORING.md` for the full contract.

## 6. Reproducible benchmark automation

The workflow `.github/workflows/baseline-regression.yml` runs:
1. `python run.py --all --no-snapshots`
2. `python run.py --check --all`
3. Uploads both logs as a downloadable artifact for 14 days.

To run it manually: open the repository's **Actions** tab → **Decode the Storm - Baseline & Regression** → **Run workflow** → select `main`.

The GitHub workflow is active, but the initial file commit did not produce a workflow run. Use the manual Run workflow action or run the commands locally to generate the first baseline artifact.

## 7. Phase 1 exit criteria

- [ ] Four public-map baseline scores captured from the runner.
- [ ] Security, fleet, timing and determinism checks recorded.
- [ ] At least one replay inspected.
- [ ] Results table populated with real measurements.
- [ ] Original `bot.py` preserved unchanged.

**Phase 2 starts only after these measurements are available.**
