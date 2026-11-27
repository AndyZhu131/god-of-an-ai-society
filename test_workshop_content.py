import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agents import AgentHarness, Decision
from society.characters import Traits, load_templates
from society.__main__ import LEGACY_TEMPLATES as TEMPLATES
from society.content import LEGACY_CONTENT as DEFAULT_CONTENT, LEGACY_CONTENT_PATH as DEFAULT_CONTENT_PATH, WorkshopContent, load_content
from society.preferences import PreferencePolicy
from society.social_benchmark import main, repair_trial_world
from society.world import World


AID_CONTENT = DEFAULT_CONTENT_PATH.with_name("workshop_mutual_aid.json")


class WorkshopContentTests(unittest.TestCase):
    def setUp(self):
        self.template = load_templates(TEMPLATES)["adaptive_keeper"]

    def test_data_only_gift_action_and_new_trait_are_scored_and_learned(self):
        content = load_content(AID_CONTENT)
        world = World({name: self.template.create(name) for name in ("donor", "recipient", "unaware")},
                      content=content, decision_mode="hybrid")
        world.wood["donor"] = 3
        card = json.loads(world.observe("donor").card)
        self.assertEqual(card["you"]["traits"]["generosity"], 1.4)
        self.assertEqual(card["action_effects"]["share:recipient"]["wood_given"], 1)
        self.assertEqual(card["decision_preferences"]["scores"]["share:recipient"]["components"]["generosity"], 1.4)
        self.assertIn("share:recipient", card["decision_preferences"]["candidate_action_ids"])
        self.assertEqual(card["decision_preferences"]["scores"]["work"]["components"]["generosity"], 0)

        policy = PreferencePolicy(lambda turn: Decision("share:recipient"))
        for _ in range(3):
            harness = AgentHarness(lambda turn: policy(turn) if turn.resident_id == "donor" else Decision("wait"))
            world.advance(harness)
        recipient = world.residents["recipient"]
        self.assertEqual(world.wood, {"donor": 0, "recipient": 3, "unaware": 0})
        self.assertEqual([event.kind for event in world.events], ["aid_received"] * 3)
        self.assertAlmostEqual(recipient.relationships["donor"].trust, 0.6)
        self.assertAlmostEqual(recipient.traits.to_dict()["generosity"], 1.7)
        self.assertEqual(recipient.template.traits.to_dict()["generosity"], 1.4)
        self.assertEqual(world.residents["donor"].traits.to_dict()["generosity"], 1.4)
        self.assertFalse(world.residents["unaware"].memories)
        self.assertFalse(world.residents["unaware"].beliefs)
        self.assertNotIn("share:recipient", json.loads(world.observe("donor").card)["legal_actions"])
        restored = World.from_dict(json.loads(json.dumps(world.to_dict())))
        self.assertEqual(restored.to_dict(), world.to_dict())
        self.assertEqual(restored.observe("recipient"), world.observe("recipient"))

    def test_data_only_work_action_cost_capacity_and_weights(self):
        data = DEFAULT_CONTENT.to_dict()
        data["actions"].append({"id": "salvage", "kind": "work", "label": "Salvage three wood.",
                                "wood_delta": 3, "uses_workshop": False})
        data["preferences"]["components"][0]["weight"] = 0.8
        content = WorkshopContent(data)
        world = World({name: self.template.create(name) for name in ("a", "b")}, content=content,
                      decision_mode="hybrid")
        card = json.loads(world.observe("a").card)
        self.assertEqual(card["action_effects"]["salvage"]["wood_after_success"], 3)
        self.assertFalse(card["action_effects"]["salvage"]["workshop_conflict_possible"])
        self.assertEqual(card["decision_preferences"]["candidate_action_ids"], ["salvage"])
        world.advance(PreferencePolicy(lambda turn: self.fail("A clear choice should not invoke the model.")))
        self.assertEqual(world.wood, {"a": 3, "b": 3})

    def test_unrelated_events_do_not_count_toward_a_custom_trait_change_threshold(self):
        world = World({name: self.template.create(name) for name in ("donor", "recipient")},
                      content=load_content(AID_CONTENT))
        world.wood["donor"] = 5
        for _ in range(2):
            promise = world.promise("donor", "recipient", due=world.tick)
            world.advance(lambda turn: Decision(f"fulfill:{promise.id}" if turn.resident_id == "donor" else "wait"))
        for _ in range(2):
            world.advance(lambda turn: Decision("share:recipient" if turn.resident_id == "donor" else "wait"))
        self.assertEqual(world.residents["recipient"].traits.to_dict()["generosity"], 1.4)
        world.advance(lambda turn: Decision("share:recipient" if turn.resident_id == "donor" else "wait"))
        self.assertAlmostEqual(world.residents["recipient"].traits.to_dict()["generosity"], 1.7)

    def test_custom_templates_can_override_trait_defaults(self):
        traits = Traits.from_dict({"generosity": 0.2})
        custom = self.template.create("custom")
        custom.template = self.template.__class__.from_dict(
            {**custom.to_dict()["template"], "traits": traits.to_dict()}
        )
        custom.traits = traits
        world = World({"custom": custom}, content=load_content(AID_CONTENT))
        self.assertEqual(world.residents["custom"].traits.to_dict()["generosity"], 0.2)
        self.assertEqual(World.from_dict(world.to_dict()).residents["custom"].traits,
                         world.residents["custom"].traits)

    def test_unknown_effects_and_unverified_experience_rules_are_rejected(self):
        data = DEFAULT_CONTENT.to_dict()
        data["preferences"]["components"][0]["field"] = "unknown_effect"
        with self.assertRaises(ValueError):
            WorkshopContent(data)
        data = DEFAULT_CONTENT.to_dict()
        data["experience"]["events"]["technical_failure"] = data["experience"]["events"]["breached"]
        with self.assertRaises(ValueError):
            WorkshopContent(data)

    def test_old_world_saves_load_and_custom_repair_requirements_are_preserved(self):
        world = World({"a": self.template.create("a")}, content=DEFAULT_CONTENT)
        legacy = world.to_dict()
        for field in ("content", "decision_mode", "repair_requirements"):
            legacy.pop(field)
        self.assertEqual(World.from_dict(legacy).observe("a"), world.observe("a"))
        repair = repair_trial_world("high/restored", "hybrid", DEFAULT_CONTENT)
        before = repair.observe("adaptive")
        restored = World.from_dict(json.loads(json.dumps(repair.to_dict())))
        self.assertEqual(restored.observe("adaptive"), before)

    def test_content_cli_uses_custom_case_schedule_and_saves_definition(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            args = ["benchmark", "--cost-sweep", "--content", str(AID_CONTENT),
                    "--decision-mode", "hybrid", "--seeds", "17", "--out", str(path)]
            with patch("sys.argv", args), redirect_stdout(io.StringIO()):
                main()
            report = json.loads(path.read_text(encoding="utf8"))
        self.assertEqual(report["completed_decisions"], 4)
        self.assertEqual(report["content"], load_content(AID_CONTENT).to_dict())
        self.assertEqual({trial["variant"].split("/")[0] for trial in report["trials"]}, {"normal", "winter"})
        self.assertTrue(all(trial["decision"]["legal"] for trial in report["trials"]))
