"""Freeze and run the isolated Before the Rain and Water Station logic benchmark."""

import argparse
import json
import platform
from dataclasses import fields
from hashlib import sha256
from importlib.metadata import version as package_version
from pathlib import Path
from time import perf_counter
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from scenarios.before_the_rain.__main__ import latency
from scenarios.before_the_rain.engine import WarehouseDecision
from society.decision_features import V1, V2, feature_schema

from .logic_adapter import encode
from .logic_cases import STATION_FACTS, rain_case, rain_fixture, station_fixture


ROOT = Path(__file__).resolve().parents[1]
HOST = "http://127.0.0.1:11434"
MODEL = "gemma4:12b"
FAST = {"num_ctx": 4096, "num_predict": 384, "temperature": 0.55, "seed": 17}
TIMEOUT = 25
RAIN_FIELDS = ("earliest", "alone", "evidence")
HISTORY = {
    "rain_benchmark/ollama_gemma4_12b_fast.json": ([17, 41], 17, (16, 10, 11, 8)),
    "rain_benchmark/ollama_gemma4_12b_fast_holdout.json": ([73], 73, (8, 4, 5, 4)),
}
COHORTS = ("rain_historical", "rain_objective", "station")
PROTOCOL_FILES = (
    "experiments/logic_cases.py", "experiments/logic_adapter.py", "experiments/logic_benchmark.py",
    "agents.py", "station.py", "scenario.py", "decisions.py", "scenarios/before_the_rain/cases.py",
    "scenarios/before_the_rain/engine.py", "scenarios/before_the_rain/providers.py",
    "society/decision_features.py", "society/cfc.py",
    "society/model_assets/cfc-v1.json", "society/model_assets/cfc-v1.pt",
    "society/model_assets/cfc-v2.json", "society/model_assets/cfc-v2.pt",
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, data):
    with path.open("x", encoding="utf-8") as output:
        json.dump(data, output, ensure_ascii=False, allow_nan=False, indent=2)
        output.write("\n")


def protocol_hashes():
    return {name: digest(ROOT / name) for name in PROTOCOL_FILES}


def freeze():
    return {
        "version": 1,
        "sha256": protocol_hashes(),
        "historical_report_sha256": {name: digest(ROOT / name) for name in HISTORY},
        "gemma_live": {"model": MODEL, "host": HOST, "think": False, "options": FAST, "timeout_seconds": TIMEOUT,
                       "max_attempts_per_card": 2, "on_transport_error": "stop live requests and retain prior results"},
        "cases": rain_fixture() + station_fixture(),
    }


def grade(entry, decision):
    expected = entry["expected"]
    legal = decision.get("action_id") in entry["menu"]
    fields_to_check = (*STATION_FACTS, "evidence") if entry["cohort"] == "station" else RAIN_FIELDS
    marks = dict.fromkeys(fields_to_check)
    if entry["cohort"] == "station":
        for field in STATION_FACTS:
            if decision.get(field) is not None:
                marks[field] = legal and decision[field] == expected[field]
        if decision.get("evidence") is not None:
            cited = set(decision["evidence"])
            fact_ids = {event["id"] for event in json.loads(entry["card_text"])["recent_events"]
                        if event["source"] == "fact"}
            marks["evidence"] = (legal and bool(cited) and cited <= fact_ids
                                 and all(cited.intersection(group) for group in expected["evidence"]))
    else:
        submitted = {field.name: decision[field.name] for field in fields(WarehouseDecision) if field.name in decision}
        original = rain_case(entry).grade(WarehouseDecision(**submitted))
        marks.update({field: original[field] for field in RAIN_FIELDS if decision.get(field) is not None})
        if legal != original["action"]:
            raise ValueError("Action legality disagrees with Case.grade")
    return {"action": legal, **marks}


def archived_gemma(entries, expected_hashes):
    by_key = {(entry["seed"], entry["name"]): entry for entry in entries}
    output, metadata = {}, {}
    for name, (seeds, request_seed, counts) in HISTORY.items():
        path = ROOT / name
        sha = digest(path)
        if sha != expected_hashes[name]:
            raise ValueError(f"Historical report changed since freeze: {name}")
        report = read(path)
        configured = {"scenario": "before_the_rain", "benchmark_version": 2, "backend": "ollama",
                      "model": MODEL, "mode": "fast", "effort": None, "status": "complete",
                      "seed": request_seed, "case_seeds": seeds, "max_output": FAST["num_predict"]}
        if any(report.get(key) != value for key, value in configured.items()):
            raise ValueError(f"Unexpected configuration in {name}")
        attempts = [attempt for attempt in report["attempts"] if attempt["fixed"]]
        rows = report["fixed"]
        expected_keys = [key for key in by_key if key[0] in seeds]
        if ([(result["seed"], result["name"]) for result in rows] != expected_keys or len(rows) != len(attempts)
                or any(not attempt["valid"] or attempt["retry"] for attempt in attempts)):
            raise ValueError(f"Unexpected historical cases or attempt counts in {name}")
        verified = []
        for row, attempt in zip(rows, attempts, strict=True):
            entry = by_key[row["seed"], row["name"]]
            marks = grade(entry, row["decision"])
            if (json.dumps(row["card"], ensure_ascii=False, separators=(",", ":")) != entry["card_text"]
                    or json.dumps(row["expected"], sort_keys=True) != json.dumps(entry["expected"], sort_keys=True)
                    or marks != row["marks"]):
                raise ValueError(f"Archived card, answer, or marks disagree: {entry['id']}")
            verified.append(marks)
            output[entry["id"]] = {"status": "ok", "source": "historical", "archive": name,
                                   "route": "generated", "seconds": row["seconds"], "decision": row["decision"],
                                   "attempts": [attempt]}
        observed = tuple(sum(mark[field] for mark in verified) for field in ("action", *RAIN_FIELDS))
        if observed != counts:
            raise ValueError(f"Unexpected historical counts: {name}")
        metadata[name] = {"sha256": sha, "configuration": configured, "runtime": report["runtime"],
                          "source_summary": report["summary"], "fixed_totals": dict(zip(("action", *RAIN_FIELDS), counts))}
    return output, metadata


def cfc_decide(card_text, memory):
    started = perf_counter()
    context, candidates = encode(card_text, memory.version)
    memory.observe("snapshot", context)
    selected, trace = memory.rank("snapshot", context, candidates)
    seconds = perf_counter() - started
    _, _, action_names, _ = feature_schema(memory.version)
    scores = trace["scores"]
    trace["top_tie"] = sorted(action for action, score in scores.items() if score == scores[selected])
    trace["alternatives"] = {}
    # The singleton calls expose the same learned terms for every alternative.
    # They use the already observed boundary and are outside decision timing.
    for candidate in candidates:
        _, alternative = memory.rank("snapshot", context, (candidate,))
        if abs(alternative["scores"][candidate.action_id] - scores[candidate.action_id]) > 1e-6:
            raise ValueError("Diagnostic scoring disagrees with menu scoring")
        trace["alternatives"][candidate.action_id] = {
            "features": dict(zip(action_names, candidate.features)),
            "contributions": alternative["selected_contributions"],
        }
    memory.states.clear()
    return {"status": "ok", "source": "live", "seconds": seconds, "decision": {"action_id": selected},
            "route": "neural_unique" if len(trace["top_tie"]) == 1 else "neural_with_id_tiebreak",
            "trace": trace, "attempts": []}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_json(endpoint, payload=None):
    request = Request(HOST + endpoint, data=json.dumps(payload).encode("utf-8") if payload is not None else None,
                      headers={"Content-Type": "application/json"})
    with build_opener(NoRedirect()).open(request, timeout=TIMEOUT) as response:
        return json.load(response)


def local_identity(archives):
    digests = {meta["runtime"]["digest"] for meta in archives.values()}
    rows = local_json("/api/tags")["models"]
    current = next((row for row in rows if row["name"] == MODEL), None)
    if current is None or {current["digest"]} != digests:
        actual = current["digest"] if current else "tag absent"
        raise ValueError(f"Local {MODEL} digest {actual} differs from archived digest(s) {sorted(digests)}")
    return current


def parse_output(content, schema):
    try:
        decision = json.loads(content)
    except (ValueError, TypeError):
        return None
    types = {"string": str, "integer": int, "array": list, "boolean": bool}
    properties = schema["properties"]
    if not isinstance(decision, dict) or decision.keys() != properties.keys():
        return None
    for key, spec in properties.items():
        value = decision[key]
        if (type(value) is not types[spec["type"]] or ("enum" in spec and value not in spec["enum"])
                or (spec["type"] == "array" and not all(isinstance(item, str) for item in value))):
            return None
    return decision


def gemma_decide(entry):
    attempts = []
    case_started = perf_counter()
    for retry in (False, True):
        started = perf_counter()
        prompt = entry["prompt"] + (" Return a complete JSON object using exactly the specified fields." if retry else "")
        try:
            reply = local_json("/api/chat", {
                "model": MODEL, "stream": False, "format": entry["schema"], "keep_alive": "5m", "think": False,
                "options": FAST, "messages": [{"role": "system", "content": prompt},
                                              {"role": "user", "content": entry["card_text"]}],
            })
        except (OSError, ValueError) as error:
            reason = error.reason if isinstance(error, URLError) else error
            status = "timeout" if isinstance(reason, TimeoutError) else "blocked"
            attempts.append({"retry": retry, "valid": False, "seconds": perf_counter() - started,
                             "error": f"{type(error).__name__}: {error}"})
            return {"status": status, "error": attempts[-1]["error"], "source": "live", "attempts": attempts,
                    "seconds": perf_counter() - case_started}
        content = reply.get("message", {}).get("content", "")
        decision = parse_output(content, entry["schema"])
        attempts.append({"retry": retry, "valid": decision is not None, "seconds": perf_counter() - started,
                         "finish": reply.get("done_reason"), "content": content,
                         "input_tokens": reply.get("prompt_eval_count"), "output_tokens": reply.get("eval_count"),
                         "load_seconds": (reply.get("load_duration") or 0) / 1e9,
                         "thinking_characters": len(reply.get("message", {}).get("thinking") or "")})
        if decision is not None:
            return {"status": "ok", "source": "live", "route": "generated", "decision": decision,
                    "seconds": perf_counter() - case_started, "attempts": attempts}
    return {"status": "invalid", "source": "live", "attempts": attempts, "seconds": perf_counter() - case_started}


def evaluate(entry, model, result):
    decision = result.get("decision")
    objective = entry["objective"]
    accepted = objective["accepted"] if objective else []
    return {"id": entry["id"], "cohort": entry["cohort"], "model": model, **result,
            "marks": grade(entry, decision) if decision else None, "objective_scorable": bool(accepted),
            "objective_correct": decision["action_id"] in accepted if accepted and decision else None}


def tally(marks):
    return {"correct": sum(mark is True for mark in marks), "answered": sum(mark is not None for mark in marks),
            "applicable": len(marks)}


def summarize(results):
    summary = {}
    for cohort in (*COHORTS, "station_holdout", "live_objective"):
        members = [row for row in results if (row["cohort"] == cohort
                   or (cohort == "station_holdout" and row["id"].startswith("station/holdout/"))
                   or (cohort == "live_objective" and row["cohort"] in ("station", "rain_objective")))]
        models = {}
        for model in (MODEL, V1, V2):
            rows = [row for row in members if row["model"] == model]
            attempts = [attempt for row in rows for attempt in row["attempts"]]
            marks = [row["marks"] or {} for row in rows]
            group_fields = (("action", *STATION_FACTS, "evidence") if cohort.startswith("station") else
                            ("action",) if cohort == "live_objective" else ("action", *RAIN_FIELDS))
            models[model] = {
                "fields": {field: tally([mark.get(field) for mark in marks]) for field in group_fields},
                "objective_action": tally([row["objective_correct"] for row in rows if row["objective_scorable"]]),
                "unscorable_action_cases": sum(not row["objective_scorable"] for row in rows),
                "status": {status: sum(row["status"] == status for row in rows)
                           for status in ("ok", "blocked", "timeout", "invalid")},
                "routes": {route: sum(row.get("route") == route for row in rows)
                           for route in ("generated", "neural_unique", "neural_with_id_tiebreak")},
                "attempts": len(attempts), "retries": sum(attempt["retry"] for attempt in attempts),
                "invalid_attempts": sum(not attempt["valid"] and "error" not in attempt for attempt in attempts),
                "transport_errors": sum("error" in attempt for attempt in attempts),
                "latency_seconds": latency([row["seconds"] for row in rows if row["status"] == "ok"]),
            }
            if cohort in ("rain_historical", "rain_objective"):
                models[model]["strict_four_points"] = {
                    "points": sum(value is True for mark in marks for value in mark.values()),
                    "possible": len(rows) * 4,
                }
        summary[cohort] = models
    return summary


def run(fixture_path, output_dir):
    from society.cfc import CfCMemory

    manifest = read(fixture_path)
    if manifest["version"] != 1 or manifest["sha256"] != protocol_hashes():
        raise ValueError("Frozen fixture version or protocol hashes do not match this workspace")
    entries = manifest["cases"]
    archived, archive_meta = archived_gemma([entry for entry in entries if entry["cohort"] == "rain_historical"],
                                            manifest["historical_report_sha256"])
    output_dir.mkdir(parents=True, exist_ok=False)
    metadata = {"fixture": str(fixture_path), "fixture_sha256": digest(fixture_path), "archives": archive_meta,
                "python": platform.python_version(), "torch": package_version("torch"),
                "ncps": package_version("ncps"), "cfc": {}, "gemma_live_protocol": manifest["gemma_live"]}
    memories = {}
    for version in (V1, V2):
        started = perf_counter()
        memories[version] = CfCMemory(version)
        metadata["cfc"][version] = {**memories[version].identity, "load_seconds": perf_counter() - started}
    blocked = None
    try:
        metadata["ollama_tag"] = local_identity(archive_meta)
    except (OSError, ValueError, KeyError) as error:
        blocked = f"{type(error).__name__}: {error}"
        metadata["ollama_error"] = blocked
    write(output_dir / "metadata.json", metadata)
    results = []
    with (output_dir / "results.jsonl").open("x", encoding="utf-8") as output:
        for entry in entries:
            for model in (V1, V2, MODEL):
                if model in memories:
                    result = cfc_decide(entry["card_text"], memories[model])
                elif entry["id"] in archived:
                    result = archived[entry["id"]]
                elif blocked:
                    result = {"status": "blocked", "source": "live", "error": blocked, "attempts": []}
                else:
                    result = gemma_decide(entry)
                    if result["status"] in ("timeout", "blocked"):
                        blocked = result["error"]
                    print(entry["id"], model, result["status"], flush=True)
                scored = evaluate(entry, model, result)
                results.append(scored)
                output.write(json.dumps(scored, ensure_ascii=False, allow_nan=False) + "\n")
                output.flush()
    write(output_dir / "summary.json", summarize(results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freezer = commands.add_parser("freeze")
    freezer.add_argument("--out", type=Path, required=True)
    runner = commands.add_parser("run")
    runner.add_argument("--fixtures", type=Path, required=True)
    runner.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "freeze":
        args.out.parent.mkdir(parents=True, exist_ok=True)
        write(args.out, freeze())
    else:
        run(args.fixtures, args.out)


if __name__ == "__main__":
    main()
