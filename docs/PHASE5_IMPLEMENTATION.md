# Controller acceptance and replay guide

**Passed locally on 28 December 2026.** The tested source is [bot.py](../bot.py). The [acceptance snapshot](../benchmarks/phase5-results.json) includes the controller SHA-256, scores, safety counters, public timing and synthetic results. The engine, runner, scoring code and four official scenarios are unchanged.

## Public results

The comparison uses the most recent integrated controller at [6c84a42](https://github.com/Rafi12234/decode-the-storm/commit/6c84a42070c2b1b05fc0aa3f75267aa207cf48e1). Each scenario ran for 240 ticks. The weighted score uses 70% of the mean plus 30% of the lowest score.

| Map | Previous | Accepted | Change | Delivered | On time | Recon |
|---|---:|---:|---:|---:|---:|---:|
| Valley Ops | 566.28 | 643.45 | +77.17 | 95/145 | 87 | — |
| Gale Corridor | 583.08 | 586.94 | +3.86 | 100/155 | 88 | 1/1 |
| Cold Chain Surge | 572.25 | 610.51 | +38.26 | 103/160 | 94 | 1/1 |
| Frontier Relay | 507.11 | 533.89 | +26.78 | 68/145 | 57 | 1/1 |
| **Weighted score** | **542.16** | **575.76** | **+33.60** | **366/605** | **326** | **3/3** |

All maps passed the sandbox, draft, timing and determinism checks. The public runs had zero crashes, no-fly zone violations and invalid actions. The slowest public totals were 34.96 ms for initialization and 1,125.78 ms for decisions, with a maximum single tick of 19.41 ms on this machine. The respective limits are 5,000 ms, 30,000 ms and 2,000 ms. Runtime depends on hardware and map complexity.

## What changed and why

- **Fleet and turn order.** Draft within the credit and slot limits, retaining heavy capacity on small fleets when possible. Use spare credits for extra coverage. Place Scouts near recon zones, then reverse the draft so a Heavy can unload before a faster receiver loads on the same tick. Initial placements use capacity, crowding, geometry and visible hazards.
- **Deadline accounting.** A drone that loads at tick 0 and flies on tick 1 can deliver at tick 2. The planner used to count extra time at the end of each leg. It now estimates arrival at the edge of the legal radius. It ranks missions by priority-weighted reward, freshness, deadline, early bonus, energy and duration. A docked drone below 70% charge can defer a late job to preserve capacity for new work.
- **Routing.** A direct route is the first choice on clear paths. A* considers detours around interacting obstacles. The drone steers into crosswinds, stops just inside the action radius and checks its displaced step against active or imminent restrictions. The planner allows time to escape a warned area and accounts for storm exposure along the affected part of each leg. It predicts storm motion with the forecast and reflects it at map boundaries.
- **Energy and recovery.** Ordinary missions budget the pickup, loaded flight, delivery, return and a reserve of 20% of capacity or 12 units, whichever is greater. Route energy includes a separate uncertainty margin starting at 18%. A loaded drone can return and charge with its cargo if weather changes. During the final part of a run, a delivery with at most 14 ticks left afterward can instead budget storm-rate hovering plus five units of spare energy, away from visible restricted zones.
- **Long trips and hub demand.** For urgent or critical orders beyond direct range, the bot can plan an intermediate charging stop. It checks both legs and a fallback return, then reevaluates charging and handoffs at the stop. Fully charged idle drones can reposition toward compatible high-value work at a different hub. The original pickup time continues to determine freshness after handoffs.
- **Recon and batching.** Future scans are considered within 24 ticks of activation. A drone can scan from outside a restricted center using its sensor radius. The auction compares both sequences of compatible two-order batches against separate deliveries, with a payload check and a return plan.
- **Runtime.** The controller caches forecasts and routes within a tick. In dense weather it shortens the candidate list, and once the speculative search has evaluated 1,250 edges, later bids use direct routes or decline blocked paths. Committed flights can still search for a detour. All decisions use the configuration and current observations.

## Tests on unfamiliar maps

The local generator creates seven families from scratch in memory. It changes hub positions, order weights, deadlines, weather and blackouts between seeds. These are independent practice cases. The organizers' private scenarios were unavailable.

| Synthetic family | Main challenge | Orders | Seed 0 score |
|---|---|---:|---:|
| Shoestring | 590 credits | 145 | 449.07 |
| Freight | Heavy cargo is common | 183 | 448.91 |
| Single pad | Two hubs with one pad each | 190 | 425.94 |
| Rotating power | Overlapping hub outages | 175 | 525.58 |
| Spokes | Work concentrated at a central hub | 190 | 519.23 |
| Survey | Three overlapping recon windows | 165 | 519.32 |
| Crosswinds | Frequent wind changes, three storms and three restrictions | 205 | 485.91 |

Across 14 seeds (0 through 13), all 98 runs completed, with 126/126 scans and zero crashes, NFZ violations or invalid actions. Seed 0 scored 465.18 using the competition weighting. The lowest individual synthetic score across all seeds was 376.73. These scores cannot predict the official private result.

The main weaknesses are scarce charging capacity, heavy parcels with very short deadlines and long journeys when a central hub loses power. The auction cannot know future orders. A newly revealed restriction can force an unplanned return. Limiting search can miss a feasible detour or a better batch. Keep these trade-offs visible in the presentation.

## Reproduce and freeze

Run from the repository root with Python 3.9 or later. On Linux or macOS replace `py` with `python3`.

```powershell
py run.py --bot bot.py --check --all
py -m unittest discover -s tests -v
py tests/stress_maps.py
0..13 | ForEach-Object { py tests/stress_maps.py $_ }
py scripts/phase5_benchmark.py
py scripts/freeze_submission.py
py run.py --bot submission/bot.py --check --all
```

The first stress command runs seed 0. The loop repeats it as part of the full set. The full suite passed 195 tests including 40 wind variations and the dense 205-order scenario. Consolidated acceptance separately passed 170 focused tests, the frozen reference and score checks, and the 240-frame replay validation. The freeze script checks the accepted digest before copying the controller. Keep the copy unchanged, apply your assigned team code as its filename and submit only that Python file alongside the separate video.

## Four-minute video plan

Use real Viewer footage. Press **V** for presentation mode, **Space** to pause, and the arrow keys to step through a handoff. Use your own voice or written captions. The competition prohibits AI-generated voiceovers. These cues refer to the accepted controller.

```powershell
py run.py --scenario pub_04_frontier_relay --view
py run.py --scenario pub_03_cold_chain_surge --view
py run.py --scenario pub_01_valley_ops --view
```

| Video time | Footage | Talking point |
|---|---|---|
| 0:00–0:35 | Frontier Relay, tick 0 | Explain the 240-tick limit and why a deadline can outweigh distance. The fleet uses 1,050 of 1,100 credits for three Heavies, four Runners and two Scouts. |
| 0:35–1:10 | Frontier Relay, ticks 13–45 | Follow D04_R carrying O007. It makes an intermediate stop, charges at tick 28 with the parcel aboard and delivers on time at tick 45. |
| 1:10–1:45 | Frontier Relay, ticks 25–38 | D08_S reveals eight orders at tick 25. D09_S loads HO004 and HO007 at tick 26, carrying 3.4 kg. Both critical deliveries arrive on time at ticks 35 and 38. |
| 1:45–2:30 | Cold Chain Surge, ticks 90–99 | H1 loses power. D01_H seeks power. At tick 93 D02_H hands O070 to D09_S, which delivers at tick 99 with 72% freshness. Explain how the original cold-chain clock survives a relay. |
| 2:30–3:00 | Valley Ops, ticks 171–176 | Pause at tick 172 to show D02_H unloading O128 before D09_S picks it up on the same tick. The Scout delivers at 176. |
| 3:00–3:35 | Public results and synthetic test output | Explain the worst-map weighting, limited search, safety counters, and why synthetic maps cannot establish the private score. |
| 3:35–4:00 | Frontier Relay final score | Discuss the 68/145 deliveries and the cost of long routes and hub queues. Disclose the AI assistance used for auditing, implementation and test generation. |

Recording the video and submitting through the official channel remain team steps.
