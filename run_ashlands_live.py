"""Serve a live settlement to the local Unity viewer."""

import argparse
import json
import logging
import re
from copy import copy, deepcopy
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from threading import Lock, Thread
from time import monotonic
from uuid import uuid4

from agents import AgentHarness
from export_unity_replay import export_replay, initial_frame
from run_ashlands import (ROOT, add_model_arguments, ashlands_policies, ashlands_summarizer, leader_token_limit,
                          check_ashlands_models, check_cfc_arguments, configure_cfc_world, require_ashlands_models,
                          summarize_latest_round)
from run_social_test import installed_models
from scenarios.ashlands.cfc_policy import CfCPolicy, decision_round
from scenarios.ashlands.chapters import chapter_record, load_questions
from scenarios.ashlands.engine import AshlandsWorld
from scenarios.ashlands.interventions import Interventions, settle_grant, valid_id


HOST = "127.0.0.1"
PORT = 8765
MAX_STEP_BYTES = 1024
SCENARIOS = {"ashlands": "ashlands", "orchard-commons": "orchard_commons"}


class CommandError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def parse_command(body, path="/step"):
    def unique_fields(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("Duplicate JSON field.")
        return fields

    try:
        payload = json.loads(body.decode("utf-8"), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError) as error:
        raise CommandError(400, "Expected a UTF-8 JSON command.") from error
    fields = {"/step": {"action", "optionId"}, "/new-run": {"seed", "questionId"}, "/legacy": {"entryId"}}[path]
    if not isinstance(payload, dict) or set(payload) != {"runId", "expectedRevision", "commandId"} | fields:
        raise CommandError(400, "Unexpected command fields.")
    revision = payload["expectedRevision"]
    if (not valid_id(payload["runId"]) or not valid_id(payload["commandId"])
            or type(revision) is not int or not 0 <= revision <= 2**31 - 1):
        raise CommandError(400, "Invalid command IDs or revision.")
    if path == "/step":
        action, option = payload["action"], payload["optionId"]
        if not isinstance(option, str) or not (action == "pass" and option == ""
                or action == "grant" and len(option) <= 129
                and len(parts := option.split(":")) == 2 and all(map(valid_id, parts))):
            raise CommandError(400, "Invalid advance action or option ID.")
    elif path == "/new-run":
        seed = payload["seed"]
        if type(seed) is not int or not -(2**31) <= seed < 2**31 or not valid_id(payload["questionId"]):
            raise CommandError(400, "Expected a signed 32-bit seed and a valid question ID.")
    elif not valid_id(payload["entryId"]):
        raise CommandError(400, "Invalid legacy entry ID.")
    return payload


def load_world(name, seed, *, resources=None):
    directory = Path(__file__).with_name("scenarios") / SCENARIOS[name]
    scenario = directory / "scenario.json"
    population = json.loads(scenario.read_text(encoding="utf-8"))["population"]
    return AshlandsWorld(population, seed, scenario=scenario, factions=directory / "factions.json",
                         resources=resources or directory / "resource_points.json")


def load_scenario(name, seed):
    world = load_world(name, seed)
    directory = Path(__file__).with_name("scenarios") / SCENARIOS[name]
    return world, Interventions.load(directory / "interventions.json", world)


class LiveSimulation:
    """Only the worker advances the world. Requests read published snapshots."""

    def __init__(self, world, args, interventions=None, *, new_world=None):
        self.args = copy(args)
        self.cfc_model = None
        if self.args.backend == "cfc":
            from society.cfc import load_model, model_identity
            from society.decision_features import V1

            version = getattr(args, "cfc_version", V1)
            load_model(version)
            self.cfc_model = model_identity(version)
        self.lock = Lock()
        self.jobs = Queue()
        self.closed = False
        self.interventions = interventions
        self.new_world = new_world
        self.questions = load_questions(world.rules) if new_world is not None and interventions is not None else {}
        self.previous_legacy = None
        self.last_restart = None
        self.reset_run(world, args.seed, next(iter(self.questions), None))
        self.worker = Thread(target=self.run, name="Settlement round worker", daemon=True)
        self.worker.start()

    def reset_run(self, world, seed, question_id):
        configure_cfc_world(world, self.args)
        cfc = self.cfc_model
        model = self.args.backend == "ollama"
        model_name = cfc["version"] if cfc else self.args.model if model else ""
        replay = export_replay({"scenario": world.rules["name"], "rules": world.rules, "rounds": [],
                                "seed": seed, "model": model_name})
        replay["initial"] = initial_frame(world)
        state = "waiting" if world.active() else "finished"
        interventions = self.interventions
        charges = interventions.charges if interventions else 0
        options = interventions.options(world, charges) if interventions and state == "waiting" else []
        chapter = (chapter_record(world, replay, self.questions[question_id], state == "finished")
                   if question_id is not None else None)
        self.world = world
        self.args.seed = seed
        self.question_id = question_id
        self.run_id = uuid4().hex
        self.replay = replay
        self.state = state
        self.charges = charges
        self.options = options
        self.chapter = chapter
        self.error = ""
        self.commands = {}
        self.last_command = None
        self.restart_id = None
        self.legacy = None
        self.version = 0
        self.started = None
        self.telemetry = dict(backend=self.args.backend, model=model_name,
                              mode="hybrid" if cfc else self.args.mode if model else "script",
                              think=model and self.args.think,
                              councilModel=(model_name if cfc else self.args.leader_model or self.args.model)
                              if self.args.factions and (model or cfc) else "",
                              councilMode="think" if getattr(self.args, "leader_think", False) else "fast",
                              stage="initial", modelChecked=bool(cfc), completed=0, total=0, elapsedSeconds=0,
                              lastRoundSeconds=-1, residentMeanSeconds=-1, councilMeanSeconds=-1,
                              calls=0, promptTokens=0, generatedTokens=0, invalidResponses=0,
                              schemaRetries=0, transportRetries=0, timeouts=0, invalidFallbacks=0,
                              summaryFallbacks=0, npcDecisions=0)
        if cfc:
            self.telemetry.update(device=cfc["device"], cfcDecisions=0, recurrentUpdates=0,
                                  councilMode="rank" if self.args.factions else "")

    def check_revision(self, payload):
        if payload["runId"] != self.run_id:
            raise CommandError(409, "The live run has changed.")
        if payload["expectedRevision"] != len(self.replay["frames"]):
            raise CommandError(409, "The command revision is stale. Refresh the live state.")

    def can_restart(self):
        return bool(self.questions) and (self.state == "finished" or
                                         self.state == "waiting" and not self.replay["frames"])

    def restart(self, payload):
        with self.lock:
            if self.last_restart is not None:
                previous, result = self.last_restart
                if (previous["runId"], previous["commandId"]) == (payload["runId"], payload["commandId"]):
                    if previous != payload:
                        raise CommandError(409, "This restart ID already belongs to a different payload.")
                    return 200, result
            self.check_revision(payload)
            if self.closed or not self.can_restart():
                raise CommandError(409, "A new chapter can replace the replay only before round one or after finishing.")
            if payload["questionId"] not in self.questions:
                raise CommandError(422, "Choose an authored chapter question.")
            legacy = self.legacy
            try:
                self.reset_run(self.new_world(payload["seed"]), payload["seed"], payload["questionId"])
            except (OSError, ValueError) as error:
                logging.exception("Could not start the new chapter")
                raise CommandError(500, "Could not load the configured chapter content.") from error
            if legacy is not None:
                self.previous_legacy = legacy
            self.restart_id = payload["commandId"]
            result = {"commandId": payload["commandId"], "status": "settled", "runId": self.run_id}
            self.last_restart = payload, result
            return 200, result

    def keep_legacy(self, payload):
        with self.lock:
            self.check_revision(payload)
            if self.closed or not self.questions or self.state != "finished":
                raise CommandError(409, "A keepsake can be saved after the chapter finishes.")
            entry = next((item for item in self.chapter["entries"] if item["id"] == payload["entryId"]), None)
            if entry is None:
                raise CommandError(422, "Choose an entry evidenced in this chapter or the empty entry.")
            if self.legacy is not None and self.legacy["entry"]["id"] != entry["id"]:
                raise CommandError(409, "This chapter already has a keepsake.")
            if self.legacy is None:
                self.legacy = {"runId": self.run_id, "seed": self.args.seed,
                               "questionId": self.question_id, "commandId": payload["commandId"], "entry": entry}
                self.version += 1
            return 200, {"commandId": payload["commandId"], "status": "settled"}

    def close(self):
        with self.lock:
            if not self.closed:
                self.closed = True
                self.jobs.put(None)

    def step(self, payload=None):
        with self.lock:
            option = None
            if payload is not None:
                command_id = payload["commandId"]
                if command_id in self.commands:
                    previous, result = self.commands[command_id]
                    if previous != payload:
                        raise CommandError(409, "This command ID already belongs to a different payload.")
                    return (202 if result["status"] == "pending" else 200), result
                if self.interventions is None:
                    raise CommandError(409, "This run accepts legacy pass advances only.")
                self.check_revision(payload)
            retry = self.state == "error" and payload is not None
            if (self.state != "waiting" and not retry) or self.closed:
                raise CommandError(409, f"The simulation cannot advance in state {self.state}.")
            if payload is None and self.questions:
                raise CommandError(409, "This chapter requires an explicit pass or grant command.")
            if payload is not None and payload["action"] == "grant":
                option = next((candidate for candidate in self.options if candidate["id"] == payload["optionId"]), None)
                if option is None:
                    raise CommandError(422, "That grant is unavailable for this revision, target or influence balance.")
            result = None
            if payload is not None:
                result = {"commandId": command_id, "status": "pending"}
                self.commands[command_id] = (payload, result)
            self.last_command = result
            self.state = "running"
            self.error = ""
            self.started = monotonic()
            self.telemetry.update(stage="initial", completed=0, total=0, elapsedSeconds=0)
            self.version += 1
            self.jobs.put((payload, option))
            return 202, result

    def snapshot(self):
        with self.lock:
            telemetry = self.telemetry.copy()
            if self.started is not None:
                telemetry["elapsedSeconds"] = int(monotonic() - self.started)
            tag = f'"{self.run_id}-{self.version}-{telemetry["elapsedSeconds"]}"'
            snapshot = {"runId": self.run_id, "state": self.state, "error": self.error,
                        "maxRounds": self.args.rounds, "replay": self.replay, "telemetry": telemetry}
            if self.interventions is not None:
                snapshot.update(commandVersion=1, revision=len(self.replay["frames"]),
                                phase={"waiting": "player", "running": "settling"}.get(self.state, self.state),
                                remainingCharges=self.charges, canRetry=self.state == "error",
                                options=self.options if self.state in {"waiting", "error"} else [],
                                lastCommand=self.last_command)
            if self.questions:
                snapshot.update(chapterVersion=1, canRestart=self.can_restart(), questionId=self.question_id,
                                questions=list(self.questions.values()), chapter=self.chapter,
                                legacy=self.legacy, previousLegacy=self.previous_legacy, restartId=self.restart_id)
            return tag, snapshot

    def record_command(self, payload, status, **fields):
        if payload is not None:
            command_id = payload["commandId"]
            self.last_command = {"commandId": command_id, "status": status, **fields}
            self.commands[command_id] = payload, self.last_command

    def run(self):
        harness = None
        worker_run_id = None
        policy = model = leader = None

        def sample():
            if isinstance(policy, CfCPolicy):
                self.telemetry.update(cfcDecisions=policy.model_decisions + policy.council_decisions,
                                      recurrentUpdates=policy.memory.updates, npcDecisions=policy.npc_decisions)
                return
            stats = [provider.stats for provider in (model, leader) if provider is not None]
            for key, field in (("calls", "attempts"), ("invalidResponses", "invalid"), ("schemaRetries", "retries"),
                               ("timeouts", "timeouts"), ("promptTokens", "prompt_tokens"), ("generatedTokens", "generated_tokens")):
                count = sum(getattr(item, field) for item in stats)
                if key in {"promptTokens", "generatedTokens"} and any(item.missing_token_counts for item in stats):
                    count = -1
                self.telemetry[key] = count
            for key, provider in (("residentMeanSeconds", model), ("councilMeanSeconds", leader)):
                if provider and provider.stats.completed_decisions:
                    self.telemetry[key] = round(provider.stats.decision_seconds / provider.stats.completed_decisions, 3)

        def stage(name, total=0):
            with self.lock:
                self.telemetry.update(stage=name, completed=0, total=total)
                self.version += 1

        def completed(trace):
            with self.lock:
                self.telemetry["completed"] += 1
                self.telemetry["npcDecisions"] = getattr(policy, "npc_decisions", 0)
                sample()
                self.version += 1

        def attempt():
            with self.lock:
                sample()
                self.version += 1

        def retry():
            with self.lock:
                self.telemetry["transportRetries"] += 1
                sample()
                self.version += 1

        while (job := self.jobs.get()) is not None:
            payload, option = job
            marks = []
            try:
                if worker_run_id != self.run_id:
                    policy = model = leader = None
                if self.args.backend == "ollama" and not self.telemetry["modelChecked"]:
                    require_ashlands_models(self.args, installed_models())
                    with self.lock:
                        self.telemetry["modelChecked"] = True
                        self.telemetry.pop("modelIssue", None)
                        self.version += 1
                if worker_run_id != self.run_id:
                    policy, council, model, leader = ashlands_policies(self.world, self.args, retry)
                    for provider in (model, leader):
                        if provider is not None:
                            provider.on_attempt = attempt
                    harness = AgentHarness(policy)
                    harness.on_window = lambda total: stage("residents", total)
                    harness.on_decision = completed
                    if council is not None:
                        if not hasattr(council, "collect"):
                            council = AgentHarness(council)
                        council.on_window = lambda total: stage("council", total)
                        council.on_decision = completed
                    summarizer = ashlands_summarizer(self.args)
                    summaries = []
                    worker_run_id = self.run_id
                marks = [(item, len(item.traces)) for item in (harness, council) if item is not None]
                working = deepcopy(self.world)
                revision = working.tick
                receipt = {"commandId": payload["commandId"], "action": payload["action"],
                           "revision": revision, "cost": 0} if payload is not None else None

                def grant(world):
                    receipt.update(settle_grant(world, option, payload["commandId"]))
                    return receipt

                needs_slot = option is not None and option["effect"]["kind"] == "resource_opportunity"
                with decision_round(working, harness):
                    working.advance(harness, council, round_setup=grant if option is not None else None,
                                    additional_point_slots=int(needs_slot), on_settlement=lambda: stage("settlement"))
                    stage("summaries")
                    summary = summarize_latest_round(working, summarizer)
                    report = working.report()
                    report.update(decisions=harness.export(), round_summaries=[*summaries, summary])
                    latest = export_replay(report)["frames"][-1]
                    charges = self.charges - (receipt["cost"] if receipt is not None else 0)
                    if receipt is not None:
                        receipt["remainingCharges"] = charges
                        latest["receipt"] = receipt
                    frames = [*self.replay["frames"], latest]
                    finished = len(frames) >= self.args.rounds or not working.active()
                    options = self.interventions.options(working, charges) if self.interventions and not finished else []
                    replay = {**self.replay, "frames": frames}
                    chapter = (chapter_record(working, replay, self.questions[self.question_id], finished)
                               if self.questions else None)
                    with self.lock:
                        summaries.append(summary)
                        self.telemetry.update(stage="ready", total=0, completed=0,
                                              lastRoundSeconds=round(monotonic() - self.started, 3),
                                              npcDecisions=getattr(policy, "npc_decisions", 0))
                        self.telemetry["invalidFallbacks"] += sum(
                            trace.outcome is not None and trace.outcome.status == "invalid"
                            for item, start in marks for trace in item.traces[start:])
                        self.telemetry["summaryFallbacks"] += sum(
                            bool(item.get("error")) and item["source"] == "program"
                            for item in (summary, summary["translation_zh"]))
                        self.started = None
                        self.world = working
                        self.charges = charges
                        self.options = options
                        self.replay = replay
                        self.chapter = chapter
                        self.state = "finished" if finished else "waiting"
                        self.record_command(payload, "settled", receipt=receipt)
                        self.version += 1
            except Exception as error:
                logging.exception("Live settlement round failed")
                with self.lock:
                    for item, start in marks:
                        del item.traces[start:]
                    sample()
                    self.telemetry.update(stage="error", completed=0, total=0, elapsedSeconds=int(monotonic() - self.started))
                    self.telemetry["modelChecked"] = self.cfc_model is not None
                    self.started = None
                    self.error = (str(error) or type(error).__name__)[:320]
                    self.state = "error"
                    self.record_command(payload, "failed", error=self.error)
                    self.version += 1


class LiveRequestHandler(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, format, *args):
        pass

    def respond(self, status, body=b"", tag=None):
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        if tag is not None:
            self.send_header("ETag", tag)
        if body:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        if status != HTTPStatus.NOT_MODIFIED:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def valid_host(self):
        return self.headers.get_all("Host") == [f"{HOST}:{self.server.server_port}"]

    def respond_json(self, status, value, tag=None):
        self.respond(status, json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), tag)

    def do_GET(self):
        if not self.valid_host() or self.path != "/status":
            self.respond(HTTPStatus.NOT_FOUND)
            return
        tag, snapshot = self.server.simulation.snapshot()
        if self.headers.get("If-None-Match") == tag:
            self.respond(HTTPStatus.NOT_MODIFIED, tag=tag)
            return
        self.respond_json(HTTPStatus.OK, snapshot, tag)

    def do_POST(self):
        if not self.valid_host() or self.path not in {"/step", "/new-run", "/legacy"}:
            self.respond(HTTPStatus.NOT_FOUND)
            return
        if self.headers.get_all("X-AI-Society-Step") != ["1"]:
            self.respond(HTTPStatus.FORBIDDEN)
            return
        try:
            lengths = self.headers.get_all("Content-Length", ["0"])
            if self.headers.get_all("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
                raise CommandError(400, "Expected one Content-Length and no transfer encoding.")
            length = int(lengths[0])
            if length > MAX_STEP_BYTES:
                raise CommandError(413, f"Commands are limited to {MAX_STEP_BYTES} bytes.")
            payload = None
            if length:
                if self.headers.get_content_type() != "application/json":
                    raise CommandError(415, "Expected application/json for a command.")
                try:
                    body = self.rfile.read(length)
                except TimeoutError as error:
                    raise CommandError(408, "Timed out reading the command.") from error
                if len(body) != length:
                    raise CommandError(400, "Incomplete command.")
                payload = parse_command(body, self.path)
            elif self.path != "/step":
                raise CommandError(400, "Expected a JSON chapter command.")
            simulation = self.server.simulation
            handler = {"/step": simulation.step, "/new-run": simulation.restart, "/legacy": simulation.keep_legacy}[self.path]
            status, command = handler(payload)
            if command is None:
                self.respond(status)
            else:
                self.respond_json(status, command)
        except CommandError as error:
            self.respond_json(error.status, {"error": str(error)})


class LiveServer(ThreadingHTTPServer):
    def __init__(self, simulation, port=PORT):
        self.simulation = simulation
        super().__init__((HOST, port), LiveRequestHandler)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int)
    parser.add_argument("--scenario", choices=SCENARIOS, default="ashlands")
    parser.add_argument("--seed", type=int, default=17)
    add_model_arguments(parser, backend=None)
    args = parser.parse_args(argv)
    args.backend = args.backend or ("cfc" if args.scenario == "ashlands" else "script")
    check_cfc_arguments(parser, args)
    if not -(2**31) <= args.seed < 2**31:
        parser.error("Seed must be a signed 32-bit integer.")
    world, interventions = load_scenario(args.scenario, args.seed)
    args.factions = world.rules["council_interval"] is not None
    args.rounds = args.rounds if args.rounds is not None else world.rules.get("live_rounds", world.rules["rounds"])
    if args.rounds < 1:
        parser.error("Require at least one round.")
    args.leader_tokens = leader_token_limit(args)
    if not 1 <= args.leader_tokens <= 3072 or args.leader_timeout < 1:
        parser.error("Leader tokens must be between 1 and 3072, and the timeout must be positive.")
    try:
        simulation = LiveSimulation(world, args, interventions, new_world=lambda seed: load_world(args.scenario, seed))
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    try:
        with LiveServer(simulation) as server:
            if args.backend == "ollama":
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                try:
                    check_ashlands_models(args, ROOT / f"ashlands_ollama_{stamp}.log")
                    with simulation.lock:
                        simulation.telemetry["modelChecked"] = True
                except (OSError, RuntimeError) as error:
                    print(f"Model unavailable: {error}. Live will check again on advance.", flush=True)
                    with simulation.lock:
                        simulation.telemetry["modelIssue"] = str(error)[:320]
            print(f"{world.rules['name']} live ({args.backend}) at http://{HOST}:{PORT}. Press Ctrl+C to stop.", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as error:
        parser.exit(1, f"Could not serve the settlement on {HOST}:{PORT}: {error}\n")
    finally:
        simulation.close()


if __name__ == "__main__":
    main()
