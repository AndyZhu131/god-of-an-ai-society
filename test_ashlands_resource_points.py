import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agents import AgentHarness, Decision
from run_ashlands import main
from scenarios.ashlands.engine import AshlandsWorld, ScorePolicy
from scenarios.ashlands.factions import FACTIONS
from scenarios.ashlands.resource_points import RESOURCE_POINTS


class ResourcePointTests(unittest.TestCase):
    def world(self):
        return AshlandsWorld(20, factions=FACTIONS, resources=RESOURCE_POINTS)

    def point(self, world, kind):
        definition = world.resources.rules["types"][kind]
        world.resources.points["P001"] = {"type": kind, "label": definition["label"],
                                          "quantity": definition["quantity"], "expires_after": world.tick + 1}

    def advance(self, world, choices):
        harness = AgentHarness(lambda turn: Decision(choices.get(turn.resident_id, "wait")))
        with patch.object(world.resources, "begin_round"):
            world.advance(harness)
        return harness

    def test_public_spawn_is_bounded_and_seed_reproducible(self):
        first, second = self.world(), self.world()
        for tick in range(1, 15):
            for world in (first, second):
                world.tick = tick
                world.resources.begin_round(world)
                self.assertLessEqual(len(world.resources.points), 2)
                self.assertTrue(all(point["expires_after"] >= tick for point in world.resources.points.values()))
            self.assertEqual(first.resources.points, second.resources.points)
        self.assertEqual(first.resources.history, second.resources.history)

    def test_contested_point_has_exactly_one_winner(self):
        world = self.world()
        self.point(world, "food")
        harness = self.advance(world, {"R10": "collect:P001", "R11": "collect:P001"})
        traces = [trace for trace in harness.traces if trace.decision.action_id == "collect:P001"]
        self.assertEqual(sorted(trace.outcome.status for trace in traces), ["applied", "contested"])
        self.assertEqual(sorted(world.stock[key]["food"] for key in ("R10", "R11")), [3, 6])
        self.assertNotIn("P001", world.resources.points)
        self.assertEqual(world.report()["event_counts"]["resource_collected"], 1)

    def test_seed_carries_forward_to_production(self):
        world = self.world()
        self.point(world, "seed")
        before = world.production_yield("R10")
        self.advance(world, {"R10": "collect:P001"})
        self.assertEqual(world.resources.production_bonus["R10"], 1)
        card = json.loads(world.observation("R10").card)
        self.assertEqual(next(action for action in card["actions"] if action["id"] == "produce")
                         ["effects"]["food_delta"], before + 1)
        self.advance(world, {"R10": "produce"})
        self.assertEqual(world.stock["R10"]["food"], 3 + before)

    def test_utility_supplies_cancel_one_shortage_penalty(self):
        world = self.world()
        self.point(world, "equipment")
        world.stock["R10"] = {"food": 0, "energy": 0}
        self.advance(world, {"R10": "collect:P001"})
        self.assertEqual(world.residents["R10"].health, 3)
        self.assertEqual(world.resources.equipment["R10"], 0)
        self.advance(world, {})
        self.assertEqual(world.residents["R10"].health, 2)

    def test_newcomer_is_independent_and_eligible_next_round(self):
        world = self.world()
        self.point(world, "population")
        model_calls = []

        def delegate(turn):
            model_calls.append(turn.resident_id)
            return Decision("wait")

        policy = ScorePolicy(delegate, "advisory", npc_ids=world.npc_ids)
        harness = self.advance(world, {"R10": "collect:P001"})
        self.assertEqual(len(harness.traces), 20)
        self.assertNotIn("R21", world.npc_ids)
        self.assertIsNone(world.group_of("R21"))
        self.assertEqual(world.residents["R21"].relationships, {})
        self.assertEqual(world.stock["R21"], {"food": 2, "energy": 2})
        with patch.object(world.resources, "begin_round"):
            world.advance(AgentHarness(policy))
        self.assertIn("R21", model_calls)
        self.assertEqual(policy.model_decisions, 12)
        self.assertEqual(policy.npc_decisions, 9)

    def test_population_cap_disables_arrival_points(self):
        world = self.world()
        world.resources.rules["maximum_population"] = 20
        self.point(world, "population")
        self.assertNotIn("collect:P001", [action.id for action in world.observation("R10").actions])
        self.assertEqual(world.resources.collect(world, "R10", "P001"), [])
        self.assertIn("P001", world.resources.points)
        self.assertEqual(world.events, [])
        world.resources.points.clear()
        for tick in range(1, 15):
            world.tick = tick
            world.resources.begin_round(world)
            self.assertTrue(all(point["type"] != "population" for point in world.resources.points.values()))

    def test_dead_resident_releases_capacity_without_reusing_id(self):
        world = self.world()
        world.resources.rules["maximum_population"] = 20
        archive = world.residents["R20"]
        archive.status = "dead"
        self.point(world, "population")
        harness = self.advance(world, {"R10": "collect:P001"})
        self.assertEqual(len(world.active()), 20)
        self.assertIs(world.residents["R20"], archive)
        self.assertIn("R21", world.active())
        self.assertTrue(next(trace for trace in harness.traces if trace.turn.resident_id == "R10").legal)

    def test_random_spawn_counts_active_residents_and_reserves_its_slot(self):
        world = self.world()
        resources = world.resources
        resources.rules["maximum_population"] = 20
        resources.rules["types"] = {"population": resources.rules["types"]["population"]}
        world.residents["R20"].status = "dead"
        resources.begin_round(world)
        self.assertEqual([point["type"] for point in resources.points.values()], ["population"])
        resources.begin_round(world)
        self.assertEqual(len(resources.points), 1)

    def test_pending_population_point_reserves_a_slot_until_expiry(self):
        world = self.world()
        resources = world.resources
        resources.rules.update(maximum_population=21, random_spawns=False)
        resources.replenishment.update(target=21, interval=1)
        self.point(world, "population")
        self.assertIn("collect:P001", [action.id for action in world.observation("R10").actions])
        with self.assertRaisesRegex(ValueError, "No population capacity"):
            resources.add_point(world, "population", "New arrival", 1)
        for _ in range(2):
            world.advance(lambda turn: Decision("wait"))
            self.assertEqual(len(world.active()), 20)
        world.advance(lambda turn: Decision("wait"))
        self.assertEqual(len(world.active()), 21)
        self.assertNotIn("P001", resources.points)
        self.assertEqual(resources.history[-1]["event"], "expired")
        self.assertEqual(world.events[-1]["details"], {"source": "scheduled"})

    def test_random_and_scheduled_admissions_share_capacity(self):
        world = self.world()
        resources = world.resources
        resources.rules["maximum_population"] = 23
        resources.replenishment.update(target=23, interval=1)
        points = [resources.add_point(world, "population", "New arrival", 1) for _ in range(2)]
        remaining_life = {}

        def welcome_choices(turn):
            return Decision(f"collect:{points[0]}" if turn.resident_id == "R10" else "wait")

        harness = AgentHarness(welcome_choices)
        world.advance(harness)
        self.assertEqual(len(harness.traces), 20)
        self.assertEqual(set(resources.points), {points[1]})
        self.assertEqual(len(world.active()), 22)
        arrivals = [event for event in world.events if event["kind"] == "new_resident"]
        self.assertEqual([(row["target"], row["details"]["source"]) for row in arrivals],
                         [("R21", "random"), ("R22", "scheduled")])
        for key in ("R21", "R22"):
            person = world.residents[key]
            remaining_life[key] = person.template.remaining_turns
            self.assertEqual(person.remaining_turns, remaining_life[key])
            self.assertEqual(world.stock[key], {"food": 2, "energy": 2})
            self.assertEqual(person.relationships, {})
        second = self.advance(world, {"R10": f"collect:{points[1]}"})
        self.assertEqual(len(world.active()), 23)
        self.assertFalse(resources.points)
        self.assertEqual(len(second.traces), 22)
        for key, before in remaining_life.items():
            self.assertEqual(world.residents[key].remaining_turns, before - 1)

    def test_normal_cadence_and_batch_limit(self):
        world = self.world()
        world.resources.rules["random_spawns"] = False
        for key in world.active()[-5:]:
            world.residents[key].status = "dead"
        for _ in range(4):
            world.advance(lambda turn: Decision("wait"))
        self.assertEqual([row["active"] for row in world.rounds], [15, 15, 15, 18])
        self.assertEqual([row["round"] for row in world.events if row["kind"] == "new_resident"], [4, 4, 4])

    def test_admission_cannot_restart_eliminated_settlement(self):
        world = self.world()
        world.resources.replenishment["interval"] = 1
        self.point(world, "population")
        for person in world.residents.values():
            person.remaining_turns = 1
        harness = self.advance(world, {"R10": "collect:P001"})
        trace = next(trace for trace in harness.traces if trace.turn.resident_id == "R10")
        self.assertTrue(trace.legal)
        self.assertEqual(trace.outcome.status, "contested")
        self.assertEqual(world.active(), [])
        self.assertIn("P001", world.resources.points)
        self.assertNotIn("resource_collected", world.report()["event_counts"])
        self.assertNotIn("new_resident", world.report()["event_counts"])

    def test_resource_cli_report(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "report.json"
            self.assertEqual(main(["--factions", "--resources", "--backend", "script", "--rounds", "3",
                                   "--out", str(output), "--no-codex"]), 0)
            report = json.loads(output.read_text(encoding="utf8"))
        self.assertIn("resource_points", report)
        self.assertTrue(all(row["resource_points_remaining"] <= 2 for row in report["rounds"]))
        self.assertEqual(report["invalid_decisions"], 0)
