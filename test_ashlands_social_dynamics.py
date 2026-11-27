import json
import unittest

from agents import AgentHarness, Decision
from scenarios.ashlands.engine import AshlandsWorld
from scenarios.ashlands.factions import FACTIONS
from scenarios.ashlands.social_dynamics import diplomacy_record
from society.chronicle_translation import event_zh


class SocialDynamicsTests(unittest.TestCase):
    def world(self):
        return AshlandsWorld(20, factions=FACTIONS)

    def advance(self, world, actions=None, council=None):
        actions = actions or {}
        world.advance(AgentHarness(lambda turn: Decision(actions.get(turn.resident_id, "wait"))),
                      AgentHarness(lambda turn: Decision((council or {}).get(
                          json.loads(turn.card)["organization"], "hold"))))

    def test_deaths_distinguish_shortage_and_natural_lifespan(self):
        world = self.world()
        world.residents["R10"].health = 1
        world.stock["R10"]["energy"] = 0
        world.residents["R11"].remaining_turns = 1
        self.advance(world)
        self.assertEqual(world.residents["R10"].status, "dead")
        self.assertEqual(world.residents["R11"].status, "dead")
        self.assertEqual({item["resident"]: item["cause"] for item in world.deaths},
                         {"R10": "energy_shortage", "R11": "natural_lifespan"})
        death_events = [event for event in world.events if event["kind"] == "death"]
        self.assertTrue(all("死亡" in event_zh(event) for event in death_events))

    def test_late_life_changes_age_and_actual_productivity(self):
        world = self.world()
        person = world.residents["R10"]
        person.remaining_turns = 7
        age = person.age
        before = world.production_yield("R10")
        world.tick = 6
        self.advance(world)
        self.assertEqual(person.age, age + 1)
        self.assertEqual(person.remaining_turns, 6)
        self.assertEqual(world.production_yield("R10"), before - 1)
        self.assertTrue(any(event["kind"] == "aging" and event["actor"] == "R10" for event in world.events))

    def test_aid_and_betrayal_change_directed_relationships_with_evidence(self):
        world = self.world()
        world.stock["R11"]["food"] = 2
        self.advance(world, {"R10": "share:R11", "R01": "withdraw"})
        recipient = world.residents["R11"].relationships["R10"]
        self.assertEqual(recipient.affinity, 0.25)
        self.assertAlmostEqual(recipient.trust, 0.15)
        self.assertEqual(world.residents["R10"].relationships["R11"].affinity, 0.05)
        self.assertEqual(world.residents["R02"].relationships["R01"].affinity, -0.3)
        self.assertEqual(world.reputation["R01"], -0.2)
        known = {event["id"] for event in world.events}
        self.assertTrue(all(change["cause"] in known for change in world.relationship_updates))
        card = json.loads(world.observation("R11").card)
        self.assertEqual(card["relationships"]["R10"], 0.25)
        self.assertEqual(card["trust"]["R10"], 0.15)

    def test_majority_recall_replaces_leader_and_preserves_organization(self):
        world = self.world()
        group = world.groups["F-MUTUAL"]
        charter = dict(group["traits"])
        self.advance(world, {"R02": "recall", "R03": "recall"})
        self.assertIn(group["leader"], ("R02", "R03"))
        self.assertEqual(group["traits"], charter)
        self.assertEqual(world.elections[0]["reason"], "recall")
        self.assertEqual(world.elections[0]["previous"], "R01")
        self.assertEqual(group["recall_votes"], [])
        self.assertIn("leader_recalled", world.report()["event_counts"])

    def test_pact_requires_agreement_and_provides_real_relief(self):
        world = self.world()
        self.advance(world, council={"F-MUTUAL": "pact:F-IRON", "F-IRON": "pact:F-MUTUAL"})
        relation = diplomacy_record(world, "F-MUTUAL", "F-IRON")
        self.assertTrue(relation["pact"])
        self.assertEqual(relation["affinity"], 0.3)
        world.groups["F-MUTUAL"]["reserve"] = 0
        world.groups["F-IRON"]["reserve"] = 3
        world.stock["R01"]["food"] = 0
        self.advance(world)
        self.assertEqual(world.residents["R01"].health, 3)
        self.assertEqual(world.groups["F-IRON"]["reserve"], 2)
        self.assertIn("pact_relief", world.report()["event_counts"])

    def test_reciprocal_dispute_has_real_cost_and_disruption(self):
        world = self.world()
        self.advance(world, council={"F-MUTUAL": "dispute:F-IRON", "F-IRON": "dispute:F-MUTUAL"})
        self.assertEqual(world.groups["F-MUTUAL"]["reserve"], 2)
        self.assertEqual(world.groups["F-IRON"]["reserve"], 2)
        self.assertEqual(diplomacy_record(world, "F-MUTUAL", "F-IRON")["affinity"], -0.6)
        self.assertEqual(world.joint_bonus("F-MUTUAL"), 0)
        self.assertEqual(world.joint_bonus("F-IRON"), 0)
        self.assertIn("faction_conflict", world.report()["event_counts"])
        self.assertLess(world.affiliation["R01"]["F-MUTUAL"], 0.25)
