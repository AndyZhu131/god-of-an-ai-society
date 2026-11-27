"""Check the resident and council decision paths using CPU CfC by default."""
import argparse
from datetime import datetime
import json
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from agents import AgentHarness
from run_ashlands import (ROOT, ashlands_policies, check_ashlands_models, scripted_ashlands_policies,
                          LEADER_TIMEOUT, leader_token_limit)
from run_ashlands_live import load_scenario
from scenarios.ashlands.cfc_policy import CfCPolicy, decision_round
from scenarios.ashlands.factions import council_turn
from society.social_benchmark import DEFAULT_SOCIAL_MODEL


def smoke(args):
    world, interventions = load_scenario("ashlands", args.seed)
    config = SimpleNamespace(backend=args.backend, mode="hybrid", model=args.model, think=False,
                             seed=args.seed, factions=True, leader_model=args.leader_model,
                             leader_timeout=LEADER_TIMEOUT, leader_tokens=args.leader_tokens, leader_think=args.leader_think)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output = args.out or ROOT / "unity-client" / "Logs" / f"milestone6-local-smoke-{stamp}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    retry_count = 0
    report = {"seed": args.seed, "backend": args.backend,
              "resident_model": args.model if args.backend == "ollama" else None,
              "leader_model": (args.leader_model or args.model) if args.backend == "ollama" else None,
              "leader_think": args.backend == "ollama" and args.leader_think,
              "mode": "hybrid", "decisions": []}

    def retry():
        nonlocal retry_count
        retry_count += 1

    start = perf_counter()
    try:
        resident_policy, leader_harness, model, leader = ashlands_policies(world, config, retry)
        resident_harness = AgentHarness(resident_policy)
        # All backends see the same settled setup and target menus. CfC also observes the setup boundary.
        with decision_round(world, resident_harness):
            world.advance(*scripted_ashlands_policies(world, True))
        if isinstance(resident_policy, CfCPolicy):
            report.update(resident_model=resident_policy.identity["version"],
                          leader_model=resident_policy.identity["version"], llm_decision_calls=0,
                          cfc_model=resident_policy.identity)
        available = interventions.options(world, interventions.charges)
        if not any(option["id"] == "reserve-hearing:F-IRON" for option in available):
            raise RuntimeError("F-IRON has no eligible early hearing at this seed.")
        if args.backend == "ollama":
            check_ashlands_models(config, output.with_suffix(".ollama.log"))
        flavor = {"cfc": "cfc", "ollama": "fast", "script": "script"}[args.backend]
        council_flavor = "think" if report["leader_think"] else flavor
        with decision_round(world, resident_harness):
            for role, harness, provider, turn in (
                    (f"resident-{flavor}", resident_harness, model, world.observation("R11")),
                    (f"council-{council_flavor}", leader_harness, leader,
                     council_turn(world, "F-IRON", reserve_only=True))):
                print(f"{role}: {turn.resident_id} — {len(turn.actions)} legal choices", flush=True)
                before = retry_count
                harness.decide(turn)
                trace = harness.export()[-1]
                trace.update(role=role, transport_retries=retry_count - before)
                if provider is not None:
                    trace.update(generation_budget=provider.num_predict, model_stats=vars(provider.stats).copy())
                report["decisions"].append(trace)
                print(f"{role}: {trace['decision']['action_id']} ({trace['seconds']}s, legal={trace['legal']})", flush=True)
        report["passed"] = len(report["decisions"]) == 2 and all(
            trace["legal"] and (args.backend != "ollama" or trace["model_stats"]["calls"] > 0)
            and (args.backend != "cfc" or trace.get("backend") == "cfc") for trace in report["decisions"])
        if not report["passed"]:
            report["error"] = "The smoke did not complete two legal decisions on the requested backend."
            print(report["error"], flush=True)
    except (OSError, RuntimeError, ValueError) as error:
        report.update(passed=False, error=str(error))
        print(f"Smoke stopped: {error}", flush=True)
    finally:
        report.update(seconds=round(perf_counter() - start, 3), transport_retries=retry_count)
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf8")
        print(f"Smoke report: {output}", flush=True)
    return 0 if report["passed"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("cfc", "ollama", "script"), default="cfc")
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--model", default=DEFAULT_SOCIAL_MODEL)
    parser.add_argument("--leader-model")
    parser.add_argument("--leader-think", action="store_true")
    parser.add_argument("--leader-tokens", type=int)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if not 1 <= leader_token_limit(args) <= 3072:
        parser.error("Leader tokens must be between 1 and 3072.")
    return smoke(args)


if __name__ == "__main__":
    raise SystemExit(main())
