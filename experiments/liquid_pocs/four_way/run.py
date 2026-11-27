"""Train, test, and run the four isolated Ashlands architectures."""

import argparse
import json
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from math import ceil
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from types import SimpleNamespace

import torch

from agents import AgentHarness, Decision, has_non_latin_letters
from decisions import ModelUnavailable
from run_ashlands import PROMPT, ashlands_policies, scripted_ashlands_policies
from run_ashlands_live import load_world
from scenarios.ashlands.resource_points import LEGACY_RESOURCE_POINTS
from scenarios.ashlands.engine import ScorePolicy

from ..ollama_cards import FIXTURE, GEMMA, HERE, get_ollama, memory_snapshot, provider, unpack, write_json
from .ashlands import Choices, frames
from .data import SEED, diagnostics, fit_models
from .model import MemoryBank, Ranker


MODES = "ABCD"
GAME_SEEDS = (61, 67)
ROUNDS = 3
TIMEOUT = 20


def ranking(scores):
    return sorted(scores, key=lambda key: (-scores[key], key))


class Policies:
    def __init__(self, world, seed, mode, models):
        self.mode = mode
        self.bank = MemoryBank(models["C" if mode == "C" else "D"]) if mode != "A" else None
        self.trace, self.update_times = [], []
        self.rows, self.raw, self.providers = {}, {}, {}
        if mode in "AB":
            args = SimpleNamespace(backend="ollama", model=GEMMA, seed=seed, mode="hybrid", think=False,
                                   factions=True, leader_model=None, leader_think=False,
                                   leader_tokens=None, leader_timeout=TIMEOUT)
            self.resident_policy, council, resident_model, council_model = ashlands_policies(world, args)
            self.raw = {"resident": self.resident_policy.delegate, "council": council.policy}
            self.providers = {"resident": resident_model, "council": council_model}
            for model in self.providers.values():
                model.timeout = TIMEOUT
            self.resident_policy.delegate = lambda turn: self.delegate(turn, "resident")
        else:
            self.resident_policy = ScorePolicy(lambda turn: self.delegate(turn, "resident"), npc_ids=world.npc_ids)

    def prepare(self, timeline):
        self.rows = timeline
        if self.bank:
            start = perf_counter()
            for agent, (frame, _) in self.rows.items():
                self.bank.observe(agent, frame)
            self.update_times.append({"agents": len(self.rows), "wall_seconds": perf_counter() - start})

    def psychological_view(self, agent):
        frame, _ = self.rows[agent]
        return self.bank.psychology(agent) if self.mode in "BD" else frame.deterministic

    def delegate(self, turn, role):
        self.routed_turn = turn
        if self.mode in "CD":
            choices = Choices.read(turn)
            scores = self.bank.scores(turn.resident_id, list(choices.effects.values()), joint=self.mode == "D")
            self.scores = dict(zip(choices.effects, scores))
            return Decision(ranking(self.scores)[0])
        if has_non_latin_letters(turn.card):
            raise ValueError("A Gemma card contains non-English-facing script.")
        model = self.providers[role]
        base = model.prompt
        if self.mode == "B":
            trust, caution = self.psychological_view(turn.resident_id)
            model.prompt += (f"\nYour experimental psychology estimates are trust {trust:.3f} and caution "
                             f"{caution:.3f} on scales from 0 to 1. Treat them as tendencies. "
                             "They establish no facts about other people or events.")
        try:
            return self.raw[role](turn)
        finally:
            model.prompt = base

    def choose(self, turn, role, *, frozen=False):
        self.routed_turn, self.scores = None, None
        model = self.providers.get(role)
        attempts = model.stats.attempts if model else 0
        start = perf_counter()
        decision = (self.resident_policy(turn) if role == "resident" and not frozen else self.delegate(turn, role))
        wall = perf_counter() - start
        offered = self.routed_turn or turn
        choices = Choices.read(offered)
        action = offered.action_for(decision)
        frame, evidence = self.rows[turn.resident_id]
        attempts = (model.stats.attempts - attempts) if model else 0
        self.trace.append({"round": turn.round_number, "resident": turn.resident_id, "role": role,
                           "selected": asdict(decision), "legal": action is not None,
                           "legal_first_pass": action is not None and attempts <= 1,
                           "backend": ("gemma" if model else "cfc") if self.routed_turn else "deterministic",
                           "wall_seconds": wall, "attempts": attempts, "candidate_count": len(offered.actions),
                           "legal_candidates": list(choices.effects), "source_card": choices.card,
                           "action_kind": action.kind if action else None, "grounding": choices.ground(action),
                           "effective_psychology": self.psychological_view(turn.resident_id),
                           "deterministic_psychology": frame.deterministic, "visible_evidence": evidence,
                           "scores": self.scores})
        return decision

    def stats(self):
        return {role: asdict(model.stats) for role, model in self.providers.items()}


def distribution(values):
    values = sorted(values)
    return {"mean": mean(values), "p50": median(values), "p95": values[ceil(len(values) * 0.95) - 1]} if values else None


def summarize(trace, stats):
    delegated = [row for row in trace if row["backend"] != "deterministic"]
    return {"decisions": len(trace), "legal_first_pass": sum(row["legal_first_pass"] for row in trace),
            "legal_final": sum(row["legal"] for row in trace), "routes": dict(Counter(row["backend"] for row in trace)),
            "by_action_kind": dict(Counter(row["action_kind"] for row in trace)),
            "grounding_flags": dict(Counter(row["grounding"]["flag"] for row in trace)),
            "grounding_mean": mean(row["grounding"]["score"] for row in trace) if trace else None,
            "generated_reasons": sum(row["backend"] == "gemma" and bool(row["selected"]["reason"]) for row in trace),
            "nonempty_gemma_messages": sum(row["backend"] == "gemma" and bool(row["selected"]["message"]) for row in trace),
            "decision_wall_seconds": distribution(row["wall_seconds"] for row in trace),
            "delegated_wall_seconds": distribution(row["wall_seconds"] for row in delegated),
            "llm": {key: sum(row[key] for row in stats.values()) for key in
                    ("calls", "attempts", "prompt_tokens", "generated_tokens", "retries", "timeouts", "invalid")}}


def frozen_timelines():
    world = load_world("ashlands", SEED, resources=LEGACY_RESOURCE_POINTS)
    policies = scripted_ashlands_policies(world, True)
    timeline = []
    for _ in range(4):
        timeline.append(frames(world))
        if len(timeline) < 4:
            world.advance(*policies)
    return timeline


def run_frozen(mode, models, cards, timeline):
    policy = Policies(load_world("ashlands", SEED, resources=LEGACY_RESOURCE_POINTS), SEED, mode, models)
    tick = 0
    for card in sorted(cards, key=lambda row: row["turn"]["round_number"]):
        turn = unpack(card)
        while tick < turn.round_number:
            policy.prepare(timeline[tick])
            tick += 1
        policy.choose(turn, card["role"], frozen=True)
        policy.trace[-1]["card_id"] = card["id"]
    return {"summary": summarize(policy.trace, policy.stats()), "decisions": policy.trace}


def checkpoint(world, bank, models, path, weights):
    bank.save(path)
    restored_model = Ranker()
    restored_model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
    restored = MemoryBank.load(restored_model, path)
    deltas, equal_ranks = [], []
    for agent, (frame, _) in frames(world).items():
        turn = world.observation(agent)
        choices = Choices.read(turn)
        a, b = bank.observe(agent, frame), restored.observe(agent, frame)
        left = dict(zip(choices.effects, bank.scores(agent, list(choices.effects.values()), joint=True)))
        right = dict(zip(choices.effects, restored.scores(agent, list(choices.effects.values()), joint=True)))
        deltas.extend(abs(x - y) for x, y in zip(a, b))
        deltas.extend(abs(left[key] - right[key]) for key in left)
        equal_ranks.append(ranking(left) == ranking(right))
    return {"resumed_agents": len(equal_ranks), "max_output_delta": max(deltas, default=0.0),
            "identical_rankings": sum(equal_ranks), "weights_unchanged": all(torch.equal(a, b) for a, b in
                zip(models["D"].state_dict().values(), restored_model.state_dict().values())),
            "state_file": path.name, "weights_file": weights.name}


def run_episode(mode, seed, models, out, path, *, rounds=ROUNDS):
    world = load_world("ashlands", seed, resources=LEGACY_RESOURCE_POINTS)
    fingerprint = sha256(json.dumps(world.report(), sort_keys=True).encode()).hexdigest()
    policy = Policies(world, seed, mode, models)
    residents = AgentHarness(lambda turn: policy.choose(turn, "resident"))
    councils = AgentHarness(lambda turn: policy.choose(turn, "council"))
    times, error = [], None
    try:
        for _ in range(rounds):
            start = perf_counter()
            policy.prepare(frames(world))
            world.advance(residents, councils)
            times.append(perf_counter() - start)
    except ModelUnavailable as exc:
        error = str(exc)
    outcomes = {(row.turn.round_number, row.turn.resident_id, role): asdict(row.outcome)
                for role, harness in (("resident", residents), ("council", councils)) for row in harness.traces
                if row.outcome is not None}
    for row in policy.trace:
        row["settled"] = outcomes.get((row["round"], row["resident"], row["role"]))
    report = world.report()
    result = {"seed": seed, "initial_world_sha256": fingerprint, "rounds": report["rounds"],
              "round_wall_seconds": times, "state_update_wall": policy.update_times, "error": error,
              "summary": summarize(policy.trace, policy.stats()), "decisions": policy.trace,
              "resolved_events": report["events"], "event_counts": report["event_counts"],
              "relationship_updates": report["relationship_updates"], "diplomacy": report["diplomacy"],
              "deaths": report["deaths"]}
    if mode == "D" and seed == GAME_SEEDS[0]:
        result["checkpoint"] = checkpoint(world, policy.bank, models, out / "D_state.json", out / "D_weights.pt")
    write_json(path, result)
    return {key: value for key, value in result.items() if key not in ("decisions", "resolved_events", "relationship_updates")}


def ollama_ready():
    try:
        if GEMMA not in {row["name"] for row in get_ollama("tags")["models"]}:
            return {"error": f"{GEMMA} is absent from the local Ollama model list."}
        start = perf_counter()
        provider(GEMMA, PROMPT, TIMEOUT).chat({"model": GEMMA, "messages": [], "stream": False,
                                             "options": {"num_ctx": 4096}, "keep_alive": "5m"})
        return {"version": get_ollama("version")["version"], "warmup_seconds": perf_counter() - start}
    except (OSError, ModelUnavailable) as error:
        return {"error": str(error)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "out" / "four-way")
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    models, learning = fit_models()
    for mode, model in models.items():
        torch.save(model.state_dict(), out / f"{mode}_weights.pt")
    write_json(out / "learning.json", learning)
    write_json(out / "diagnostics.json", diagnostics(models))
    ollama = ollama_ready()
    report = {"fixture_sha256": sha256(FIXTURE.read_bytes()).hexdigest(), "seeds": GAME_SEEDS,
              "rounds_per_episode": ROUNDS, "local_ollama": ollama,
              "cpu_parameter_bytes": {mode: sum(p.numel() * p.element_size() for p in m.parameters())
                                      for mode, m in models.items()}, "modes": {}}
    cards = json.loads(FIXTURE.read_text(encoding="utf-8"))["cards"]
    timeline = frozen_timelines()
    for mode in MODES:
        result = report["modes"][mode] = {"episodes": {}}
        if mode in "AB" and "error" in ollama:
            result["error"] = ollama["error"]
            continue
        print(f"{mode} frozen cards", flush=True)
        try:
            fixed = run_frozen(mode, models, cards, timeline)
            write_json(out / f"{mode}_frozen.json", fixed)
            result["frozen"] = fixed["summary"]
        except ModelUnavailable as exc:
            result["error"] = str(exc)
            continue
        for seed in GAME_SEEDS:
            print(f"{mode} seed {seed}", flush=True)
            result["episodes"][seed] = run_episode(mode, seed, models, out, out / f"{mode}_{seed}.json")
        if mode in "AB":
            result["gemma_memory"] = memory_snapshot(GEMMA)
        write_json(out / "report.json", report)
    write_json(out / "report.json", report)
    return int(any("error" in row or any(episode["error"] for episode in row["episodes"].values())
                   for row in report["modes"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
