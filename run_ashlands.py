"""Run the Ashlands settlement with CPU CfC, scripted decisions, or local Ollama."""

import argparse
import json
import os
import webbrowser
from datetime import datetime
from math import ceil
from pathlib import Path
from time import perf_counter, process_time, sleep

from agents import AgentHarness
from decisions import ModelUnavailable, OllamaPolicy, RetryableModelError
from scenarios.ashlands.cfc_policy import CfCPolicy, decision_round
from scenarios.ashlands.engine import AshlandsWorld, ScorePolicy
from scenarios.ashlands.experience import DEFAULT_V2_EXPERIENCE
from scenarios.ashlands.factions import FACTIONS, scripted_council
from scenarios.ashlands.resource_points import RESOURCE_POINTS
from run_social_test import ROOT, ensure_ollama, queue_codex_review
from society.social_benchmark import DEFAULT_SOCIAL_MODEL
from society.round_summary import RoundSummarizer
from society.chronicle import build_chronicle, configure_console, format_chronicle, format_round_summary, write_chronicle
from society.chronicle_translation import translate_summaries
from society.decision_features import V1, V2


PROMPT = """Play one fictional resident in the settlement. Only the state card describes the world.
Choose exactly one listed action ID. Consider your survival, your three personality tendencies,
relationships, group membership, and observable consequences. Resource requests may fail when
the station is oversubscribed or a public resource point has competing claimants.
A group charter is a voluntary social agreement, not a mandatory rule.
A public vote is the only way to change station priority. Do not invent events or new actions.
If preference scores are provided, treat them as guidance, not proof of consequences.
Return a short decision reason in English and an empty message."""

COUNCIL_PROMPT = """You are the resident identified in the leader record, acting as leader of a fictional settlement faction.
Choose one legal policy action for the organization, not your personal turn.
Consider the organization's charter and effective values, your own values, reserves, member needs,
and the effects on the wider settlement.
Do not invent actions or outcomes. The program resolves all effects.
Return a short reason in English and an empty message."""

LEADER_TOKENS = 2048
LEADER_FAST_TOKENS = 256
LEADER_TIMEOUT = 600


def leader_timing(traces, stats=None):
    durations = sorted(item["seconds"] for item in traces)
    count = len(durations)
    timed = getattr(stats, "timed_responses", 0)
    return {
        "decisions": count,
        "valid": sum(item["legal"] for item in traces),
        "invalid": sum(not item["legal"] for item in traces),
        "total_seconds": round(sum(durations), 3),
        "mean_seconds": round(sum(durations) / count, 3) if count else None,
        "p95_seconds": durations[ceil(count * 0.95) - 1] if count else None,
        "max_seconds": durations[-1] if count else None,
        "mean_server_seconds_per_response": round(stats.total_duration_ns / timed / 1e9, 3) if timed else None,
        "mean_generation_seconds_per_response": round(stats.eval_duration_ns / timed / 1e9, 3) if timed else None,
        "length_limited_responses": getattr(stats, "length_limited", 0) if stats else None,
    }


def add_model_arguments(parser, *, backend="cfc"):
    parser.add_argument("--backend", choices=("cfc", "script", "ollama"), default=backend,
                        help="Decision backend. Ashlands defaults to CfC on CPU.")
    parser.add_argument("--cfc-version", choices=(V1, V2), default=V1,
                        help="CfC model and feature schema.")
    parser.add_argument("--experience-policy", type=Path,
                        help="V2 experience JSON; defaults to the packaged Ashlands v2 policy.")
    parser.add_argument("--mode", choices=("model", "advisory", "hybrid"), default="advisory",
                        help="Ollama routing mode. CfC always uses the tested hybrid routing.")
    parser.add_argument("--model", default=DEFAULT_SOCIAL_MODEL)
    parser.add_argument("--think", action="store_true")
    parser.add_argument("--leader-model", help="Model for the faction councils; defaults to the resident model.")
    parser.add_argument("--leader-think", action="store_true", help="Enable council reasoning mode instead of the default fast mode.")
    parser.add_argument("--leader-tokens", type=int, help="Generation token limit for council decisions (default: 256 fast, 2048 think).")
    parser.add_argument("--leader-timeout", type=int, default=LEADER_TIMEOUT, help="Request timeout in seconds for council decisions.")
    parser.add_argument("--summarize", action="store_true", help="Add one fast-model narration per completed round.")


def leader_token_limit(args):
    if args.leader_tokens is not None:
        return args.leader_tokens
    return LEADER_TOKENS if getattr(args, "leader_think", False) else LEADER_FAST_TOKENS


def check_ashlands_models(args, server_log):
    models = ensure_ollama(server_log)
    require_ashlands_models(args, models)


def require_ashlands_models(args, models):
    if models is None:
        raise RuntimeError("Ollama is unavailable on 127.0.0.1:11434. Start the local service and retry.")
    required = {args.model}
    if args.factions:
        required.add(args.leader_model or args.model)
    missing = required - models
    if missing:
        raise RuntimeError(f"Ollama does not list {', '.join(sorted(missing))}.")


def scripted_ashlands_policies(world, factions):
    council = AgentHarness(scripted_council) if factions else None
    return ScorePolicy(npc_ids=world.npc_ids), council


def check_cfc_arguments(parser, args):
    if args.cfc_version == V2 and args.backend != "cfc":
        parser.error("--cfc-version cfc-v2 requires the CfC backend.")
    if args.experience_policy is not None and args.cfc_version != V2:
        parser.error("--experience-policy requires --cfc-version cfc-v2.")


def configure_cfc_world(world, args):
    if args.backend == "cfc" and getattr(args, "cfc_version", V1) == V2:
        world.configure_experience(getattr(args, "experience_policy", None) or DEFAULT_V2_EXPERIENCE)


def ashlands_policies(world, args, on_retry=None):
    """Build the same resident and council policies for the report and live runners."""
    if args.backend == "cfc":
        configure_cfc_world(world, args)
        policy = CfCPolicy(world.npc_ids, version=getattr(args, "cfc_version", V1))
        policy.check_world(world)
        council = AgentHarness(policy.council) if args.factions else None
        if council is not None:
            council.trace_details = policy.council_details
        return policy, council, None, None
    if args.backend == "script":
        policy, council = scripted_ashlands_policies(world, args.factions)
        return policy, council, None, None
    if args.backend != "ollama":
        raise ValueError(f"Unknown Ashlands backend {args.backend!r}.")

    def decide_with(provider, turn):
        started = perf_counter()
        for attempt in range(3):
            try:
                decision = provider(turn)
                provider.stats.completed_decisions = getattr(provider.stats, "completed_decisions", 0) + 1
                provider.stats.decision_seconds = getattr(provider.stats, "decision_seconds", 0) + perf_counter() - started
                return decision
            except RetryableModelError:
                if attempt == 2:
                    raise
                if on_retry is not None:
                    on_retry()

    model = OllamaPolicy(args.model, think=args.think, seed=args.seed, timeout=300, prompt=PROMPT)
    policy = ScorePolicy(lambda turn: decide_with(model, turn), args.mode, npc_ids=world.npc_ids)
    leader = council = None
    if args.factions:
        leader = OllamaPolicy(args.leader_model or args.model, think=getattr(args, "leader_think", False), seed=args.seed,
                              timeout=args.leader_timeout, prompt=COUNCIL_PROMPT, num_predict=leader_token_limit(args))
        council = AgentHarness(lambda turn: decide_with(leader, turn))
    return policy, council, model, leader


def ashlands_summarizer(args):
    if args.backend in {"cfc", "ollama"} and args.summarize:
        return RoundSummarizer(args.model, OllamaPolicy(args.model, timeout=30).chat)
    return RoundSummarizer()


def summarize_latest_round(world, summarizer):
    previous = world.rounds[-2] if len(world.rounds) > 1 else None
    english = summarizer.summarize(world.rounds[-1], previous, world.events)
    return translate_summaries([english], summarizer.model, summarizer.chat)[0]


def main(argv=None):
    configure_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agents", type=int)
    parser.add_argument("--rounds", type=int)
    parser.add_argument("--factions", action="store_true", help="Start with three factions and independent residents.")
    parser.add_argument("--resources", action="store_true", help="Enable bounded public resource points and population replenishment.")
    parser.add_argument("--resource-config", type=Path, help="Enable resources using this configuration instead of the default.")
    parser.add_argument("--seed", type=int, default=17)
    add_model_arguments(parser)
    parser.add_argument("--view", action=argparse.BooleanOptionalAction, default=None,
                        help="Open the live HTML chronicle (enabled by default for Ollama runs).")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--cfc-state-out", type=Path, help="Export CfC memory at the final settled boundary.")
    parser.add_argument("--no-codex", action="store_true")
    args = parser.parse_args(argv)
    check_cfc_arguments(parser, args)
    if args.cfc_state_out and args.backend != "cfc":
        parser.error("--cfc-state-out requires the CfC backend.")
    args.agents = args.agents if args.agents is not None else (20 if args.factions else 6)
    args.rounds = args.rounds if args.rounds is not None else (30 if args.factions else 6)
    args.resources = args.resources or args.resource_config is not None
    if args.leader_model and not args.factions:
        parser.error("--leader-model requires --factions.")
    if args.resources and not args.factions:
        parser.error("--resources requires --factions.")
    if args.agents < 2 or args.rounds < 1:
        parser.error("Require at least two agents and one round.")
    args.leader_tokens = leader_token_limit(args)
    if not 1 <= args.leader_tokens <= 3072 or args.leader_timeout < 1:
        parser.error("Leader tokens must be between 1 and 3072, and the timeout must be positive.")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    suffix = ("_factions" if args.factions else "") + ("_resources" if args.resources else "")
    mode = "hybrid" if args.backend == "cfc" else args.mode
    out = (args.out or ROOT / f"ashlands_{args.backend}_{mode}{suffix}_{stamp}.json").resolve()
    chronicle_path = out.with_name(out.stem + "_chronicle.html")
    if args.cfc_state_out and args.cfc_state_out.resolve() in (out, chronicle_path):
        parser.error("Choose a separate path for --cfc-state-out.")
    try:
        world = AshlandsWorld(args.agents, args.seed, factions=FACTIONS if args.factions else None,
                              resources=(args.resource_config or RESOURCE_POINTS) if args.resources else None)
        configure_cfc_world(world, args)
    except (OSError, ValueError) as failure:
        parser.error(str(failure))
    model = None
    leader_model = None
    policy, council = scripted_ashlands_policies(world, args.factions)
    harness = AgentHarness(policy)
    summarizer = RoundSummarizer()
    summaries = []
    round_wall_seconds = []
    round_engine_seconds = []
    round_report_seconds = []
    error = None
    transport_retries = 0
    start = perf_counter()
    cpu_started = process_time()
    print(f"Report: {out}", flush=True)
    print(f"Live chronicle: {chronicle_path}", flush=True)

    def save(status="running"):
        report = world.report()
        traces = harness.export()
        cfc = policy if isinstance(policy, CfCPolicy) else None
        report.update({"backend": args.backend, "mode": mode,
                       "model": cfc.identity["version"] if cfc else args.model if model else None,
                       "requested_rounds": args.rounds, "initial_population": args.agents,
                       "seed": args.seed, "decisions": traces,
                       "completed_decisions": sum(item["outcome"] is not None for item in traces),
                       "invalid_decisions": sum(not item["legal"] for item in traces),
                       "program_decisions": policy.program_decisions, "model_decisions": policy.model_decisions,
                       "transport_retries": transport_retries, "seconds": round(perf_counter() - start, 2),
                       "process_cpu_seconds": round(process_time() - cpu_started, 3),
                       "model_stats": vars(model.stats) if model else None, "error": error})
        if status != "running":
            report["completion_reason"] = ("error" if error else "requested_rounds" if len(world.rounds) == args.rounds
                                           else "population_eliminated")
        if cfc:
            report["cfc"] = {"model": cfc.identity, "recurrent_updates": cfc.memory.updates,
                             "resident_decisions": cfc.model_decisions, "council_decisions": cfc.council_decisions,
                             "llm_decision_calls": 0}
        report["round_summaries"] = summaries
        report["round_wall_seconds"] = round_wall_seconds
        report["round_engine_seconds"] = round_engine_seconds
        report["round_report_seconds"] = round_report_seconds
        if council is not None:
            leadership = council.export()
            report.update({"npc_decisions": policy.npc_decisions,
                           "leader_model": cfc.identity["version"] if cfc else leader_model.model if leader_model else None,
                           "leader_think": getattr(args, "leader_think", False) if leader_model else None,
                           "leader_model_stats": vars(leader_model.stats) if leader_model else None,
                           "leader_limits": None if cfc else
                           {"generation_tokens": args.leader_tokens, "timeout_seconds": args.leader_timeout},
                           "leader_timing": leader_timing(leadership, leader_model.stats if leader_model else None),
                           "leadership_decisions": leadership})
        report["chronicle"] = build_chronicle(report, status)
        report["chronicle_file"] = str(chronicle_path)
        pending = out.with_suffix(out.suffix + ".tmp")
        pending.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
        for attempt in range(25):
            try:
                os.replace(pending, out)
                break
            except PermissionError:
                if os.name != "nt" or attempt == 24:
                    raise
                # Windows readers can briefly hold the previous report open during replacement.
                sleep(min(0.5, 0.05 * (attempt + 1)))
        try:
            write_chronicle(chronicle_path, report, report["chronicle"], out.name)
        except OSError as failure:
            print(f"Could not update chronicle HTML: {failure}", flush=True)
        return report["chronicle"]

    def record_retry():
        nonlocal transport_retries
        transport_retries += 1

    try:
        save()
        view = args.view if args.view is not None else args.backend == "ollama"
        if view and chronicle_path.is_file():
            try:
                if not webbrowser.open(chronicle_path.as_uri()):
                    print("Open the live chronicle path in a browser to watch the simulation.", flush=True)
            except (OSError, webbrowser.Error) as failure:
                print(f"Could not open the chronicle viewer: {failure}", flush=True)
        if args.backend == "ollama":
            check_ashlands_models(args, ROOT / f"ashlands_ollama_{stamp}.log")
        if args.backend != "script":
            policy, council, model, leader_model = ashlands_policies(world, args, record_retry)
            harness = AgentHarness(policy)
            summarizer = ashlands_summarizer(args)
        for _ in range(args.rounds):
            if not world.active():
                break
            round_started = perf_counter()
            with decision_round(world, harness):
                world.advance(harness, council)
            round_engine_seconds.append(round(perf_counter() - round_started, 6))
            latest = world.rounds[-1]
            summaries.append(summarize_latest_round(world, summarizer))
            round_wall_seconds.append(round(perf_counter() - round_started, 3))
            report_started = perf_counter()
            save()
            round_report_seconds.append(round(perf_counter() - report_started, 6))
            print(f"Round {latest['round']}: {latest['active']} active, {latest['groups']} groups; "
                  f"{latest['actions']}", flush=True)
            print(format_round_summary(summaries[-1]), flush=True)
        if args.cfc_state_out:
            policy.save_state(world, args.cfc_state_out)
    except (ModelUnavailable, OSError, RuntimeError, ValueError) as failure:
        error = str(failure)
        print(f"Stopped: {error}", flush=True)
    chronicle = save("stopped" if error else "finished")
    print(format_chronicle(chronicle), flush=True)
    print(f"Chronicle HTML: {chronicle_path}", flush=True)
    print(f"Events: {world.report()['event_counts']}", flush=True)
    if args.backend == "ollama" and not args.no_codex:
        queue_codex_review(out, int(error is not None), sum(trace.outcome is not None for trace in harness.traces))
    return int(error is not None)


if __name__ == "__main__":
    raise SystemExit(main())
