"""Summarize both pressure journals and replay the v2 journal with matched v1/v2 scores."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import replace
from math import ceil
from pathlib import Path
from statistics import mean, median
from time import perf_counter

from agents import AgentHarness
from experiments.cfc_v2_pressure import PRESSURE_CONFIG, REPORT, STATE
from scenarios.ashlands.cfc_policy import CfCPolicy, candidates_for, context_for, decision_round
from scenarios.ashlands.engine import TRAITS, AshlandsWorld
from scenarios.ashlands.experience import DEFAULT_V2_EXPERIENCE
from scenarios.ashlands.factions import FACTIONS
from society.cfc import CfCMemory
from society.decision_features import V1, V2


SAMPLE_ROUNDS = {10, 25, 50, 75, 100}
MIN_OBSERVATIONS = 8
LOW_CURRENT, HIGH_CURRENT = .8, 1.2
LOW_BASE, STILL_LOW = .4, .4


def kind(action_id):
    return action_id.split(":", 1)[0]


def timing(values):
    ordered = sorted(values)
    if not ordered:
        return {"count": 0}
    return {"count": len(values), "sum": sum(values), "mean": mean(values), "p50": median(values),
            "p95": ordered[ceil(.95 * len(values)) - 1]}


def first_receipt(events, *, personal_only):
    result = {}
    for event in events:
        if event["kind"] == "aid" or not personal_only and event["kind"] == "faction_public_aid":
            result.setdefault(event["target"], event["round"])
        elif not personal_only and event["kind"] in ("mutual_aid", "reserve_aid"):
            result.setdefault(event["actor"], event["round"])
    return result


def trait_changes(report):
    by_trait = {}
    events = report["events"]
    grouped = defaultdict(list)
    counts_by_round, caps = Counter(), Counter()
    scaled_cap_excesses = 0
    for event in events:
        if event["kind"] == "personality_change":
            if "details" in event:
                before, after = (event["details"][key] for key in ("before", "after"))
            else:
                words = event["text"].rstrip(".").split()
                before, after = float(words[-3]), float(words[-1])
            number, resident, trait = event["round"], event["actor"], event["target"]
            grouped[trait].append((resident, round(after - before, 9)))
            adaptability = report["residents"][resident]["template"]["adaptability"]
            scaled_cap_excesses += abs(after - before) > .08 * min(1, adaptability) + 1e-9
            counts_by_round[number] += 1
            caps[number, resident, trait] += 1
    for trait in TRAITS:
        changes = grouped[trait]
        differences = [current["traits"][trait] - current["template"]["traits"][trait]
                       for current in report["residents"].values()]
        by_trait[trait] = {"events": len(changes), "positive": sum(delta > 0 for _, delta in changes),
                           "negative": sum(delta < 0 for _, delta in changes),
                           "distinct_residents": len({resident for resident, _ in changes}),
                           "max_logged_absolute_step": max((abs(delta) for _, delta in changes), default=0),
                           "at_v2_cap": sum(abs(delta) >= .08 - 1e-9 for _, delta in changes),
                           "final_above_core": sum(delta > 0 for delta in differences),
                           "final_below_core": sum(delta < 0 for delta in differences)}
    return {"by_dimension": by_trait, "max_updates_same_round_resident_trait": max(caps.values(), default=0),
            "violations_v2_cap": sum(abs(delta) > .08 for changes in grouped.values() for _, delta in changes),
            "violations_v2_adaptability_scaled_cap": scaled_cap_excesses}, counts_by_round


def simultaneous_gifts(report):
    events = report["events"]
    counts = Counter((event["round"], event["target"]) for event in events if event["kind"] == "aid")
    if not counts:
        return []
    maximum = max(counts.values())
    return [{"round": number, "target": resident, "gifts_received": count,
             "gave_in_earlier_round": any(event["kind"] == "aid" and event["actor"] == resident
                                           and event["round"] < number for event in events),
             "generosity_changes": [event for event in events if event["kind"] == "personality_change"
                                    and (event["round"], event["actor"], event["target"])
                                    == (number, resident, "generosity")]}
            for (number, resident), count in counts.items() if count == maximum]


def summarize(report, *, process=None):
    rounds = report["rounds"]
    residents, council = report["decisions"], report["leadership_decisions"]
    first_gift = first_receipt(report["events"], personal_only=True)
    first_aid = first_receipt(report["events"], personal_only=False)
    initial = {key: row["template"]["traits"]["generosity"] for key, row in report["residents"].items()}
    by_round = defaultdict(Counter)
    legal = Counter()
    low_g = Counter()
    conditional = {name: Counter({"choices": 0, "menus": 0}) for name in ("low", "middle", "high")}
    target_tie = Counter({"multi_recipient_selected_share": 0, "tied_at_chosen_score": 0,
                          "neural_share_decisions": 0})
    total_actions = Counter()
    in_group = Counter()
    trait_disagreement = 0
    for row in residents:
        key, number = row["resident"], row["round"]
        action = row["decision"]["action_id"]
        chosen = kind(action)
        total_actions[chosen] += 1
        details = by_round[number]
        details[chosen] += 1
        details[row["backend"]] += 1
        legal["invalid_resident"] += not row["legal"]
        card = row["card"]
        current = card["you"]["traits"]["generosity"]
        if chosen == "share":
            target = action.split(":", 1)[1]
            group = card["you"]["group"]
            target_group = next(person["group"] for person in card["public_residents"] if person["id"] == target)
            in_group["same_group" if group and group == target_group else "other_or_independent"] += 1
        if row["backend"] != "cfc":
            continue
        scores = row["decision_factors"]["scores"]
        input_g = row["decision_factors"]["context"].get("current_generosity",
                                                            row["decision_factors"]["context"].get("generosity"))
        trait_disagreement += abs(current - 2 * input_g) > 1e-8
        offered = {kind(option) for option in scores}
        if "share" in offered and len(offered) > 1:
            category = "low" if current <= LOW_CURRENT else "high" if current > HIGH_CURRENT else "middle"
            conditional[category]["menus"] += 1
            conditional[category]["choices"] += chosen == "share"
        if chosen == "share":
            target_tie["neural_share_decisions"] += 1
            target_scores = [score for option, score in scores.items() if kind(option) == "share"]
            target_tie["multi_recipient_selected_share"] += len(target_scores) > 1
            target_tie["tied_at_chosen_score"] += sum(value == scores[action] for value in target_scores) > 1
            if initial[key] <= LOW_BASE:
                prior_gift = first_gift.get(key, float("inf")) < number
                prior_aid = first_aid.get(key, float("inf")) < number
                low_g["all_gifts"] += 1
                low_g["current_at_most_point_four"] += current <= STILL_LOW
                low_g["after_personal_gift" if prior_gift else "before_personal_gift"] += 1
                low_g["after_any_aid" if prior_aid else "before_any_aid"] += 1
                if current <= STILL_LOW:
                    low_g["still_low_after_personal_gift" if prior_gift else "still_low_before_personal_gift"] += 1
    for row in council:
        legal["invalid_council"] += not row["legal"]
        by_round[row["round"]]["council"] += 1
    all_decisions = residents + council
    changes, trait_counts = trait_changes(report)
    counts = Counter(event["round"] for event in report["events"] if event["kind"] == "new_resident")
    per_round = [{**row, "decision_counts": by_round[row["round"]], "personality_changes": trait_counts[row["round"]],
                  "arrivals": counts[row["round"]], "engine_seconds": engine, "before_write_seconds": wall,
                  "report_seconds": io, "settled_reserved_slots": row["active"] + sum(
                      point["type"] == "population" for point in remaining)}
                 for row, engine, wall, io, remaining in zip(
                     rounds, report["round_engine_seconds"], report["round_wall_seconds"], report["round_report_seconds"],
                     reserved_points(report))]
    organizations = {}
    for key, record in report["groups"].items():
        active_rounds = [row["round"] for row in rounds if row.get("faction_members", {}).get(key, 0)]
        organizations[key] = {"name": record.get("name", key), "first": min(active_rounds, default=None),
                              "last": max(active_rounds, default=None), "active_rounds": len(active_rounds),
                              "final_members": len(record["members"])}
    present = [round_data["active"] for round_data in rounds]
    return {"summary": {
        "model": report["cfc"]["model"], "experience": report.get("experience_policy", {}).get("identity"),
        "seed": report["seed"], "completion": report["completion_reason"],
        "population": {"rounds": len(rounds), "peak": max(present), "average": mean(present), "final": present[-1],
                       "historical_total": len(report["residents"]),
                       "peak_active_plus_reservations": max(row["settled_reserved_slots"] for row in per_round),
                       "arrivals": Counter(event["details"]["source"] for event in report["events"]
                                           if event["kind"] == "new_resident"),
                       "deaths": Counter(event["cause"] for event in report["deaths"])},
        "decisions": {"resident": len(residents), "council": len(council), "legal": sum(row["legal"] for row in all_decisions),
                      **legal, "routes": Counter(row["backend"] for row in residents), "npc": report["npc_decisions"],
                      "updates": report["cfc"]["recurrent_updates"], "llm": report["cfc"]["llm_decision_calls"],
                      "resident_outcomes": Counter(row["outcome"]["status"] for row in residents)},
        "resident_actions": total_actions,
        "per_100_resident_decisions": {action: 100 * total_actions[action] / len(residents)
                                       for action in ("share", "produce", "join")},
        "share_given_share_and_nonshare": {key: {**counts, "rate": counts["choices"] / counts["menus"]
                                                 if counts["menus"] else None} for key, counts in conditional.items()},
        "low_base_neural_gifts": low_g, "group_membership_of_gifts": in_group,
        "largest_simultaneous_receipts": simultaneous_gifts(report),
        "neural_gift_target_ties": target_tie, "neural_current_generosity_input_mismatches": trait_disagreement,
        "traits": changes, "organizations": organizations,
        "last_round_with_any_group": max(row["round"] for row in rounds if row["groups"]),
        "events": report["event_counts"], "timing_seconds": {
            "round_engine": timing(report["round_engine_seconds"]),
            "round_before_write": timing(report["round_wall_seconds"]),
            "report_io": timing(report["round_report_seconds"]),
            "round_total": timing([engine + io for engine, io in zip(report["round_wall_seconds"],
                                                                      report["round_report_seconds"])]),
            "all_decisions": timing([row["seconds"] for row in all_decisions]),
            "neural_resident": timing([row["seconds"] for row in residents if row["backend"] == "cfc"]),
            "script_resident": timing([row["seconds"] for row in residents if row["backend"] == "script"]),
            "council": timing([row["seconds"] for row in council]),
            "wall_before_final_save": report["seconds"], "process_cpu_before_final_save": report["process_cpu_seconds"]},
        "process": process,
    }, "per_round": per_round}


def reserved_points(report):
    created, removed = defaultdict(list), defaultdict(list)
    for point in report["resource_points"]["history"]:
        if point["type"] == "population":
            changes = created if point["event"] == "spawned" else removed
            changes[point["round"]].append(point["point"])
    pending = set()
    for round_data in report["rounds"]:
        number = round_data["round"]
        pending.update(created[number])
        pending.difference_update(removed[number])
        yield [{"type": "population"} for _ in pending]


def shortlist(trace):
    turn = trace.turn
    data = json.loads(turn.card)
    ids = set(data["decision_preferences"]["candidate_action_ids"])
    data["actions"] = [row for row in data["actions"] if row["id"] in ids]
    return replace(turn, card=json.dumps(data, separators=(",", ":")),
                   actions=tuple(action for action in turn.actions if action.id in ids))


def matched_ablation(memory, previous, resident, context, candidates):
    started = perf_counter()
    choice, factors = memory.rank(resident, context, candidates)
    duration = perf_counter() - started
    state = memory.states[resident]
    memory.states[resident] = replace(previous, hidden=previous.hidden.clone().zero_())
    try:
        memory.observe(resident, context)
        reset, reset_factors = memory.rank(resident, context, candidates)
    finally:
        memory.states[resident] = state
        memory.updates -= 1
    return {"choice": choice, "scores": factors["scores"], "reset_choice": reset,
            "reset_scores": reset_factors["scores"], "ranking_seconds": duration}


def replay(report, state_path, version):
    world = AshlandsWorld(20, 61, factions=FACTIONS, resources=PRESSURE_CONFIG,
                          experience_policy=DEFAULT_V2_EXPERIENCE if version == V2 else None)
    policy = CfCPolicy(version=version)
    memories = {V1: CfCMemory(), V2: policy.memory} if version == V2 else {V1: policy.memory}
    resident_by_round, council_by_round = defaultdict(list), defaultdict(list)
    for source, grouped in ((report["decisions"], resident_by_round), (report["leadership_decisions"], council_by_round)):
        for row in source:
            grouped[row["round"]].append(row)
    admissions, samples = defaultdict(int), []
    for number in range(1, 101):
        resident, council = AgentHarness(policy), AgentHarness(policy.council)
        council.trace_details = policy.council_details
        observations = world.decision_observations()
        previous = {name: memory.states.copy() for name, memory in memories.items()}
        for key, boundary in observations.items():
            if version == V2:
                memories[V1].observe(key, context_for(key, number, boundary))
            admissions[key] += 1
        with decision_round(world, resident):
            world.advance(resident, council)
        for label, traces, recorded in (("resident", resident.traces, resident_by_round[number]),
                                         ("council", council.traces, council_by_round[number])):
            actual = json.loads(json.dumps([trace.to_dict() for trace in traces]))
            if len(actual) != len(recorded) or any(
                    {k: v for k, v in row.items() if k != "seconds"} !=
                    {k: v for k, v in reference.items() if k != "seconds"}
                    for row, reference in zip(actual, recorded)):
                raise ValueError(f"Replay diverged in round {number}, {label} window.")
        if number not in SAMPLE_ROUNDS:
            continue
        for trace in resident.traces:
            key = trace.turn.resident_id
            if admissions[key] < MIN_OBSERVATIONS or trace.details["backend"] != "cfc":
                continue
            turn = shortlist(trace)
            frozen = observations[key]
            models = {}
            for name, memory in memories.items():
                candidates = tuple(candidates_for(turn, name, frozen))
                models[name] = matched_ablation(memory, previous[name][key], key,
                                                 context_for(key, number, frozen, name), candidates)
            samples.append({"round": number, "resident": key, "models": models})
    if any(report[key] != value for key, value in json.loads(json.dumps(world.report())).items()):
        raise ValueError(f"The final replayed world diverged from the {version} journal.")
    restored = CfCPolicy(version=version)
    restored.load_state(world, state_path)
    if restored.memory.export() != policy.memory.export():
        raise ValueError(f"The reloaded checkpoint diverged from the {version} replay.")
    return {
        "deterministic_world_and_decisions": True, "checkpoint_equal": True,
        "rounds": sorted(SAMPLE_ROUNDS), "minimum_admission_count": MIN_OBSERVATIONS, "sample_count": len(samples),
        "different_full_model_choices": sum(row["models"][V1]["choice"] != row["models"][V2]["choice"]
                                            for row in samples) if version == V2 else None,
        "reset_choice_differences": {name: sum(row["models"][name]["choice"] !=
                                              row["models"][name]["reset_choice"] for row in samples)
                                     for name in memories},
        "ranking_seconds": {name: timing([row["models"][name]["ranking_seconds"] for row in samples])
                            for name in memories},
        "samples": samples,
    }


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v1-report", type=Path, required=True)
    parser.add_argument("--v1-state", type=Path, required=True)
    parser.add_argument("--v2-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    legacy = read(args.v1_report)
    previous = summarize(legacy)
    previous["replay"] = replay(legacy, args.v1_state, V1)
    del legacy
    report = read(args.v2_dir / REPORT)
    current = summarize(report, process=read(args.v2_dir / "process.json"))
    matched = replay(report, args.v2_dir / STATE, V2)
    if args.out.exists():
        parser.error("Choose a new output path.")
    result = {"thresholds": {"low_current_inclusive": LOW_CURRENT, "high_current_exclusive": HIGH_CURRENT,
                             "low_base_inclusive": LOW_BASE, "still_low_inclusive": STILL_LOW},
              "v1": previous, "v2": current, "matched_on_v2_frozen_menus": matched}
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2, ensure_ascii=False)
        output.write("\n")
    print(f"Replayed 100 rounds and {matched['sample_count']} matched shortlist comparisons.", flush=True)


if __name__ == "__main__":
    main()
