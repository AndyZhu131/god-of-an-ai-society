import json
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


FOLDER = Path(__file__).parent
MANIFEST = FOLDER.parent / "rain_pull_status.jsonl"
FIRST = 11434
BENCH = 11435
INSTALLED = ("gemma4:12b", "qwen3.5:9b-q4_K_M", "qwen3.5:4b-q4_K_M")
CANDIDATES = (
    "gemma4:e4b-it-q4_K_M", "gemma4:e2b-it-q4_K_M", "qwen3.5:2b-q4_K_M", "qwen3.5:0.8b",
    "ministral-3:8b", "ministral-3:3b", "ministral-3:14b", "llama3.1:8b", "phi4-mini:3.8b", "phi4:14b",
    "qwen3:8b", "qwen3:14b", "deepseek-r1:8b", "gpt-oss:20b", "qwen3.8:27b-q4_K_M",
    "olmo-3:7b-instruct", "llama3.2:3b", "qwen2.5:7b", "mistral:7b", "gemma3:12b",
)


def api(port, route, body=None):
    request = Request(f"http://127.0.0.1:{port}/api/{route}",
                      data=json.dumps(body).encode() if body is not None else None,
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=12) as response:
        return json.load(response)


def slug(model, mode):
    return re.sub(r"[^a-zA-Z0-9._-]", "_", f"ollama_{model}_{mode}")


def benchmark(model, port, mode="fast", extra=(), tag=""):
    output = FOLDER / f"{slug(model, mode)}{tag}.json"
    if output.exists():
        previous = json.loads(output.read_text(encoding="utf-8"))
        if previous["status"] == "complete":
            return previous
    args = [sys.executable, "-X", "utf8", "-m", "scenarios.before_the_rain", "--model", model,
            "--mode", mode, "--out", str(output), "--host", f"http://127.0.0.1:{port}", *extra]
    if model == "gpt-oss:20b":
        args += ["--effort", "low" if mode == "fast" else "medium"]
        if mode == "fast":
            args += ["--max-output", "768"]
    result = subprocess.run(args)
    try:
        if any(row["name"] == model for row in api(port, "ps").get("models", [])):
            api(port, "generate", {"model": model, "keep_alive": 0, "stream": False})
    except (OSError, ValueError):
        pass
    if not output.exists():
        raise RuntimeError(f"Benchmark exited with {result.returncode}: {model}")
    return json.loads(output.read_text(encoding="utf-8"))


def pull_status():
    status = {}
    if MANIFEST.exists():
        for line in MANIFEST.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                status[row["model"]] = row["pull_status"]
            except ValueError:
                continue
    return status


def run():
    reports = {model: benchmark(model, FIRST) for model in INSTALLED}
    pending = set(CANDIDATES)
    while pending:
        status = pull_status()
        try:
            available = {row["name"] for row in api(BENCH, "tags")["models"]}
        except (URLError, TimeoutError):
            available = set()
        for model in CANDIDATES:
            if model not in pending:
                continue
            if model in available:
                reports[model] = benchmark(model, BENCH)
            elif model in status and status[model] != "success":
                print("Download unavailable", model, status[model], flush=True)
            else:
                continue
            pending.remove(model)
        (FOLDER / "pending.txt").write_text("\n".join(sorted(pending)), encoding="utf-8")
        if pending:
            time.sleep(8)

    complete = [report for report in reports.values() if report["status"] == "complete"]
    complete.sort(key=lambda d: (-d["summary"]["points"], d["summary"]["fixed_warm_seconds"]["median"]))
    interactive = [d for d in complete if d["summary"]["fixed_warm_seconds"]["median"] <= 3]
    leaders = interactive[:3]
    if interactive:
        social_leader = max(interactive, key=lambda d: (d["games"][0]["summary"]["storage"].get("shared", 0),
                                                       d["games"][0]["summary"]["community_score"]))
        if social_leader not in leaders:
            leaders.append(social_leader)
    for report in leaders:
        model = report["model"]
        port = FIRST if model in INSTALLED else BENCH
        benchmark(model, port, extra=("--seed", "73", "--case-seeds", "73", "--game-seeds", "73"), tag="_holdout")

    checked = 0
    for report in interactive:
        model = report["model"]
        port = FIRST if model in INSTALLED else BENCH
        try:
            profile = api(port, "show", {"model": model})
        except (URLError, TimeoutError):
            continue
        if "thinking" not in profile.get("capabilities", []) and not any((profile.get("thinking") or {}).get("values", [])):
            continue
        benchmark(model, port, mode="deep", extra=("--fixed-only", "--case-seeds", "17"))
        checked += 1
        if checked == 2:
            break
    print("All local tests, holdouts and reasoning checks finished", flush=True)


if __name__ == "__main__":
    run()
