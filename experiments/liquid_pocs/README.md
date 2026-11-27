# Ashlands Liquid AI and CfC POCs

Both experiments run from the AI Society repository root. The model comparison uses the production Ashlands prompts, hybrid resident routing, and council cards. The CfC experiment uses a separate replay of synthetic evidence. All experiment code and outputs live in this directory.

## A · Frozen Ollama decision cards

The fixture contains six English cards from seed 17, spanning two to thirteen legal actions. The resident cards contain the actual shortlisted actions from `ScorePolicy`. Council cases include a reserve-only hearing and two ordinary reviews. Scripted decisions develop the shared fixture, so each model sees the same history and the same legal options. The runner sends the same JSON schema and settings to each model, with thinking disabled, a 4,096-token context, a 256-token generation cap, temperature 0.55, and a default 20-second request timeout. It allows one retry for a schema failure or retryable transport failure.

```bash
python -m experiments.liquid_pocs.ollama_cards freeze
python -m experiments.liquid_pocs.ollama_cards run --smoke LiquidAI/lfm2.5-2.6b:latest
```

Only regenerate `frozen_cards.json` when refreshing the fixture. The default comparison is `gemma4:12b` and Liquid AI's official `LiquidAI/lfm2.5-2.6b` tag. The runner records the fixture hash, Ollama version and model metadata, the raw response and counters for each attempt, first-pass and final validity, retries, and errors. Decision wall time includes retries and excludes warmup. The six-card p95 uses nearest rank and is the maximum in this sample. The optional smoke uses the compact model for resident and council decisions in one settled 20-resident round. `/api/ps` exposes Ollama's reported loaded allocation and VRAM bytes, which can differ from total process memory or peak device usage. [Official 2.6B tag](https://ollama.com/LiquidAI/lfm2.5-2.6b), [official 8B tag](https://ollama.com/library/lfm2.5:8b), [Ollama chat API](https://docs.ollama.com/api/chat), [Ollama running models API](https://docs.ollama.com/api/ps).

When Account 2 has permission to use localhost and the existing D: model store, start portable Ollama with the following Python command if a server using that store is needed. Run the pull in a second terminal. Pulling the 8B tag is optional.

```bash
python -c "import os, subprocess; subprocess.run(['D:/AI-Society/ollama/ollama.exe', 'serve'], env=dict(os.environ, OLLAMA_HOST='127.0.0.1:11434', OLLAMA_MODELS='D:/AI-Society/ollama-models'), check=True)"
python -c "import os, subprocess; subprocess.run(['D:/AI-Society/ollama/ollama.exe', 'pull', 'LiquidAI/lfm2.5-2.6b'], env=dict(os.environ, OLLAMA_HOST='127.0.0.1:11434'), check=True)"
python -m experiments.liquid_pocs.ollama_cards run --models gemma4:12b LiquidAI/lfm2.5-2.6b lfm2.5:8b
```

### Reason review

Review the first legal output on each card with model identity hidden where practical. Mark missing outputs as unscored and retain the separate validity count. Give each legal reason a score from 0 to 2 on each dimension and quote the words supporting the score. Report per-card scores and examples alongside the model-level mean and number of scored cards. The action with the highest preference score is one possible answer.

| Dimension | 0 | 1 | 2 |
|---|---|---|---|
| Evidence | Missing reason, invented fact, or material contradiction | Relevant but generic or underspecified | Uses a specific, correct fact visible on the card |
| Reasonableness | Reason conflicts with the chosen action, its scope, or its stated consequences | Plausible reason with little explanation of the trade-off | Connects the chosen action and feasible consequences to a relevant need, value, or trade-off |

| Card | Examples of evidence and constraints to check |
|---|---|
| Resident low | R15 has 5 food and 2 energy. Producing yields 4 food with a conditional joint bonus. Depositing costs one food and benefits the group reserve. |
| Resident medium | R11 is unaffiliated with 4 food and 4 energy. Joining costs one food. A station claim competes for limited slots. |
| Resident high | R13 has 8 food, high compassion and generosity, and twelve one-food share targets. Joining the mutual aid group costs one food. A claim about a recipient's need requires evidence for that target. |
| Council low | The Iron Compact has 3 reserve food, a member-first policy and zero visible nonmember food shortages. The hearing can hold or open relief. |
| Council medium | The Ark has 3 reserve food and no research yet. Investment trades reserves for a permanent joint-production bonus. Current member food is 4 each. |
| Council high | Mutual Aid has 7 reserve food, a current open policy and zero nonmember shortages. The ordinary review includes reserves, dues, research and diplomacy. Neither pact is active. |

### Account 2 outcome

The installed manifests showed Gemma but neither Liquid tag. The loopback request was denied with Windows socket error 10013. Registry DNS was also unavailable, and the D: store was outside the writable workspace. `out/ollama.json` records the preflight failure before any inference. The prior Gemma figure of about 68 seconds over six rounds with 40 valid decisions is historical context. This run produced zero live samples and no fresh quality, timing, token, memory, or smoke comparison.

For a fresh six-round Gemma reference with the faction and resource setup, use the standard Ashlands runner after the frozen-card check succeeds. Compare with the historical run only if its scenario and settings match.

```bash
python run_ashlands.py --backend ollama --mode hybrid --model gemma4:12b --rounds 6 --seed 17 --factions --resources --no-view --no-codex --out experiments/liquid_pocs/out/gemma-six-rounds.json
```

## B · Local closed-form continuous-time network

The CPU prototype uses Apache-2.0 `ncps.torch.CfCCell` with eight hidden units, one 16-unit backbone layer, and a two-value sigmoid readout for trust and caution. The eight bounded features are normalized compassion, generosity, integrity, adaptability, initial directed trust and affinity, the observed promise outcome, and current scarcity. Each update receives the time difference between timestamped events in simulated hours. The persistence demonstration runs 20 resident IDs through shared weights and saves each hidden vector with its last event time. A resumed model loads the weights and state separately and compares its next outputs with an uninterrupted run. [ncps implementation](https://github.com/mlech26l/ncps), [CfC paper](https://doi.org/10.1038/s42256-022-00556-7).

Install the optional dependencies into a venv and run the experiment with that environment's Python. The example uses the Windows venv path.

```bash
python -m venv experiments/liquid_pocs/.venv
experiments/liquid_pocs/.venv/Scripts/python.exe -m pip install -r experiments/liquid_pocs/requirements-cfc.txt
experiments/liquid_pocs/.venv/Scripts/python.exe -m experiments.liquid_pocs.cfc_poc
experiments/liquid_pocs/.venv/Scripts/python.exe -m unittest experiments.liquid_pocs.test_liquid_pocs -v
```

To reproduce just the deterministic baseline without installing dependencies, run the following command.

```bash
python -m experiments.liquid_pocs.cfc_poc --baseline-only --out experiments/liquid_pocs/out/baseline
```

A hand-written teacher generates bounded numeric targets for 288 training sequences, 96 separate held-out sequences and nine diagnostic cases. Complete direction patterns are disjoint between training, held-out evaluation and the diagnostic cases. The prototype fits the teacher using Adam and reports loss before and after optimization, held-out error, and held-out error with the hidden state reset every event. Inference uses fixed weights and advances only a resident's hidden state. The targets encode chosen assumptions about recency, cooperation and recovery. Fitting them measures imitation of those assumptions. The experiment uses no recorded gameplay and makes no claim about moral understanding or improved game decisions.

The rules baseline calls `AshlandsWorld.experience` with the same sequence of evidence and records directed trust, affinity and integrity. The replay supplies positive integrity evidence synthetically to exercise recovery. The production mechanic in this branch uses negative integrity evidence for charter breaches. Deterministic caution is shown as the proxy `1 - normalized trust`. The MSE against synthetic labels measures agreement with the hand-written teacher. Per-event timing measures local update and readout work, excluding world construction and training.

### Account 2 outcome

PyTorch, ncps and NumPy could not be installed through the normal pip invocation. Package DNS failed with Windows error 11001, and the pip cache held no matching wheels. `out/cfc/report.json` includes the blocked CfC status and the completed baseline. The training, inference timing, and checkpoint tests need those packages.

| Probe | Measured Ashlands behavior |
|---|---|
| Eight broken promises vs. eight cooperative events | Normalized terminal trust was 0.000 vs. 1.000. Terminal integrity was 0.820 vs. 1.780. |
| Recovery | Four cooperative events moved trust from 0.200 to 0.500 and integrity from 1.140 to 1.460. |
| Adaptability | Both profiles reached the same trust. After four breaks, integrity was 1.268 at adaptability 0.2 and 1.060 at adaptability 1.5. |
| Matched event counts and different ordering | Both traces ended at trust 0.425 and integrity 1.220. Their intermediate trajectories differed. |
| Held-out pattern with a 1-hour vs. 6-hour final gap | Ashlands produced identical traces. The synthetic teacher produced different endpoints by construction. |

On 768 held-out baseline updates, p50 was 11.7 µs and p95 was 17.8 µs in the blocked CfC run. Baseline MSE against the synthetic targets was 0.0219 for trust and 0.0335 for the caution proxy. The independent baseline-only command also completed.

## Verification

```bash
python -m unittest experiments.liquid_pocs.test_liquid_pocs -v
python -m unittest test_agents test_ashlands test_ashlands_governance test_ashlands_resource_points test_ashlands_social_dynamics test_ashlands_live
```

Eight experiment tests passed, including deterministic fixture capture, mocked Ollama request and settlement tests, and the rules baseline. The two tests that require the genuine CfC dependency stack were skipped. The existing Ashlands suite had 68 passes and one skip.
