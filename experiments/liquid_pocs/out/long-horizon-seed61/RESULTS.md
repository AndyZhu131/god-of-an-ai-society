# Seed-61 long-horizon results

D reached the round-30 checkpoint and ended at round 44 under the authoritative zero-active-resident stop. A settled zero rounds because local Gemma requests timed out. Both modes used initial-world SHA-256 `935a55a7fad849fbca1a2e9ee3a30fde2e138d5c6d18d91a934dbf6daf8df5ff`. D loaded the prior weights with SHA-256 `893ecbf54e4c46851d5921a569c1a353c37e55bdd935ce5fc4731d21c12f5bc8`, replayed all 44 rounds, and reproduced the prior four-way seed's first three rounds. The two targets refer to nested checkpoints from one trajectory per mode. The requested horizon stays in the outer loop and metadata. It is absent from the engine calls and observations.

## Checkpoint comparison

| Result | A at 30 and 100 targets | D at round 30 | D at terminal round 44 for the 100 target |
|---|---:|---:|---:|
| Settled rounds | 0, provider timeout | 30 | 44, extinction |
| Active / ever registered residents | No settled observation | 8 / 24 | 0 / 24 |
| Active groups / independent residents | — | 2 / 0 | 0 / 0 |
| Food / energy among active residents | — | 244 / 17 | 0 / 0 |
| Legal first pass / legal final / total | — | 589 / 589 / 589 | 649 / 649 / 649 |
| CfC delegated / deterministic choices | — | 198 / 391 | 209 / 440 |
| Contested resource draws / energy claims | — | 37 / 51 | 37 / 54 |
| Applied / contested / invalid | — | 501 / 88 / 0 | 558 / 91 / 0 |
| Deaths by energy shortage / natural lifespan | — | 5 / 11 | 5 / 19 |
| Direct aid / deposits / diplomatic aid | — | 136 / 32 / 17 | 148 / 35 / 21 |
| Joins / leaves / groups founded | — | 12 / 0 / 1 | 12 / 0 / 1 |
| Pact offers / formed pacts / research | — | 4 / 1 / 2 | 4 / 1 / 2 |
| Leadership changes / confirmations | — | 7 / 6 | 8 / 9 |
| Cumulative settled-round wall | 0 s | 1.336 s | 1.465 s |
| Round mean / p50 / p95, ms | — | 44.54 / 44.11 / 58.14 | 33.31 / 40.73 / 54.39 |
| All decisions mean / p50 / p95, ms | — | 0.306 / 0.172 / 0.723 | 0.289 / 0.163 / 0.708 |
| Delegated mean / p50 / p95, ms | — | 0.640 / 0.493 / 0.825 | 0.623 / 0.473 / 0.807 |

D made no LLM calls, retries, or fallbacks. For its 44 settled rounds the frame and psychology work took 0.110 s, including 0.094 s of recurrent updates. Timed routing and selection took 0.188 s, durable decision writes took 0.809 s, and the residual engine and trace work took 0.359 s. The full D session took 2.488 s including post-settlement publication. `comparison-030.json` and `comparison-100.json` preserve per-round timing, stocks, reserve policy, action kinds per resident, and trust trajectories. D residents used seven action kinds and councils used three at round 30, rising to four council action kinds by the end. The authority logs emit no `mutual_aid`, `betrayal`, `faction_dispute`, or `faction_conflict` events in this trajectory. Direct gifts, deposits, diplomatic aid, and the completed pact are separate logged outcomes.

## Grounded examples and memory effect

- **Early scarcity, rounds 6–7.** R01 through R04 each started without energy and chose `claim` under the unchanged deterministic NPC route. All four were denied in both rounds (`E00129`–`E00132` and `E00163`–`E00166`). Their round-7 energy-shortage deaths were `E00170`, `E00172`, `E00174`, and `E00176`. The action addressed a genuine need and lost under competition. This is a settlement failure the legality and nominal-effect screen cannot detect.
- **Repeated cooperation, rounds 9–13.** R16 observed prior joint-production events `E00195`, `E00202`, and `E00204`. In round 10 D ranked a pact offer to Iron just above one unit of immediate diplomatic aid, about 0.3775 vs 0.3768. Resetting prior memory chose aid on the exact card. The actual offer `E00212` was followed by Iron's reciprocal offer `E00273`, creating pact `E00274`. The engine required both offers. This is an observed commitment and a local memory effect. The small score margin limits confidence in this choice as a general policy property.
- **Late trade-off, round 31.** R10 had nine food and two energy and observed earlier production bonuses `E00669`, `E00671`, and `E00676`. D chose `produce`, which earned a joint bonus (`E00691`), while resetting prior memory chose `share:R21`. Production supported a feasible joint action. Immediate aid was also plausible because the actor was already stocked. Late faction decisions included three redundant `dues:0` selections, so full legality coexisted with weak policy choices.
- **Terminal round 44.** R24 entered with 129 food and six energy, chose `produce` through the deterministic route, and died by natural lifespan expiry (`E00771`). The engine then had zero active residents. The reported active stock of zero reflects the absence of active residents. No additional rounds were manufactured.

Replaying D from the actual prior frames reproduced the recorded candidate scores. Replacing the prior hidden vector with zeros and recalculating the current psychology and ranking changed 17 of 198 delegated top choices through round 30 and 18 of 209 through extinction. This is a local comparison on fixed observed histories. It cannot establish the settlement effects of running a reset controller. Mean learned trust rose from 0.555 at the opening frame to 0.759 at round 30 and was 0.704 in the last pre-death frame. Up to 12.5% of components in a frame reached absolute magnitude 0.95. The state still moved late in the run. The cohort shrank substantially, and the run provides no evidence on repeated betrayal. Authoritative directed trust among active observers averaged 0.054 across 79 recorded links at the end of round 30. The learned signal is on its own scale and averages pre-decision psychology for the active cohort.

The panel preserved three D contexts and replayed the correctly matched state. It contains R13's round-4 resident choice among 20 candidates, R16's round-13 council choice among seven, and R24's round-37 council choice among five. A was unavailable before any settled observations. Its panel entries record the blocker and zero additional requests. The panel shows the D candidates, rankings, and memory-reset alternatives. It supplies no comparative Gemma decisions.

## Ollama blocker and next milestone

The localhost metadata endpoints responded. Ollama reported version 0.40.16, listed `gemma4:12b`, and returned its Q4_K_M metadata. `/api/ps` showed no loaded model during diagnosis. The production fast-hybrid path exhausted three 20-second council attempts in each of the initial and recovery runs, with error `Ollama 请求超时（20 秒）。`. Each session took about 80 seconds including a timed-out 20-second warmup. A separate load-only request timed out after 150.020 seconds. There were six timed-out decision requests, four retry attempts across the two first decisions, no completed model calls, no returned tokens, and no fallback. Both failed attempts and the separate preload are preserved. The requests reached the localhost service. No permission denial was observed.

Treat D as research-only. The causal claim supported here is that the recurrent history can alter its rankings. Observed pact formation and joint production are promising. The episode also contains deterministic allocation losses, attrition, and redundant policy actions. A direct A/D behavioral comparison requires a healthy Gemma runner. Gemma remains useful where an agent must interpret a new verbal constraint, explain a choice, or negotiate in natural language. A falsifiable next D milestone is a preregistered paired test on multiple held-out seeds, with the same routing and an otherwise identical D reset control. Require fewer deprivation events after eligible scarcity decisions without a reduction in round-30 survival, and inspect losses as well as wins on matched decision cards.
