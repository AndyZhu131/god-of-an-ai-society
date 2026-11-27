"""Journal and replay an unmodified seed-61 A/D trajectory through round 100."""

import argparse
import json
import os
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import torch

from agents import AgentHarness, Decision
from decisions import ModelUnavailable
from run_ashlands_live import load_world
from scenarios.ashlands.resource_points import LEGACY_RESOURCE_POINTS

from ..ollama_cards import GEMMA, HERE, get_ollama, memory_snapshot
from .ashlands import frames
from .model import Ranker
from .run import GAME_SEEDS, TIMEOUT, Policies, ollama_ready, summarize


SEED = GAME_SEEDS[0]
HORIZON = 100
CHECKPOINTS = (30, 100)
WEIGHTS = HERE / "out" / "four-way" / "D_weights.pt"


def atomic_json(path, data):
    pending = path.with_suffix(path.suffix + ".tmp")
    with pending.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(pending, path)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def world_hash(world):
    return sha256(json.dumps(world.report(), sort_keys=True).encode()).hexdigest()


def load_ranker(weights):
    model = Ranker()
    model.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
    return model.eval().requires_grad_(False)


def settled_rounds(directory):
    return [read_json(path) for path in sorted(directory.glob("round-???.json"))]


def replay(world, journal, policy):
    """Replay only fully settled decisions, checking the authoritative world after each round."""
    for record in journal:
        if record["round"]["round"] != world.tick:
            raise ValueError(f"Missing or unordered settled round {world.tick}.")
        if policy.bank is not None:
            policy.prepare(frames(world))
        decisions = {(row["role"], row["resident"]): Decision(**row["selected"]) for row in record["decisions"]}
        world.advance(lambda turn: decisions.pop(("resident", turn.resident_id)),
                      lambda turn: decisions.pop(("council", turn.resident_id)))
        if decisions or world_hash(world) != record["world_sha256"]:
            raise ValueError(f"Replay diverged from the journal at round {world.tick - 1}.")
    policy.update_times.clear()


def save_checkpoint(directory, world, policy, journal):
    number = journal[-1]["round"]["round"]
    path = directory / f"checkpoint-{number:03}.json"
    if path.exists():
        return
    report = world.report()
    stats = Counter()
    for record in journal:
        for row in record["model_stats"].values():
            stats.update(row)
    snapshot = {"round": number, "world_sha256": world_hash(world), "world": report,
                "cumulative_round_wall_seconds": sum(row["timing"]["round"] for row in journal),
                "cumulative_summary": summarize([d for row in journal for d in row["decisions"]], {"all": stats}),
                "warmup_is_separate": True, "memory_state": None}
    if policy.bank is not None:
        memory = directory / f"memory-{number:03}.json"
        pending = memory.with_suffix(".tmp")
        policy.bank.save(pending)
        with pending.open("ab") as handle:
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(pending, memory)
        snapshot["memory_state"] = memory.name
    atomic_json(path, snapshot)


def run(mode, directory, model, settings, *, resume=False, horizon=HORIZON, checkpoints=CHECKPOINTS,
        on_phase=None):
    directory.mkdir(exist_ok=True)
    world = load_world("ashlands", SEED, resources=LEGACY_RESOURCE_POINTS)
    policy = Policies(world, SEED, mode, {"D": model})
    meta = {**settings, "mode": mode, "seed": SEED, "planned_rounds": horizon,
            "initial_world_sha256": world_hash(world), "timeout_seconds": TIMEOUT}
    meta_path = directory / "metadata.json"
    if meta_path.exists():
        if not resume or read_json(meta_path) != meta:
            raise ValueError(f"Output already exists or has different inputs: {directory}")
    else:
        atomic_json(meta_path, meta)
    journal = settled_rounds(directory)
    replay(world, journal, policy)
    if journal and (len(journal) in checkpoints or not world.active()):
        save_checkpoint(directory, world, policy, journal)
    if len(journal) >= horizon or not world.active():
        status = "complete" if len(journal) >= horizon else "terminal_no_active_residents"
        progress_path = directory / "progress.json"
        if not progress_path.exists() or read_json(progress_path)["status"] != status:
            atomic_json(progress_path, {"status": status, "last_settled": len(journal)})
        return True

    def progress(status, **extra):
        data = {"status": status, "last_settled": len(journal), "next_round": world.tick,
                "wall_seconds_since_start_or_resume": perf_counter() - started,
                "cumulative_settled_round_seconds": total_wall, **extra}
        atomic_json(directory / "progress.json", data)

    started = perf_counter()
    total_wall = sum(row["timing"]["round"] for row in journal)
    attempted = None
    before = policy.stats()
    try:
        if mode == "A":
            # The game requests keep the original provider's retry and timeout behavior.
            if on_phase:
                on_phase("warmup")
            warmup = ollama_ready()
            if on_phase:
                on_phase(None)
            capture_path = directory / f"warmup-at-{world.tick:03}.json"
            if capture_path.exists():
                capture_path = capture_path.with_name(f"warmup-{len(list(directory.glob('warmup-*.json'))) + 1:03}.json")
            atomic_json(capture_path, warmup)
            if "error" in warmup:
                # A failed preload can still leave an available server for the real production request.
                names = {row["name"] for row in get_ollama("tags")["models"]}
                if GEMMA not in names:
                    raise ModelUnavailable(warmup["error"])
        progress("running")
        if on_phase:
            on_phase("game")
        while world.tick <= horizon and world.active():
            number = world.tick
            attempt = len(list(directory.glob(f"attempt-{number:03}-*.jsonl"))) + 1
            attempted = directory / f"attempt-{number:03}-{attempt:02}.jsonl"
            before = policy.stats()
            start_event, start_rel = len(world.events), len(world.relationship_updates)
            wall_start = perf_counter()
            prepared = frames(world)
            policy.prepare(prepared)
            frame_seconds = perf_counter() - wall_start
            persisted = 0.0
            policy.trace.clear()
            policy.update_times[:] = policy.update_times[-1:]
            with attempted.open("x", encoding="utf-8", newline="\n") as log:
                def choose(turn, role):
                    nonlocal persisted
                    answer = policy.choose(turn, role)
                    offer = policy.routed_turn or turn
                    row = policy.trace[-1]
                    row["offered_actions"] = [asdict(action) for action in offer.actions]
                    begin = perf_counter()
                    log.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
                    log.flush()
                    os.fsync(log.fileno())
                    persisted += perf_counter() - begin
                    return answer

                resident = AgentHarness(lambda turn: choose(turn, "resident"))
                council = AgentHarness(lambda turn: choose(turn, "council"))
                world.advance(resident, council)
            outcomes = {(role, t.turn.resident_id): asdict(t.outcome) for role, harness in
                        (("resident", resident), ("council", council)) for t in harness.traces}
            for row in policy.trace:
                row["settled"] = outcomes[(row["role"], row["resident"])]
            duration = perf_counter() - wall_start
            decision_seconds = sum(row["wall_seconds"] for row in policy.trace)
            stats = {role: {key: value - before[role][key] for key, value in row.items()}
                     for role, row in policy.stats().items()}
            record = {"round": world.rounds[-1], "world_sha256": world_hash(world),
                      "timing": {"round": duration, "frames_and_psychology": frame_seconds,
                                 "recurrent_update": policy.update_times[-1]["wall_seconds"] if policy.bank else 0,
                                 "decisions": decision_seconds, "durable_decision_writes": persisted,
                                 "engine_and_trace": duration - decision_seconds - frame_seconds - persisted},
                      "model_stats": stats, "summary": summarize(policy.trace, stats),
                      "decisions": policy.trace.copy(), "events": world.events[start_event:],
                      "relationship_updates": world.relationship_updates[start_rel:],
                      "timeline": {agent: {"frame": asdict(frame), "evidence": evidence}
                                   for agent, (frame, evidence) in prepared.items()},
                      "active_trust": {agent: {target: relation.trust for target, relation in
                                                world.residents[agent].relationships.items()}
                                       for agent in world.active()}}
            atomic_json(directory / f"round-{number:03}.json", record)
            journal.append(record)
            total_wall += duration
            attempted = None
            if number in checkpoints or not world.active() or number == horizon:
                save_checkpoint(directory, world, policy, journal)
            progress("running", active=len(world.active()), last_round_seconds=duration)
            if number == 1 or number % 5 == 0 or not world.active():
                print(f"{mode} round {number}: {len(world.active())} active, {duration:.2f}s this round, "
                      f"{total_wall:.1f}s settled", flush=True)
        if on_phase:
            on_phase(None)
        progress("complete" if len(journal) == horizon else "terminal_no_active_residents",
                 active=len(world.active()), gemma_memory=memory_snapshot(GEMMA) if mode == "A" else None)
        return True
    except (Exception, KeyboardInterrupt) as error:
        if on_phase:
            on_phase(None)
        failed_stats = policy.stats()
        failure = {"type": type(error).__name__, "message": str(error), "round": world.tick,
                   "last_settled": len(journal), "attempt_file": attempted.name if attempted else None,
                   "wall_seconds_since_start_or_resume": perf_counter() - started,
                   "model_stats_since_resume": failed_stats,
                   "failed_round_model_stats": {role: {key: value - before[role][key] for key, value in row.items()}
                                               for role, row in failed_stats.items()} if attempted else {}}
        atomic_json(directory / f"failure-{len(list(directory.glob('failure-*.json'))) + 1:03}.json", failure)
        progress("interrupted" if isinstance(error, KeyboardInterrupt) else "failed", error=failure)
        if not isinstance(error, (ModelUnavailable, OSError, KeyboardInterrupt)):
            raise
        print(f"{mode} {failure['type']} after round {len(journal)}: {error}", flush=True)
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mode", choices=("D", "A", "both"), default="both")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    args.out.mkdir(parents=True, exist_ok=True)
    settings = {"D_weights": str(WEIGHTS.relative_to(HERE)), "D_weights_sha256": sha256(WEIGHTS.read_bytes()).hexdigest(),
                "gemma_model": GEMMA, "torch_version": torch.__version__}
    model = load_ranker(WEIGHTS)
    for mode in ("DA" if args.mode == "both" else args.mode):
        if not run(mode, args.out / mode, model, settings, resume=args.resume):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
