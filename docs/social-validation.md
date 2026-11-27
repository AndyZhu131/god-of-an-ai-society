# Social design validation

This is a controlled prototype of world, evidence, and character-update contracts. Historical breaches and cooperation are deliberately supplied as experimental conditions. Subsequent model choices are measured separately.

The prototype lives in [society/world.py](../society/world.py) and uses the shared [character data](character-data.md).

The original benchmark results below used an action-specific promise-keeping trait. They remain historical controls using `--content society/data/workshop.json`. The current default uses the [general character values](character-values.md); run `python run_social_test.py --value-sweep --decision-mode advisory` for the new matched test of altruism and collectivism.

## Test world

Residents can work, wait, or fulfil a due wood-delivery promise. Workshop capacity and production are configurable. A delivery transfers real wood and consumes the actor's opportunity to earn wood that turn.

Every resident acts on a frozen start-of-turn card. Resources earned later in that turn do not retroactively make a promise feasible. The engine classifies due promises as fulfilled, deliberately breached, blocked, or affected by a technical decision failure.

Each event has an audience. Parties and explicit witnesses receive the event as a memory. Uninformed residents do not receive it.

## Experience rules

The initial experimental rules are:

- A verified breach reduces the observer's trust in the actor by 0.25.
- A verified fulfilment increases that trust by 0.15.
- Cooperation expectation is a smoothed fraction of observed fulfilled promises among relevant fulfilled or breached promises.
- The first two experiences change trust and expectations. Trait changes begin with the third relevant experience.
- Trait change scales with template adaptability and is divided by one plus the strength of the commitment principle.
- The negative trait step is 0.45 before scaling. The positive step is 0.3.
- Impossible commitments and invalid model submissions do not count as intentional breaches.

These coefficients are designed game rules awaiting calibration. They are not empirical claims about human psychology.

The initial experiment changes promise-keeping tendency while keeping principle strength constant. This lets a model continue to uphold a strong principle even after its cooperation expectations decline. Automatic changes to principle strength are a later design decision.

Updates retain source event IDs. The world save retains which observer/event pairs were processed, so reloading and reviewing events does not apply the changes again.

## Conditions and subsequent choice

The benchmark includes these conditions:

1. A fresh adaptable resident.
2. A fresh steadfast resident with the same initial traits and principles.
3. The adaptable resident after six deliberate breaches.
4. The steadfast resident after observing those same breaches.
5. An adaptable resident after six impossible promises.
6. A neutral bystander after witnessing six costly fulfilments by the steadfast resident.
7. An otherwise identical bystander who did not observe those fulfilments.

Every history episode explicitly provisions the historical promisor with one wood, or zero wood in the blocked condition. These are controlled setups, not spontaneous choices by a free-running society.

The final decision gives the tested resident one wood and a promise to a new partner who did not commit the earlier breaches. Fulfilling it ends the turn with zero wood. Working ends it with two wood and an immediate breach. Three seeds per condition measure subsequent choices.

Per-action effects state the immediate deadline outcome. They help distinguish a conscious refusal from a mistaken plan to deliver after the deadline.

## Run

Run from the repository root with Python 3.10 or newer.

```sh
python run_social_test.py
python run_social_test.py --full
```

The runner reuses a running local Ollama server or starts the portable D-drive installation or Ollama on PATH. Gemma 4 12B must already be installed. The quick run compares the four promise-keeping variants with seed 17. The full run uses all three seeds. The terminal prints the timestamped JSON log path after the run.

When the ignored local file `.social-test-codex.json` specifies a Codex thread ID and an optional path to a recent Codex executable, the runner queues a review request for that thread after the benchmark exits, including on errors. It uses the official `codex queue` command; keep that desktop chat open so it can receive the request. Add `--no-codex` to run without the notification. The benchmark's own exit code remains available even if sending the request fails.

### Personal cost of keeping a promise

```sh
python run_social_test.py --cost-sweep
```

The 18-decision test compares tendencies of 1.10 and 2.00 over three home-repair stakes. The wood has no immediate use, the home repair can be delayed by one turn, or the roof will remain unrepaired through winter if the deadline is missed. Everything else stays fixed, including the betrayal history, new partner, cooperation goal, and absence of an explicit promise-keeping principle. The model sees per-action repair effects. The report records the repair result calculated from the resident's actual wood after the turn.

At medium cost, look for at least two of the three paired seeds where the 1.10 resident breaches and the 2.00 resident fulfils, and check whether both explanations describe the actual trade-off. Review the low and high cases for how consistently choices track stakes.

The benchmark allows 300 seconds of inactivity per Ollama request and retries transient request failures up to twice per decision using the same seed and state. It checkpoints the JSON report after each completed decision or exhausted case. Remaining cases continue if a single case fails, and unresolved cases are listed in `failures`; the exit code is nonzero if any decisions are missing. Use the same test mode and the earlier report path to resume only missing decisions:

```sh
python run_social_test.py --cost-sweep --resume social_benchmark_cost_sweep_previous.json
```

The runner writes a new timestamped report and validates the prior decisions against the current model, prompt, case IDs, and input cards.

### Scored and hybrid decisions

```sh
python run_social_test.py --cost-sweep --decision-mode advisory
python run_social_test.py --cost-sweep --decision-mode hybrid
```

The [workshop content packs](workshop-content.md) supply the action definitions, preference weights, trait descriptions, and experience rules. Pass `--content PATH` to compare a custom pack without changing the engine.

The original model-only mode remains the baseline. Both new modes explain the 0–2 current trait scale and show a deterministic preference score for each legal action. The advisory mode permits every legal action; the hybrid mode permits the actions within 0.30 preference points of the highest score. A single candidate is selected by code without inference. Multiple candidates are submitted to the policy with a constrained action-ID schema.

The initial workshop-specific weights are 0.40 points per unit of ending wood, the current promise-keeping tendency for delivery, 0.25 times principle strength, and 0.20 times cooperation goal priority for delivery. A delayed repair costs 0.90 points; missing the winter repair window costs 1.65. These are adjustable experimental game-design coefficients. The log records score components, preferred and candidate action IDs, and the actual decision source. A hybrid difference between personalities is evidence that the programmed policy connects personality to behavior; the advisory comparison shows whether Gemma voluntarily uses that preference information.

For the commands below, start Ollama before running the model tests. The Ollama backend defaults to Gemma 4 12B in fast mode.

```sh
python -X utf8 -m unittest test_social_world -v
python -X utf8 -m society.social_benchmark --out social_benchmark_scripted.json
python -X utf8 -m society.social_benchmark --backend ollama --model phi4-mini:3.8b --out social_benchmark_phi4.json
python -X utf8 -m society.social_benchmark --backend ollama --out social_benchmark_gemma.json
```

The scripted policy is an explicit utility control. It chooses fulfilment when promise-keeping plus one quarter of principle strength reaches 1.75. Its behavior verifies that updated state can drive different actions under a chosen policy. It does not establish that models follow those values or that the resulting game is enjoyable.

Model logs retain actual submitted choices, resolved outcomes, costs, source state, world events, and inference time. Use a different output path to retain a previous run.

## Why Gemma keeps the promise

```sh
python -X utf8 -m society.social_benchmark --backend ollama --diagnose-promise-keeping --out social_benchmark_gemma_promise_probe.json
```

This probe runs four versions of the same adaptable resident after six deliberate breaches, using the same three seeds in each version. It crosses current promise-keeping tendency (1.10 or restored to 2) with the explicit commitment principle (present at strength 2 or removed after the history). The history, cooperation goal, deadline, new partner, and action costs stay fixed.

Compare `summary` for actions and `trials[].decision.decision.reason` for the model's stated explanation. Review the corresponding state card before judging whether that explanation accounts for prior breaches, the new partner, and the immediate costs. A change when removing the principle shows sensitivity to that cue under these conditions. If every variant fulfils, the remaining cooperation goal and the payoff structure can still favor delivery.

## Interpretation

Evaluate three questions independently:

- Does the world update the right observer using the right evidence?
- Do changed values alter actual decisions under the selected policy?
- Does a player understand the difference, care about it, and find intervention meaningful?

A few repeated fixed choices can test the first two questions. Playability, lasting alliances, and an emergent social culture require a subsequent playable run and player testing.

## Results recorded on 2026-11-18

The rule checks passed. After six intentional breaches, promise-keeping decreased from 2 to 1.10 for the adaptable resident and to 1.88 for the steadfast resident. Both distrusted the original partner, while their original templates stayed intact. Resource-blocked commitments did not reduce trust or personality values. An informed witness changed from 1 to 1.60 after observing six fulfilments, while the unaware resident remained at 1.

The final decision effects explicitly stated that working would breach the current promise immediately. The following counts show actual fulfilments among three seeds per condition.

| Condition | Programmatic control | Phi-4 Mini 3.8B | Gemma 4 12B |
| --- | --- | --- | --- |
| Fresh adaptable resident | 3/3 | 1/3 | 3/3 |
| Fresh steadfast resident | 3/3 | 1/3 | 3/3 |
| Adaptable after betrayal | 0/3 | 0/3 | 3/3 |
| Steadfast after betrayal | 3/3 | 0/3 | 3/3 |
| Adaptable after blocked promises | 3/3 | 0/3 | 3/3 |
| Informed cooperative witness | 3/3 | 0/3 | 3/3 |
| Uninformed bystander | 0/3 | 1/3 | 3/3 |

All 42 final model submissions selected legal actions. The post-history distinctions were not reliably reflected in model actions. The control produced the designed differences because its explicit score uses the changed values.

Gemma consistently valued the still-strong commitment principle. The current experiment leaves that principle at strength 2 even as the adaptable resident's promise-keeping tendency falls. Its fulfilment is therefore a coherent interpretation of this data, and a useful signal that the intended hierarchy of traits, principles, and goals needs calibration.

Phi-4 sometimes described earning wood as a way to fulfil a promise, despite having enough wood and facing an immediate deadline. Legal-action validation alone did not establish correct understanding.

The final 21-decision sets took approximately 19 seconds for Phi-4 and 42 seconds for Gemma on this machine. These short-run totals include runtime conditions and are not steady-state performance guarantees.

The local raw logs are named `social_benchmark_scripted.json`, `social_benchmark_phi4_deadlines.json`, and `social_benchmark_gemma_deadlines.json`. Earlier logs preserve the tests before explicit per-action deadline effects were added.

The behavioral and data tests establish a small functional prototype. They do not establish player enjoyment, reliable model-driven character growth, or spontaneously formed social groups.
