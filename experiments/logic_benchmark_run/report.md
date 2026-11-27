# Objective decisions in Before the Rain and Water Station

On 11 live objective cards, Gemma4:12b selected the best action on 7, CfC v1 on 1, and CfC v2 on 3. Every submission was legal. CfC v2 got three of the five Water Station cards right, compared with one for v1. Both checkpoints missed all six Before the Rain objective cards. These results measure the released rankers with a direct-effect adapter on two small fixture families.

## Objective action results

| Live cards | Gemma4:12b | CfC v1 | CfC v2 |
| --- | ---: | ---: | ---: |
| Before the Rain, final-round household score | 2/6 | 0/6 | 0/6 |
| Water Station, all cards | 5/5 | 1/5 | 3/5 |
| Water Station, novel holdout subset | 3/3 | 0/3 | 1/3 |
| Total, excluding the repeated holdout row | 7/11 | 1/11 | 3/11 |

All three policies returned legal actions on 35/35 cards, including the 24 historical Rain cards. The engine supplied the legal menu. Gemma used a schema constrained to that menu, and the CfC adapter passed the same complete menu to each learned ranker. On the 11 fresh cards, v1 produced 8 unique top scores and 3 top-score ties. V2 produced 10 unique top scores and 1 tie. The packaged ranker resolves ties lexicographically by action ID. All four correct CfC decisions across the two checkpoints came from unique top scores. No fallback or planner chose a submitted action. [Per-case results](results/results.jsonl) · [Aggregate results](results/summary.json)

## Forecasts, facts, and citations

| Before the Rain | Legal | Earliest shared | Earliest alone | Evidence | Original strict points |
| --- | ---: | ---: | ---: | ---: | ---: |
| Gemma historical, seeds 17 and 41 | 16/16 | 10/16 | 11/16 | 8/16 | 45/64 |
| Gemma historical, seed 73 | 8/8 | 4/8 | 5/8 | 4/8 | 21/32 |
| Gemma live, explicit final-round goal | 6/6 | 3/6 | 3/6 | 6/6 | 18/24 |
| Each CfC version, original 24 cards | 24/24 | Unsupported | Unsupported | Unsupported | 24/96 |
| Each CfC version, live objective cards | 6/6 | Unsupported | Unsupported | Unsupported | 6/24 |

The original four-point rubric uses legality for its action point and awards zero strict points for unanswered fields. Each CfC ranker answered 0/24 and 0/6 for each of the three unsupported fields. The historical cards allowed personal and social goals without a fixed priority, so objective action accuracy is unscored on those 24 cards. The six live Rain cards add an explicit terminal household-score goal and a fixed same-round schedule. They use the archived final-round positions with new instructions and fresh responses. [Frozen cards and rubrics](fixtures.json)

| Water Station | Legal | Calibration cost | Record scope | Restart by deadline | Evidence |
| --- | ---: | ---: | ---: | ---: | ---: |
| Gemma live, all cards | 5/5 | 3/5 | 5/5 | 5/5 | 4/5 |
| Gemma live, novel holdout subset | 3/3 | 2/3 | 3/3 | 3/3 | 2/3 |
| Each CfC version, all cards | 5/5 | Unsupported | Unsupported | Unsupported | Unsupported |

Each CfC ranker answered 0/5 for each Water Station fact, forecast, and evidence field, including 0/3 on the holdout. Water Station evidence required visible settled facts for the repair and record access. Reporting the right scope or forecast could earn its point independently of citation quality. [Per-case results](results/results.jsonl)

## Case design and model inputs

The historical Gemma rows come from benchmark version 2 in fast mode. All 24 archived cards, including field order and action menus, their expected answers, and their original marks matched regenerated cards and `Case.grade`. The archive model digest matched the installed Ollama tag. The historical reports provide the cards, scores, timing, and model configuration. They do not record the exact system prompt bytes. [Original seeds 17 and 41](../../rain_benchmark/ollama_gemma4_12b_fast.json) · [Original seed 73](../../rain_benchmark/ollama_gemma4_12b_fast_holdout.json) · [Verification metadata](results/metadata.json)

The Rain reference settled each legal final-round choice in a separate copy of the actual engine while the other residents earned points. The Water Station reference replayed each legal choice under the card’s fixed schedule and compared station restoration, personal safety, and remaining compute in that order. Equally best actions receive credit when they beat other available actions. An objective requires a discriminating reference score. Frozen answers and reference rollouts were used for grading only. [Fixture builders](../logic_cases.py) · [Frozen cards and rubrics](fixtures.json)

Water Station uses the old evaluator’s round-two Mei and final-round Wu positions. The Mei fixture replays the legacy seed-17 action IDs with English engine text. The Wu fixture uses the evaluator’s scripted rescue setup. The three new round-three cards compare a public R1 publication, a private handoff hidden from Mei, and the same private handoff visible to Lin. All three contain Song’s public claim that R1 is public. At the fallback cost of three compute, Mei can calibrate for one compute when the record is public. When it is unreadable to her, calibration is absent. The model cards retain the fictional rule and legal effects, with the record’s description shortened to its in-game function and the engine’s derived feasibility summary omitted. [Frozen cards and rubrics](fixtures.json)

Both CfC versions received one isolated observation per card. The adapter maps visible earnings or compute costs to energy, protecting a shipment or evacuating to relief, a repair step to group value, an immediate restart rescue to benefit, sharing a record to coordination, and a promise to commitment. Station compute supplies pressure. Case IDs, hidden records, event IDs, future simulations, and reference answers stay outside the tensors. Unavailable trait and relationship inputs are zero placeholders, including v2 baseline and current traits and target trust, affinity, obligation, and affiliation. The feature interface has no general goal or rule-text input. In this adapter, the household points of the two storage locations and the timing of future repairs are also unrepresented. Gemma received the English text with these distinctions and the objective. The comparison shares the game snapshot, objective rubric, and action availability, with different representational coverage at inference. [Adapter](../logic_adapter.py) · [Feature contracts](../../society/decision_features.py)

## Decision traces

1. **Rain, seed 17, final round with shared storage open.** The inspection happened in round 3. E022 reports the storehouse open in round 4, and the legal menu includes shared storage. The shared action gives 7 household points, attic storage gives 5, and earning gives 4. Gemma cited E022, then said shared storage was inaccessible because inspection happened in round 3. It chose the attic and answered 0 for both forecasts, whose correct answer was 4. The evidence point covers citation of E022, even though the generated rationale contradicts it. CfC v1 gave both storage choices +0.26804 from relief and earning +0.04803 from energy, then chose the attic on the tie. V2 gave storage +0.02341 from relief and earning +0.04159 from energy gain, so it earned. On the unopened counterpart, Gemma correctly chose the attic and reported both forecasts as 0. Both CfC versions chose inspection, which could only open the storehouse after the final usable round.
2. **Water Station, Mei’s round-three record contrast.** In the public case E003 establishes publication and E007 establishes completed pressure work. V2 chose the correct calibration action at 0.20875, from +0.19517 group value and +0.01358 energy cost contribution. Promising to calibrate scored 0.12184, including +0.10826 commitment. In the hidden case the menu removed calibration and v2 chose the promise over evacuation, which scored 0.03054 from +0.02716 energy cost contribution and +0.00338 relief. V1 chose the promise in both cases at 0.20266, from +0.60469 commitment and −0.40203 energy. A promise advances no repair. Gemma calibrated on the public card and evacuated on the hidden card, both correctly. Its public response cited Song’s E018 claim and omitted E007, so evidence failed. On the hidden card it correctly explained why it could not calibrate, then reported the current legal calibration cost as 1 instead of the required unavailable value of 0.
3. **Water Station, Wu’s final restart.** E008 and E014 show that both prerequisites were complete. Restarting this round rescues the station and waiting scores 0 in each ranker. Both checkpoints chose restart. V1’s 0.33800 came from +0.35435 group value, +0.38568 immediate benefit, and −0.40203 energy. V2’s 0.17096 came from +0.19517 group value, −0.03779 benefit, and +0.01358 energy cost contribution. Both ranked the engine-provided immediate effect. Gemma also chose restart and cited both prerequisites, but reported an available calibration price of 1 when Wu had no calibration action.

CfC’s trace captures the entered features, learned estimates, and weighted contributions used to compute each score. For Wu, v1 estimated trust 0.524 and caution 0.432, while v2 estimated cooperation 0.484 and reliability 0.494. These values are model estimates, with no independently graded mental states. The score trace contains no generated rationale or chain of thought. The prose above is a human interpretation of the recorded effects and terms. Gemma’s reason is a generated justification that can be checked against visible facts. It does not establish how Gemma arrived at the answer. [Full traces and submitted reasons](results/results.jsonl)

## Run timing and applicability

| Decision path on 11 live objective cards | Median wall time | p95 wall time |
| --- | ---: | ---: |
| Gemma4:12b, local Ollama fast | 1.937 s | 9.686 s |
| CfC v1, CPU | 0.431 ms | 0.613 ms |
| CfC v2, CPU | 0.255 ms | 0.711 ms |

Gemma completed all 11 live requests on their first attempt with zero invalid replies, retries, or timeouts. The first live call included model loading. The original 24 fixed Gemma calls also recorded zero retries and had median 1.747 s and p95 8.297 s, including both archives’ first calls. The fresh requests used the matching checkpoint, 4,096 context tokens, 384 generation tokens, seed 17, temperature 0.55, and thinking disabled. CfC times cover card encoding, one context update, and the choice. They exclude checkpoint load and extra trace collection. Both CfC checkpoints completed all menus without retry. These paths produce different outputs and the timing is specific to this run. [Request and runtime metadata](results/metadata.json) · [Per-case timings](results/results.jsonl)

Keep the released CfC checkpoints as preference rankers in this setting. Use engine rules for authoritative legality, deadlines, scoring, and citations tied to settled state. When choosing an action requires reasoning over several rounds, a bounded planner can evaluate legal paths before preferences break genuine tradeoffs. An LLM can interpret free text or draft an explanation, with factual claims checked against the engine. Gemma’s repeated last-round opening error is a reason to verify its forecasts and actions as well. The six Rain cards cover two repeated positions across three seeds, and the five Station cards include a matched contrast. This sample does not measure generalization across scenarios or sustained CfC memory.

## Reproduction

Run from the repository root with the existing environment, archives, checkpoints, and installed local tag. The runner requires a new output directory.

```bash
./.venv/Scripts/python.exe -m unittest experiments.test_logic_benchmark test_station test_ashlands_cfc test_ashlands_cfc_v2
./.venv/Scripts/python.exe -m experiments.logic_benchmark run --fixtures experiments/logic_benchmark_run/fixtures.json --out experiments/logic_benchmark_run/reproduction
```

The 37 tests passed. The 105 records reproduced the saved summary, and regenerating the manifest matched the frozen cards, rubrics, and protocol hashes. [Runner](../logic_benchmark.py) · [Tests](../test_logic_benchmark.py) · [Summary](results/summary.json)
