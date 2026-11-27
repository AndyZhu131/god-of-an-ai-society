import json
import unittest
from contextlib import closing, redirect_stdout
from http.client import HTTPConnection, HTTPResponse
from io import BytesIO, StringIO
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch

from agents import AgentHarness, Decision
from export_unity_replay import export_replay
from run_ashlands import main as batch_main, scripted_ashlands_policies, summarize_latest_round
from run_ashlands_live import (HOST, MAX_STEP_BYTES, PORT, LiveRequestHandler, LiveServer, LiveSimulation,
                               load_scenario, load_world, main as live_main)
from smoke_ashlands import main as smoke_main
from scenarios.ashlands.chapters import load_questions
from scenarios.ashlands.engine import AshlandsWorld
from scenarios.ashlands.factions import FACTIONS
from scenarios.ashlands.interventions import Interventions
from scenarios.ashlands.resource_points import RESOURCE_POINTS


class HttpStreams:
    def __init__(self, incoming):
        self.incoming = BytesIO(incoming)
        self.outgoing = BytesIO()

    def makefile(self, mode, *args):
        return self.incoming

    def sendall(self, data):
        self.outgoing.write(data)

    def settimeout(self, timeout):
        pass


class AshlandsLiveTests(unittest.TestCase):
    def start_simulation(self, rounds=2, world=None, *, scenario=None, seed=17, backend="script"):
        interventions = None
        if scenario and world is None:
            world, interventions = load_scenario(scenario, seed)
        elif scenario:
            _, interventions = load_scenario(scenario, seed)
        args = SimpleNamespace(backend=backend, seed=seed, rounds=rounds, mode="advisory", model="resident-test",
                               think=False, leader_model="council-test", leader_timeout=600,
                               leader_tokens=2048, summarize=False,
                               factions=world is None or world.rules.get("council_interval") is not None)
        world = world or AshlandsWorld(20, args.seed, factions=FACTIONS, resources=RESOURCE_POINTS)
        simulation = LiveSimulation(world, args, interventions,
                                    new_world=(lambda seed: load_world(scenario, seed)) if scenario else None)
        self.addCleanup(simulation.worker.join, 2)
        self.addCleanup(simulation.close)
        self.server = SimpleNamespace(simulation=simulation, server_port=PORT)
        return simulation

    def request(self, method, path, headers=None, body=b""):
        content_length = {"Content-Length": str(len(body))} if body else {}
        fields = {"Host": f"{HOST}:{self.server.server_port}", **content_length, **(headers or {})}
        raw = [f"{method} {path} HTTP/1.1", *(f"{key}: {value}" for key, value in fields.items()), "", ""]
        streams = HttpStreams("\r\n".join(raw).encode("ascii") + body)
        LiveRequestHandler(streams, (HOST, 12345), self.server)
        with closing(HTTPResponse(HttpStreams(streams.outgoing.getvalue()))) as response:
            response.begin()
            body = response.read()
            return response.status, response.getheader("ETag"), json.loads(body) if body else None

    def step(self):
        return self.request("POST", "/step", {"X-AI-Society-Step": "1"})[0]

    def command(self, command_id, option="", **fields):
        snapshot = self.status()
        return {"runId": snapshot["runId"], "expectedRevision": snapshot["revision"],
                "commandId": command_id, "action": "grant" if option else "pass", "optionId": option, **fields}

    def submit(self, payload, **headers):
        return self.request("POST", "/step", {"X-AI-Society-Step": "1", "Content-Type": "application/json", **headers},
                            json.dumps(payload).encode() if isinstance(payload, dict) else payload)

    def chapter_command(self, path, command_id, /, **fields):
        snapshot = self.status()
        payload = {"runId": snapshot["runId"], "expectedRevision": snapshot["revision"],
                   "commandId": command_id, **fields}
        return self.request("POST", path, {"X-AI-Society-Step": "1", "Content-Type": "application/json"},
                            json.dumps(payload).encode())

    def status(self):
        code, _, snapshot = self.request("GET", "/status")
        self.assertEqual(code, 200)
        return snapshot

    def wait_for(self, state, rounds):
        deadline = monotonic() + 3
        while True:
            snapshot = self.status()
            if snapshot["state"] == state and len(snapshot["replay"]["frames"]) == rounds:
                return snapshot
            if snapshot["state"] == "error" or monotonic() >= deadline:
                self.fail(f"Expected {state} with {rounds} rounds, got {snapshot['state']}: {snapshot['error']}")
            sleep(0.01)

    def test_live_chapter_default_lengths_and_cli_override(self):
        class NoSocketServer:
            def __init__(self, simulation):
                self.simulation = simulation

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                pass

            def serve_forever(self):
                snapshot = self.simulation.snapshot()[1]
                lengths.append(snapshot["maxRounds"])
                self.simulation.close()
                self.simulation.worker.join(2)

        lengths = []
        with patch("run_ashlands_live.LiveServer", NoSocketServer), redirect_stdout(StringIO()):
            live_main([])
            live_main(["--scenario", "orchard-commons"])
            live_main(["--rounds", "8"])
        self.assertEqual(lengths, [6, 3, 8])

    def test_chapter_setup_rejects_invalid_selection_and_is_idempotent(self):
        simulation = self.start_simulation(scenario="ashlands")
        initial = self.status()
        self.assertTrue(initial["canRestart"])
        self.assertEqual(initial["questionId"], "outsider-relief")
        self.assertEqual(initial["chapter"]["findings"], [])
        self.assertEqual(self.step(), 409)
        self.assertEqual(len(initial["questions"]), 2)
        self.assertTrue(all(item["label"] and item["labelZh"] for item in initial["questions"]))
        for fields, expected in (({"questionId": "missing"}, 422), ({"seed": True}, 400),
                                 ({"seed": 2**31}, 400), ({"questionId": "../scenario"}, 400),
                                 ({"expectedRevision": 1}, 409), ({"runId": "stale"}, 409),
                                 ({"path": "scenario.json"}, 400)):
            payload = {"seed": 17, "questionId": "independent-survival", **fields}
            self.assertEqual(self.chapter_command("/new-run", "invalid", **payload)[0], expected)
        self.assertEqual(self.status(), initial)
        self.assertEqual(self.request("POST", "/new-run")[0], 403)
        self.assertEqual(self.chapter_command("/legacy", "early", entryId="none")[0], 409)
        fields = {"runId": initial["runId"], "expectedRevision": 0, "seed": -21, "questionId": "independent-survival"}
        first = self.chapter_command("/new-run", "restart", **fields)
        self.assertEqual(first[0], 200)
        self.assertEqual(self.chapter_command("/new-run", "restart", **fields), first)
        self.assertEqual(self.chapter_command("/new-run", "restart", **{**fields, "seed": 3})[0], 409)
        self.assertEqual(self.chapter_command("/new-run", "old", **fields)[0], 409)
        new = self.status()
        self.assertEqual(new["runId"], first[2]["runId"])
        self.assertNotEqual(initial["runId"], new["runId"])
        self.assertNotEqual(initial["replay"]["initial"]["agents"], new["replay"]["initial"]["agents"])
        self.assertEqual((new["replay"]["seed"], new["questionId"], new["restartId"]), (-21, "independent-survival", "restart"))
        with self.assertRaisesRegex(ValueError, "Invalid or duplicate"):
            load_questions({"questions": [dict(simulation.world.rules["questions"][0], lens="unknown")]})
        with self.assertRaisesRegex(ValueError, "Invalid or duplicate"):
            load_questions({"questions": simulation.world.rules["questions"] * 2})

    def test_reset_replays_script_deterministically_and_question_does_not_change_decisions(self):
        for seed in (17, 42, -1):
            with self.subTest(seed=seed):
                simulation = self.start_simulation(rounds=6, scenario="ashlands", seed=seed)
                initial = self.status()
                worker = simulation.worker
                for revision in range(1, 7):
                    self.assertEqual(self.submit(self.command(f"pass-{revision}"))[0], 202)
                    baseline = self.wait_for("finished" if revision == 6 else "waiting", revision)
                    if revision == 1:
                        self.assertFalse(baseline["canRestart"])
                        self.assertEqual(self.chapter_command("/new-run", "too-early", seed=seed,
                                                              questionId=initial["questionId"])[0], 409)
                self.assertEqual(baseline["chapter"]["survivors"], simulation.world.active())
                self.assertTrue(baseline["chapter"]["answer"])
                entry = next(item for item in baseline["chapter"]["entries"] if item["id"] != "none")
                evidence = entry["evidence"]
                event = next(event for event in baseline["replay"]["frames"][evidence["round"] - 1]["events"]
                             if event["id"] == evidence["eventId"])
                self.assertEqual(entry["id"], event["id"])
                self.assertEqual(evidence["text"], event["text"])
                self.assertEqual(self.chapter_command("/legacy", "wrong", entryId="unrecorded")[0], 422)
                keep = self.chapter_command("/legacy", "keep", entryId=entry["id"])
                self.assertEqual(keep[0], 200)
                self.assertEqual(self.chapter_command("/legacy", "keep", entryId=entry["id"]), keep)
                self.assertEqual(self.chapter_command("/legacy", "overwrite", entryId="none")[0], 409)
                saved = self.status()["legacy"]
                self.assertEqual((saved["runId"], saved["entry"]), (baseline["runId"], entry))
                self.assertEqual(self.chapter_command("/new-run", "same-seed", seed=seed,
                                                      questionId="independent-survival")[0], 200)
                reset = self.status()
                self.assertIs(simulation.worker, worker)
                self.assertEqual(reset["replay"]["initial"], initial["replay"]["initial"])
                self.assertEqual(reset["replay"]["frames"], [])
                self.assertEqual(reset["remainingCharges"], initial["remainingCharges"])
                self.assertEqual(reset["previousLegacy"], saved)
                self.assertIsNone(reset["legacy"])
                self.assertEqual(self.submit(self.command("old-run", runId=baseline["runId"]))[0], 409)
                for revision in range(1, 7):
                    self.assertEqual(self.submit(self.command(f"pass-{revision}"))[0], 202)
                    repeated = self.wait_for("finished" if revision == 6 else "waiting", revision)
                self.assertEqual(repeated["replay"], baseline["replay"])
                self.assertEqual(self.chapter_command("/new-run", "different-intervention", seed=seed,
                                                      questionId="independent-survival")[0], 200)
                self.assertEqual(self.submit(self.command("grant", initial["options"][0]["id"]))[0], 202)
                changed = self.wait_for("waiting", 1)
                self.assertEqual(changed["chapter"]["grantCount"], 1)
                self.assertEqual(changed["chapter"]["influenceSpent"], 1)
                self.assertNotEqual(changed["replay"]["frames"][0], baseline["replay"]["frames"][0])
                for revision in range(2, 7):
                    self.assertEqual(self.submit(self.command(f"pass-{revision}"))[0], 202)
                    self.wait_for("finished" if revision == 6 else "waiting", revision)
                self.assertEqual(self.chapter_command("/new-run", "reset-charges", seed=seed,
                                                      questionId="independent-survival")[0], 200)
                self.assertEqual(self.status()["remainingCharges"], 2)
                self.assertEqual(self.status()["previousLegacy"], saved)

    def test_relief_objective_requires_settled_transfer_and_rejects_restart_during_worker(self):
        world, _ = load_scenario("ashlands", 17)
        for key in world.active():
            if world.group_of(key) is None:
                world.stock[key]["food"] = 1
        self.start_simulation(rounds=2, scenario="ashlands", world=world)
        ready, release = Event(), Event()
        cards = []

        def resident(turn):
            cards.append(turn.card)
            if turn.round_number == 2:
                ready.set()
                if not release.wait(2):
                    raise TimeoutError("Round did not resume")
            return Decision("wait")

        with patch("run_ashlands_live.ashlands_policies", return_value=(
                resident, lambda turn: Decision("policy:open"), None, None)):
            self.assertEqual(self.submit(self.command("grant", "relief-cache:F-IRON"))[0], 202)
            first = self.wait_for("waiting", 1)
            self.assertEqual(first["chapter"]["findings"], [])
            self.assertTrue(any(item["kind"] == "faction_policy" for item in first["replay"]["frames"][0]["events"]))
            self.assertEqual(self.submit(self.command("pass"))[0], 202)
            try:
                self.assertTrue(ready.wait(2))
                self.assertFalse(self.status()["canRestart"])
                self.assertEqual(self.status()["chapter"]["findings"], [])
                self.assertEqual(self.chapter_command("/new-run", "while-running", seed=19,
                                                      questionId=first["questionId"])[0], 409)
            finally:
                release.set()
            last = self.wait_for("finished", 2)
        transfers = [item for item in last["replay"]["frames"][1]["events"] if item["kind"] == "faction_public_aid"]
        self.assertTrue(transfers)
        self.assertEqual([item["eventId"] for item in last["chapter"]["findings"]], [item["id"] for item in transfers])
        self.assertEqual(last["chapter"]["reserveSpent"], len(transfers))
        self.assertEqual(last["chapter"]["personalGifts"], 0)
        self.assertTrue(all("outsider-relief" not in card and "questions" not in card for card in cards))
        self.assertTrue(all(agent["action"] == "wait" for frame in last["replay"]["frames"] for agent in frame["agents"]))

    def test_orchard_early_finish_and_empty_legacy(self):
        world, _ = load_scenario("orchard-commons", 17)
        for resident in world.residents.values():
            resident.remaining_turns = 1
        self.start_simulation(rounds=3, scenario="orchard-commons", world=world)
        initial = self.status()
        self.assertEqual(initial["questionId"], "orchard-independents")
        self.assertEqual(initial["questions"][0]["lens"], "independent_survival")
        with patch("run_ashlands_live.ashlands_policies", return_value=(lambda turn: Decision("wait"), None, None, None)):
            self.assertEqual(self.submit(self.command("wait"))[0], 202)
            ending = self.wait_for("finished", 1)["chapter"]
        self.assertEqual(ending["endReason"], "All residents departed.")
        self.assertEqual(ending["survivors"], [])
        self.assertEqual(ending["findings"], [])
        self.assertEqual([entry["id"] for entry in ending["entries"]], ["none"])
        self.assertEqual(ending["entries"][0]["name"], "No qualifying practice emerged")
        self.assertEqual(self.chapter_command("/legacy", "empty", entryId="none")[0], 200)
        self.assertEqual(self.chapter_command("/new-run", "orchard-restart", seed=17, questionId=initial["questionId"])[0], 200)
        self.assertEqual(self.status()["previousLegacy"]["entry"]["id"], "none")

    def test_independent_question_excludes_resident_who_joined_and_left(self):
        simulation = self.start_simulation(rounds=2, scenario="orchard-commons")

        def resident(turn):
            action = ("join:growers" if turn.round_number == 1 else "leave") if turn.resident_id == "R03" else "wait"
            return Decision(action)

        with patch("run_ashlands_live.ashlands_policies", return_value=(resident, None, None, None)):
            self.assertEqual(self.submit(self.command("pass-one"))[0], 202)
            first = self.wait_for("waiting", 1)
            self.assertEqual([item["subjectId"] for item in first["chapter"]["findings"]], ["R04", "R05"])
            self.assertEqual(self.submit(self.command("pass-two"))[0], 202)
            final = self.wait_for("finished", 2)
        self.assertIn("R03", final["chapter"]["survivors"])
        self.assertIsNone(simulation.world.group_of("R03"))
        self.assertEqual([(item["round"], item["subjectId"]) for item in final["chapter"]["findings"]],
                         [(2, "R04"), (2, "R05")])

    def test_script_lifecycle_publishes_ordered_bilingual_replay(self):
        self.start_simulation()
        code, tag, initial = self.request("GET", "/status")
        self.assertEqual(code, 200)
        self.assertEqual(initial["state"], "waiting")
        self.assertEqual(initial["maxRounds"], 2)
        self.assertEqual(initial["replay"]["schemaVersion"], 1)
        self.assertEqual(initial["replay"]["frames"], [])
        self.assertEqual(self.request("GET", "/status", {"If-None-Match": tag}), (304, tag, None))

        self.assertEqual(self.step(), 202)
        first = self.wait_for("waiting", 1)["replay"]["frames"][0]
        self.assertEqual(first["round"], 1)
        self.assertEqual(len(first["agents"]), 20)
        self.assertTrue(first["factions"] and first["points"] and first["events"])
        self.assertTrue(first["summary"]["headline"])
        self.assertTrue(first["summaryZh"]["headline"])
        for english, chinese in zip(first["summary"]["points"], first["summaryZh"]["points"], strict=True):
            self.assertEqual(english["evidence_ids"], chinese["evidence_ids"])

        self.assertEqual(self.step(), 202)
        finished = self.wait_for("finished", 2)
        self.assertEqual(finished["runId"], initial["runId"])
        self.assertEqual(finished["replay"]["frames"][0], first)
        self.assertEqual(finished["replay"]["frames"][1]["round"], 2)
        self.assertEqual(self.step(), 409)

    def test_status_stays_responsive_and_hides_round_while_worker_waits(self):
        entered, release = Event(), Event()

        def wait_before_summary(world, summarizer):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test did not release the worker.")
            return summarize_latest_round(world, summarizer)

        self.start_simulation(rounds=1)
        with patch("run_ashlands_live.summarize_latest_round", side_effect=wait_before_summary), \
             patch("run_ashlands_live.monotonic", return_value=100.0) as clock:
            self.assertEqual(self.step(), 202)
            try:
                self.assertTrue(entered.wait(2))
                _, tag, pending = self.request("GET", "/status")
                self.assertEqual((pending["telemetry"]["stage"], pending["telemetry"]["total"]), ("summaries", 0))
                clock.return_value += 12
                code, _, still_pending = self.request("GET", "/status", {"If-None-Match": tag})
                self.assertEqual(code, 200)
                self.assertEqual(still_pending["telemetry"]["elapsedSeconds"], 12)
                self.assertEqual(still_pending["replay"], pending["replay"])
                self.assertEqual(self.step(), 409)
            finally:
                release.set()
            self.assertEqual(self.wait_for("finished", 1)["telemetry"]["lastRoundSeconds"], 12)

    def test_worker_error_preserves_last_settled_snapshot(self):
        self.start_simulation()
        self.assertEqual(self.step(), 202)
        previous = self.wait_for("waiting", 1)["replay"]
        with self.assertLogs(level="ERROR"), patch("run_ashlands_live.summarize_latest_round",
                                                    side_effect=RuntimeError("Example worker failure")):
            self.assertEqual(self.step(), 202)
            failed = self.wait_for("error", 1)
        self.assertEqual(failed["error"], "Example worker failure")
        self.assertEqual(failed["replay"], previous)
        self.assertEqual(self.step(), 409)

    def test_window_counts_and_working_data_are_separate_from_publication(self):
        sim = self.start_simulation(scenario="ashlands")
        initial = sim.snapshot()[1]
        seen = []

        def observe():
            snap = sim.snapshot()[1]
            progress = snap["telemetry"]
            seen.append((progress["stage"], progress["completed"], progress["total"]))
            self.assertEqual(snap["lastCommand"], {"commandId": "sample", "status": "pending"})
            for key in ("replay", "revision", "remainingCharges", "chapter"):
                self.assertEqual(snap[key], initial[key])
            self.assertEqual(snap["options"], [])
            self.assertNotIn("R01", json.dumps(progress))

        def choose(turn):
            observe()
            return Decision("hold" if seen[-1][0] == "council" else "wait")

        def summarize(world, summarizer):
            observe()
            return summarize_latest_round(world, summarizer)

        resource_class = type(sim.world.resources)
        allocate = resource_class.allocate

        def allocate_observed(resources, chosen):
            observe()
            return allocate(resources, chosen)

        with patch("run_ashlands_live.ashlands_policies", return_value=(choose, choose, None, None)), \
             patch.object(resource_class, "allocate", allocate_observed), \
             patch("run_ashlands_live.summarize_latest_round", summarize):
            self.submit(self.command("sample", "relief-cache:F-ARK"))
            settled = self.wait_for("waiting", 1)
        self.assertEqual(seen, [("council", i, 3) for i in range(3)] +
                         [("residents", i, 20) for i in range(20)] + [("settlement", 0, 0), ("summaries", 0, 0)])
        self.assertEqual(settled["telemetry"]["stage"], "ready")
        self.assertEqual(settled["telemetry"]["total"], 0)
        self.assertGreater(settled["telemetry"]["lastRoundSeconds"], 0)
        self.assertEqual(settled["telemetry"]["residentMeanSeconds"], -1)

    def test_unavailable_model_retry_and_real_provider_counters_with_fake_transport(self):
        simulation = self.start_simulation(scenario="ashlands", backend="ollama")
        simulation.args.summarize = True
        initial = self.status()
        command = self.command("unavailable", "relief-cache:F-ARK")
        with patch("run_ashlands_live.installed_models", return_value=None), self.assertLogs(level="ERROR"):
            self.submit(command)
            failed = self.wait_for("error", 0)
        self.assertTrue(failed["canRetry"])
        self.assertEqual(failed["replay"], initial["replay"])
        self.assertEqual(self.submit(command)[2], failed["lastCommand"])
        calls = []

        def chat(request, timeout):
            body = json.loads(request.data)
            if "headline" in body["format"]["properties"]:
                return BytesIO(b'{"message":{"content":"invalid optional narration"}}')
            calls.append(body["model"])
            if len(calls) == 1:
                raise TimeoutError("fake timeout")
            legal = body["format"]["properties"]["action_id"]["enum"]
            action = "invalid-test" if len(calls) <= 3 else legal[0]
            reply = json.dumps(dict(action_id=action, message="", reason="Test decision."))
            return BytesIO(json.dumps(dict(message=dict(content=reply), prompt_eval_count=10, eval_count=4)).encode())

        with patch("run_ashlands_live.installed_models", return_value={"resident-test", "council-test"}), \
             patch("decisions.urlopen", side_effect=chat):
            self.submit(self.command("retry", "relief-cache:F-ARK"))
            settled = self.wait_for("waiting", 1)
        metrics = settled["telemetry"]
        self.assertEqual(len(calls), 16)
        self.assertEqual((metrics["calls"], metrics["promptTokens"], metrics["generatedTokens"]), (16, 150, 60))
        self.assertEqual((metrics["schemaRetries"], metrics["transportRetries"], metrics["timeouts"]), (1, 1, 1))
        self.assertEqual((metrics["invalidResponses"], metrics["invalidFallbacks"], metrics["npcDecisions"]), (2, 1, 9))
        self.assertEqual(metrics["summaryFallbacks"], 1)
        self.assertEqual((metrics["model"], metrics["councilModel"], metrics["think"], metrics["councilMode"]),
                         ("resident-test", "council-test", False, "fast"))
        self.assertGreaterEqual(min(metrics["residentMeanSeconds"], metrics["councilMeanSeconds"]), 0)
        self.assertEqual(settled["remainingCharges"], initial["remainingCharges"] - 1)

    def test_targeted_smoke_checks_two_actual_delegations(self):
        def chat(provider, body):
            action = body["format"]["properties"]["action_id"]["enum"][0]
            return {"message": {"content": json.dumps(dict(action_id=action, message="", reason="Test."))}}

        with TemporaryDirectory() as directory, redirect_stdout(StringIO()), \
             patch("smoke_ashlands.check_ashlands_models"), patch("decisions.OllamaPolicy.chat", chat):
            path = Path(directory) / "smoke.json"
            for flags, mode, tokens in (([], "fast", 256), (["--leader-think"], "think", 2048)):
                with self.subTest(mode=mode):
                    self.assertEqual(smoke_main(["--backend", "ollama", "--out", str(path), *flags]), 0)
                    report = json.loads(path.read_text(encoding="utf8"))
                    self.assertEqual([(row["role"], row["model_stats"]["calls"]) for row in report["decisions"]],
                                     [("resident-fast", 1), (f"council-{mode}", 1)])
                    self.assertEqual(report["decisions"][1]["generation_budget"], tokens)

    def test_finishes_when_last_residents_depart(self):
        world = AshlandsWorld(2, 17)
        for resident in world.residents.values():
            resident.remaining_turns = 1
        self.start_simulation(rounds=10, world=world)
        self.assertEqual(self.step(), 202)
        frame = self.wait_for("finished", 1)["replay"]["frames"][0]
        self.assertEqual(frame["active"], 0)
        self.assertEqual(sorted(frame["deaths"]), ["R01", "R02"])
        self.assertEqual(self.step(), 409)

    def test_only_fixed_loopback_operations_are_accepted(self):
        self.start_simulation()
        self.assertEqual(self.request("GET", "/status?path=test")[0], 404)
        self.assertEqual(self.request("GET", "/step")[0], 404)
        self.assertEqual(self.request("GET", "/status", {"Host": "example.test"})[0], 404)
        self.assertEqual(self.request("POST", "/step")[0], 403)
        self.wait_for("waiting", 0)

    def test_round_zero_and_reserve_grant_settle_before_frozen_cards(self):
        simulation = self.start_simulation(scenario="ashlands")
        initial = self.status()
        frame = initial["replay"]["initial"]
        faction = next(item for item in frame["factions"] if item["id"] == "F-IRON")
        self.assertEqual((initial["phase"], initial["revision"], initial["remainingCharges"]), ("player", 0, 2))
        self.assertEqual((frame["round"], frame["active"], frame["food"], frame["energy"]), (0, 20, 80, 80))
        self.assertEqual((faction["members"], faction["leader"], faction["reserve"]), (3, "R04", 3))
        self.assertEqual(frame["events"], [])
        self.assertEqual(frame["points"], [])
        self.assertTrue(all("action" not in item for item in frame["agents"]))
        self.assertEqual(initial["replay"]["frames"], [])

        resident_cards = {}
        council_cards = {}

        def resident(turn):
            resident_cards[turn.resident_id] = json.loads(turn.card)
            return Decision("wait")

        def council(turn):
            card = json.loads(turn.card)
            council_cards[card["organization"]] = card
            return Decision("policy:open" if card["organization"] == "F-IRON" else "hold")

        command = self.command("grant-once", "relief-cache:F-IRON")
        with patch("run_ashlands_live.ashlands_policies", return_value=(resident, council, None, None)):
            self.assertEqual(self.submit(command)[0], 202)
            settled = self.wait_for("waiting", 1)
        self.assertEqual(council_cards["F-IRON"]["group"]["reserve"], 6)
        self.assertEqual(council_cards["F-IRON"]["group"]["reserve_policy"], "members")
        self.assertEqual(council_cards["F-ARK"]["other_organizations"]["F-IRON"]["reserve"], 6)
        self.assertEqual(resident_cards["R04"]["groups"]["F-IRON"]["reserve_policy"], "open")
        self.assertNotIn(command["commandId"], json.dumps([council_cards, resident_cards]))
        receipt = settled["lastCommand"]["receipt"]
        settled_frame = settled["replay"]["frames"][0]
        grant = next(event for event in settled_frame["events"] if event["id"] == receipt["eventId"])
        policy = next(event for event in settled_frame["events"] if event["kind"] == "faction_policy")
        self.assertLess(settled_frame["events"].index(grant), settled_frame["events"].index(policy))
        self.assertEqual((grant["phase"], grant["commandId"], grant["target"]), ("intervention", "grant-once", "F-IRON"))
        self.assertEqual(set(grant["audience"]), set(resident_cards))
        self.assertEqual(grant["effect"], receipt["effect"])
        self.assertEqual((receipt["effect"]["amount"], receipt["cost"], receipt["remainingCharges"]), (3, 1, 1))
        self.assertEqual(receipt, settled_frame["receipt"])
        self.assertEqual(settled["replay"]["initial"], frame)
        self.assertEqual(simulation.world.groups["F-IRON"]["reserve"], 6)
        self.assertEqual(self.submit(command), (200, None, settled["lastCommand"]))

    def test_conflicts_validation_and_pending_retry(self):
        self.start_simulation(scenario="ashlands")
        command = self.command("only-once", "relief-cache:F-ARK")
        for payload, status in (
            (dict(command, runId="wrong-run"), 409),
            (dict(command, expectedRevision=1), 409),
            (dict(command, expectedRevision=True), 400),
            (dict(command, commandId="../path"), 400),
            (dict(command, action="arbitrary"), 400),
            (dict(command, action="pass"), 400),
            (dict(command, optionId="relief-cache:unknown"), 422),
            (dict(command, file="arbitrary.json"), 400),
            (b"[" * (MAX_STEP_BYTES + 1), 413),
            (b'{"runId":"one","runId":"two"}', 400),
        ):
            with self.subTest(payload=payload):
                code, _, response = self.submit(payload)
                self.assertEqual(code, status)
                self.assertTrue(response["error"])
        self.assertEqual(self.submit(command, **{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.submit(command, **{"Transfer-Encoding": "chunked"})[0], 400)
        self.assertEqual(self.submit(b"{}", **{"Content-Length": "10"})[0], 400)
        self.assertEqual(self.submit(command, **{"X-AI-Society-Step": "0"})[0], 403)
        _, initial_tag, _ = self.request("GET", "/status")

        entered, release = Event(), Event()

        def wait_before_summary(world, summarizer):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("Test did not release the worker.")
            return summarize_latest_round(world, summarizer)

        with patch("run_ashlands_live.summarize_latest_round", side_effect=wait_before_summary):
            try:
                accepted = self.submit(command)
                self.assertEqual(accepted, (202, None, {"commandId": "only-once", "status": "pending"}))
                self.assertTrue(entered.wait(2))
                _, pending_tag, pending = self.request("GET", "/status", {"If-None-Match": initial_tag})
                self.assertEqual((pending["phase"], pending["revision"], pending["remainingCharges"]), ("settling", 0, 2))
                self.assertEqual(pending["replay"]["frames"], [])
                self.assertEqual(self.submit(command), accepted)
                self.assertEqual(self.submit(dict(command, optionId="relief-cache:F-IRON"))[0], 409)
                self.assertEqual(self.submit(self.command("another-command"))[0], 409)
                self.assertEqual(self.step(), 409)
                self.assertEqual(self.request("GET", "/status", {"If-None-Match": pending_tag}), (304, pending_tag, None))
            finally:
                release.set()
            settled = self.wait_for("waiting", 1)
        self.assertNotEqual(self.request("GET", "/status")[1], pending_tag)
        self.assertEqual(self.submit(command), (200, None, settled["lastCommand"]))
        self.assertEqual(settled["remainingCharges"], 1)
        self.assertEqual([event["kind"] for event in settled["replay"]["frames"][0]["events"]].count("player_grant"), 1)
        self.assertEqual(self.submit(dict(command, commandId="stale-command"))[0], 409)

    def test_failed_grant_rolls_back_world_randomness_charge_and_frame(self):
        simulation = self.start_simulation(scenario="ashlands")
        command = self.command("failed-grant", "relief-cache:F-ARK")
        previous = simulation.world
        rng = previous.resources.spawn_rng.getstate()
        before = self.status()

        def fail(working, summarizer):
            self.assertIsNot(working, previous)
            self.assertIn("player_grant", working.report()["event_counts"])
            raise RuntimeError("Discard this round.")

        with self.assertLogs(level="ERROR"), patch("run_ashlands_live.summarize_latest_round", side_effect=fail):
            self.assertEqual(self.submit(command)[0], 202)
            failed = self.wait_for("error", 0)
        self.assertEqual(failed["replay"], before["replay"])
        self.assertEqual((failed["revision"], failed["remainingCharges"]), (0, 2))
        self.assertIs(simulation.world, previous)
        self.assertEqual((previous.tick, previous.groups["F-ARK"]["reserve"], previous.events), (1, 3, []))
        self.assertEqual(previous.resources.spawn_rng.getstate(), rng)
        self.assertEqual(failed["lastCommand"], {"commandId": "failed-grant", "status": "failed", "error": "Discard this round."})
        self.assertEqual(self.submit(command), (200, None, failed["lastCommand"]))
        self.assertEqual(self.submit(self.command("fresh-grant", "relief-cache:F-ARK"))[0], 202)
        settled = self.wait_for("waiting", 1)
        self.assertEqual((settled["revision"], settled["remainingCharges"]), (1, 1))
        self.assertEqual(settled["lastCommand"]["receipt"]["commandId"], "fresh-grant")
        self.assertEqual(len(settled["replay"]["frames"][0]["agents"]), 20)

    def test_ashlands_charges_can_be_spent_across_two_advances(self):
        self.start_simulation(rounds=3, scenario="ashlands")
        option_id = "relief-cache:F-MUTUAL"
        first = self.command("first-grant", option_id)
        self.assertEqual(self.submit(first)[0], 202)
        opening = self.wait_for("waiting", 1)
        second = self.command("second-grant", option_id)
        self.assertEqual(self.submit(second)[0], 202)
        next_round = self.wait_for("waiting", 2)
        self.assertEqual((opening["remainingCharges"], next_round["remainingCharges"]), (1, 0))
        self.assertEqual(next_round["options"], [])
        self.assertEqual(next_round["replay"]["frames"][0], opening["replay"]["frames"][0])
        self.assertNotEqual(opening["lastCommand"]["receipt"]["eventId"], next_round["lastCommand"]["receipt"]["eventId"])
        self.assertEqual(self.submit(self.command("third-grant", option_id))[0], 422)
        self.assertEqual(self.submit(self.command("pass-after-grants"))[0], 202)
        self.wait_for("finished", 3)

    def test_public_grant_reserves_capacity_and_rejects_full_destination(self):
        seed = next(seed for seed in range(100) if Random(seed + 100).randint(1, 2) == 2)
        simulation = self.start_simulation(scenario="ashlands", seed=seed)
        command = self.command("public-offering", "relief-cache:public-relief")
        with patch("run_ashlands_live.ashlands_policies",
                   return_value=(lambda turn: Decision("wait"), None, None, None)):
            self.assertEqual(self.submit(command)[0], 202)
            settled = self.wait_for("waiting", 1)
        point_id = settled["lastCommand"]["receipt"]["effect"]["pointId"]
        self.assertEqual(len(simulation.world.resources.points), 2)
        self.assertEqual(simulation.world.resources.points[point_id]["quantity"], 3)
        self.assertEqual(settled["replay"]["initial"]["points"], [])
        self.assertNotIn(command["optionId"], [option["id"] for option in settled["options"]])
        self.assertEqual(self.submit(self.command("full-capacity", command["optionId"]))[0], 422)

    def test_orchard_destinations_and_configured_cost_use_same_handler(self):
        for target, access in (("growers", "group"), ("shared-seed-table", "public")):
            with self.subTest(target=target):
                simulation = self.start_simulation(scenario="orchard-commons")
                start = self.status()
                self.assertEqual(start["replay"]["scenario"], "Orchard Commons")
                self.assertEqual(start["replay"]["initial"]["active"], 5)
                self.assertEqual(len(start["options"]), 2)
                option = next(option for option in start["options"] if option["effect"]["targetId"] == target)
                self.assertEqual((option["label"], option["cost"], option["effect"]["resourceType"]), ("Planting Gift", 2, "seed"))
                cards = {}

                def resident(turn):
                    cards[turn.resident_id] = card = json.loads(turn.card)
                    points = card["public_resource_points"] or card.get("group_resource_points", {})
                    return Decision(f"collect:{next(iter(points))}" if points and turn.resident_id == "R01" else "wait")

                def council(turn):
                    self.fail("Orchard Commons has no council decision window.")

                command = self.command("orchard-grant", option["id"])
                with patch("run_ashlands_live.ashlands_policies", return_value=(resident, council, None, None)):
                    self.assertEqual(self.submit(command)[0], 202)
                    settled = self.wait_for("waiting", 1)
                    receipt = settled["lastCommand"]["receipt"]
                    self.assertEqual(receipt["remainingCharges"], 0)
                    self.assertEqual(settled["options"], [])
                    self.assertEqual(self.submit(command), (200, None, settled["lastCommand"]))
                    self.assertEqual(self.submit(self.command("cannot-afford", option["id"]))[0], 422)
                frame = settled["replay"]["frames"][0]
                grant = next(event for event in frame["events"] if event["id"] == receipt["eventId"])
                point = receipt["effect"]["pointId"]
                self.assertEqual((receipt["effect"]["access"], receipt["effect"]["amount"]), (access, 2))
                self.assertEqual(frame["points"][0]["status"], "collected")
                self.assertEqual(simulation.world.resources.production_bonus, {"R01": 2})
                self.assertEqual(simulation.world.groups["growers"]["reserve"], 1)
                self.assertEqual(settled["replay"]["initial"], start["replay"]["initial"])
                group_only = access == "group"
                self.assertEqual(set(grant["audience"]), {"R01", "R02"} if group_only else set(cards))
                self.assertEqual(point in cards["R03"]["public_resource_points"], not group_only)
                self.assertEqual(point in cards["R01"].get("group_resource_points", {}), group_only)
                if group_only:
                    self.assertNotIn(point, json.dumps(cards["R03"]))
                self.assertNotIn("orchard-grant", json.dumps(cards))

    def test_authored_grants_validate_kind_target_resource_and_cost(self):
        world, content = load_scenario("orchard-commons", 17)
        for changes in ({"cost": False}, {"cost": 3}, {"amount": 0},
                        {"targets": [{"id": "growers", "kind": "unsupported", "access": "group"}]},
                        {"targets": [{"id": "growers", "kind": "faction_food_reserve", "access": "reserve"}]},
                        {"targets": [{"id": "missing", "kind": "resource_opportunity", "access": "group"}]}):
            with self.subTest(changes=changes), TemporaryDirectory() as directory:
                path = Path(directory) / "interventions.json"
                path.write_text(json.dumps({"charges": content.charges, "powers": [{**content.powers[0], **changes}]}),
                                encoding="utf-8")
                with self.assertRaises(ValueError):
                    Interventions.load(path, world)

    def test_six_passes_match_batch_cards_choices_outcomes_and_replay(self):
        simulation = self.start_simulation(rounds=6, scenario="ashlands")
        policy, council = scripted_ashlands_policies(simulation.world, True)
        residents = AgentHarness(policy)
        with patch("run_ashlands_live.AgentHarness", return_value=residents), patch(
            "run_ashlands_live.ashlands_policies", return_value=(policy, council, None, None)
        ):
            for number in range(1, 7):
                command = self.command(f"pass-{number}")
                self.assertEqual(self.submit(command)[0], 202)
                completed = self.wait_for("finished" if number == 6 else "waiting", number)
                receipt = completed["lastCommand"]["receipt"]
                self.assertEqual((receipt["action"], receipt["cost"], receipt["remainingCharges"]), ("pass", 0, 2))
                self.assertNotIn("eventId", receipt)
        with TemporaryDirectory() as directory, redirect_stdout(StringIO()):
            report_path = Path(directory) / "batch.json"
            self.assertEqual(batch_main(["--backend", "script", "--seed", "17", "--rounds", "6", "--factions",
                                         "--resources", "--no-view", "--no-codex", "--out", str(report_path)]), 0)
            batch = json.loads(report_path.read_text(encoding="utf-8"))

        def without_clock(traces):
            return [{key: value for key, value in record.items() if key != "seconds"} for record in traces]

        live_report = json.loads(json.dumps(simulation.world.report()))
        self.assertEqual({key: batch[key] for key in live_report}, live_report)
        self.assertEqual(without_clock(batch["decisions"]), without_clock(json.loads(json.dumps(residents.export()))))
        self.assertEqual(without_clock(batch["leadership_decisions"]), without_clock(json.loads(json.dumps(council.export()))))
        self.assertEqual({card["round"] for card in council.export()}, {1, 4})
        self.assertIn("faction_research", batch["event_counts"])
        live_frames = [{key: value for key, value in frame.items() if key != "receipt"} for frame in completed["replay"]["frames"]]
        self.assertEqual(live_frames, export_replay(batch)["frames"])

    def test_hearing_reuses_policy_window_and_distinguishes_transfers(self):
        for action in ("hold", "policy:open"):
            with self.subTest(action=action):
                world = load_world("ashlands", 17)
                for group in world.groups.values():
                    group["reserve_policy"] = "members"
                world.stock["R11"]["food"] = 1
                sim = self.start_simulation(4, world, scenario="ashlands")
                reviews = []
                cards = {}

                def council(turn):
                    reviews.append((turn.round_number, turn.resident_id, [a.id for a in turn.actions]))
                    return Decision(action if turn.round_number == 2 else "hold")

                def resident(turn):
                    cards[turn.round_number, turn.resident_id] = json.loads(turn.card)
                    return Decision("wait")

                option_id = "reserve-hearing:F-MUTUAL"
                with patch("run_ashlands_live.ashlands_policies", return_value=(resident, council, None, None)):
                    self.assertEqual(self.submit(self.command("too-early", option_id))[0], 422)
                    self.submit(self.command("pass"))
                    opening = self.wait_for("waiting", 1)
                    option = next(o for o in opening["options"] if o["id"] == option_id)
                    self.assertEqual(option["effect"]["ordinaryRound"], 4)
                    command = self.command("early-review", option_id)
                    self.assertEqual(self.submit(command)[0], 202)
                    result = self.wait_for("waiting", 2)
                    frame = result["replay"]["frames"][-1]
                    receipt = frame["receipt"]
                    self.assertEqual((receipt["cost"], receipt["remainingCharges"]), (1, 1))
                    self.assertEqual(self.submit(command)[2]["receipt"], receipt)
                    self.assertEqual(self.submit({**command, "commandId": "old"})[0], 409)
                    self.assertEqual(result["replay"]["frames"][0], opening["replay"]["frames"][0])
                    decision, = [e for e in frame["events"] if e["kind"] == "hearing_decision"]
                    self.assertEqual((decision["sourceEventId"], decision["actionId"]), (receipt["eventId"], action))
                    policy = "open" if action == "policy:open" else "members"
                    self.assertEqual(cards[2, "R11"]["groups"]["F-MUTUAL"]["reserve_policy"], policy)
                    payments = [e for e in frame["events"] if e["kind"] == "faction_public_aid"]
                    self.assertEqual([e["target"] for e in payments], ["R11"] if policy == "open" else [])
                    self.assertEqual(sim.world.groups["F-MUTUAL"]["reserve"], 3 - len(payments))
                    for payment in payments:
                        self.assertLess(frame["events"].index(decision), frame["events"].index(payment))
                    self.submit(self.command("pass-three"))
                    regular = self.wait_for("waiting", 3)
                    self.assertFalse(any(o["powerId"] == "reserve-hearing" for o in regular["options"]))
                    self.submit(self.command("pass-four"))
                    self.wait_for("finished", 4)
                self.assertEqual([r for r, _, _ in reviews], [1, 1, 1, 2, 4, 4, 4])
                self.assertEqual(reviews[3][2], ["hold", "policy:open"])

    def test_account_delivery_uses_only_settled_gift_and_named_resident_card(self):
        for scenario, cost in (("ashlands", 1), ("orchard-commons", 2)):
            with self.subTest(scenario=scenario):
                world = load_world(scenario, 17)
                world.stock["R02"]["food"] = 1
                sim = self.start_simulation(3, world, scenario=scenario)
                cards = {}

                def resident(turn):
                    cards[turn.round_number, turn.resident_id] = json.loads(turn.card)
                    return Decision("share:R02" if (turn.round_number, turn.resident_id) == (1, "R01") else "wait")

                with patch("run_ashlands_live.ashlands_policies", return_value=(resident, None, None, None)):
                    self.assertFalse(any(o["powerId"] == "verified-account" for o in self.status()["options"]))
                    self.submit(self.command("observe"))
                    first = self.wait_for("waiting", 1)
                    gift, = [e for e in first["replay"]["frames"][0]["events"] if e["kind"] == "aid"]
                    accounts = [o for o in first["options"] if o["powerId"] == "verified-account"]
                    self.assertEqual({o["effect"]["targetId"] for o in accounts}, set(world.active()) - {"R01", "R02"})
                    if scenario == "orchard-commons":
                        self.assertFalse(any(o["powerId"] == "reserve-hearing" for o in first["options"]))
                    command = self.command("publish", next(o["id"] for o in accounts if o["effect"]["targetId"] == "R03"))
                    self.assertEqual(self.submit(command)[0], 202)
                    second = self.wait_for("waiting", 2)
                    receipt = second["lastCommand"]["receipt"]
                    self.assertEqual((receipt["effect"]["sourceEventId"], receipt["cost"]), (gift["id"], cost))
                    frame = second["replay"]["frames"][1]
                    delivery, = [e for e in frame["events"] if e["kind"] == "verified_account"]
                    self.assertEqual((delivery["id"], delivery["audience"]), (receipt["eventId"], ["R03"]))
                    self.assertEqual(second["replay"]["frames"][0], first["replay"]["frames"][0])
                    self.assertNotIn("verified_accounts", cards[1, "R03"])
                    account, = cards[2, "R03"]["verified_accounts"]
                    self.assertEqual((account["source_event_id"], account["delivery_event_id"]), (gift["id"], delivery["id"]))
                    for key in world.active():
                        if key != "R03":
                            self.assertNotIn("verified_accounts", cards[2, key])
                            self.assertNotIn(delivery["text"], cards[2, key]["recent_observed_events"])
                    self.assertEqual(self.submit(command)[2]["receipt"], receipt)
                    self.assertEqual(self.submit(self.command("again", command["optionId"]))[0], 422)
                    self.assertFalse(any(u["cause"] == delivery["id"] for u in
                                         sim.world.relationship_updates + sim.world.reputation_updates))
                    self.assertFalse(any("verifiedAccounts" in a for a in first["replay"]["frames"][0]["agents"]))
                    learned = [a for a in frame["agents"] if "verifiedAccounts" in a]
                    self.assertEqual([a["id"] for a in learned], ["R03"])
                    self.assertEqual(learned[0]["verifiedAccounts"], [
                        {"round": 1, "eventId": gift["id"], "text": account["fact"]}])
                    self.submit(self.command("finish"))
                    self.wait_for("finished", 3)
                    self.assertEqual(cards[3, "R03"]["verified_accounts"], [account])

    def test_invalid_hearing_decision_rolls_back_charge_and_review(self):
        self.start_simulation(3, scenario="ashlands")

        def council(turn):
            return Decision("hold" if turn.round_number == 1 else "invest")

        with patch("run_ashlands_live.ashlands_policies", return_value=(lambda turn: Decision("wait"), council, None, None)):
            self.submit(self.command("pass"))
            before = self.wait_for("waiting", 1)
            command = self.command("bad-review", "reserve-hearing:F-IRON")
            with self.assertLogs(level="ERROR"):
                self.assertEqual(self.submit(command)[0], 202)
                failed = self.wait_for("error", 1)
            self.assertEqual((failed["replay"], failed["remainingCharges"]), (before["replay"], 2))
            self.assertEqual(self.submit(command)[2], failed["lastCommand"])

    def test_failed_publication_discards_delivery_memory_and_receipt(self):
        sim = self.start_simulation(3, scenario="ashlands")
        for number in (1, 2):
            self.submit(self.command(f"pass-{number}"))
            before = self.wait_for("waiting", number)
        option = next(o for o in before["options"] if o["powerId"] == "verified-account")
        command = self.command("delivery-failure", option["id"])
        target, source = (option["effect"][key] for key in ("targetId", "sourceEventId"))

        def fail(working, summarizer):
            self.assertIn(source, working.verified_accounts[target])
            raise RuntimeError("Discard publication.")

        with self.assertLogs(level="ERROR"), patch("run_ashlands_live.summarize_latest_round", side_effect=fail):
            self.assertEqual(self.submit(command)[0], 202)
            failed = self.wait_for("error", 2)
        self.assertNotIn(target, sim.world.verified_accounts)
        self.assertEqual((failed["replay"], failed["remainingCharges"]), (before["replay"], 2))
        self.assertNotIn("receipt", failed["lastCommand"])
        self.assertEqual(self.submit(command)[2], failed["lastCommand"])

    def test_loopback_socket_accepts_step(self):
        self.start_simulation(rounds=1, scenario="ashlands")
        try:
            server = LiveServer(self.server.simulation, port=0)
        except PermissionError as error:
            self.skipTest(f"Loopback bind is denied: {error}")
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        with closing(HTTPConnection(HOST, server.server_port, timeout=2)) as connection:
            try:
                connection.connect()
            except PermissionError as error:
                self.skipTest(f"Loopback connection is denied: {error}")
            connection.request("GET", "/status")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            snapshot = json.loads(response.read())
            self.assertEqual(snapshot["state"], "waiting")
            command = {"runId": snapshot["runId"], "expectedRevision": snapshot["revision"], "commandId": "socket-grant",
                       "action": "grant", "optionId": snapshot["options"][0]["id"]}
            connection.request("POST", "/step", body=json.dumps(command),
                               headers={"X-AI-Society-Step": "1", "Content-Type": "application/json"})
            response = connection.getresponse()
            self.assertEqual(response.status, 202)
            self.assertEqual(json.loads(response.read())["commandId"], "socket-grant")
        self.assertEqual(self.wait_for("finished", 1)["lastCommand"]["receipt"]["remainingCharges"], 1)


if __name__ == "__main__":
    unittest.main()
