"""Start local Ollama if needed and run the shared workshop decision test."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from uuid import UUID

from decisions import OLLAMA_URL
from society.content import DEFAULT_CONTENT, VALUES_AID_CONTENT_PATH, load_content
from society.social_benchmark import DEFAULT_SOCIAL_MODEL


ROOT = Path(__file__).resolve().parent
PORTABLE_OLLAMA = Path("D:/AI-Society/ollama/ollama.exe")
PORTABLE_MODELS = Path("D:/AI-Society/ollama-models")
CODEX_REVIEW_CONFIG = ROOT / ".social-test-codex.json"


def installed_models() -> set[str] | None:
    try:
        with urlopen(f"{OLLAMA_URL}/api/tags", timeout=1) as response:
            return {model["name"] for model in json.load(response)["models"]}
    except HTTPError:
        raise
    except (URLError, TimeoutError):
        return None


def ensure_ollama(server_log: Path) -> set[str]:
    models = installed_models()
    if models is not None:
        return models

    portable = PORTABLE_OLLAMA.is_file()
    executable = str(PORTABLE_OLLAMA) if portable else shutil.which("ollama")
    if executable is None:
        raise RuntimeError("Ollama was not found. Install it or add its executable to PATH.")

    env = os.environ.copy()
    env["OLLAMA_HOST"] = "127.0.0.1:11434"
    if portable and PORTABLE_MODELS.is_dir():
        env.setdefault("OLLAMA_MODELS", str(PORTABLE_MODELS))

    print(f"Starting Ollama. Service log: {server_log}", flush=True)
    with server_log.open("wb") as log:
        process = subprocess.Popen(
            [executable, "serve"], env=env, stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    deadline = monotonic() + 15
    while monotonic() < deadline:
        models = installed_models()
        if models is not None:
            return models
        if process.poll() is not None:
            break
        sleep(0.25)
    raise RuntimeError(f"Ollama did not become ready. See {server_log}.")


def resolve_codex_executable(preferred: str | None) -> str:
    if preferred and Path(preferred).is_file():
        return preferred
    executable = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if executable:
        return executable
    if os.name == "nt":
        # The Store app's versioned installation directory changes during updates.
        powershell = shutil.which("powershell.exe")
        if powershell:
            try:
                package = subprocess.run(
                    [powershell, "-NoProfile", "-NonInteractive", "-Command",
                     "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation"],
                    capture_output=True, text=True, timeout=10,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                location = package.stdout.strip()
                if package.returncode == 0 and location:
                    candidate = Path(location) / "app" / "resources" / "codex.exe"
                    if candidate.is_file():
                        return str(candidate)
            except (OSError, subprocess.TimeoutExpired):
                pass
    raise RuntimeError("A Codex CLI with queue support was not found. Check the desktop app or its configured path.")


def queue_codex_review(report: Path, exit_code: int, expected_decisions: int) -> None:
    if not CODEX_REVIEW_CONFIG.is_file():
        return
    try:
        config = json.loads(CODEX_REVIEW_CONFIG.read_text(encoding="utf8"))
        thread = str(UUID(config["thread_id"]))
        executable = resolve_codex_executable(config.get("codex_executable"))
        account = config.get("account", 1)
        if type(account) is not int or account not in (1, 2):
            raise ValueError("The configured Codex account must be 1 or 2.")
        profile = Path(os.environ.get("USERPROFILE") or Path.home())
        env = os.environ.copy()
        env["CODEX_HOME"] = str(profile / (".codex" if account == 1 else ".codex-second-account"))
        message = (
            f"Social benchmark finished (exit code {exit_code}; expected {expected_decisions} decisions). "
            f"Report: {report}. Please inspect this report and briefly explain the key results in Chinese, "
            "including whether the intended social behavior appeared and any model errors or timeouts. "
            "If the report was not created, report the startup failure. Do not run another benchmark "
            "or edit files unless I ask."
        )
        result = subprocess.run([executable, "queue", "--thread", thread, "--message", message],
                                cwd=ROOT, timeout=30, env=env)
        if result.returncode:
            raise RuntimeError(f"Codex queue exited with code {result.returncode}.")
        print(f"Review request queued for the configured Codex chat (Account {account}).", flush=True)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print(f"Could not queue the Codex review: {error}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    experiment = parser.add_mutually_exclusive_group()
    experiment.add_argument("--full", action="store_true", help="Run all three seeds instead of one.")
    experiment.add_argument("--cost-sweep", action="store_true", help="Run the 18-decision repair-cost test.")
    experiment.add_argument("--value-sweep", action="store_true", help="Run the 12-decision general values test.")
    parser.add_argument("--no-codex", action="store_true", help="Skip the configured Codex review notification.")
    parser.add_argument("--resume", type=Path, help="Reuse completed decisions from a matching report.")
    parser.add_argument("--decision-mode", choices=("model", "advisory", "hybrid"), default="model",
                        help="Select the decision policy for scored benchmarks.")
    parser.add_argument("--content", type=Path, help="Load a custom workshop content JSON file.")
    args = parser.parse_args(argv)
    if args.decision_mode != "model" and not (args.cost_sweep or args.value_sweep):
        parser.error("Scored decision modes require --cost-sweep or --value-sweep.")
    try:
        content = (load_content(args.content) if args.content else
                   load_content(VALUES_AID_CONTENT_PATH) if args.value_sweep else DEFAULT_CONTENT)
    except (OSError, ValueError) as error:
        parser.error(f"Invalid content: {error}")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")

    if args.value_sweep:
        mode, count, benchmark_flag = "value_sweep", 12, "--value-sweep"
    elif args.cost_sweep:
        mode, count, benchmark_flag = "cost_sweep", 6 * len(content.repair_cases), "--cost-sweep"
    else:
        mode, count = ("full", 12) if args.full else ("quick", 4)
        benchmark_flag = "--diagnose-promise-keeping"
    report_mode = mode if args.decision_mode == "model" else f"{mode}_{args.decision_mode}"
    if args.content:
        report_mode = f"{report_mode}_{args.content.stem}"
    out = ROOT / f"social_benchmark_{report_mode}_{stamp}.json"
    try:
        models = ensure_ollama(ROOT / f"social_benchmark_ollama_{stamp}.log")
        if DEFAULT_SOCIAL_MODEL not in models:
            raise RuntimeError(f"The local Ollama server does not list {DEFAULT_SOCIAL_MODEL}. "
                               "Check its model directory.")
        print(f"Running {DEFAULT_SOCIAL_MODEL} in fast mode ({count} decisions, {args.decision_mode} policy).",
              flush=True)
        if args.cost_sweep or args.value_sweep:
            print(f"Report: {out}", flush=True)
        command = [sys.executable, "-X", "utf8", "-m", "society.social_benchmark", "--backend", "ollama",
                   benchmark_flag, "--out", str(out)]
        if args.decision_mode != "model":
            command.extend(["--decision-mode", args.decision_mode])
        if args.content:
            command.extend(["--content", str(args.content.resolve())])
        if args.resume:
            command.extend(["--resume", str(args.resume.resolve())])
        if mode == "quick":
            command.extend(["--seeds", "17"])
        exit_code = subprocess.run(command, cwd=ROOT).returncode
    except (OSError, RuntimeError) as error:
        print(error, file=sys.stderr)
        exit_code = 1
    if not args.no_codex:
        queue_codex_review(out, exit_code, count)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
