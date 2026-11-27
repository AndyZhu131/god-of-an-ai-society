"""Aggregate settled rounds, replay D's memory, and compare a bounded matched panel."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

import torch

from agents import Action, Decision, Turn
from decisions import ModelUnavailable
from run_ashlands_live import load_world
from scenarios.ashlands.resource_points import LEGACY_RESOURCE_POINTS

from .ashlands import Choices
from .long_horizon import CHECKPOINTS, SEED, WEIGHTS, atomic_json, load_ranker, read_json, settled_rounds
from .model import Frame, MemoryBank
from .run import Policies, distribution, ranking, summarize


def frames_from(record):
    return {actor: (Frame(**row["frame"]), row["evidence"]) for actor, row in record["timeline"].items()}


def turn_from(row):
    return Turn(row["resident"], json.dumps(row["source_card"], separators=(",", ":")),
                tuple(Action(**action) for action in row["offered_actions"]), row["round"])


def aggregate(directory, journal, target):
    rounds = journal[:target]
    progress = read_json(directory / "progress.json")
    terminal = progress["status"] == "terminal_no_active_residents"
    status = "terminal_early" if terminal else "pending"
    if progress["status"] in {"failed", "interrupted"}:
        status = "incomplete_error"
    result = {"requested_checkpoint": target, "settled_rounds": len(rounds), "run_status": progress["status"],
              "checkpoint_status": "reached" if len(rounds) == target else status,
              "warmups": [read_json(path) for path in sorted(directory.glob("warmup-*.json"))],
              "load_only_recovery": [read_json(path) for path in sorted(directory.glob("preload-recovery*.json"))],
              "failures": [read_json(path) for path in sorted(directory.glob("failure-*.json"))],
              "run_elapsed_seconds_including_startup_and_journaling": progress.get("wall_seconds_since_start_or_resume")}
    if not rounds:
        return result
    stats = Counter()
    events = Counter()
    by_role, by_individual = defaultdict(Counter), defaultdict(Counter)
    decisions = []
    trajectory = []
    timings = Counter()
    outcomes = Counter()
    attempts_by_actor = Counter()
    for record in rounds:
        timings.update(record["timing"])
        events.update(event["kind"] for event in record["events"])
        for values in record["model_stats"].values():
            stats.update(values)
        trust = [value for relations in record["active_trust"].values() for value in relations.values()]
        estimates = {}
        for row in record["decisions"]:
            decisions.append(row)
            kind = row["action_kind"] or "invalid"
            by_role[row["role"]][kind] += 1
            by_individual[row["resident"]][kind] += 1
            outcomes[row["settled"]["status"]] += 1
            attempts_by_actor[row["backend"]] += max(0, row["attempts"] - 1)
            estimates[row["resident"]] = row["effective_psychology"]
        trajectory.append({**record["round"], "wall": record["timing"], "decisions": len(record["decisions"]),
                           "llm_calls": record["summary"]["llm"]["calls"], "directed_trust_links": len(trust),
                           "directed_trust_mean": mean(trust) if trust else None,
                           "effective_trust_mean": mean(x[0] for x in estimates.values()) if estimates else None,
                           "effective_caution_mean": mean(x[1] for x in estimates.values()) if estimates else None})
    final = rounds[-1]["round"]
    deaths = [event for record in rounds for event in record["events"] if event["kind"] == "death"]
    result.update(summary=summarize(decisions, {"all": stats}), settled_outcomes=outcomes, fallback_count=0,
                  extra_model_attempts=attempts_by_actor["gemma"], transport_failures=stats["attempts"] - stats["calls"],
                  schema_retries=stats["retries"], invalid_model_responses=stats["invalid"],
                  model_server_wall_seconds=stats["total_duration_ns"] / 1e9,
                  model_generation_seconds=stats["eval_duration_ns"] / 1e9,
                  cumulative_wall_seconds=timings,
                  delegated_selection_wall_seconds=sum(row["wall_seconds"] for row in decisions if row["backend"] != "deterministic"),
                  round_wall_distribution=distribution(row["timing"]["round"] for row in rounds),
                  actions_by_role=by_role, actions_by_individual=by_individual, events=events, end=final,
                  deaths_by_cause=Counter(event["details"]["cause"] for event in deaths),
                  final_deaths=[event for event in deaths if event["round"] == final["round"]],
                  reported_gemma_memory=progress.get("gemma_memory"), per_round=trajectory)
    return result


@torch.inference_mode()
def without_history(model, bank, turn, elapsed):
    frame, hidden, _ = bank.states[turn.resident_id]
    features = torch.tensor([frame.features], dtype=torch.float32)
    reset, psychology = model.update(features, torch.zeros_like(hidden), torch.tensor([[elapsed]], dtype=torch.float32))
    choices = Choices.read(turn)
    candidates = torch.tensor([list(choices.effects.values())], dtype=torch.float32)
    scores = model.score(features, reset, psychology, candidates)[0].tolist()
    return dict(zip(choices.effects, scores)), psychology[0].tolist()


@torch.inference_mode()
def replay_memory(journal, model, selected=()):
    bank = MemoryBank(model)
    selected_keys = {(row["round"], row["role"], row["resident"]) for row in selected}
    trace, diagnostic_rows, snapshots = {}, [], []
    for record in journal:
        previous = {agent: (frame.time, hidden) for agent, (frame, hidden, _) in bank.states.items()}
        active = frames_from(record)
        for agent, (frame, _) in active.items():
            bank.observe(agent, frame)
        hidden = [bank.states[agent][1] for agent in active]
        prior_deltas = [(bank.states[agent][1] - previous[agent][1]).abs().mean().item()
                        for agent in active if agent in previous]
        estimates = [bank.psychology(agent) for agent in active]
        snapshots.append({"round": record["round"]["round"], "active_in_frame": len(active),
                          "mean_trust": mean(p[0] for p in estimates), "mean_caution": mean(p[1] for p in estimates),
                          "saturated_hidden_fraction_abs_at_least_0_95": torch.cat(hidden).abs().ge(0.95).float().mean().item(),
                          "mean_absolute_frame_to_frame_hidden_delta": mean(prior_deltas) if prior_deltas else None})
        for row in record["decisions"]:
            key = (row["round"], row["role"], row["resident"])
            if row["backend"] != "cfc" and key not in selected_keys:
                continue
            turn = turn_from(row)
            choices = Choices.read(turn)
            full = dict(zip(choices.effects, bank.scores(turn.resident_id, list(choices.effects.values()), joint=True)))
            prior_time = previous[turn.resident_id][0] if turn.resident_id in previous else 0
            zero, reset_psych = without_history(model, bank, turn, active[turn.resident_id][0].time - prior_time)
            action, reset_action = ranking(full)[0], ranking(zero)[0]
            if row["backend"] == "cfc" and (action != row["selected"]["action_id"] or any(
                    abs(full[k] - v) > 1e-6 for k, v in row["scores"].items())):
                raise ValueError(f"D's replay changed recorded candidate scores at {key}.")
            item = {"round": row["round"], "resident": row["resident"], "role": row["role"],
                    "action_id": action, "reset_action_id": reset_action, "top_changed": action != reset_action,
                    "trust_caution": bank.psychology(turn.resident_id), "reset_trust_caution": reset_psych,
                    "evidence": row["visible_evidence"], "scores": full, "reset_scores": zero,
                    "grounding": choices.ground(turn.action_for(Decision(action)))}
            if row["backend"] == "cfc":
                diagnostic_rows.append(item)
            if key in selected_keys:
                trace[key] = item
    return {"rounds": snapshots, "delegates": diagnostic_rows}, trace


def select_panel(journals):
    phases = [("early", 1, 10), ("mid", 11, 30), ("late", 31, 100)]
    panel = []
    for phase, low, high in phases:
        for mode in "AD":
            cases = [row for rec in journals[mode] if low <= rec["round"]["round"] <= high
                     for row in rec["decisions"] if row["backend"] != "deterministic"]
            roles = ("resident", "council") if mode == "A" else ("resident" if phase == "early" else "council",)
            for role in roles:
                eligible = [row for row in cases if row["role"] == role]
                if eligible:
                    chosen = (max if role == "resident" else min)(eligible, key=lambda row: row["candidate_count"])
                    panel.append((phase, mode, chosen))
    return panel


def matched_panel(out, journals, model):
    panel = select_panel(journals)
    _, shadow_a = replay_memory(journals["A"], model, [row for _, mode, row in panel if mode == "A"])
    _, shadow_d = replay_memory(journals["D"], model, [row for _, mode, row in panel if mode == "D"])
    policy = Policies(load_world("ashlands", SEED, resources=LEGACY_RESOURCE_POINTS), SEED, "A", {})
    progress = read_json(out / "A" / "progress.json")
    blocked = progress.get("error") if progress["status"] == "failed" and not journals["A"] else None
    entries = []
    for phase, source, row in panel:
        key = (row["round"], row["role"], row["resident"])
        entry = {"phase": phase, "source": source, "round": row["round"], "role": row["role"],
                 "resident": row["resident"], "candidate_count": row["candidate_count"],
                 "source_decision": row, "D": (shadow_a if source == "A" else shadow_d)[key]}
        if source == "A":
            entry["A"] = row
        elif blocked:
            entry["A_status"] = "skipped_after_episode_failure"
            entry["A_error"] = blocked["message"]
        else:
            policy.prepare(frames_from(journals["D"][row["round"] - 1]))
            try:
                policy.choose(turn_from(row), row["role"], frozen=True)
                entry["A"] = policy.trace[-1]
            except (ModelUnavailable, OSError) as error:
                entry["A_error"] = str(error)
        entries.append(entry)
        atomic_json(out / "panel.json", {"entries": entries, "planned_cases": len(panel),
                                         "new_A_model_calls": policy.stats()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--panel", action="store_true", help="Permit up to three fresh A decisions on D contexts.")
    args = parser.parse_args()
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    journals = {mode: settled_rounds(args.out / mode) for mode in "AD"}
    for target in CHECKPOINTS:
        atomic_json(args.out / f"comparison-{target:03}.json", {
            mode: aggregate(args.out / mode, records, target) for mode, records in journals.items()})
    model = load_ranker(WEIGHTS)
    diagnostic, _ = replay_memory(journals["D"], model)
    atomic_json(args.out / "D-history-ablation.json", diagnostic)
    if args.panel:
        matched_panel(args.out, journals, model)


if __name__ == "__main__":
    main()
