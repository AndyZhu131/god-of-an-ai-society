"""Run and optionally replay the production Ashlands pressure world with a compact journal."""

import argparse
import json
import os
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from time import perf_counter, process_time

import torch

from agents import AgentHarness
from scenarios.ashlands.cfc_policy import CfCPolicy, candidates_for, decision_round
from scenarios.ashlands.engine import AshlandsWorld
from scenarios.ashlands.experience import DEFAULT_V2_EXPERIENCE
from scenarios.ashlands.factions import FACTIONS
from society.decision_features import V2

from .evaluate import read, timings
from .freeze import ROOT
from .model import LearnedMemory


PRESSURE = ROOT / "scenarios" / "ashlands" / "resource_points_pressure.json"
SAMPLE_ROUNDS = (10, 25, 50, 75, 100)


def fingerprint(value):
    return sha256(json.dumps(value, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class JournalPolicy(CfCPolicy):
    def __init__(self, world, arm, path):
        super().__init__(world.npc_ids, version=V2)
        if arm != "v2":
            self.memory = LearnedMemory(arm, path)
            self.identity = self.memory.identity
        self.probes = []

    def rank(self, turn):
        decision, factors = super().rank(turn)
        if (turn.round_number in SAMPLE_ROUNDS and len(self.probes) < 24
                and '"you"' in turn.card):
            context = self.contexts[turn.resident_id]
            menu = tuple(candidates_for(turn, V2, self.observations[turn.resident_id]))
            self.probes.append((turn.resident_id, context, menu, decision.action_id, factors["scores"]))
        return decision, factors


def reset_probes(policy, before, first_seen):
    memory = policy.memory
    rows = []
    normal_updates = memory.updates
    for key, context, menu, choice, normal in policy.probes:
        if context.round_number - first_seen[key] < 7:
            continue
        active = memory.states[key]
        prior = before[key]
        try:
            memory.states[key] = replace(prior, hidden=prior.hidden.clone().zero_())
            memory.observe(key, context)
            reset, trace = memory.rank(key, context, menu)
        finally:
            memory.states[key] = active
            memory.updates = normal_updates
        rows.append({"resident": key, "choice": choice, "reset": reset, "normal_scores": normal,
                     "reset_scores": trace["scores"],
                     "maximum_score_change": max(abs(value - trace["scores"][action]) for action, value in normal.items())})
    return rows


def compact_traces(traces, expected_traits, stats):
    compact = []
    for trace in traces:
        key = trace.turn.resident_id
        action = trace.decision.action_id
        kind = action.partition(":")[0]
        status = trace.outcome.status if trace.outcome else None
        factors = trace.details.get("decision_factors", {})
        scores = factors.get("scores", {})
        stats["legal" if trace.legal else "invalid"] += 1
        stats[f"outcome_{status}"] += 1
        if status == "contested":
            stats[f"contested_{kind}"] += 1
        ties = None
        if expected_traits is not None:
            stats["resident_decisions"] += 1
            stats[f"chosen_{kind}"] += 1
            if scores:
                generosity = factors["context"]["current_generosity"] * 2
                stats["neural_current_trait_mismatches"] += sum(
                    factors["context"][f"current_{name}"] * 2 != value
                    for name, value in zip(("compassion", "generosity", "integrity"), expected_traits[key], strict=True))
                shares = [name for name in scores if name.startswith("share:")]
                label = "low" if generosity <= .8 else "high" if generosity > 1.2 else "mid"
                if shares and len(shares) < len(scores):
                    stats[f"{label}_mixed_menu"] += 1
                    stats[f"{label}_chosen_share"] += kind == "share"
                if kind == "share":
                    stats["neural_share"] += 1
                    ties = sum(scores[name] == scores[action] for name in shares)
                    stats["multi_recipient_share"] += len(shares) > 1
                    stats["recipient_ties"] += ties > 1
        compact.append({"resident": key, "action": action, "status": status, "legal": trace.legal,
                        "backend": trace.details["backend"], "seconds": trace.seconds, "recipient_ties": ties,
                        "card_sha256": sha256(trace.turn.card.encode()).hexdigest(), "admitted_ids": list(scores),
                        "decision_sha256": fingerprint(factors)})
    return compact


def event_stats(events, world, totals, traits, representative):
    seen = set()
    for event in events:
        kind, actor, target = event["kind"], event["actor"], event["target"]
        totals[kind] += 1
        if kind in {"aid", "death", "personality_change", "alliance_joined", "resource_contested", "allocation_denied",
                    "group_founded", "joint_production", "betrayal", "reserve_aid", "pact_relief"}:
            examples = representative.setdefault(kind, [])
            if len(examples) < 3:
                examples.append(event)
        if kind == "personality_change":
            old, new = event["details"]["before"], event["details"]["after"]
            cap = world.experience_policy["round_cap"] * min(1, world.residents[actor].template.adaptability)
            traits["cap_violations"] += (actor, target) in seen or abs(new - old) > cap + 1e-9 or not 0 <= new <= 2
            traits[f"{target}_{'increase' if new > old else 'decrease'}"] += 1
            traits["largest_step"] = max(traits["largest_step"], abs(new - old))
            seen.add((actor, target))


def run(path, arm, weights, rounds):
    path.mkdir(parents=True)
    world = AshlandsWorld(20, 61, factions=FACTIONS, resources=PRESSURE, experience_policy=DEFAULT_V2_EXPERIENCE)
    policy = JournalPolicy(world, arm, weights)
    resident, council = AgentHarness(policy), AgentHarness(policy.council)
    council.trace_details = policy.council_details
    stats, events, traits = Counter(), Counter(), Counter()
    samples, groups, representative, first_seen = [], {}, {}, {}
    core_ms, io_ms, rank_ms = [], [], []
    max_occupied = max_active = 20
    initial_groups = tuple(world.groups)
    trait_residents = set()
    started, cpu = perf_counter(), process_time()
    with (path / "rounds.jsonl").open("x", encoding="utf-8") as journal:
        for _ in range(rounds):
            if not world.active():
                break
            number = world.tick
            memory = policy.memory
            active = world.active()
            elapsed_before = memory.updates
            for key in active:
                first_seen.setdefault(key, number)
            before = memory.states.copy() if number in SAMPLE_ROUNDS else {}
            expected_traits = {key: tuple(world.residents[key].traits.to_dict().values()) for key in active}
            first_event = len(world.events)
            policy.probes.clear()
            tick_started = perf_counter()
            with decision_round(world, resident):
                world.advance(resident, council)
            core_ms.append((perf_counter() - tick_started) * 1000)
            write_started = perf_counter()
            if memory.updates - elapsed_before != len(active):
                raise ValueError("Each pre-round active resident must receive exactly one recurrent update.")
            outcome = world.rounds[-1]
            recent = world.events[first_event:]
            event_stats(recent, world, events, traits, representative)
            trait_residents.update(event["actor"] for event in recent if event["kind"] == "personality_change")
            row_residents = compact_traces(resident.traces, expected_traits, stats)
            row_council = compact_traces(council.traces, None, stats)
            rank_ms.extend(trace.seconds * 1000 for trace in resident.traces if trace.details["backend"] == "cfc")
            resident.traces.clear()
            council.traces.clear()
            probes = reset_probes(policy, before, first_seen)
            samples.extend({"round": number, **row} for row in probes)
            reserved = sum(point["type"] == "population" and point["expires_after"] >= number
                           for point in world.resources.points.values())
            max_occupied = max(max_occupied, outcome["active"] + reserved)
            max_active = max(max_active, outcome["active"])
            for key, count in outcome["faction_members"].items():
                if count:
                    groups.setdefault(key, []).append(number)
            trace = {"round": outcome, "reserved_population": reserved, "decisions": row_residents,
                     "council": row_council, "event_counts": dict(Counter(e["kind"] for e in recent)),
                     "events_sha256": fingerprint(recent), "recurrent_updates": memory.updates,
                     "probes": probes}
            # Keep reproducibility hashes independent of runtime observations.
            hashable = {**trace, "decisions": [{k: v for k, v in row.items() if k != "seconds"} for row in row_residents],
                        "council": [{k: v for k, v in row.items() if k != "seconds"} for row in row_council]}
            trace.update({"sha256": fingerprint(hashable), "core_ms": core_ms[-1]})
            journal.write(json.dumps(trace, separators=(",", ":"), allow_nan=False) + "\n")
            journal.flush()
            os.fsync(journal.fileno())
            io_ms.append((perf_counter() - write_started) * 1000)
    boundary, _, _ = world.decision_checkpoint_boundary()
    state_path = path / "memory.json"
    policy.save_state(world, state_path)
    policy.memory.states.clear()
    policy.load_state(world, state_path)
    if policy.memory.export() != {k: v for k, v in read(state_path).items() if k != "boundary"}:
        raise ValueError("Reloaded resident state differs from saved state.")
    (path / "world.json").write_text(json.dumps(world.report(), separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    report = {"arm": arm, "model": policy.identity, "seed": 61, "initial_population": 20, "cap": 50,
              "requested_rounds": rounds, "completed_rounds": len(world.rounds),
              "final_active": len(world.active()), "max_active": max_active, "max_active_plus_reserved": max_occupied,
              "average_active": sum(row["active"] for row in world.rounds) / len(world.rounds),
              "initial_groups": initial_groups, "group_rounds": groups,
              "initial_group_last_active_round": max((max(groups.get(key, [0])) for key in initial_groups), default=0),
              "final_groups": world.rounds[-1]["groups"], "deaths": dict(Counter(row["cause"] for row in world.deaths)),
              "arrivals": dict(Counter(event["details"]["source"] for event in world.events if event["kind"] == "new_resident")),
              "events": dict(events), "examples": representative, "decisions": dict(stats),
              "per_100_resident_decisions": {kind: 100 * stats[f"chosen_{kind}"] / stats["resident_decisions"]
                                             for kind in ("share", "join", "produce")},
              "trait_changes": dict(traits) | {"affected_residents": len(trait_residents)},
              "recurrent_updates": policy.memory.updates, "memory_roundtrip": True,
              "program_resident": policy.program_decisions, "neural_resident": policy.model_decisions,
              "council_neural": policy.council_decisions, "forced_npc": policy.npc_decisions, "llm_calls": 0,
              "memory_ablation": {"sampled": len(samples), "different_actions": sum(r["choice"] != r["reset"] for r in samples),
                                  "different_scores": sum(r["maximum_score_change"] > 0 for r in samples),
                                  "changed": [r for r in samples if r["choice"] != r["reset"]]},
              "boundary": boundary, "timing": {"core_seconds": sum(core_ms) / 1000, "round_core": timings(core_ms),
                                               "round_journal_seconds": sum(io_ms) / 1000, "round_journal": timings(io_ms),
                                               "resident_delegated": timings(rank_ms), "cpu_seconds": process_time() - cpu,
                                               "wall_seconds": perf_counter() - started}}
    (path / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return report


def hashes(path):
    with (path / "rounds.jsonl").open(encoding="utf-8") as source:
        return [json.loads(line)["sha256"] for line in source]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=("v2", "small", "wide"), required=True)
    parser.add_argument("--weights", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rounds", default=100, type=int)
    parser.add_argument("--replay-of", type=Path)
    args = parser.parse_args()
    if args.arm != "v2" and args.weights is None:
        parser.error("Learned arms require --weights.")
    if args.rounds < 1:
        parser.error("At least one round is required.")
    torch.set_num_threads(1)
    report = run(args.out, args.arm, args.weights, args.rounds)
    if args.replay_of:
        equal = (hashes(args.replay_of) == hashes(args.out)
                 and read(args.replay_of / "memory.json") == read(args.out / "memory.json")
                 and report["boundary"] == read(args.replay_of / "summary.json")["boundary"])
        (args.out / "replay.json").write_text(json.dumps({"matches": equal, "rounds": report["completed_rounds"]}) + "\n",
                                             encoding="utf-8")
        if not equal:
            raise ValueError("Deterministic pressure replay mismatched.")
    print(args.arm, report["completed_rounds"], report["final_active"], report["decisions"], report["timing"], flush=True)


if __name__ == "__main__":
    main()
