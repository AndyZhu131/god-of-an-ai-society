"""Compare local models on six frozen Ashlands decision requests."""

import argparse
import json
from dataclasses import asdict
from hashlib import sha256
from math import ceil
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from urllib.error import URLError
from urllib.request import urlopen

from agents import Action, AgentHarness, Decision, Turn, has_non_latin_letters
from decisions import (OLLAMA_URL, SCHEMA_RETRY_FEEDBACK, ModelUnavailable, OllamaPolicy,
                       RetryableModelError)
from run_ashlands import COUNCIL_PROMPT, PROMPT, scripted_ashlands_policies
from run_ashlands_live import load_world
from scenarios.ashlands.resource_points import LEGACY_RESOURCE_POINTS
from scenarios.ashlands.engine import ScorePolicy
from scenarios.ashlands.factions import council_turn


HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "frozen_cards.json"
GEMMA = "gemma4:12b"
COMPACT = "LiquidAI/lfm2.5-2.6b:latest"
SEED = 17


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def capture_cards():
    world = load_world("ashlands", SEED, resources=LEGACY_RESOURCE_POINTS)
    scripted, council = scripted_ashlands_policies(world, True)
    cards = []

    def freeze(identifier, role, turn):
        prompt = PROMPT if role == "resident" else COUNCIL_PROMPT
        if has_non_latin_letters(prompt + turn.card):
            raise ValueError(f"Review translated fields before freezing {identifier}.")
        cards.append({"id": identifier, "role": role, "prompt": prompt, "turn": asdict(turn)})

    for tick in range(1, 5):
        resident = {1: ("resident-medium", "R11"), 2: ("resident-high", "R13"),
                    3: ("resident-low", "R15")}.get(tick)
        if resident:
            identifier, resident_id = resident

            def delegate(turn):
                freeze(identifier, "resident", turn)
                return Decision(turn.actions[0].id)

            ScorePolicy(delegate, npc_ids=world.npc_ids)(world.observation(resident_id))
            if not cards or cards[-1]["id"] != identifier:
                raise ValueError(f"The hybrid policy did not delegate {identifier}.")
        if tick == 2:
            freeze("council-low", "council", council_turn(world, "F-IRON", reserve_only=True))
        if tick == 1:
            freeze("council-medium", "council", council_turn(world, "F-ARK"))
        if tick == 4:
            freeze("council-high", "council", council_turn(world, "F-MUTUAL"))
        if tick < 4:
            world.advance(scripted, council)
    return {"seed": SEED, "cards": sorted(cards, key=lambda card: card["id"])}


def unpack(card):
    data = card["turn"]
    return Turn(data["resident_id"], data["card"], tuple(Action(**a) for a in data["actions"]),
                data["round_number"])


def provider(model, prompt, timeout):
    return OllamaPolicy(model, think=False, timeout=timeout, seed=SEED, prompt=prompt,
                        num_predict=256)


def sample(policy, turn):
    """Use the production schema and legal-ID check, with at most one total retry."""
    request = policy.build_request(turn)
    attempts = []
    started = perf_counter()
    for _ in range(2):
        start = perf_counter()
        attempt = {"status": "invalid"}
        attempts.append(attempt)
        try:
            response = policy.chat(request)
        except ModelUnavailable as error:
            cause = error.__cause__
            reason = cause.reason if isinstance(cause, URLError) else cause
            timeout = isinstance(reason, TimeoutError) or getattr(cause, "code", None) in (408, 504)
            attempt.update(status="timeout" if timeout else "error", error=str(error))
            if not isinstance(error, RetryableModelError):
                break
        else:
            message = response.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            attempt.update(content=content, **{key: response.get(key) for key in (
                "eval_count", "prompt_eval_count", "done_reason", "load_duration", "total_duration")})
            try:
                decision = policy.decode_decision(json.loads(content))
                feedback = policy.validation_error(turn, decision)
            except (KeyError, TypeError, ValueError):
                feedback = SCHEMA_RETRY_FEEDBACK
            if feedback is None:
                attempt.update(status="valid", decision=asdict(decision))
                break
            request["messages"][0]["content"] += f"\n{feedback}"
        finally:
            attempt["wall_seconds"] = perf_counter() - start
    return {"wall_seconds": perf_counter() - started, "attempts": attempts}


def summarize(rows):
    attempts = [attempt for row in rows for attempt in row["attempts"]]
    durations = sorted(row["wall_seconds"] for row in rows)
    tokens = [attempt["eval_count"] for attempt in attempts if attempt.get("eval_count") is not None]
    return {"cards": len(rows), "valid_first_pass": sum(row["attempts"][0]["status"] == "valid" for row in rows),
            "valid_final": sum(row["attempts"][-1]["status"] == "valid" for row in rows),
            "retries": len(attempts) - len(rows),
            **{status: sum(attempt["status"] == status for attempt in attempts)
               for status in ("invalid", "error", "timeout")},
            "wall_mean_seconds": mean(durations) if durations else None,
            "wall_p50_seconds": median(durations) if durations else None,
            "wall_p95_seconds": durations[ceil(len(durations) * 0.95) - 1] if durations else None,
            "generated_tokens_total": sum(tokens) if tokens else None,
            "generated_tokens_mean_per_reported_attempt": mean(tokens) if tokens else None,
            "attempts_with_generated_token_count": len(tokens)}


def get_ollama(endpoint):
    with urlopen(f"{OLLAMA_URL}/api/{endpoint}", timeout=5) as response:
        return json.load(response)


def model_key(name):
    return (name if ":" in name else f"{name}:latest").casefold()


def memory_snapshot(model):
    try:
        return [item for item in get_ollama("ps")["models"]
                if model_key(item["name"]) == model_key(model)]
    except OSError as error:
        return {"error": str(error)}


def smoke(model, timeout):
    """Settle one real hybrid round with the compact model as both delegates."""
    world = load_world("ashlands", SEED, resources=LEGACY_RESOURCE_POINTS)
    rows = []

    def run(role, prompt):
        policy = provider(model, prompt, timeout)

        def decide(turn):
            row = sample(policy, turn)
            rows.append(dict(row, role=role, resident_id=turn.resident_id))
            return Decision(**row["attempts"][-1].get("decision", {"action_id": ""}))

        return decide

    residents = ScorePolicy(run("resident", PROMPT), npc_ids=world.npc_ids)
    council = AgentHarness(run("council", COUNCIL_PROMPT))
    start = perf_counter()
    world.advance(residents, council)
    counts = summarize(rows)
    passed = counts["valid_final"] == len(rows) and {row["role"] for row in rows} == {"resident", "council"}
    return {"status": "passed" if passed else "failed", "wall_seconds": perf_counter() - start,
            "rounds_settled": len(world.rounds), "scripted_residents": residents.program_decisions,
            "summary": counts, "rows": rows}


def benchmark(fixture, models, timeout, smoke_model):
    report = {"fixture_sha256": sha256(fixture.read_bytes()).hexdigest(), "models": {},
              "requested_models": list(models), "requested_smoke_model": smoke_model,
              "settings": {"seed": SEED, "timeout_seconds_per_attempt": timeout, "think": False,
                           "num_ctx": 4096, "num_predict": 256, "temperature": 0.55, "max_attempts": 2}}
    cards = json.loads(fixture.read_text(encoding="utf-8"))["cards"]
    try:
        installed = {model_key(item["name"]): item for item in get_ollama("tags")["models"]}
        report["ollama_version"] = get_ollama("version").get("version")
    except OSError as error:
        report.update(status="blocked", preflight_error=str(error))
        return report
    for model in models:
        entry = {"rows": [], "installed_metadata": installed.get(model_key(model))}
        report["models"][model] = entry
        if entry["installed_metadata"] is None:
            entry["status"] = "missing_model"
            continue
        start = perf_counter()
        warmup = provider(model, cards[0]["prompt"], timeout)
        request = warmup.build_request(unpack(cards[0]))
        request["messages"] = []
        try:
            warmup.chat(request)
        except ModelUnavailable as error:
            entry["warmup_error"] = str(error)
        entry["warmup_wall_seconds"] = perf_counter() - start
        for card in cards:
            print(f"{model} {card['id']}", flush=True)
            row = sample(provider(model, card["prompt"], timeout), unpack(card))
            entry["rows"].append(dict(row, card_id=card["id"], role=card["role"]))
        counts = summarize(entry["rows"])
        status = "measured" if counts["valid_final"] or counts["invalid"] else "no_responses"
        entry.update(status=status, memory=memory_snapshot(model), summary=counts,
                     by_role={role: summarize([row for row in entry["rows"] if row["role"] == role])
                              for role in ("resident", "council")})
    if smoke_model:
        report["smoke"] = (smoke(smoke_model, timeout) if model_key(smoke_model) in installed
                           else {"status": "missing_model"})
    measured = all(entry["status"] == "measured" for entry in report["models"].values())
    passed_smoke = not smoke_model or report["smoke"]["status"] == "passed"
    report["status"] = "measured" if measured and passed_smoke else "incomplete"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "run"))
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--out", type=Path, default=HERE / "out" / "ollama.json")
    parser.add_argument("--models", nargs="+", default=(GEMMA, COMPACT))
    parser.add_argument("--timeout", type=float, default=20)
    parser.add_argument("--smoke", metavar="MODEL")
    args = parser.parse_args()
    if not 0 < args.timeout <= 120:
        parser.error("--timeout must be greater than zero and at most 120 seconds")
    if args.mode == "freeze":
        write_json(args.fixture, capture_cards())
        print(args.fixture)
        return 0
    report = benchmark(args.fixture, args.models, args.timeout, args.smoke)
    write_json(args.out, report)
    print(f"{report['status']}: {args.out}")
    return 0 if report["status"] == "measured" else 1


if __name__ == "__main__":
    raise SystemExit(main())
