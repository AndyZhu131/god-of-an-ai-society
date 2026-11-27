import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from agents import AgentHarness
from export_unity_replay import export_replay
from run_ashlands import ashlands_policies, main as batch_main
from run_ashlands_live import LiveSimulation, load_scenario, load_world
from scenarios.ashlands.cfc_policy import CfCPolicy, candidates_for, decision_round
from scenarios.ashlands.resource_points import LEGACY_RESOURCE_POINTS, RESOURCE_POINTS
from smoke_ashlands import main as smoke_main
from society.cfc import ASSETS, WEIGHTS_SHA256, load_model
from society.characters import Memory
from society.chronicle_translation import event_zh
from society.decision_features import ActionCandidate, DecisionContext


def policies(world):
    policy, council, _, _ = ashlands_policies(world, SimpleNamespace(backend="cfc", factions=True))
    return AgentHarness(policy), council


def advance(world, residents, council):
    with decision_round(world, residents):
        world.advance(residents, council)


def digest(data):
    return sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


class AshlandsCfCTests(unittest.TestCase):
    def test_weight_bytes_cpu_sharing_and_startup_errors(self):
        weights = (ASSETS / "cfc-v1.pt").read_bytes()
        self.assertEqual(sha256(weights).hexdigest(), WEIGHTS_SHA256)
        first, second = CfCPolicy(), CfCPolicy()
        self.assertIs(first.memory.model, second.memory.model)
        self.assertTrue(all(parameter.device.type == "cpu" and not parameter.requires_grad
                            for parameter in first.memory.model.parameters()))
        with TemporaryDirectory() as directory:
            target = Path(directory)
            (target / "cfc-v1.json").write_bytes((ASSETS / "cfc-v1.json").read_bytes())
            try:
                with patch("society.cfc.ASSETS", target):
                    load_model.cache_clear()
                    with self.assertRaisesRegex(RuntimeError, "Could not start cfc-v1"):
                        load_model()
                    (target / "cfc-v1.pt").write_bytes(weights[:-1])
                    with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                        load_model()
            finally:
                load_model.cache_clear()

    def test_rank_validates_candidates_and_uses_opaque_ids(self):
        policy = CfCPolicy()
        context = DecisionContext(1, 1.0, (0.0,) * 10)
        policy.memory.observe("agent", context)
        first = ActionCandidate.from_effects("opaque-z", future=0.7)
        second = replace(first, action_id="opaque-a")
        winner, factors = policy.memory.rank("agent", context, [first, second])
        self.assertEqual(winner, "opaque-a")
        self.assertEqual(factors["scores"][first.action_id], factors["scores"][second.action_id])
        for candidates in ([], [first, first]):
            with self.assertRaisesRegex(ValueError, "nonempty menu with unique"):
                policy.memory.rank("agent", context, candidates)
        with self.assertRaisesRegex(ValueError, "current decision boundary"):
            policy.memory.rank("agent", replace(context, features=(0.1,) * 10), [first])
        for effect in (float("nan"), float("inf"), "one", True):
            with self.assertRaises(ValueError):
                ActionCandidate.from_effects("arbitrary", food=effect)
        world = load_world("ashlands", 61)
        turn = world.observation("R11")
        for malformed in (replace(turn, actions=turn.actions[:-1]), replace(turn, resident_id="R12"),
                          replace(turn, round_number=2)):
            with self.assertRaises(ValueError):
                tuple(candidates_for(malformed))

    def test_only_observed_prior_events_enter_each_residents_frozen_context(self):
        world = load_world("ashlands", 61)
        world.emit("joint_production", "R01", "", "Private cooperation.", audience=("R11",))
        private_event = world.emit("betrayal", "R01", "R12", "Private betrayal.")
        world.residents["R12"].memories.append(Memory(private_event, "Reported betrayal.", world.tick,
                                                      source="claim", speaker_id="R01"))
        world.tick += 1
        world.emit("betrayal", "R01", "R11", "Current-round event.", audience=("R11",))
        boundary = world.decision_observations()
        policy = CfCPolicy(world.npc_ids)
        with policy.round_scope(world.tick, boundary):
            old_food = policy.contexts["R11"].features[-2]
            world.stock["R11"]["food"] = 0
            self.assertEqual(policy.contexts["R11"].features[6], 1)
            self.assertEqual(policy.contexts["R12"].features[6], 0)
            self.assertEqual(policy.contexts["R11"].features[-2], old_food)
            self.assertIsNot(policy.memory.states["R11"].hidden, policy.memory.states["R12"].hidden)
            self.assertEqual(policy.memory.updates, len(world.active()))
            with self.assertRaisesRegex(ValueError, "strictly increase"):
                policy.memory.observe("R11", policy.contexts["R11"])

    def test_exact_seed_61_world_and_all_decisions_match_the_measured_journal(self):
        world = load_world("ashlands", 61, resources=LEGACY_RESOURCE_POINTS)
        resident, council = policies(world)
        decisions = []
        for number in range(1, 41):
            for harness in resident, council:
                harness.traces.clear()
            advance(world, resident, council)
            decisions.extend((number, role, trace.turn.resident_id, trace.decision.action_id, asdict(trace.outcome))
                             for role, harness in (("council", council), ("resident", resident))
                             for trace in harness.traces)
        # Digests from the settled seed-61 measurement, without timing fields.
        self.assertEqual(digest(world.report()), "e77e0a9f2e848b995d3bcc5be2a70c009031a10eefc8078c01b5db0e2790ad67")
        self.assertEqual(digest(decisions), "cfb43e19241173790cdc18f2012c6c4419ffcf01679faebe3d13b6970dc0b54c")
        self.assertEqual(world.active(), ["R23", "R24"])
        self.assertEqual((resident.policy.memory.updates, resident.policy.model_decisions,
                          resident.policy.council_decisions), (613, 179, 29))

    def test_resume_against_replayed_world_and_deterministic_reset(self):
        world = load_world("ashlands", 61)
        replayed = load_world("ashlands", 61)
        resident, council = policies(world)
        reset, _ = policies(replayed)
        self.assertEqual(reset.policy.memory.export(), resident.policy.memory.export())
        with TemporaryDirectory() as directory:
            path = Path(directory) / "memory.json"
            for number in range(1, 8):
                advance(world, resident, council)
                answers = [{trace.turn.resident_id: trace.decision for trace in harness.traces
                            if trace.turn.round_number == number} for harness in (resident, council)]
                replayed.advance(lambda turn: answers[0].pop(turn.resident_id),
                                 lambda turn: answers[1].pop(turn.resident_id))
                self.assertEqual(answers, [{}, {}])
                if number == 2:
                    self.assertIn("R21", world.active())
                    self.assertNotIn("R21", resident.policy.memory.states)
                    resident.policy.save_state(world, path)
                    reset.policy.load_state(replayed, path)
                    self.assertEqual(reset.policy.memory.export(), resident.policy.memory.export())
            resident.policy.save_state(world, path)
            state = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(state["residents"]["R01"]["round"], 7)
            self.assertNotIn("R01", world.active())
            restored, restored_council = policies(replayed)
            with self.assertRaisesRegex(ValueError, "does not belong"):
                restored.policy.load_state(load_world("ashlands", 61), path)
            for field, value in (("state_version", True), ("model", {}), ("updates", -1), ("residents", {})):
                path.write_text(json.dumps({**state, field: value}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    restored.policy.load_state(replayed, path)
            damaged = deepcopy(state)
            damaged["residents"]["R01"]["hidden"][0] = float("inf")
            path.write_text(json.dumps(damaged), encoding="utf-8")
            with self.assertRaises(ValueError):
                restored.policy.load_state(replayed, path)
            self.assertEqual(restored.policy.memory.states, {})
            path.write_text(json.dumps(state), encoding="utf-8")
            restored.policy.load_state(replayed, path)
        advance(world, resident, council)
        advance(replayed, restored, restored_council)
        self.assertEqual(replayed.report(), world.report())
        self.assertEqual(restored.policy.memory.export(), resident.policy.memory.export())
        for actual, expected in ((restored, resident), (restored_council, council)):
            self.assertEqual([(t.decision, t.details, t.outcome) for t in actual.traces],
                             [(t.decision, t.details, t.outcome) for t in expected.traces if t.turn.round_number == 8])

    def test_pressure_newcomers_get_fresh_memory_on_the_next_boundary(self):
        config = RESOURCE_POINTS.with_name("resource_points_pressure.json")
        world, replay = (load_world("ashlands", 61, resources=config) for _ in range(2))
        resident, council = policies(world)
        self.assertEqual(world.npc_ids, set())
        self.assertEqual(len(world.groups), 3)
        self.assertIn("attributes", json.loads(world.observation("R01").card)["you"])
        for number in range(1, 10):
            previous_arrivals = [row["target"] for row in world.events
                                 if row["kind"] == "new_resident" and row["round"] == number - 1]
            with decision_round(world, resident):
                if previous_arrivals:
                    fresh = CfCPolicy()
                    for key in previous_arrivals:
                        context = resident.policy.contexts[key]
                        fresh.memory.observe(key, context)
                        current = resident.policy.memory.export()["residents"][key]
                        self.assertEqual(current, fresh.memory.export()["residents"][key])
                world.advance(resident, council)
            arrived = {row["target"] for row in world.events
                       if row["kind"] == "new_resident" and row["round"] == number}
            self.assertTrue(arrived.isdisjoint(resident.policy.memory.states))
            choices = [{trace.turn.resident_id: trace.decision for trace in harness.traces
                        if trace.turn.round_number == number} for harness in (resident, council)]
            replay.advance(lambda turn: choices[0].pop(turn.resident_id), lambda turn: choices[1].pop(turn.resident_id))
            self.assertEqual(choices, [{}, {}])
        self.assertEqual(world.report(), replay.report())
        arrivals = [row for row in world.events if row["kind"] == "new_resident"]
        self.assertEqual({row["details"]["source"] for row in arrivals}, {"random", "scheduled"})
        self.assertGreater(len({world.residents[row["target"]].template.traits for row in arrivals}), 1)
        for row in arrivals:
            template = world.residents[row["target"]].template
            self.assertLessEqual(world.rules["lifespan"][0], template.remaining_turns)
            self.assertLessEqual(template.remaining_turns, world.rules["lifespan"][1])
            self.assertTrue(all(world.rules["attribute_range"][0] <= value <= world.rules["attribute_range"][1]
                                for value in asdict(template.attributes).values()))
        self.assertEqual(resident.policy.npc_decisions, 0)
        self.assertGreater(resident.policy.council_decisions, 0)
        frames = export_replay(dict(world.report(), decisions=resident.export()))["frames"]
        for row in arrivals:
            frame = frames[row["round"] - 1]
            self.assertIn(row["target"], frame["arrivals"])
            self.assertNotIn(row["target"], {agent["id"] for agent in frame["agents"]})
            if row["details"]["source"] == "scheduled":
                self.assertEqual(event_zh(row), f"聚落接纳了独立居民 {row['target']}，新居民从下一轮开始行动。")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            resident.policy.save_state(world, path)
            restored, _ = policies(replay)
            self.assertEqual(restored.policy.memory.states, {})
            restored.policy.load_state(replay, path)
            self.assertEqual(restored.policy.memory.export(), resident.policy.memory.export())

    def test_default_batch_and_smoke_use_cfc_with_zero_ollama_calls(self):
        with TemporaryDirectory() as directory, redirect_stdout(io.StringIO()), (
                patch("run_ashlands.OllamaPolicy", side_effect=AssertionError("Ollama must remain idle"))):
            report = Path(directory) / "report.json"
            memory = Path(directory) / "memory.json"
            self.assertEqual(batch_main(["--factions", "--resources", "--seed", "61", "--rounds", "2",
                                         "--out", str(report), "--cfc-state-out", str(memory)]), 0)
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(data["backend"], "cfc")
            self.assertEqual(data["cfc"]["llm_decision_calls"], 0)
            self.assertEqual(data["npc_decisions"], 18)
            self.assertTrue(all(row["legal"] for row in data["decisions"] + data["leadership_decisions"]))
            self.assertEqual(data["cfc"]["resident_decisions"], 6)
            self.assertEqual(data["cfc"]["council_decisions"], 3)
            self.assertEqual(json.loads(memory.read_text(encoding="utf-8"))["boundary"]["next_round"], 3)
            self.assertEqual(smoke_main(["--out", str(report)]), 0)
            smoke = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual([row["backend"] for row in smoke["decisions"]], ["cfc", "cfc"])

    def test_batch_uses_selected_population_config_and_initial_roster_size(self):
        config = RESOURCE_POINTS.with_name("resource_points_pressure.json")
        with TemporaryDirectory() as directory, redirect_stdout(io.StringIO()), (
                patch("run_ashlands.OllamaPolicy", side_effect=AssertionError("Ollama must remain idle"))):
            path = Path(directory) / "report.json"
            self.assertEqual(batch_main(["--factions", "--resource-config", str(config), "--agents", "19",
                                         "--seed", "61", "--rounds", "3", "--out", str(path)]), 0)
            report = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(report["initial_population"], 19)
            self.assertEqual(report["rounds"][0]["active"], 19)
            self.assertEqual(report["npc_decisions"], 0)
            self.assertEqual(report["completion_reason"], "requested_rounds")
            self.assertEqual(report["resource_points"]["rules"]["maximum_population"], 50)
            self.assertEqual(sum(row.get("details", {}).get("source") == "scheduled" for row in report["events"]), 5)

    def test_live_retry_and_new_chapter_keep_model_state_at_the_settled_boundary(self):
        world, interventions = load_scenario("ashlands", 61)
        config = SimpleNamespace(backend="cfc", factions=True, seed=61, rounds=1, summarize=False)
        simulation = LiveSimulation(world, config, interventions, new_world=lambda seed: load_world("ashlands", seed))
        self.addCleanup(simulation.worker.join, 3)
        self.addCleanup(simulation.close)
        completed = Event()
        original = simulation.record_command

        def record_command(*args, **kwargs):
            original(*args, **kwargs)
            completed.set()

        def step(command):
            completed.clear()
            self.assertEqual(simulation.step(dict(commandId=command, action="pass", optionId="",
                                                  runId=simulation.run_id, expectedRevision=0))[0], 202)
            self.assertTrue(completed.wait(3))
            return simulation.snapshot()[1]

        with patch.object(simulation, "record_command", record_command), (
                patch("run_ashlands_live.installed_models", side_effect=AssertionError("Ollama must remain idle"))):
            with patch("run_ashlands_live.summarize_latest_round", side_effect=RuntimeError("Summary test failure")), (
                    self.assertLogs(level="ERROR")):
                failed = step("first")
            self.assertEqual((failed["revision"], failed["telemetry"]["recurrentUpdates"]), (0, 0))
            settled = step("retry")
            telemetry = settled["telemetry"]
            self.assertEqual((telemetry["backend"], telemetry["device"], telemetry["calls"]), ("cfc", "cpu", 0))
            self.assertEqual((telemetry["cfcDecisions"], telemetry["recurrentUpdates"]), (3, 20))
            self.assertNotIn("decision_factors", json.dumps(settled))
            self.assertNotIn('"hidden"', json.dumps(settled))
            report = simulation.world.report()
            simulation.restart(dict(seed=61, questionId=settled["questionId"], runId=settled["runId"],
                                    commandId="restart", expectedRevision=1))
            initial = simulation.snapshot()[1]
            self.assertEqual(initial["telemetry"]["recurrentUpdates"], 0)
            restarted = step("again")
            self.assertEqual(restarted["state"], "finished")
            self.assertEqual(simulation.world.report(), report)

    def test_explicit_legacy_backends_work_without_site_packages(self):
        source = """
import sys
from types import SimpleNamespace
from unittest.mock import patch
from agents import AgentHarness, Decision
from run_ashlands import ashlands_policies
from run_ashlands_live import load_world
world = load_world('ashlands', 61)
for backend in ('script', 'ollama'):
    args = SimpleNamespace(backend=backend, factions=True, model='installed-gemma', mode='hybrid',
                           leader_model=None, think=False, seed=61, leader_timeout=600, leader_tokens=256)
    resident, council, model, leader = ashlands_policies(world, args)
    with patch('decisions.OllamaPolicy.__call__', new=lambda self, turn: Decision(turn.actions[0].id)):
        world.advance(resident, council)
assert 'society.cfc' not in sys.modules and 'torch' not in sys.modules and 'ncps' not in sys.modules
"""
        result = subprocess.run([sys.executable, "-S", "-X", "utf8", "-c", source],
                                cwd=Path(__file__).resolve().parent, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
