"""Generate evidence-linked round summaries from an existing Ashlands report."""

import argparse
import json
from pathlib import Path

from decisions import OllamaPolicy
from run_social_test import ensure_ollama
from society.round_summary import RoundSummarizer
from society.chronicle import configure_console, format_round_summary
from society.chronicle_translation import translate_summaries
from society.social_benchmark import DEFAULT_SOCIAL_MODEL


def main(argv=None):
    configure_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--round", type=int, help="Summarize one completed round instead of all rounds.")
    parser.add_argument("--ai", action="store_true", help="Use a local model to narrate the facts.")
    parser.add_argument("--model", default=DEFAULT_SOCIAL_MODEL)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    report = json.loads(args.report.read_text(encoding="utf8"))
    states = report["rounds"]
    if args.round is not None and not any(state["round"] == args.round for state in states):
        parser.error("The selected round is not present in the report.")
    summarizer = RoundSummarizer()
    if args.ai:
        try:
            models = ensure_ollama(args.report.with_suffix(".summary-ollama.log"))
            if args.model not in models:
                raise RuntimeError(f"Ollama does not list {args.model}.")
            summarizer = RoundSummarizer(args.model, OllamaPolicy(args.model, timeout=30).chat)
        except (OSError, RuntimeError) as error:
            print(f"Narrator unavailable; using program summaries: {error}", flush=True)
    summaries = []
    for index, state in enumerate(states):
        if args.round is not None and state["round"] != args.round:
            continue
        english = summarizer.summarize(state, states[index - 1] if index else None, report["events"])
        summaries.append(translate_summaries([english], summarizer.model, summarizer.chat)[0])
        print(format_round_summary(summaries[-1]), flush=True)
    suffix = f"_round_{args.round}_summary" if args.round is not None else "_summaries"
    out = args.out or args.report.with_name(args.report.stem + suffix + ".json")
    if out.resolve() == args.report.resolve():
        parser.error("The output must not overwrite the source report.")
    out.write_text(json.dumps({"source_report": str(args.report), "round_summaries": summaries},
                              ensure_ascii=False, indent=2), encoding="utf8")
    print(f"Report: {out.resolve()}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
