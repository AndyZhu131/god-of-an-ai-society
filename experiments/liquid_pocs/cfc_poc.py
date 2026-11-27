"""Train and evaluate an offline ncps CfC beside the deterministic Ashlands rules."""

import argparse
from dataclasses import asdict
import json
from math import ceil
from pathlib import Path
from statistics import fmean, median
from time import perf_counter, perf_counter_ns

from scenarios.ashlands.engine import AshlandsWorld

from .cfc_data import baseline, datasets, probes, teacher


HERE = Path(__file__).resolve().parent
SEED = 17


def timing(durations):
    durations = sorted(durations)
    return {"steps": len(durations), "mean_us": fmean(durations) / 1000,
            "p50_us": median(durations) / 1000, "p95_us": durations[ceil(len(durations) * 0.95) - 1] / 1000}


def deterministic_report(heldout, cases):
    report = {"probes": {}, "probe_profiles": {name: asdict(profile) for name, (profile, _) in cases.items()},
              "synthetic_target_order": ["trust", "caution"]}
    durations, trust_errors, caution_errors = [], [], []
    for profile, events in heldout:
        trace, steps = baseline(profile, events)
        durations.extend(steps)
        for point, (trust, caution) in zip(trace, teacher(profile, events)):
            trust_errors.append((point["trust"] - trust) ** 2)
            caution_errors.append((point["caution_proxy"] - caution) ** 2)
    report["baseline"] = {"heldout_mse_by_output": [fmean(trust_errors), fmean(caution_errors)],
                          "timing": timing(durations)}
    for name, (profile, events) in cases.items():
        trace, _ = baseline(profile, events)
        report["probes"][name] = [dict(event=asdict(event), synthetic_target=list(target), deterministic=point)
                                  for event, target, point in zip(events, teacher(profile, events), trace)]
    return report


def persistence(model, model_type, memory_type, cases, torch, out):
    checkpoint_path, state_path = out / "cfc_weights.pt", out / "cfc_agent_states.json"
    torch.save(model.state_dict(), checkpoint_path)
    bank = memory_type(model)
    residents = list(AshlandsWorld().residents)
    timelines = dict(zip(residents, [cases["broken_promises"], cases["stable_cooperation"]] * 10))
    for index in range(7):
        for resident, (profile, events) in timelines.items():
            bank.observe(resident, profile, events[index])
    bank.save(state_path)
    reloaded = model_type()
    reloaded.load_state_dict(torch.load(checkpoint_path, map_location="cpu", weights_only=True))
    resumed_bank = memory_type.load(reloaded, state_path)
    max_delta, reset_delta = 0.0, 0.0
    fresh_bank = memory_type(model)
    for resident, (profile, events) in timelines.items():
        expected = bank.observe(resident, profile, events[-1])
        restored = resumed_bank.observe(resident, profile, events[-1])
        reset = fresh_bank.observe(resident, profile, events[-1])
        max_delta = max(max_delta, *(abs(a - b) for a, b in zip(expected, restored)))
        reset_delta = max(reset_delta, *(abs(a - b) for a, b in zip(expected, reset)))
    return {"agents": len(bank.states), "distinct_vectors_before_resume": len({
                tuple(row["hidden"]) for row in json.loads(state_path.read_text(encoding="utf-8")).values()}),
            "max_resume_output_delta": max_delta, "max_fresh_state_output_delta": reset_delta,
            "weights_unchanged_during_persistence_demo": all(torch.equal(a, b) for a, b in
                zip(model.state_dict().values(), reloaded.state_dict().values())),
            "checkpoint": checkpoint_path.name, "hidden_state_snapshot": state_path.name}


def run_cfc(train, heldout, cases, report, out):
    import ncps
    import torch
    from importlib.metadata import version

    from .cfc_model import AgentMemory, SocialCfC, fit, tensors

    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    torch.manual_seed(SEED)
    model = SocialCfC()
    started = perf_counter()
    metrics = fit(model, tensors(train), tensors(heldout), SEED)
    metrics["training_wall_seconds"] = perf_counter() - started
    metrics["parameter_count"] = sum(param.numel() for param in model.parameters())
    report.update(status="measured", cfc={"ncps_version": version(ncps.__name__), "torch_version": torch.__version__,
                                         "fit": metrics})
    bank, durations = AgentMemory(model), []
    for index, (profile, events) in enumerate(heldout):
        for event in events:
            start = perf_counter_ns()
            bank.observe(str(index), profile, event)
            durations.append(perf_counter_ns() - start)
    report["cfc"]["single_agent_timing"] = timing(durations)
    bank = AgentMemory(model)
    for name, (profile, events) in cases.items():
        for step, event in zip(report["probes"][name], events):
            trust, caution = bank.observe(name, profile, event)
            step["cfc"] = {"trust": trust, "caution": caution}
    report["cfc"]["persistence"] = persistence(model, SocialCfC, AgentMemory, cases, torch, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "out" / "cfc")
    parser.add_argument("--baseline-only", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    train, heldout = datasets(SEED)
    cases = probes()
    report = deterministic_report(heldout, cases)
    report.update(status="baseline_only", seed=SEED, training_sequences=len(train), heldout_sequences=len(heldout),
                  supervision="Hand-generated numerical labels on synthetic evidence timelines only.")
    if not args.baseline_only:
        try:
            run_cfc(train, heldout, cases, report, args.out)
        except ModuleNotFoundError as error:
            if error.name not in {"torch", "ncps", "numpy"}:
                raise
            report.update(status="blocked", cfc_error=f"Optional dependency missing: {error.name}")
    path = args.out / "report.json"
    path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"{report['status']}: {path}")
    return 1 if report["status"] == "blocked" else 0


if __name__ == "__main__":
    raise SystemExit(main())
