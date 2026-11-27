# Seed-61 long-horizon A/D follow-up

Run from the repository root using the existing workspace venv and local Ollama installation.

```bash
experiments/liquid_pocs/.venv/Scripts/python.exe -X utf8 -u -m experiments.liquid_pocs.four_way.long_horizon --out experiments/liquid_pocs/out/long-horizon-seed61
experiments/liquid_pocs/.venv/Scripts/python.exe -X utf8 -m experiments.liquid_pocs.four_way.long_horizon_analysis --out experiments/liquid_pocs/out/long-horizon-seed61 --panel
```

D runs first with the prior `D_weights.pt` loaded on CPU and frozen. A uses the same `Policies` wrapper and production Gemma fast hybrid path as the four-way experiment. Both modes keep the normal deterministic NPC and single-candidate routing, the legal shortlist, council cadence, resource rules and survival rules. The per-request timeout is 20 seconds, with the existing two schema attempts and up to three transport attempts. Model loading is logged separately from game decisions.

The planned horizon is used only in the runner's outer loop and journal metadata. `AshlandsWorld.advance()` receives no horizon and uses the current tick. The observation builders omit planned length. The unit test checks matching observations, decisions, memory inputs and world hash at a common checkpoint for short and long runs. Round 30 is a prefix of the same trajectory used for the 100-round target. The checkpoints are paired within the seed and do not constitute independent samples. The normal zero-active-resident stop applies before another round begins.

## Durable output and resume

Each mode writes `round-NNN.json` only after the engine settles an entire round. It contains the frozen offered candidates, selected decisions and authoritative outcomes, provider counters, visible-history inputs, elapsed timing and the world fingerprint. `attempt-NNN-XX.jsonl` is flushed and synced after each successful decision. It preserves partial rounds independently of settlement. `checkpoint-NNN.json` stores the full authoritative report at round 30 and at the endpoint. D also saves its recurrent-state file at both boundaries. The standalone analysis replays the journal to verify D's scores and records the same-frame memory ablation.

A recoverable interruption can be resumed with the same output folder. The runner replays completed decisions without inference, checks each settled world fingerprint, rebuilds D's state if required and runs the first unsettled round again. It preserves earlier attempts as separate files. Use one writer for a given output folder.

```bash
experiments/liquid_pocs/.venv/Scripts/python.exe -X utf8 -u -m experiments.liquid_pocs.four_way.long_horizon --mode A --resume --out experiments/liquid_pocs/out/long-horizon-seed61
```

`comparison-030.json` and `comparison-100.json` aggregate outcomes, action kinds by role and resident, provider attempts, timings and per-round trust observations. Before-settlement decision time includes routing and the provider call when delegated. The round wall breakdown includes frame preparation, recurrent updates, synced decision writes, and the remaining engine and trace work. Post-settlement journal publishing and model warmup are tracked separately from settled-round timing. Final `progress.json` records session elapsed time.

The optional panel draws from three fixed periods, rounds 1–10, 11–30, and 31 onward. For A it selects a widest resident shortlist and a narrowest council shortlist per available period. For D it selects a resident context early and a council context for each available later period. Ties follow journal order. Existing A responses are reused on A contexts. D is replayed from all prior frames appropriate to each source. At most three new Gemma decisions are needed on D contexts. The panel records whether an answer was available and compares choices on shared information without affecting settled play. Candidate count is a proxy for complexity. Primary conclusions still depend on actual settled events and the one paired seed.

```bash
experiments/liquid_pocs/.venv/Scripts/python.exe -X utf8 -m unittest experiments.liquid_pocs.four_way.test_long_horizon experiments.liquid_pocs.four_way.test_four_way experiments.liquid_pocs.test_liquid_pocs test_agents test_ashlands test_ashlands_governance test_ashlands_resource_points test_ashlands_social_dynamics test_ashlands_live
```
