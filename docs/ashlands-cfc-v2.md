# Ashlands CfC v2 validation

**Recommendation. Keep `cfc-v1` as the production default and leave v2 opt-in.** V2 learns to use current traits, history, and directed recipient ties. The fixed probes still found gaps in how often those effects change a decision. The pressure run measures how the two policies behave under the same rules and seed, with different subsequent populations and candidate menus.

## Model and settlement

- The character template holds immutable core compassion, generosity, and integrity. The character's explicit current values can move independently on the 0–2 scale. Each resident has a separate eight-value CfC state with one update per round boundary. An arrival's first update uses one elapsed step. Both decision windows reuse that resident's boundary state. Model parameters stay fixed during play.
- V2 projects core and current traits, adaptability, food and energy buffer pressure, affiliation, and six signed or role-specific evidence channels. The legal candidate effects include separate resource gains and costs, benefit, relief, need, commitments, and directed trust, affinity, and obligations where the card and boundary permit them. A recent observed personal gift can contribute to an obligation feature. Missing ties are neutral. The actual card still determines legal actions and the deterministic shortlist.
- Settlement reads the original event audiences through observed memory. Named recipients learn at full base strength. A witness starts at 0.25 and an affected group member at 0.55. A verified account supplies witness evidence when delivered. Claims supply none. The current round's evidence and evolved traits first reach CfC at the next boundary. The preexisting council and resident windows retain their order and the legal effects of council settlement.
- The experience config starts from the v1 step of 0.08. Each trait aggregates signed evidence once per round, multiplies by adaptability, and applies resistance of `1 + 0.6 × distance from core` to movement away from core. The per-round limit is `0.08 × min(1, adaptability)` and the absolute range is 0–2. Existing directed affinity and trust updates still happen where the engine originally applied them. [Experience config](../scenarios/ashlands/experience_v2.json)
- Gifts primarily affect generosity and can also affect compassion. Receiving reserve support under the charter or witnessing fulfilled pacts can reinforce integrity. A reserve breach can erode affected members' integrity. Personal deprivation can raise compassion while contributing mild negative history evidence. Credibility uses the observer's pre-round tie and affiliation. A giver receives no learning credit for its own gift. Round-start eligibility prevents settlement arrivals from inheriting the earlier events.
- The checkpoint sidecar is tied to an exact settled world, model digest, and schema version. V2 records the explicit experience configuration in the world fingerprint. The default keeps the original v1 event policy, v1 model, and v1 sidecar format.

## Training and controlled evidence

The 3,195-parameter CPU fit used PyTorch, NumPy, and a shared ncps CfCCell. The synthetic teacher balances survival costs and opportunities, recipient welfare, need, ties, and commitment costs or benefits. The auxiliary targets decay over elapsed time and respond to repeated support, harm, fulfilled commitments, and breaches. Generosity lowers the effective cost of assistance, compassion emphasizes relief and need, and integrity emphasizes agreements. Training varies paired inputs and uses development and test splits separated by trajectory family, generation seed, cost grids, and event run lengths. The same fixed 55-epoch schedule reproduced the shipped checkpoint bytes. No pressure log enters the teacher or training data. [Feature and training manifest](../society/model_assets/cfc-v2.json)

| Teacher fit | Menus | Top-choice agreement | Agreement when utility gap ≥ 0.08 |
| --- | ---: | ---: | ---: |
| Train | 4,096 | 97.22% | 99.72% |
| Development validation | 768 | 96.35% | 99.69% |
| Synthetic test | 768 | 96.74% | 100% |

The synthetic test selected assistance as the teacher's top choice in 41.54% of its menus. Test centered utility MAE was 0.02319 and mental target MAE was 0.01845. These numbers measure fit to a designed preference function. Behavioral validity is assessed separately on authored probes and remains limited to the tested game conditions.

The independent probes used the same named effects for each model, projected into its versioned schema. They fixed expected choice changes and minimum score-margin shifts before evaluation. The thresholds were 0.04 for general directional changes and 0.08 for the main history and trust-plus-obligation comparisons. V2 passed 16 of 20 checks and v1 passed 8 of 20. The JSON records the cases, scores, actual selections, and every predicate.

| Fixed probe | V1 | V2 |
| --- | --- | --- |
| Low versus high generosity in the fixed food tradeoff | Chose keep in both. Help margin −0.674 to −0.398. | Chose keep in both. Help margin −0.791 to −0.259. |
| Low versus high compassion for emergency help | Keep → help. Margin −0.668 to +0.645. | Keep → help. Margin −1.007 to +0.228. |
| Low versus high willingness to honor a costly commitment | Break → keep. Keep margin −0.369 to +0.254. | Break → keep. Keep margin −0.685 to +0.309. |
| Low-generosity resident with expensive versus low-cost assistance | Keep → help. | Keep → help. |
| Core fixed, current generosity rises with no positive history | Help margin stayed at −0.651. | Help margin moved from −0.748 to −0.595. |
| Same final context after negative, neutral, and positive histories | Keep in all three. Help margins −0.480, −0.481, −0.511. | Keep in all three. Help margins −0.803, −0.509, −0.311. |
| Reversal and recovery following repeated opposite evidence | Failed the minimum margin shifts. | Passed both. Help margin −0.709 after reversal and −0.362 after recovery. |
| Fixed tie, then add trust and a prior obligation to one recipient | Remained tied at 0.24500 and chose A. | Chose B, 0.54296 versus 0.01379. Neutral scores tied exactly. |
| Matched adaptable and steadfast profiles | Adaptability did not give the predicted wider history response. | Positive-to-negative margin spans were 0.537 and 0.371. |

The four missed v2 checks were the generosity choice flip, minimum generosity-by-scarcity interaction, matched positive-versus-negative history choice flip, and controlled reset choice flip. The scarcity margin penalty was 0.570 for the lower-generosity profile and 0.536 for the higher-generosity profile, a difference of 0.034 against the fixed 0.04 gate. Resetting only prior hidden state equalized the positive and negative history scores for the matched context. Both reset cases still chose keep. A separate engine test verified that repeated real gifts moved the explicit trait farther for an adaptable resident and that a group breach could lower integrity before fulfilled charter support reversed part of the loss. [Fixed probe results](../ashlands_cfc_v2_controlled.json)

## Seed-61 pressure run

Both journals ran 100 rounds with the same population, resource, faction, and eligibility settings. The v2 run finished with 41 residents, compared with 47 on v1. Both reached 50 and stayed within the combined active-plus-reserved cap. V2 averaged 44.62 active residents and v1 averaged 43.99. V2 admitted 147 scheduled and 17 random arrivals, compared with 151 and 5. Both ran on CPU with zero LLM calls and zero forced NPC decisions.

| Measure | V1 | V2 |
| --- | ---: | ---: |
| Legal decisions | 4,424 / 4,424 | 4,477 / 4,477 |
| Resident decisions, delegated to CfC | 2,207 / 4,372 | 2,678 / 4,441 |
| Council decisions | 52 | 36 |
| Gifts per 100 resident decisions | 40.87 | 17.65 |
| Produce per 100 resident decisions | 28.52 | 29.59 |
| Join per 100 resident decisions | 0.73 | 0.11 |
| Share when offered share plus a nonshare action, current generosity ≤ 0.8 | 450 / 486 (92.6%) | 117 / 264 (44.3%) |
| Same condition, current generosity > 1.2 | 311 / 330 (94.2%) | 255 / 622 (41.0%) |
| Exact recipient ties at the chosen score, all neural gifts | 998 / 1,573 | 312 / 633 |
| Neural decisions where the active generosity input differed from the card's current trait | 543 / 2,207 | 0 / 2,678 |

The conditional rates use the actual delegated menu and the generosity recorded at admission. The v2 high-generosity rate fell below its low-generosity rate on this trajectory. The two groups faced different menus and social conditions. Within initially low-generosity neural givers, 463 of 537 v1 gifts and 126 of 144 v2 gifts occurred with current generosity at or below 0.4. Of those still-low gifts, 361 v1 and 116 v2 were given before receiving a personal gift in an earlier round. The counts after receipt were 102 v1 and 10 v2. Across the whole initially low group, the before/after counts were 361/176 and 119/25. A low-generosity resident can still help because relief matters, food is abundant, or the recipient is a trusted group member or prior helper.

V1 logged 659 generosity increases across 80 residents. R26 first gave in round 11, then received 22 gifts in round 25 and gained 1.6 generosity through 20 immediate updates. V2 logged 575 generosity increases across 110 residents and 342 compassion increases across 114. Every v2 step met the adaptability-scaled cap and each trait changed at most once per resident per round. The largest simultaneous receipt was 36 gifts in round 83. The recipient's generosity changed once, from 1.960 to 2.000. V2 had no integrity changes in this trajectory. The game recorded no reserve breaches or fulfilled pact transfers in the run. The opposing integrity effects were exercised separately in regression fixtures.

V2 had 784 gifts, two pacts, 30 joint-production bonuses, and five joins. V1 had 1,787 gifts, three pacts, 267 joint-production bonuses, and 32 joins. The original organizations lost their last members by round 48 on v2 and round 87 on v1. A new v2 group appeared in rounds 97–99. Both runs ended with no surviving group. V2 also had more legal contention losses, rising from 233 to 1,164. Resource contests increased from 51 to 621, energy denials from 182 to 543, and energy-shortage deaths from 17 to 31. This run shows a shift toward contested resources and weaker organization continuity. Legality alone establishes neither decision quality nor social resilience.

Both 100-round runs replayed to identical cards, choices, scores, outcomes, final worlds, and reloaded checkpoints, excluding elapsed-time fields. At rounds 10, 25, 50, 75, and 100, the sample used delegated residents with at least eight boundary updates. V1 changed 0 of 94 choices when its prior hidden state was reset on the native v1 trajectory. On 120 matched v2-trajectory menus, v1 and v2 chose differently 74 times. A prior-state reset changed 2 v1 choices and 3 v2 choices while preserving elapsed time and the admitted inputs. All three v2 changes moved from collecting to producing. Their original score advantages were 0.010–0.017. The older 40-round D run changed 18 of 208 sampled choices. These ablations show a decision effect in some menus and limited influence on the tested pressure sample. [Compact metrics and matched scores](../ashlands_cfc_v2_population_pressure_seed61_rounds.json)

| Time scope | V1 mean / p50 / p95 | V2 mean / p50 / p95 |
| --- | ---: | ---: |
| Engine and model per round | 33.92 / 34.09 / 48.82 ms | 35.74 / 35.90 / 47.85 ms |
| Round including report write | 1.053 / 1.017 / 2.063 s | 0.982 / 0.944 / 1.971 s |
| All decisions | 0.247 / 0.241 / 0.560 ms | 0.332 / 0.294 / 0.922 ms |
| Delegated resident decisions | 0.389 / 0.354 / 0.665 ms | 0.490 / 0.387 / 1.017 ms |
| Program resident decisions | 0.103 / 0.091 / 0.179 ms | 0.094 / 0.086 / 0.158 ms |
| Council decisions | 0.184 / 0.163 / 0.315 ms | 0.250 / 0.235 / 0.378 ms |

V2 spent 3.574 s in the engine and model, 94.627 s on per-round report generation and I/O, and 101.885 s end to end. Process CPU time was 92.344 s, with a peak working set of 1,377.4 MiB (1.35 GiB). The historical v1 pressure run took 3.392 s for engine and model, 101.835 s for per-round reporting, 109.19 s end to end, and about 1.34 GiB of peak working set. These are individual runs on different trajectories. Report time includes the existing cumulative JSON and HTML writes. Two earlier attempts stopped on Windows file locks, and a completed development run preceded the first-step fix for late arrivals. The final run uses a bounded retry around atomic replacement. Those earlier journals remain separate. [Final raw v2 journal](../ashlands_cfc_v2_pressure_seed61_complete/ashlands_cfc_v2_population_pressure_seed61.json) · [V2 checkpoint](../ashlands_cfc_v2_pressure_seed61_complete/ashlands_cfc_v2_population_pressure_seed61_state.json) · [Final v2 process and GPU measurements](../ashlands_cfc_v2_pressure_seed61_complete/process.json)

| Device measurement | 40-round A | 40-round D | V2 seed-61 pressure |
| --- | ---: | ---: | ---: |
| Measured interval | 292.925 s | 2.205 s | 101.885 s end to end |
| Mean GPU utilization | 76.3% | 0% | 12.03% |
| Peak GPU memory | 9,940 MiB | 1,199 MiB | 2,110 MiB |
| Mean GPU power | 169.24 W | 6.68 W | 9.84 W |
| Integrated GPU energy | 13.77 Wh | 0.00409 Wh | 0.278 Wh |

A and D are the older controlled 40-round runs. The v2 column spans the engine and report process and uses the same device sampler. The GPU already averaged 9.08% utilization and 9.98 W before the run, and 12.97% and 9.76 W afterward. Device readings include desktop and other activity. The CPU Torch build and model identity establish CPU inference. GPU device readings cannot attribute energy to the model or measure workstation energy. No GPU sampling was collected for the historical 100-round v1 pressure run. [40-round GPU benchmark](../experiments/liquid_pocs/four_way/GPU_BENCHMARK.md) · [Historical pressure report](ashlands-population-pressure.md)

The production suite ran 203 tests, with 202 passing and one loopback test skipped because the sandbox denied the socket. It covered the preserved v1 world and decision hashes, version mismatch and reload checks, frozen legal inputs, neutral and private ties, own-event and duplicate exclusion, repeated negative experience, witness weighting, caps, and late arrivals. [Production test log](../ashlands_cfc_v2_production_tests_final.log)

## Reproduction

From the workspace root, use the existing CPU environment. These commands use new output paths.

```bash
./.venv/Scripts/python.exe -X utf8 -m experiments.cfc_v2_train --out-dir ashlands_cfc_v2_weights_repeat
./.venv/Scripts/python.exe -X utf8 -m experiments.cfc_v2_validate --out ashlands_cfc_v2_controlled_repeat.json
./.venv/Scripts/python.exe -X utf8 -m experiments.cfc_v2_pressure --out-dir ashlands_cfc_v2_pressure_repeat
./.venv/Scripts/python.exe -X utf8 -m experiments.cfc_v2_pressure_analysis \
  --v1-report ashlands_cfc_population_pressure_seed61.json \
  --v1-state ashlands_cfc_population_pressure_seed61_state.json \
  --v2-dir ashlands_cfc_v2_pressure_repeat \
  --out ashlands_cfc_v2_population_pressure_seed61_rounds_repeat.json
./.venv/Scripts/python.exe -X utf8 -m unittest discover
```

The pressure wrapper runs the ordinary batch CLI with `--backend cfc --cfc-version cfc-v2 --factions --agents 20 --seed 61 --rounds 100 --resource-config scenarios/ashlands/resource_points_pressure.json --experience-policy scenarios/ashlands/experience_v2.json --no-view --no-codex`. It starts with 20 residents, caps active plus reserved population at 50, and admits up to five scheduled newcomers every three rounds toward 50. All initial residents and newcomers are CfC-eligible. The established hybrid router still answers singleton menus in the program.

## Separate follow-up for parallel inference

Batch actions only within each already-admitted decision window. Freeze and validate the council cards, rank that batch, then settle council choices in the established order before constructing resident cards. Rank the resident batch after applying the existing program and NPC routing. Pad variable menus with a mask, retain per-resident memory ownership, and preserve the stable action-ID tie break. Commit scores and effects in the existing order. Compare single and batched execution on the same frozen cards, require identical choices, legality and state hashes, and measure inference separately from report writes. The smoke cases should cover singleton menus, ties, late arrivals, disjoint hidden state, and the boundary between council effects and subsequent resident observation.
