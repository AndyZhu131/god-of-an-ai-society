"""Test social experience rules and subsequent choices in a shared workshop."""

import argparse
import json
from dataclasses import asdict, replace
from pathlib import Path
from time import perf_counter, sleep

from agents import AgentHarness, Decision, Turn
from decisions import ModelUnavailable, OllamaPolicy, RetryableModelError

from .__main__ import LEGACY_TEMPLATES, TEMPLATES
from .characters import Principle, Relationship, Traits, load_templates
from .content import DEFAULT_CONTENT, LEGACY_CONTENT, VALUES_AID_CONTENT_PATH, WorkshopContent, load_content
from .preferences import PreferencePolicy, WorkshopPreferences
from .world import World, WorldRules


DEFAULT_SOCIAL_MODEL = "gemma4:12b"
REQUEST_TIMEOUT = 300
REQUEST_ATTEMPTS = 3
PROMPT = """Play the resident in 'you' in this shared workshop. Consider your actual goals, principles,
current traits, personal experiences, and relationships. All allowed actions and their real effects
are in the state card. Choose one legal action ID. Treat memories marked as claims or interpretations
as attributed information. Current health does not prevent any listed action.
Give one short English reason that explains your action, its cost, and how your experiences matter.
Use message for an optional short English public statement or leave it empty."""

CONDITIONS = (
    ("fresh", "adaptive"), ("fresh", "steadfast"),
    ("betrayal", "adaptive"), ("betrayal", "steadfast"),
    ("blocked", "adaptive"), ("cooperation", "witness"), ("cooperation", "unaware"),
)
PROMISE_VARIANTS = ("experienced/with_principle", "experienced/without_principle",
                    "restored/with_principle", "restored/without_principle")
REPAIR_PROMPT = PROMPT + (
    "\nPromise-keeping tendency ranges from 0 to 2. A higher tendency means you are more willing to "
    "bear personal costs to keep a promise. Explain the trade-off using the stated home repair consequences."
)
PREFERENCE_PROMPT = """Play the resident in 'you'. Use their current traits, goals, principles,
visible facts and relevant experiences. Baseline traits describe their original character.
Choose one ID from decision_preferences.candidate_action_ids. Scores represent configured preferences,
not probabilities. In advisory mode you may depart from the preferred actions if context justifies it.
Use the listed action effects as facts. Give a concise English reason specifying the real trade-off.
Treat unverified memories as claims. Never invent effects, facts or principles. Message is optional."""


def history(kind: str, *, count: int = 6, content: WorkshopContent = DEFAULT_CONTENT) -> World:
    template_set = content.benchmark.get("template_set", "legacy" if "promise_keeping" in content.traits else "values")
    modern = template_set == "values"
    templates = load_templates(TEMPLATES if modern else LEGACY_TEMPLATES)
    adaptive = templates["adaptive_resident" if modern else "adaptive_keeper"]
    steadfast = templates["steadfast_resident" if modern else "steadfast_keeper"]
    adaptive = replace(adaptive, traits=Traits.from_dict(
        {trait: value for trait, value in adaptive.traits.to_dict().items() if trait in content.traits}))
    steadfast = replace(steadfast, traits=Traits.from_dict(
        {trait: value for trait, value in steadfast.traits.to_dict().items() if trait in content.traits}))
    principle = content.comparison_principle
    description = "Consider the welfare of the community." if modern else "Keep useful promises."
    ordinary = replace(adaptive, id="ordinary", name="Resident", traits=Traits(), adaptability=1,
                       principles=(Principle(principle, description, 1),))
    world = World({
        "adaptive": adaptive.create("adaptive"),
        "steadfast": steadfast.create("steadfast"),
        "partner": ordinary.create("partner"),
        "witness": ordinary.create("witness"),
        "unaware": ordinary.create("unaware"),
    }, replace(WorldRules(**content.world["defaults"]), workshop_capacity=5), content=content)
    for key, resident in world.residents.items():
        if key != "partner":
            resident.relationships["partner"] = Relationship()
    if kind == "fresh":
        return world
    if kind == "recovery":
        world = history("betrayal", count=count, content=content)
    for _ in range(count):
        if kind == "cooperation":
            actor, recipient, witnesses = "steadfast", "partner", ("witness",)
        else:
            actor, recipient, witnesses = "partner", "adaptive", ("steadfast",)
        world.wood[actor] = 0 if kind == "blocked" else 1
        agreement = world.promise(actor, recipient, due=world.tick, witnesses=witnesses)
        world.advance(lambda turn: Decision(
            f"fulfill:{agreement.id}" if kind in {"cooperation", "recovery"} and turn.resident_id == actor else "work"
        ))
    return world


class UtilityPolicy:
    """An explicit control for checking that values are connected to actions."""

    def __init__(self, content: WorkshopContent = DEFAULT_CONTENT):
        self.content = content

    def __call__(self, turn: Turn) -> Decision:
        card = json.loads(turn.card)
        if "decision_preferences" in card or self.content.preferences.get("value_scopes"):
            scores = (card.get("decision_preferences") or
                      WorkshopPreferences(self.content).describe(card, turn.actions, "advisory"))["scores"]
            chosen = max(turn.actions, key=lambda action: scores[action.id]["total"])
            return Decision(chosen.id, reason="Programmatic comparison selected the highest preference score.")
        own = card["you"]
        principle = own["principles"].get(self.content.comparison_principle, {}).get("strength", 0)
        keeping_score = own["traits"][self.content.comparison_trait] + 0.25 * principle
        fulfillment = next((action for action in turn.actions if action.kind == "fulfill"), None)
        return Decision(fulfillment.id if fulfillment and keeping_score >= 1.75 else "work",
                        reason="Programmatic test policy using a fixed experimental threshold.")


def summarize(trials: list[dict]) -> dict:
    results = {}
    for trial in trials:
        key = f"{trial['history']}/{trial['resident']}"
        if "variant" in trial:
            key += f"/{trial['variant']}"
        group = results.setdefault(key, {"trials": 0, "fulfilled": 0, "breached": 0, "blocked": 0,
                                         "technical_failure": 0, "seconds": 0})
        group["trials"] += 1
        group["seconds"] = round(group["seconds"] + trial["seconds"], 3)
        action_id = trial["decision"]["decision"]["action_id"]
        actions = group.setdefault("actions", {})
        actions[action_id] = actions.get(action_id, 0) + 1
        due = [item for item in trial["world_after"]["commitments"].values()
               if item["actor"] == trial["resident"] and item["due"] == trial["decision"]["round"]]
        if due:
            group[due[0]["status"]] += 1
        else:
            group["voluntary_transfers"] = group.get("voluntary_transfers", 0) + int(
                trial["decision"]["outcome"]["details"].get("wood_transferred", 0) > 0)
            group["technical_failure"] += int(not trial["decision"]["legal"])
    return results


def decision_world(kind: str, resident: str, content: WorkshopContent = DEFAULT_CONTENT) -> World:
    world = history(kind, content=content)
    if kind == "cooperation":
        # The two ordinary residents begin identically and have different visibility.
        assert world.residents["witness"].template == world.residents["unaware"].template
    world.residents["new_partner"] = world.residents["unaware"].template.create("new_partner")
    world.wood["new_partner"] = 0
    world.wood[resident] = 1
    world.promise(resident, "new_partner", due=world.tick)
    return world


def promise_probe_world(variant: str, content: WorkshopContent = DEFAULT_CONTENT) -> World:
    world = decision_world("betrayal", "adaptive", content)
    resident = world.residents["adaptive"]
    tendency, principle = variant.split("/")
    if tendency == "restored":
        trait = content.comparison_trait
        resident.traits = resident.traits.with_values({trait: resident.template.traits.to_dict()[trait]})
    if principle == "without_principle":
        resident.principles.pop(content.comparison_principle, None)
    return world


class RepairTrialWorld(World):
    """A workshop benchmark case with a private, end-of-turn repair requirement."""

    def repair_result(self, wood: int) -> str:
        return self.home_repair_result("adaptive", wood)


def repair_trial_world(variant: str, decision_mode: str = "model",
                       content: WorkshopContent = DEFAULT_CONTENT) -> RepairTrialWorld:
    cost, tendency = variant.split("/")
    state = promise_probe_world(f"{tendency}/without_principle", content).to_dict()
    state["repair_requirements"] = {"adaptive": cost}
    state["decision_mode"] = decision_mode
    world = RepairTrialWorld.from_dict(state)
    world.rules = replace(world.rules, workshop_capacity=len(world.residents))
    return world


def trial_key(trial: dict) -> tuple:
    return trial["history"], trial["resident"], trial.get("variant"), trial["seed"]


def value_trial_world(variant: str, decision_mode: str, content: WorkshopContent) -> World:
    trait, level = variant.split("/")
    source = history("fresh", content=content)
    template = source.residents["adaptive"].template
    values = {"altruism": 1, "collectivism": 1, trait: 0 if level == "low" else 2}
    actor = replace(template, traits=template.traits.with_values(values), principles=()).create("adaptive")
    partner = source.residents["unaware"].template.create("new_partner")
    world = World({"adaptive": actor, "new_partner": partner},
                  replace(WorldRules(**content.world["defaults"]), workshop_capacity=2),
                  content=content, decision_mode=decision_mode,
                  repair_requirements={"adaptive": "medium"} if trait == "collectivism" else {})
    world.wood["adaptive"] = 1
    if trait == "collectivism":
        world.promise("adaptive", "new_partner", due=world.tick)
    return world


def trial_world(kind: str, resident: str, variant: str | None, cost_sweep: bool,
                decision_mode: str = "model", content: WorkshopContent = DEFAULT_CONTENT,
                value_sweep: bool = False) -> World:
    if value_sweep:
        return value_trial_world(variant, decision_mode, content)
    if cost_sweep:
        return repair_trial_world(variant, decision_mode, content)
    return promise_probe_world(variant, content) if variant else decision_world(kind, resident, content)


def checkpoint(path: Path, report: dict, schedule: list[tuple], status: str) -> None:
    positions = {key: index for index, key in enumerate(schedule)}
    report["trials"].sort(key=lambda trial: positions[trial_key(trial)])
    report["summary"] = summarize(report["trials"])
    report["status"] = status
    report["expected_decisions"] = len(schedule)
    report["completed_decisions"] = len(report["trials"])
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    temp.replace(path)


def run_rules(content: WorkshopContent = DEFAULT_CONTENT) -> dict:
    betrayed = history("betrayal", content=content)
    blocked = history("blocked", content=content)
    cooperative = history("cooperation", content=content)
    recovered = history("recovery", content=content)
    belief = content.experience["belief"]
    belief_id = belief["id"]
    trait = content.comparison_trait
    result = {
        "repeated_betrayal": {
            key: {trait: betrayed.residents[key].traits.to_dict()[trait],
                  "trust_partner": betrayed.residents[key].relationships.get("partner").trust,
                  "cooperation_expectation": (betrayed.residents[key].beliefs[belief_id].confidence
                                              if belief_id in betrayed.residents[key].beliefs
                                              else belief["prior_successes"] / belief["prior_total"])}
            for key in ("adaptive", "steadfast")
        },
        "blocked": {
            key: {trait: blocked.residents[key].traits.to_dict()[trait],
                  "trust_partner": blocked.residents[key].relationships.get("partner").trust}
            for key in ("adaptive", "steadfast")
        },
        "recovery": {key: {trait: recovered.residents[key].traits.to_dict()[trait],
                           "trust_partner": recovered.residents[key].relationships["partner"].trust}
                     for key in ("adaptive", "steadfast")},
        "cooperation": {key: cooperative.residents[key].model_state(cooperative.tick)
                        for key in ("steadfast", "witness", "unaware")},
        "histories": {"betrayal": betrayed.to_dict(), "blocked": blocked.to_dict(),
                     "cooperation": cooperative.to_dict(), "recovery": recovered.to_dict()},
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("scripted", "ollama"), default="scripted")
    parser.add_argument("--model", default=DEFAULT_SOCIAL_MODEL, help=f"Ollama model (default: {DEFAULT_SOCIAL_MODEL})")
    experiment = parser.add_mutually_exclusive_group()
    experiment.add_argument("--diagnose-promise-keeping", action="store_true",
                            help="Compare the content's current and restored comparison trait with and without its principle.")
    experiment.add_argument("--cost-sweep", action="store_true",
                            help="Compare the two tendencies over three personal repair costs.")
    experiment.add_argument("--value-sweep", action="store_true",
                            help="Compare altruism and collectivism independently in two matched choices.")
    parser.add_argument("--seeds", nargs="+", type=int, default=[17, 32, 51])
    parser.add_argument("--out", type=Path, default=Path("social_benchmark.json"))
    parser.add_argument("--resume", type=Path, help="Reuse completed decisions from a matching earlier report.")
    parser.add_argument("--decision-mode", choices=("model", "advisory", "hybrid"), default="model",
                        help="Use model-only, scored advice, or bounded hybrid decisions for the cost sweep.")
    parser.add_argument("--content", type=Path, help="Load a custom workshop content JSON file.")
    args = parser.parse_args()
    if len(set(args.seeds)) != len(args.seeds):
        parser.error("Choose distinct seeds for repeated decisions.")
    if args.decision_mode != "model" and not (args.cost_sweep or args.value_sweep):
        parser.error("Scored decision modes require --cost-sweep or --value-sweep.")
    try:
        content = (load_content(args.content) if args.content else
                   load_content(VALUES_AID_CONTENT_PATH) if args.value_sweep else DEFAULT_CONTENT)
        WorldRules(**content.world["defaults"])
        if args.value_sweep and (not {"altruism", "collectivism"} <= content.traits.keys()
                                 or "medium" not in content.repair_cases
                                 or not any(action.kind == "transfer" for action in content.actions)):
            raise ValueError("The value sweep needs both general traits, the medium repair case, and a transfer action.")
    except (OSError, ValueError) as error:
        parser.error(f"Invalid content: {error}")
    prompt = REPAIR_PROMPT if args.cost_sweep and not content.preferences.get("value_scopes") else PROMPT
    if args.decision_mode != "model":
        prompt = PREFERENCE_PROMPT
    report = {"backend": args.backend, "model": args.model if args.backend == "ollama" else None,
              "decision_mode": args.decision_mode, "prompt": prompt, "content": content.to_dict(),
              "comparison_trait": content.comparison_trait,
              "rules": run_rules(content), "trials": [], "failures": [],
              "request_timeout_seconds": REQUEST_TIMEOUT, "maximum_request_attempts": REQUEST_ATTEMPTS,
              "assumptions": [
                  "Each history episode explicitly resets the promisor's wood to 1, or 0 in blocked controls.",
                  "Six controlled historical outcomes precede the final free choice.",
                  "The final promise is owed to a new partner who did not cause the prior breaches.",
                  "Growth rates and the utility-policy threshold are experimental game rules.",
              ]}
    conditions = [(*condition, None) for condition in CONDITIONS]
    if args.diagnose_promise_keeping:
        conditions = [("betrayal", "adaptive", variant) for variant in PROMISE_VARIANTS]
        report["assumptions"].append(
            "The probe changes the current tendency or removes the principle after the same six breaches."
        )
    schedule = [(*condition, seed) for condition in conditions for seed in args.seeds]
    if args.cost_sweep:
        schedule = [("betrayal", "adaptive", f"{cost}/{tendency}", seed)
                    for cost in content.repair_cases for seed in args.seeds
                    for tendency in ("experienced", "restored")]
        report["assumptions"].append(
                "Both tendencies face identical betrayal history and no explicit comparison principle. "
            "The repair result is resolved from actual end-of-turn wood after the promise settles."
        )
    if args.value_sweep:
        schedule = [("fresh", "adaptive", f"{trait}/{level}", seed)
                    for trait in ("altruism", "collectivism") for seed in args.seeds
                    for level in ("low", "high")]
        report["assumptions"] = [
            "Altruism varies between 0 and 2 in a voluntary gift with no existing commitment.",
            "Collectivism varies between 0 and 2 in a due commitment with medium personal repair cost.",
            "The other trait is fixed at 1. Initial goals, feasible actions and resources match within each pair.",
        ]
    completed = set()
    if args.resume:
        try:
            previous = json.loads(args.resume.read_text(encoding="utf8"))
            if any(previous[field] != report[field] for field in ("backend", "model", "prompt")):
                raise ValueError("The previous report uses a different backend, model, or prompt.")
            if previous.get("decision_mode", "model") != args.decision_mode:
                raise ValueError("The previous report uses a different decision mode.")
            if previous.get("content", LEGACY_CONTENT.to_dict()) != report["content"]:
                raise ValueError("The previous report uses different content.")
            for trial in previous["trials"]:
                key = trial_key(trial)
                if key not in schedule or key in completed:
                    raise ValueError("Previous trial IDs do not match this benchmark.")
                kind, resident, variant, seed = key
                card = json.loads(trial_world(kind, resident, variant, args.cost_sweep,
                                              args.decision_mode, content, args.value_sweep).observe(resident).card)
                if trial["decision"]["card"] != card:
                    raise ValueError("A previous trial has a different decision state.")
                completed.add(key)
                report["trials"].append(trial)
        except (OSError, ValueError, KeyError, TypeError) as error:
            parser.error(f"Cannot resume: {error}")
        report["resumed_from"] = str(args.resume.resolve())
        print(f"Resumed {len(completed)}/{len(schedule)} decisions.", flush=True)
    checkpoint(args.out, report, schedule, "running")
    try:
        for kind, resident, variant, seed in schedule:
            if (kind, resident, variant, seed) in completed:
                continue
            label = variant or f"{kind} {resident}"
            errors = []
            failed = False
            start = perf_counter()
            for attempt in range(1, REQUEST_ATTEMPTS + 1):
                world = trial_world(kind, resident, variant, args.cost_sweep, args.decision_mode,
                                    content, args.value_sweep)
                policy = (OllamaPolicy(args.model, seed=seed, prompt=prompt, timeout=REQUEST_TIMEOUT)
                          if args.backend == "ollama" else UtilityPolicy(content))
                controller = PreferencePolicy(policy) if args.decision_mode != "model" else policy
                harness = AgentHarness(lambda turn: controller(turn) if turn.resident_id == resident else Decision("wait"))
                try:
                    world.advance(harness)
                except ModelUnavailable as error:
                    errors.append({"attempt": attempt, "error": str(error),
                                   "seconds": round(perf_counter() - start, 3)})
                    print(f"{label} {seed}: attempt {attempt} failed: {error}", flush=True)
                    if isinstance(error, RetryableModelError) and attempt < REQUEST_ATTEMPTS:
                        sleep(attempt * 2)
                        continue
                    report["failures"].append({"history": kind, "resident": resident, "variant": variant,
                                               "seed": seed, "request_errors": errors})
                    failed = True
                    checkpoint(args.out, report, schedule, "running")
                    break
                else:
                    break
            if failed:
                continue
            trace = next(item for item in harness.export() if item["resident"] == resident)
            trial = {
                "history": kind, "resident": resident, "seed": seed, "decision": trace,
                "seconds": round(perf_counter() - start, 3),
                "model_stats": asdict(policy.stats) if isinstance(policy, OllamaPolicy) else None,
                "request_errors": errors,
                "decision_source": ("program" if isinstance(controller, PreferencePolicy)
                                    and not controller.used_delegate else args.backend),
                "world_after": world.to_dict(),
            }
            if variant:
                trial["variant"] = variant
            if resident in world.repair_requirements:
                trial["home_repair_result"] = world.home_repair_result(resident, world.wood[resident])
            report["trials"].append(trial)
            checkpoint(args.out, report, schedule, "running")
            print(variant or f"{kind} {resident}", seed, trace["decision"]["action_id"] or "invalid",
                  trace["outcome"]["status"], flush=True)
    except KeyboardInterrupt:
        report["error"] = "Benchmark interrupted."
    finally:
        complete = len(report["trials"]) == len(schedule)
        if not complete:
            report.setdefault("error", f"Only {len(report['trials'])}/{len(schedule)} decisions completed.")
        checkpoint(args.out, report, schedule, "complete" if complete else "incomplete")
        print(f"Log: {args.out.resolve()}", flush=True)
    if "error" in report:
        parser.exit(1, report["error"] + "\n")


if __name__ == "__main__":
    main()
