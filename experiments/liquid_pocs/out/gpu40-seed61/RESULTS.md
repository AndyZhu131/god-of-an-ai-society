# Fresh seed-61 A/D GPU benchmark

Both modes settled the same 40-round horizon from initial-world SHA-256 `935a55a7fad849fbca1a2e9ee3a30fde2e138d5c6d18d91a934dbf6daf8df5ff`. D ran first and its 40 world hashes matched the corresponding prior D journal. Its parameter and live recurrent-cell input tensors were on CPU. A used the original Gemma4:12b hybrid settings and completed without timeouts or retries. A's last resident died in round 40. D still had two active residents when the requested horizon ended.

D used essentially the observed desktop GPU baseline while A used an additional 8,739 MiB on average and drew about 169 W during play. This is direct evidence for the GPU budget on this machine. Any conclusion about general decision or survival quality is limited to one paired seed and a small matched decision panel.

## Resource results

| 40-round game phase | A · Gemma hybrid | D · CPU CfC |
|---|---:|---:|
| Measured wall time, including all decisions and round journals | 292.925 s | 2.205 s |
| Sum of settled round processing times | 292.188 s | 1.359 s |
| GPU samples inside phase | 2,667 | 20 |
| Device utilization mean / peak | 76.33% / 100% | 0% / 0% |
| Used VRAM mean / peak | 9,937.75 / 9,940 MiB | 1,199 / 1,199 MiB |
| VRAM mean / peak increase vs the baseline mean | 8,738.75 / 8,741 MiB | 0 / 0 MiB |
| Device power mean / peak | 169.24 / 189.01 W | 6.68 / 6.72 W |
| GPU temperature mean / peak | 64.58 / 72 °C | 41 / 41 °C |
| Integrated device energy | 49,572.72 J · 13.7702 Wh | 14.74 J · 0.00409 Wh |
| Device energy per settled round | 1,239.32 J | 0.368 J |
| Device energy per delegated decision | 262.29 J | 0.071 J |
| Total decisions / delegated decisions | 603 / 189 | 642 / 208 |
| Game wall per round / per delegated decision | 7.323 s / 1.550 s | 55.14 ms / 10.60 ms |
| Actual delegated call mean / p95 | 1.539 s / 1.950 s | 0.441 ms / 0.706 ms |
| Python CPU time / sampled working-set peak | 1.453 s / 226.03 MiB | 1.469 s / 224.79 MiB |
| LLM calls / prompt tokens / generated tokens | 189 / 317,953 / 10,916 | 0 / 0 / 0 |
| Model timeout / retry / invalid responses | 0 / 0 / 0 | 0 / 0 / 0 |

The normalized energy divides total game-phase device energy by the indicated count, including device activity during deterministic decisions and idle gaps. It does not attribute that energy to individual model calls. A's 292.925-second game phase includes 288.36 seconds reported by Ollama for the model responses. The game phase wall was about 133 times longer and its integrated board energy about 3,364 times larger. This ratio includes the runs' different durations. It measures device energy for the 40-round workload and does not measure total workstation electricity or process-specific power. Python CPU and working set exclude Ollama and the NVIDIA sampler subprocess. The same host process ran both modes and can retain allocated memory between them.

Both three-second baselines averaged 1,199 MiB and 0% utilization. D's baseline power averaged 6.72 W and A's averaged 6.71 W. `/api/ps` had no loaded models in either baseline. No unload was needed. The RTX 4070 reported 12,282 MiB under WDDM, and `nvidia-smi` listed no compute application in its before and after snapshots. That process view cannot rule out other device activity. D's 20 in-phase samples at 111 ms median cadence give a short-window estimate. The idle-adjusted difference of about −0.08 J is within idle variation, so it gives no useful positive incremental GPU estimate for D. A's corresponding idle-adjusted estimate was approximately 47,606 J or 13.22 Wh.

A's separate cold-load phase took 3.855 s and used 108.10 J, or 0.0300 Wh, at 28.04 W mean and 45.16 W peak. Its two-second post window averaged 9,938 MiB and 96.01 W as the GPU settled. D's post averaged 1,199 MiB and 6.70 W. Ollama's `/api/ps` separately reported 1,085,926,276 `size_vram` bytes after cold load and 1,145,716,079 after play, at 4,096 context. These allocation figures differ from NVIDIA's device-wide readings. All GPU values in the table and VRAM changes come from NVIDIA device telemetry.

The persistent sampler requested 100 ms. Actual median cadence in play was 110 ms for A and 111 ms for D. Across the file there were 2,815 valid timestamp rows, zero rejected rows and zero N/A samples in the measured phases. No phase had a gap over 350 ms. The trapezoids span both play intervals at 100% time coverage. UTC game intervals were 2026-11-27 01:27:37.772–01:27:39.977 for D and 01:27:48.915–01:32:41.833 for A. Raw NVIDIA timestamps are local and the stored phase markers use UTC epoch seconds.

## Outcomes and attribution

| Settled result | A | D |
|---|---:|---:|
| First-pass legal | 603/603 | 642/642 |
| Active residents at round 10 / 20 / 30 / 40 | 20 / 16 / 7 / 0 | 19 / 19 / 8 / 2 |
| Energy-deprivation / natural-lifespan deaths | 8 / 16 | 5 / 17 |
| Deprivation events | 39 | 35 |
| Contested resource draws / energy claims | 62 / 56 | 37 / 54 |
| Contested outcomes on delegated / deterministic routes | 29 / 89 | 11 / 80 |
| Direct gifts on delegated / deterministic routes | 38 / 44 | 86 / 62 |
| Diplomatic aid / deposits / joint production events | 0 / 31 / 109 | 21 / 35 / 111 |
| Pact offers / completed pacts | 1 / 0 | 4 / 1 |
| Joins / newly founded groups / research | 11 / 0 / 1 | 12 / 1 / 2 |
| Distinct resident / council action kinds | 6 / 3 | 7 / 4 |
| Redundant council choices | 33/36 | 2/29 |

The action-grounding screen averaged 1.945/2 for A and 1.997/2 for D. Legal or feasible choices can still lose allocations. Both policies inherited the same deterministic NPC route for R01–R04. Each died from energy shortage in round 7 after contested claims. The other A energy-shortage deaths were R21 (`E00245`), R16 (`E00318`), R17 (`E00320`), and R18 (`E00335`). D's remaining energy-shortage death was R17 (`E00324`). A's last resident, R24, died by natural lifespan expiry at round 40 (`E00650`). D ended the measured horizon with R23 and R24 in Ark. Route-level counts distinguish actions selected directly by a model from deterministic choices. Closed-loop trajectories changed stocks, leaders and later legal lists, so the difference in deaths cannot be assigned to the model alone.

## Matched choice and memory evidence

The bounded panel used nine cases in three periods, two A-origin and one D-origin per period. Matching supplied the exact same visible candidate card for both policies and replayed D's prior frames. Three new A calls ran after GPU measurement. The nine pairs chose different action IDs. The independent screen flagged three A choices and two D choices as redundant. A's reasons were stored separately from D's ranker inputs and scores. The panel is structured around roles and candidate counts and cannot establish population-level reasoning quality.

- **A used concrete evidence in round 11.** R14 correctly cited R17's visible one food and zero energy and transferred a food unit (`E00243`). On the same card D ranked joining Mutual Aid higher. The gift was useful and did not directly supply energy. One reason can be grounded without resolving the underlying bottleneck.
- **A used stock evidence on the D round-4 card.** R13 had eight food. Gemma chose to welcome a newcomer without spending that food. Direct sharing, chosen by D and observed to settle (`E00072`), helped an existing resident. Welcoming was a contested counterfactual on that card. Both preferences were feasible.
- **A could repeatedly miss that a policy was already in force.** On the A round-10 and round-13 council cards A described opening relief. Eligibility was already open and outsider shortages were zero. Neither choice created a new event. D's counterfactual aid would spend a reserve unit. This is a distinction between plausible-sounding prose and a state change.
- **D could also select a no-op.** On the D round-37 council card, D set dues to their existing zero. A proposed switching member-only reserves to open and correctly described member priority. There was no immediate outsider shortage, so the value of that policy change was prospective.
- **Memory changed D's local ranking.** Resetting prior hidden state on the same frames changed 18 of 208 delegated top choices. At round 10 it changed the ranking from a pact offer to immediate aid. The actual D offer (`E00212`) was reciprocated (`E00273`), forming a pact (`E00274`). D also founded a group in round 16 (`E00338`) and recorded two research events in round 4 (`E00060`, `E00061`). A completed one research action at round 1 (`E00002`) and no pact. The memory ablation keeps the trajectory fixed and cannot measure the eventual effects of playing with reset memory.

The board measurements make D the lower-GPU option decisively for this experiment. The outcome differences favor D on cooperation and survival for seed 61, and the matched cases show credible decisions and misses on both sides. General survival or reasoning advantages remain unestablished. All 94 relevant tests passed before measurement. The two 40-round journals, their checkpoints, the raw GPU samples, and the comparison report were cross-checked after both runs.
