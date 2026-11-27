"""Measure fresh 40-round D then A on the original seed and controllers."""

import argparse
import json
import shutil
import subprocess
from hashlib import sha256
from pathlib import Path
from time import perf_counter, sleep
from urllib.request import Request, urlopen

import torch

from decisions import OLLAMA_URL

from ..ollama_cards import GEMMA, HERE, get_ollama
from .gpu_telemetry import Sampler
from .long_horizon import TIMEOUT, WEIGHTS, atomic_json, load_ranker, read_json, run, settled_rounds
from .long_horizon_analysis import aggregate, matched_panel, replay_memory


HORIZON = 40
BASELINE_SECONDS = 3
POST_SECONDS = 2


def occupancy():
    try:
        return get_ollama("ps")
    except OSError as error:
        return {"error": repr(error)}


def gpu_inventory():
    executable = shutil.which("nvidia-smi")
    if not executable:
        return {"error": "nvidia-smi was not found on PATH."}
    checks = {"device": "--query-gpu=name,driver_version,memory.total,driver_model.current",
              "visible_compute_applications": "--query-compute-apps=pid,process_name,used_memory"}
    result = {}
    for name, query in checks.items():
        try:
            completed = subprocess.run([executable, "--id=0", query, "--format=csv"], capture_output=True,
                                       text=True, errors="replace", timeout=5)
            result[name] = {"exit_code": completed.returncode, "csv": completed.stdout, "stderr": completed.stderr}
        except (OSError, subprocess.TimeoutExpired) as error:
            result[name] = {"error": repr(error)}
    return result


def release_initial_gemma(snapshot):
    if GEMMA not in {row["name"] for row in snapshot.get("models", [])}:
        return {"requested": False}
    request = Request(OLLAMA_URL + "/api/chat", json.dumps({"model": GEMMA, "messages": [], "keep_alive": 0,
                                                           "stream": False}).encode(),
                      headers={"Content-Type": "application/json"})
    start = perf_counter()
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            return {"requested": True, "wall_seconds": perf_counter() - start, "response": json.load(response)}
    except OSError as error:
        return {"requested": True, "wall_seconds": perf_counter() - start, "error": repr(error)}


def capture_mode(mode, sampler, model, directory, settings, observations):
    observations["before_baseline"] = occupancy()
    sampler.mark(f"{mode}_baseline")
    sleep(BASELINE_SECONDS)
    sampler.mark(None)
    observations["after_baseline"] = occupancy()

    def mark(phase):
        previous = sampler.active
        sampler.mark(f"{mode}_{phase}" if phase else None)
        if previous == "A_warmup":
            observations["after_warmup"] = occupancy()

    success = run(mode, directory, model, settings, horizon=HORIZON, checkpoints=(HORIZON,), on_phase=mark)
    observations["before_post"] = occupancy()
    sampler.mark(f"{mode}_post")
    sleep(POST_SECONDS)
    sampler.mark(None)
    observations["after_post"] = occupancy()
    return success


def resource_comparison(telemetry, outcomes):
    comparisons = {}
    for mode, outcome in outcomes.items():
        phases = telemetry["phases"]
        baseline = phases[f"{mode}_baseline"]
        game = phases.get(f"{mode}_game")
        if game is None:
            continue
        summary = outcome.get("summary", {})
        rounds = outcome["settled_rounds"]
        decisions = summary.get("decisions", 0)
        delegates = summary.get("routes", {}).get("gemma" if mode == "A" else "cfc", 0)
        idle = baseline["metrics"]["vram_mib"]["mean"]
        power = baseline["metrics"]["power_watts"]["mean"]
        joules = game["energy"]["observed_joules"]
        covered = game["metrics"]["power_watts"]["covered_seconds"]
        comparisons[mode] = {"rounds": rounds, "decisions": decisions, "delegated_decisions": delegates,
                             "vram_delta_vs_baseline_mib": {key: val - idle if val is not None and idle is not None else None
                                 for key, val in game["metrics"]["vram_mib"].items() if key in ("mean", "peak")},
                             "device_joules_per_settled_round": joules / rounds if joules is not None and rounds else None,
                             "device_joules_per_delegated_decision": joules / delegates if joules is not None and delegates else None,
                             "game_wall_seconds_per_settled_round": game["wall_seconds"] / rounds if rounds else None,
                             "game_wall_seconds_per_delegated_decision": game["wall_seconds"] / delegates if delegates else None,
                             "python_cpu_seconds_per_settled_round": game["python_cpu_seconds"] / rounds if rounds else None,
                             "python_cpu_seconds_per_delegated_decision": game["python_cpu_seconds"] / delegates if delegates else None,
                             "idle_adjusted_device_joules_over_covered_time": joules - power * covered
                                if joules is not None and power is not None else None}
    return comparisons


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New output directory.")
    parser.add_argument("--panel", action="store_true", help="Run a bounded panel after telemetry only if A succeeds.")
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    model = load_ranker(WEIGHTS)
    device_sets = {"parameters": sorted({str(p.device) for p in model.parameters()}), "live_D_cell_inputs": []}

    def inspect_inputs(_, inputs):
        device_sets["live_D_cell_inputs"] = sorted(set(device_sets["live_D_cell_inputs"]) |
                                                   {str(t.device) for t in inputs})

    hook = model.cell.register_forward_pre_hook(inspect_inputs)
    settings = {"D_weights": str(WEIGHTS.relative_to(HERE)), "D_weights_sha256": sha256(WEIGHTS.read_bytes()).hexdigest(),
                "gemma_model": GEMMA, "torch_version": torch.__version__}
    snapshots = {"initial": occupancy()}
    snapshots["initial_gemma_release"] = release_initial_gemma(snapshots["initial"])
    snapshots["after_initial_release"] = occupancy()
    snapshots["gpu_inventory_before"] = gpu_inventory()
    atomic_json(out / "initial-environment.json", snapshots)
    if GEMMA in {row["name"] for row in snapshots["after_initial_release"].get("models", [])}:
        raise RuntimeError("Gemma remains resident after the authorized unload, so D's baseline is not clear.")
    status = {}
    with Sampler(out) as sampler:
        for mode in "DA":
            print(f"{mode} baseline and fresh run", flush=True)
            snapshots[mode] = {}
            status[mode] = capture_mode(mode, sampler, model, out / mode, settings, snapshots[mode])
            if mode == "D":
                hook.remove()
    snapshots["gpu_inventory_after"] = gpu_inventory()
    telemetry = sampler.report()
    telemetry.update(occupancy=snapshots, devices=device_sets, measured_phases="Sequential; model loading and idle windows separated from play")
    atomic_json(out / "telemetry.json", telemetry)
    journal = {mode: settled_rounds(out / mode) for mode in "AD"}
    comparison = {mode: aggregate(out / mode, rows, HORIZON) for mode, rows in journal.items()}
    compare_hashes = {mode: read_json(out / mode / "metadata.json")["initial_world_sha256"] for mode in "AD"}
    if len(set(compare_hashes.values())) != 1:
        raise ValueError("A and D initial world hashes disagree.")
    common_rounds = min(map(len, journal.values()))
    matched = {mode: aggregate(out / mode, rows, common_rounds) for mode, rows in journal.items()} if common_rounds else None
    report = {"initial_world_sha256": compare_hashes, "horizon": HORIZON, "modes": comparison,
              "resource": resource_comparison(telemetry, comparison), "common_settled_rounds": common_rounds,
              "matched_prefix": matched}
    atomic_json(out / "comparison-040.json", report)
    diagnostic, _ = replay_memory(journal["D"], model)
    atomic_json(out / "D-history-ablation.json", diagnostic)
    if args.panel and status.get("A"):
        print("Matched panel outside measured intervals", flush=True)
        matched_panel(out, journal, model)
    print(out / "comparison-040.json", flush=True)
    return int(not all(status.values()))


if __name__ == "__main__":
    raise SystemExit(main())
