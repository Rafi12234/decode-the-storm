# Phase 1 — Baseline, API and Competition Constraints

**Implementation status:** Phase 1 tooling and source audit are implemented. The single consolidated runtime suite is intentionally run only after the implementation is complete.  
**Baseline controller:** Original starter bot.py — preserved unchanged.  
**Engine:** Decode the Storm 2.1.0.

## 1. Phase 1 purpose

Before improving the controller, establish a trustworthy benchmark and lock down the rules. Every later controller version will be compared against this exact starter baseline. The goal is to improve the competition result, not merely make the code look more advanced.

The baseline run must produce real measurements. Do not fill scores with estimates or manually invented values.

## 2. Public scenario coverage

The repository contains four public scenarios:

| Scenario ID | Map |
|---|---|
| pub_01_valley_ops | Valley Ops |
| pub_02_gale_corridor | Gale Corridor |
| pub_03_cold_chain_surge | Cold Chain Surge |
| pub_04_frontier_relay | Frontier Relay |

The seven private scenarios are not present in the participant repository. They cannot be run locally. The controller must therefore use the live config/state and generalize to unseen layouts rather than hardcode the public map IDs or coordinates.

## 3. One consolidated Phase 1 test

No repeated tests are required during implementation. Once all Phase 1 files are in place, run this **single command from the repository root**:

**Windows**
```powershell
py scripts/phase1_benchmark.py
```

**macOS / Linux**
```bash
python3 scripts/phase1_benchmark.py
```

The same command is run by GitHub Actions. It performs the complete Phase 1 validation in one controlled sequence:

1. Runs the official pre-submission checker with all four public scenarios: `run.py --check --all`.
2. For each map, checks AST security, sandbox loading, fleet-draft validity, CPU/wall-clock limits, and deterministic behavior across two runs. The first run supplies the score and runtime baseline.
3. Extracts the real per-map score breakdown, delivery/recon/safety statistics, fleet mix and runtime measurements.
4. Calculates the public aggregate using `0.70 × average + 0.30 × minimum`.
5. Runs one additional Cold Chain scenario solely to save a replay file for visual inspection. It does not repeat the full benchmark.
6. Validates the replay JSON and creates machine-readable JSON and Markdown baseline reports.

The suite fails if a public scenario is missing, a required check fails, the runner output cannot be parsed, or the replay is missing/invalid.

### Generated evidence

The script writes the following files to the ignored local directory `phase1-artifacts/`:

| File | Purpose |
|---|---|
| `phase1-preflight.log` | Full official security, runtime, score and determinism output |
| `phase1-baseline.json` | Structured per-map scores, components, operations, fleet and timing |
| `phase1-baseline.md` | Human-readable measured score table and public aggregate |
| `phase1-replay-run.log` | Output from the replay evidence run |
| `cold-chain-surge-replay.json` | Replay to inspect in Viewer v2 |

GitHub Actions uploads the entire directory as a 90-day artifact, including partial logs if the suite fails.

### Inspecting the replay

Download the Phase 1 artifact, open the repository's `viewer/index.html` in a browser, and drag `cold-chain-surge-replay.json` onto the viewer. Inspect the fleet behavior, score progression, deliveries, charging, recon, and any safety events. The Viewer v2 event timeline supports navigation to delivery, UNLOAD relay, RECON_SCAN, NFZ_VIOLATION, and crash events.

## 4. Baseline metrics

The measured report captures these values for every public map:

| Metric | Scoring / operational meaning |
|---|---|
| Total score | Overall scenario result |
| Delivery value | Maximum 450 points; priority- and freshness-adjusted reward |
| On-time SLA | Maximum 250 points; deadline performance |
| Energy efficiency | Maximum 175 points; useful work relative to battery consumed |
| Fleet safety | Maximum 125 points; affected by crashes, NFZ violations and invalid actions |
| Early bonus | Up to +60 points for fast on-time Critical/Urgent deliveries |
| Delivered / total orders | Delivery coverage |
| Recon scanned / total | Discovery of hidden orders |
| Crashes | Drones permanently lost |
| NFZ violations | Active restricted-zone violations |
| Invalid actions | Rejected controller actions |
| Fleet mix and cost | SCOUT / RUNNER / HEAVY draft and budget usage |
| Init CPU | Fleet selection + initialization CPU time |
| Decide CPU total | Total decision CPU time over the scenario |
| Average / max tick wall time | Per-tick runtime headroom |

The generated JSON is the machine-readable source of truth for future regression comparisons. The Markdown report is the readable version. Only actual runner output is accepted as baseline data.

## 5. Starter bot — source audit

These are static code findings from the original bot.py, not measured runtime claims.

| Area | Existing starter behavior | Opportunity for later phases |
|---|---|---|
| Fleet drafting | Fixed RUNNER / SCOUT / HEAVY cycle with SCOUT fallback | Adapt fleet class mix and hub placement to map demand |
| Task selection | Greedy priority and reward selection | Estimate trip value, deadline feasibility and freshness |
| Loading | One order per load | Feasible multi-order batching |
| Battery | Fixed 40% return threshold | Calculate delivery + return energy with safety reserve |
| Routing | Direct target/hub movement | Wind-, storm-, surge- and NFZ-aware routes |
| Perishables | No freshness-aware planning | Protect cold-chain value and deadline slack |
| Recon | No recon-zone targeting | Reveal hidden orders before they expire |
| Charging | Simple nearest-hub behavior | Consider blackout windows, power status and pad capacity |
| Relays | No UNLOAD strategy | Transfer cargo when it improves reachability or delivery time |
| Coordination | Basic per-drone greedy choices | Avoid duplicate claims, congestion and conflicting plans |

The original bot is deliberately not changed in Phase 1. It is the benchmark against which all improvements will be judged.

## 6. API and sandbox contract

The full contract is in `docs/API_REFERENCE.md`. The important constraints are:

- Final submission is one Python file defining `SkyFleetController`.
- Optional `select_fleet(config)` is called before initialization and must be stateless. `__init__(config)` receives the finalized fleet on a fresh instance.
- Fleet draft must be a plain list of 1–14 valid drone dictionaries, with valid class and existing home hub, within the scenario budget. Return `None` to use the default fleet.
- `decide(state)` is called for ticks 0–239 and must return a plain list of action dictionaries. A tuple or other non-list return is fatal.
- Return at most one action per drone per tick.
- Valid actions: `MOVE`, `LOAD`, `UNLOAD`, `DELIVER`, `CHARGE`, `IDLE`.
- Omitted drones behave as IDLE. Actions execute in fleet list order.
- Same-tick relay succeeds only when the unloading drone executes before the receiving drone.
- Only documented standard-library modules, NumPy (within restrictions), and `skyfleet.helpers` imports are allowed. No file, network, process, or dynamic-code execution.
- Keep all controller decisions deterministic, including tie-breaking.
- Runtime ceilings: `select_fleet + __init__ <= 5,000 ms CPU`; total `decide()` CPU per scenario `<= 30,000 ms`; any single tick `<= 2,000 ms` wall time.
- Do not modify `skyfleet/` or `scenarios/`; judging uses the organizers' engine and maps.

## 7. Scoring and strategic implications

Each scenario score consists of delivery value (450), on-time SLA (250), energy efficiency (175), fleet safety (125), and up to +60 early bonus. There is no hard 1,000-point cap.

Public scenario aggregation is:

```text
Public Final = 0.70 × average(public map scores)
             + 0.30 × minimum(public map scores)
```

The Final Round weights private maps at 60%, public maps at 10%, and the explanatory video at 30%. Therefore:
- Robustness across unseen maps is more valuable than overfitting a single public map.
- The weakest scenario materially affects the aggregate.
- Safety matters: crashes, NFZ violations and invalid actions reduce fleet safety.
- Fast Critical/Urgent delivery, recon, freshness and energy efficiency all contribute to score.
- The 3–5 minute video must use the team's own voice or clear captions; AI-generated voiceovers are prohibited.

See `docs/RULES_AND_SCORING.md` for formulas, exact physics, map conditions and the full video rubric.

## 8. Automated workflow

The workflow is `.github/workflows/baseline-regression.yml`. It runs the same single Phase 1 command on pushes affecting the controller, runner, engine/scenario references, benchmark script or documentation, and can also be started manually from GitHub Actions.

It uploads the complete Phase 1 evidence directory for 90 days. The benchmark script and workflow are development tooling; neither changes the one-file controller submission requirement.

## 9. Phase 1 completion gate

- [x] Original starter controller audited and preserved.
- [x] API, action formats, sandbox and runtime constraints reviewed.
- [x] Scoring model, aggregation and final-round weights reviewed.
- [x] Viewer v2 replay and event-inspection workflow documented.
- [x] One-command benchmark, metrics parser, JSON/Markdown reporting and evidence capture implemented.
- [x] GitHub Actions workflow configured to run the consolidated suite.
- [ ] Consolidated four-map runtime suite passes.
- [ ] Measured baseline artifact is generated and retained.
- [ ] Cold Chain replay is visually inspected.

**Phase 2 begins only after the final three runtime/evidence gates are satisfied.**
