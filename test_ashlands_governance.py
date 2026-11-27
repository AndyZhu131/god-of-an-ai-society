import json
import unittest
from dataclasses import replace

from agents import AgentHarness, Decision
from scenarios.ashlands.engine import AshlandsWorld
from scenarios.ashlands.factions import FACTIONS, council_turn, update_leadership
from society.characters import Attributes, Character, CharacterTemplate


class AttributesAndGovernanceTests(unittest.TestCase):
    def world(self):
        return AshlandsWorld(20, factions=FACTIONS)

    def test_template_attributes_and_skill_growth_roundtrip(self):
        slow = CharacterTemplate("slow", "Resident", attributes=Attributes(5, 0, 5)).create("a")
        fast = CharacterTemplate.from_dict({
            "id": "fast", "name": "Resident", "attributes": {"strength": 5, "intelligence": 10, "charisma": 7}
        }).create("b")
        for _ in range(2):
            slow.gain_skill("production", source="practice")
            fast.gain_skill("production", source="practice")
        self.assertEqual(slow.skill_level("production"), 0)
        self.assertEqual(fast.skill_level("production"), 1)
        self.assertEqual(fast.model_state(0)["attributes"]["charisma"], 7)
        self.assertEqual(fast.model_state(0)["skill_levels"]["production"], 1)
        self.assertEqual(Character.from_dict(json.loads(json.dumps(fast.to_dict()))), fast)
        for invalid in (-1, 11, True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                Attributes(strength=invalid)

    def test_strength_and_training_affect_actual_production(self):
        world = self.world()
        for key, strength in (("R10", 8), ("R11", 3)):
            person = world.residents[key]
            person.template = replace(person.template, attributes=Attributes(strength, 5, 5))
        world.residents["R10"].skill_experience["production"] = 12
        before = {key: world.stock[key]["food"] for key in ("R10", "R11")}
        turns = {key: json.loads(world.observation(key).card) for key in before}
        for key, expected in (("R10", 6), ("R11", 3)):
            self.assertEqual(next(action["effects"]["food_delta"] for action in turns[key]["actions"]
                                  if action["id"] == "produce"), expected)
        world.advance(lambda turn: Decision("produce" if turn.resident_id in before else "wait"))
        self.assertEqual(world.stock["R10"]["food"] - before["R10"], 5)
        self.assertEqual(world.stock["R11"]["food"] - before["R11"], 2)

    def test_election_uses_members_and_successor_receives_leadership_turn(self):
        world = self.world()
        group = world.groups["F-MUTUAL"]
        for key in group["members"]:
            person = world.residents[key]
            person.template = replace(person.template, attributes=Attributes(5, 5, 10 if key == "R02" else 0))
        world.tick = group["next_election"]
        update_leadership(world)
        self.assertEqual(group["leader"], "R02")
        self.assertEqual(world.elections[-3]["winner"], "R02")
        turn = council_turn(world, "F-MUTUAL")
        self.assertEqual(turn.resident_id, "R02")
        self.assertEqual(json.loads(turn.card)["leader"]["id"], "R02")
        reserve = group["reserve"]
        council = AgentHarness(lambda turn: Decision("hold"))
        world.advance(lambda turn: Decision("leave" if turn.resident_id == "R02" else "wait"), council)
        self.assertNotEqual(group["leader"], "R02")
        self.assertIn(group["leader"], group["members"])
        self.assertEqual(group["reserve"], reserve)

    def test_dues_respect_membership_and_reserve_floor(self):
        world = self.world()
        world.tick = 3
        group = world.groups["F-MUTUAL"]
        group["dues"] = 1
        world.stock["R02"]["food"] = 2
        choices = {"R03": "leave", "R10": "join:F-MUTUAL"}
        world.advance(lambda turn: Decision(choices.get(turn.resident_id, "wait")))
        self.assertEqual(group["reserve"], 5)
        self.assertEqual(world.stock["R01"]["food"], 2)
        self.assertEqual(world.stock["R02"]["food"], 1)
        self.assertEqual(world.stock["R03"]["food"], 3)
        self.assertEqual(world.stock["R10"]["food"], 2)
        self.assertEqual(world.report()["event_counts"]["membership_dues"], 1)

    def test_member_values_affect_effective_values_without_rewriting_charter(self):
        world = self.world()
        group = world.groups["F-MUTUAL"]
        for key in group["members"]:
            person = world.residents[key]
            person.traits = person.traits.with_values({"compassion": 0})
        update_leadership(world)
        self.assertEqual(group["traits"]["compassion"], 1.8)
        self.assertEqual(group["effective_traits"]["compassion"], 0.9)
