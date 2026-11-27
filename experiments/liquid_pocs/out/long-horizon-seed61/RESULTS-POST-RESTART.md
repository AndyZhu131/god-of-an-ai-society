# Seed-61 A/D follow-up after the approved service restart

A resumed from zero settled rounds and failed at the first round-1 council choice. D's 30-round checkpoint and round-44 terminal trajectory remain the only settled long-horizon results. The seed-61 initial-world hash agrees between modes. The 30-round checkpoint is a prefix of each trajectory toward the 100-round target.

## Resume and failure

The desktop reported a 4.38-second load-only warmup after restarting the portable service with Gemma4:12b at 4,096 context. The restart clock time was unavailable. The resumed runner recorded its own 0.01675-second warmup in `A/warmup-003.json`, written at 2026-11-27 01:10:48.781 UTC. Ollama reported Gemma loaded at 4,096 context during the attempt.

The round-1 attempt file opened at 01:10:48.786 UTC. The failure was written at 01:11:48.845 UTC after a 60.119-second session. R01, acting for the Last-Light Mutual Aid Society (`F-MUTUAL`), had 12 legal council choices. An offline interception of the first outbound request reproduced the original Gemma configuration and preserved the full card. The production policy exhausted three 20-second attempts, including two transport retries. It received zero model responses and returned no decisions or tokens. The error was `RetryableModelError` with `Ollama 请求超时（20 秒）。`.

`A/failure-003.json` and the empty `A/attempt-001-03.jsonl` record the new attempt. SHA-256 checks confirmed preservation of both earlier failures and partial attempts, their warmup records, and the two corrected D checkpoints. The separate desktop restart artifact, the runner warmup, and the third failure each record their own observation or timing.

## What the durable journals support

| Measure | A at both targets | D at round 30 | D at the 100-round target |
|---|---|---:|---:|
| Settled rounds | 0, generation timeout | 30 | 44, no active residents |
| Active residents | No settled observation | 8 | 0 |
| Legal on first pass | No settled decisions | 589/589 | 649/649 |
| Contested outcomes | No settled outcomes | 88 | 91 |
| Deaths from energy shortage | No settled events | 5 | 5 |
| Deaths from natural lifespan | No settled events | 11 | 19 |

D settled round 30 at 00:56:43.754 UTC and round 44 at 00:56:44.163 UTC. These are durable round file write times. The checkpoint summaries were repaired offline later. The last resident, R24, died from natural lifespan expiry (`E00771`). The run ended after the engine reported zero active residents. The 100-round target report records the earlier terminal event.

The prior-memory ablation changed 18 of 209 delegated choices across the recorded D history. One such flip favored a pact offer (`E00212`), which was reciprocated and settled as a pact (`E00274`). The measured margin was small. Station claims by the deterministic route also repeatedly failed for four residents with no energy, and all four died in round 7. Action legality and grounded candidate effects leave room for costly coordination failures. These observations describe D's one seed. An effect on survival from the learned policy, or a difference in decision quality versus A, remains unmeasured.

The independent panel retains the three history-matched D contexts from rounds 4, 13, and 37. A supplied no panel responses. The exhausted council requests provided a concrete generation failure, so no further panel generation was requested. The checkpoint comparisons, timestamped run report, and reconstructed request are separate from the pre-restart artifacts.
