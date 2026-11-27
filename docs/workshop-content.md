# Data-driven workshop content

The shared simulation loads a versioned JSON content pack. [The standard workshop](../society/data/workshop_values.json) uses the [general character values](character-values.md). [The mutual-aid workshop](../society/data/workshop_values_mutual_aid.json) adds a gift action and learning from received help using data alone.

## Edit and run

Copy either complete JSON pack into a new file and edit its definitions. Run the same engine with the custom file.

```sh
python -X utf8 -m society.social_benchmark --cost-sweep --decision-mode hybrid --content society/data/workshop_values_mutual_aid.json --out social_benchmark_mutual_aid_scripted.json
python run_social_test.py --cost-sweep --decision-mode hybrid --content society/data/workshop_values_mutual_aid.json
```

The first command uses the programmatic control, and the second uses Gemma for decisions with multiple candidates. Both automatically test all repair cases defined in the pack. Both current packs have three cases (18 decisions).

## Content fields

| Field | What it controls |
| --- | --- |
| `world` | Name, English rule descriptions, production, capacity and learning-rate defaults |
| `actions` | Stable action IDs, supported operations, labels, resource changes, facility use, tags and verified transfer events |
| `traits` | Trait definitions and default values for added personality dimensions |
| `trait_scale` | English explanations for the common 0–2 scale |
| `experience` | Event-specific trust, belief evidence, emotion, and trait change with optional principle resistance |
| `preferences` | Value scopes, weights from traits/goals/principles, composable effect components, and hybrid choice margin |
| `repair_cases` | End-of-turn reserve requirements and their resulting consequences |

Character templates can set any configured trait by name in their `traits` object. Values already in a template take precedence over content defaults. Each resident retains separate original and current trait values. The world supplies defaults for newly configured dimensions missing from an existing template.

## Example

This action is defined in the mutual-aid content pack.

```json
{
  "id": "share",
  "kind": "transfer",
  "label": "Give {amount} wood to {recipient} as a voluntary gift.",
  "wood_delta": -1,
  "uses_workshop": false,
  "tags": ["aid"],
  "event": "aid_received"
}
```

The same operation automatically checks the actor's start-of-turn stock, expands the action for each eligible recipient, transfers the wood, and emits a verified event observed by its parties. The resource received contributes to the interpersonal value scope under both gift and commitment delivery. An experience rule for `aid_received` increases the recipient's trust and, after three relevant observed events, their altruism.

The engine evaluates score components from numeric action effects, categorical action results, traits, principles, and goal priorities. Components can be gated by an action tag or a commitment result. The hybrid policy executes a single preferred candidate directly, or delegates a close choice to the model. The advisory mode offers all legal actions. Models receive structured effects, trait descriptions, and candidate scores with a short common prompt.

Ordinary workshop worlds can use the same policy: construct a world with the content and `decision_mode="hybrid"`, then pass a `PreferencePolicy` wrapping a decision provider to `World.advance`.

## Reproducibility and current limits

Reports and world snapshots embed the exact content definitions. Resuming a benchmark checks the content, model, prompt and decision cards before reusing results. Old world saves without embedded content load with the original legacy pack. Historical comparisons can explicitly select `--content society/data/workshop.json` or `--content society/data/workshop_mutual_aid.json`; current general-value reports require their matching content.

Supported physical operations are waiting, changing owned wood, fulfilling a recorded commitment, and transferring wood to another active resident. Only real settled events can drive experience changes, and unrelated events do not satisfy a trait's relevant-evidence threshold. Adding a wood activity, an alternative action, a new trait, or a transfer event that fits the supported operations is a content edit. New physical systems such as additional resource types, spatial movement, education, or group governance will require reusable engine operations before content packs can define variants. Repair cases currently measure reserve requirements rather than simulate a physical building.
