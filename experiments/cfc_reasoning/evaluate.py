"""Score frozen cases and measure native and planner-assisted CPU decisions."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import replace
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter_ns

import torch

from experiments import cfc_v2_validate as behavior
from experiments.logic_benchmark import grade
from society.cfc import CfCMemory
from society.decision_features import V2

from .adapters import fictional_card, old_card, rain_forecasts, station_facts
from .freeze import HERE, ROOT, digest
from .game import FEATURE_NAMES, Game, encode, plan
from .model import LearnedMemory, parameter_count, rank


VARIANTS = {"v2": ("v2", 1, 0), "small": ("small", 1, 0), "wide": ("wide", 1, 0),
            **{f"iterative-{steps}": ("iterative", steps, 0) for steps in (1, 4, 8, 16)},
            **{f"planner-{horizon}": ("wide", 1, horizon) for horizon in (2, 3, 4)}}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def timings(samples):
    values = sorted(samples)
    return {"n": len(values), "median_ms": median(values), "p95_ms": values[ceil(.95 * len(values)) - 1],
            "within_budget": {budget: sum(t <= budget for t in values) for budget in (1, 5, 10, 50)}}


def observed_behavior(memory, frozen):
    rows = {}
    for name, desc in frozen.items():
        for reset in (False, True) if name in ("positive_history", "negative_history") else (False,):
            memory.states.clear()
            inputs = {key: value for key, value in desc.items() if key not in ("history", "menu")}
            for number, evidence in enumerate(desc["history"], 1):
                context = behavior.context(V2, number, **inputs, history=evidence)
                if reset and number == len(desc["history"]):
                    prior = memory.states["snapshot"]
                    memory.states["snapshot"] = replace(prior, hidden=prior.hidden.clone().zero_())
                memory.observe("snapshot", context)
            winner, trace = memory.rank("snapshot", context, behavior.menu_for(V2, desc["menu"]))
            rows[name + ("_reset" if reset else "")] = {"choice": winner, **trace}
    checks = behavior.evaluate(rows)
    return {"passed": sum(sum(group.values()) for group in checks.values()), "total": sum(map(len, checks.values())),
            "checks": checks, "scenes": rows}


def prepare(row, cohort):
    if cohort == "fictional":
        game = Game.load(row["game"])
        context, candidates = fictional_card(game, row["menu"])
        return None, context, candidates, game
    return old_card(row["card_text"])


def decision(memory, prepared, steps, horizon, model_input=None):
    card, context, candidates, game = prepared
    winner, trace = rank(memory, "snapshot", context, candidates, game, steps, model_input)
    result = {"action_id": winner}
    projection = None
    if horizon and game:
        picked, projection = plan(game, horizon, trace["preference_scores"])
        result["action_id"] = winner if picked is None else picked
        if card is not None and "compute_remaining" in card:
            result.update(station_facts(card, projection))
    if horizon and card is not None and "shipments" in card:
        result.update(rain_forecasts(card))
    return result, trace, projection


def timed_case(row, cohort, memory, steps, horizon):
    card, context, candidates, game = prepared = prepare(row, cohort)
    keys = tuple(item.action_id for item in candidates)
    model_input = torch.tensor(encode(game, keys), dtype=torch.float32) if game else None
    slices = defaultdict(list)
    for _ in range(3):
        start = perf_counter_ns()
        current = prepare(row, cohort)
        memory.states.clear()
        memory.observe("snapshot", current[1])
        result, trace, projection = decision(memory, current, steps, horizon)
        slices["end_to_end"].append((perf_counter_ns() - start) / 1e6)
        start = perf_counter_ns()
        native, _ = rank(memory, "snapshot", context, candidates, game, steps, model_input)
        slices["model_only"].append((perf_counter_ns() - start) / 1e6)
        if projection is not None:
            start = perf_counter_ns()
            plan(game, horizon, trace["preference_scores"])
            slices["planner_only"].append((perf_counter_ns() - start) / 1e6)
    selected = result["action_id"]
    record = {"id": row["id"], "cohort": cohort, "decision": result, "native_choice": native,
              "legal": selected in keys, "scores": trace["scores"], "planner": projection,
              "planner_supported": bool(projection and projection["robust_best_actions"]),
              "top_score_ties": sum(value == max(trace["scores"].values()) for value in trace["scores"].values()),
              "v2_features_distinct": len({candidate.features for candidate in candidates}),
              "structured_features_distinct": len({tuple(values) for values in model_input.tolist()}) if game else None,
              "neural_choice_contributions": trace["selected_contributions"]}
    if "game_values" in trace:
        record.update({"game_values": trace["game_values"], "preference_scores": trace["preference_scores"],
                       "neural_choice_game_inputs": trace["selected_game_inputs"]})
    if cohort == "fictional":
        record.update({"correct": selected in row["accepted"], "accepted": row["accepted"], "layout": row["layout"],
                       "regret": max(row["scores"].values()) - row["scores"][selected],
                       "selected_objective": row["scores"][selected]})
    else:
        record["marks"] = grade(row, result)
        if row["objective"]:
            record.update({"correct": selected in row["objective"]["accepted"], "accepted": row["objective"]["accepted"],
                           "selected_objective": row["objective"]["scores"][selected]})
    return record, slices


def aggregate(rows):
    truth = [row for row in rows if "correct" in row]
    supported = [row for row in truth if row["planner_supported"]]
    out = {"menus": len(rows), "legal": sum(row["legal"] for row in rows),
           "correct": sum(row["correct"] for row in truth), "objective_cases": len(truth),
           "planner_supported": len(supported), "correct_on_planner_supported": sum(row["correct"] for row in supported),
           "top_ties": sum(row["top_score_ties"] > 1 for row in rows)}
    if rows and "regret" in rows[0]:
        out["regret"] = sum(row["regret"] for row in rows)
        out["selected_objective_sum"] = sum(row["selected_objective"] for row in rows)
    if rows and "marks" in rows[0]:
        out["marks"] = {key: {"correct": sum(row["marks"][key] is True for row in rows),
                               "answered": sum(row["marks"][key] is not None for row in rows), "total": len(rows)}
                        for key in rows[0]["marks"]}
        out["strict_points"] = sum(stat["correct"] for stat in out["marks"].values())
    return out


def flips(before, after):
    outcomes = {"corrected": [], "regressed": [], "changed": []}
    for left, right in zip(before, after, strict=True):
        if left["id"] != right["id"]:
            raise ValueError("Mismatched fixture ordering")
        if left["decision"]["action_id"] != right["decision"]["action_id"]:
            outcomes["changed"].append(left["id"])
        if left.get("correct") is False and right.get("correct") is True:
            outcomes["corrected"].append(left["id"])
        if left.get("correct") is True and right.get("correct") is False:
            outcomes["regressed"].append(left["id"])
    return outcomes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(1)
    frozen_path = HERE / "fixtures.json"
    frozen = read(frozen_path)
    for path, expected in frozen["references"].items():
        if digest(ROOT / path) != expected:
            raise ValueError(f"Frozen input changed: {path}")
    history = read(ROOT / "ashlands_cfc_v2_controlled.json")
    old = read(ROOT / "experiments/logic_benchmark_run/fixtures.json")["cases"]
    cases = [(row, row["cohort"]) for row in old] + [(row, "fictional") for row in frozen["cases"]]
    memories = {"v2": CfCMemory(V2)} | {arm: LearnedMemory(arm, args.weights) for arm in ("small", "wide", "iterative")}
    reports = {}
    for arm, memory in memories.items():
        parameters = parameter_count(memory.model)
        reports[arm] = {"life": parameters, "thought": parameter_count(memory.thought) if arm != "v2" else 0,
                        "behavior": observed_behavior(memory, history["frozen_scenes"])}
    if reports["v2"]["behavior"]["checks"] != history["models"][V2]["checks"]:
        raise ValueError("Released baseline behavioral checks differ from the frozen record.")
    results = {}
    for name, (arm, steps, horizon) in VARIANTS.items():
        memory = memories[arm]
        # Warm the complete stack before collecting samples.
        timed_case(*cases[-1], memory, steps, horizon)
        timing, rows = defaultdict(lambda: defaultdict(list)), []
        for row, cohort in cases:
            result, samples = timed_case(row, cohort, memory, steps, horizon)
            rows.append(result)
            for kind, values in samples.items():
                timing[cohort][kind].extend(values)
        totals = {cohort: aggregate([row for row in rows if row["cohort"] == cohort]) for cohort in timing}
        layouts = Counter(row["layout"] for row in rows if row["cohort"] == "fictional")
        results[name] = {"arm": arm, "steps": steps, "horizon": horizon, "totals": totals,
                         "layouts": {layout: aggregate([r for r in rows if r.get("layout") == layout]) for layout in layouts},
                         "timings": {cohort: {kind: timings(values) for kind, values in samples.items()}
                                     for cohort, samples in timing.items()}, "cases": rows}
        print(name, {cohort: (group["correct"], group["objective_cases"]) for cohort, group in totals.items()}, flush=True)
    comparisons = {f"{first} -> {second}": flips(results[first]["cases"], results[second]["cases"])
                   for first, second in [("v2", "small"), ("small", "wide"), ("wide", "iterative-16"),
                                         ("iterative-1", "iterative-16"), ("wide", "planner-4")]}
    with args.out.open("x", encoding="utf-8") as output:
        json.dump({"fixtures_sha256": digest(frozen_path), "game_feature_names": FEATURE_NAMES,
                   "behavior_and_parameters": reports,
                   "variants": results, "comparisons": comparisons, "llm_calls": 0}, output, indent=2, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
