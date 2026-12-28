# Phase 1 — Baseline, API and Competition Constraints

<badge>Not used in repository docs</badge>

**Status: COMPLETE.** The implementation, consolidated four-map test, baseline artifact, and replay inspection are complete.  
**Baseline controller:** Original starter bot.py — preserved unchanged (Git blob SHA: `9e96fda0a68e53c2136dd7a150bb7bf052b95383`).  
**Engine:** Decode the Storm 2.1.0.

## 1. Phase 1 purpose

Before improving the controller, establish a trustworthy benchmark and lock down the rules. Every later controller version must be compared against this exact starter baseline. The goal is to improve the competition result, not merely make the code look more advanced.

No scores in this document are estimates. They come from the official runner output captured by GitHub Actions.

## 2. Public scenario coverage

| Scenario ID | Map |
|---|---|
| `pub_01_valley_ops` | Valley Ops |
| `pub_02_gale_corridor` | Gale Corridor |
| `pub_03_cold_chain_surge` | Cold Chain Surge |
| `pub_04_frontier_relay` | Frontier Relay |

The seven private scenarios are not present in the participant repository. They cannot be run locally. The controller must therefore use the live config/state and generalize to unseen layouts rather than hardcode public map IDs or coordinates.

## 3. Consolidated Phase 1 test

Phase 1 was implemented first, then validated with one consolidated suite. No repeated manual tests were requested.

The single command is:

**Windows**
```powershell
py scripts/phase1_benchmark.py
```

**macOS / Linux**
```bash
python3 scripts/phase1_benchmark.py
```

It performs the complete Phase 1 validation in one controlled sequence:

1. Runs the official pre-submission checker across all four public maps: `run.py --check --all`.
2. Checks AST security, sandbox loading, fleet-draft validity, CPU/wall-clock limits, and deterministic behavior across two runs per map. The first run supplies the score and runtime baseline.
3. Extracts per-map score components, delivery/recon/safety statistics, fleet mix and runtime.
4. Calculates the public aggregate using `0.70 × average + 0.30 × minimum`.
5. Runs one additional Cold Chain scenario only to save a replay for inspection; it does not repeat the full four-map benchmark.
6. Validates the replay JSON and writes JSON/Markdown reports.

The test completed successfully.

<row align="center" gap={2}>
  <badge color="success">GitHub Actions run #6: SUCCESS</badge>
  <badge color="success">4/4 maps passed</badge>
</row>

- Run: [GitHub Actions — Phase 1 Baseline](https://github.com/Rafi12234/decode-the-storm/actions/runs/52296664727)
- Measured commit: `2d737587980ba8ff25f4e05b69e96b6159e9ba05`
- Evidence artifact: `decode-the-storm-phase1-2d737587980ba8ff25f4e05b69e96b6159e9ba05` (90-day retention)
- Permanent measured baseline: `benchmarks/phase1-baseline.json`

### Test results

| Scenario | Total | Delivery | SLA | Efficiency | Safety | Early | Delivered | Recon | Crashes | NFZ | Invalid | Decide CPU ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Valley Ops | 200.95 | 99.0 | 49.8 | 48.5 | 0.0 | +3.7 | 28/145 | 0/0 | 9 | 0 | 0 | 4.30 |
| Gale Corridor | 176.90 | 89.2 | 43.4 | 40.5 | 0.0 | +3.8 | 26/155 | 1/1 | 8 | 0 | 0 | 4.31 |
| Cold Chain Surge | 215.88 | 102.5 | 42.6 | 65.8 | 0.0 | +5.0 | 38/160 | 1/1 | 9 | 0 | 0 | 3.75 |
| Frontier Relay | 100.22 | 52.1 | 22.3 | 25.2 | 0.0 | +0.6 | 15/145 | 1/1 | 10 | 0 | 0 | 3.65 |

<box border radius="lg" padding={3} gap={2}>
  **Public aggregate — starter baseline**
  <title size="2xl" tabularNums>151.51</title>
  <text color="secondary" size="xs">70% average + 30% minimum</text>
  <divider color="subtle"/>
  <row justify="between">
    <text color="secondary" size="sm">Average</text>
    **173.4875**
  </row>
  <row justify="between">
    <text color="secondary" size="sm">Minimum</text>
    **100.22**
  </row>
</box>

### Runtime headroom

- Init CPU: 0.93–1.41 ms across maps.
- Total decision CPU: 3.65–4.31 ms per scenario, versus the 30,000 ms limit.
- Average tick wall time: 0.014–0.017 ms.
- Maximum tick wall time: 0.053–0.549 ms, versus the 2,000 ms limit.

The starter uses very little of the available compute budget. Later versions can afford more deliberate route, energy, and assignment evaluation while remaining far below the limits.

## 4. Replay inspection — Cold Chain Surge

The 240-frame Cold Chain replay was generated, its JSON validated, and its frame trajectories and event timeline inspected.

**Replay evidence:**
- 240 frames and 50 events.
- 38 deliveries: 26 on-time and 12 late.
- 9 crash events; all 9 drafted drones were crashed by the end of the scenario.
- 1 reconnaissance scan out of 1 zone.
- 1 hub blackout and 1 hub restoration.
- 0 NFZ violations and 0 invalid actions.
- First crash: `D06_H` at tick 68. Last crash: tick 167.

**Important failure diagnosis:** `D06_H` was already returning toward a hub. Its observed battery fell from 7.2 to 4.8, then 2.4, then 0 while it was still outside the 25-unit docking radius. The drone then crashed. This is direct evidence that the starter's fixed 40% return threshold is not a safe return-energy calculation.

The replay trajectory inspection also shows direct routes repeatedly crossing the map and converging around hubs. The starter does not explicitly plan a safe delivery-plus-return route.

This replay is the first visual/data reference for Phase 2's battery reserve and route-safety work.

## 5. Starter bot — source audit and measured weaknesses

These findings combine static source review with the actual baseline measurements.

| Area | Existing starter behavior | Measured finding / later opportunity |
|---|---|---|
| Fleet drafting | Fixed RUNNER / SCOUT / HEAVY cycle with SCOUT fallback | Fleet composition is not adapted to map demand or geometry |
| Task selection | Greedy priority and reward selection | No deadline-feasibility or full-trip value calculation |
| Loading | One order per load | No payload-aware multi-order batching |
| Battery | Fixed 40% return threshold | 8–10 crashes per map; return threshold does not ensure hub reachability |
| Routing | Direct target/hub movement | No explicit wind-, storm-, surge- or NFZ-aware waypoint planning |
| Perishables | No freshness-aware planning | 12 of 38 Cold Chain deliveries were late; freshness needs to influence task value |
| Recon | No explicit recon-zone targeting | 1/1 zones were scanned on three maps, apparently incidentally rather than by a deliberate policy |
| Charging | Simple nearest-hub behavior | No blackout-aware hub choice or fleet pad coordination |
| Relays | No UNLOAD strategy | Cannot deliberately exploit hub-to-hub transfers |
| Coordination | Basic per-drone greedy choices | No multi-drone route, congestion or charging coordination |

### Main strategic conclusion

**Safety is the first priority.** Every map received 0/125 fleet-safety points. The starter crashed 8–10 drones per map while recording zero NFZ violations and zero invalid actions. Therefore, the largest baseline failure is battery/crash management, not API correctness or restricted-zone behavior.

The weakest map is Frontier Relay: 100.22 points, 15/145 deliveries and 10 crashes. It must receive special attention during later tuning, but the controller must still generalize to private maps.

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
- Safety, early delivery, recon, freshness and energy efficiency all contribute to score.
- The 3–5 minute video must use the team's own voice or clear captions; AI-generated voiceovers are prohibited.

See `docs/RULES_AND_SCORING.md` for formulas, exact physics, map conditions and the full video rubric.

## 8. Frozen baseline and future regression use

The permanent machine-readable baseline is `benchmarks/phase1-baseline.json`. Use it as the comparison reference for Phase 2 and later controller versions.

The original starter bot is identified by Git blob SHA `9e96fda0a68e53c2136dd7a150bb7bf052b95383`. The Phase 1 benchmark script verifies this SHA and refuses to relabel a later controller as the starter baseline. Its GitHub Actions workflow is manual-only so ordinary Phase 2 bot changes do not rerun or overwrite the frozen Phase 1 baseline.

The workflow is `.github/workflows/baseline-regression.yml`. The run artifact contains the full preflight log, structured report, Markdown report, replay run log and replay JSON.

## 9. Phase 1 completion gate

- [x] Original starter controller audited and preserved unchanged.
- [x] API, action formats, sandbox and runtime constraints reviewed.
- [x] Scoring model, aggregation and final-round weights reviewed.
- [x] Viewer v2 replay generated and inspected.
- [x] One-command benchmark, metrics parser, JSON/Markdown reporting and evidence capture implemented.
- [x] Four public maps passed security, sandbox, fleet, timing and determinism checks.
- [x] Measured baseline committed to `benchmarks/phase1-baseline.json`.
- [x] GitHub Actions artifact uploaded and retained.

**Phase 1 is complete. Phase 2 can now begin using this measured baseline.**
