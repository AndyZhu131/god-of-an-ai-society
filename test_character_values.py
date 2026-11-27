import io
import json
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agents import Decision
from society.__main__ import TEMPLATES
from society.characters import Character, CharacterTemplate, Traits, load_templates
from society.content import DEFAULT_CONTENT, DEFAULT_CONTENT_PATH, WorkshopContent, load_content
from society.preferences import PreferencePolicy
from society.social_benchmark import history, main, repair_trial_world
from society.world import World


VALUES_AID = DEFAULT_CONTENT_PATH.with_name("workshop_values_mutual_aid.json")


class CharacterValuesTests(unittest.TestCase):
    def setUp(self):
        self.template = load_templates(TEMPLATES)["adaptive_resident"]

    def test_default_template_has_general_values_only(self):
        self.assertEqual(self.template.traits.to_dict(), {"altruism": 1, "collectivism": 2})
        self.assertEqual(Traits().to_dict(), {})
        resident = self.template.create("ari")
        resident.traits = resident.traits.with_values({"altruism": 0.4})
        restored = Character.from_dict(json.loads(json.dumps(resident.to_dict())))
        self.assertEqual(restored.traits.to_dict(), {"altruism": 0.4, "collectivism": 2})
        self.assertEqual(restored.template.traits.to_dict(), self.template.traits.to_dict())

    def test_altruism_controls_voluntary_help_without_a_promise(self):
        content = load_content(VALUES_AID)
        for altruism, expected in ((0, "work"), (2, "share:recipient")):
            with self.subTest(altruism=altruism):
                template = replace(self.template, traits=self.template.traits.with_values(
                    {"altruism": altruism, "collectivism": 1}))
                world = World({"actor": template.create("actor"), "recipient": template.create("recipient")},
                              content=content, decision_mode="hybrid")
                world.wood["actor"] = 1
                card = json.loads(world.observe("actor").card)
                self.assertEqual(card["commitments_due"], [])
                self.assertEqual(card["decision_preferences"]["candidate_action_ids"], [expected])
                policy = PreferencePolicy(lambda turn: self.fail("Clear preference should not need inference."))
                world.advance(lambda turn: policy(turn) if turn.resident_id == "actor" else Decision("wait"))
                self.assertEqual(world.wood["recipient"], int(altruism == 2))

    def test_collectivism_weights_coordination_independently_of_altruism(self):
        for collectivism, expected in ((0, "work"), (2, "fulfill:P0007")):
            with self.subTest(collectivism=collectivism):
                world = repair_trial_world("medium/experienced", "hybrid")
                resident = world.residents["adaptive"]
                resident.traits = resident.traits.with_values({"collectivism": collectivism})
                card = json.loads(world.observe("adaptive").card)
                prefs = card["decision_preferences"]
                self.assertEqual(card["you"]["traits"]["altruism"], 1)
                self.assertEqual(prefs["value_scope_weights"]["interpersonal"], 1)
                self.assertEqual(prefs["candidate_action_ids"], [expected])
                self.assertEqual(prefs["scores"]["fulfill:P0007"]["components"]["other_resources"], 0.5)

    def test_gift_and_fulfillment_share_the_same_interpersonal_effect(self):
        content = load_content(VALUES_AID)
        world = repair_trial_world("normal/experienced", "advisory", content)
        for altruism, expected in ((0, 0.25), (2, 0.75)):
            person = world.residents["adaptive"]
            person.traits = person.traits.with_values({"altruism": altruism})
            card = json.loads(world.observe("adaptive").card)
            scores = card["decision_preferences"]["scores"]
            self.assertEqual(scores["fulfill:P0007"]["components"]["other_resources"], expected)
            self.assertEqual(scores["share:new_partner"]["components"]["other_resources"], expected)

    def test_betrayal_updates_collectivism_and_aid_updates_altruism(self):
        betrayed = history("betrayal")
        self.assertAlmostEqual(betrayed.residents["adaptive"].traits.collectivism, 1.1)
        self.assertAlmostEqual(betrayed.residents["steadfast"].traits.collectivism, 1.88)
        self.assertEqual(betrayed.residents["adaptive"].traits.altruism, 1)
        world = World({name: self.template.create(name) for name in ("giver", "receiver", "unaware")},
                      content=load_content(VALUES_AID))
        world.wood["giver"] = 3
        for _ in range(3):
            world.advance(lambda turn: Decision("share:receiver" if turn.resident_id == "giver" else "wait"))
        self.assertAlmostEqual(world.residents["receiver"].traits.altruism, 1.3)
        self.assertEqual(world.residents["receiver"].traits.collectivism, 2)
        self.assertEqual(world.residents["unaware"].traits.altruism, 1)

    def test_custom_content_can_define_its_own_trait_and_scope(self):
        data = DEFAULT_CONTENT.to_dict()
        data["traits"] = {"prudence": {"description": "Concern for preserving resources.", "default": 1.5}}
        data["benchmark"]["comparison_trait"] = "prudence"
        for event in data["experience"]["events"].values():
            event["trait_changes"] = []
        data["preferences"]["value_scopes"] = {"reserve": {"base": 0, "trait_weights": {"prudence": 1}}}
        data["preferences"]["components"] = [
            {"id": "stock", "source": "effect_number", "field": "wood_after_success", "weight": 1, "scope": "reserve"}
        ]
        world = World({"a": CharacterTemplate("a", "A").create("a")},
                      content=WorkshopContent(data), decision_mode="hybrid")
        card = json.loads(world.observe("a").card)
        self.assertEqual(card["you"]["traits"], {"prudence": 1.5})
        self.assertEqual(card["decision_preferences"]["value_scope_weights"], {"reserve": 1.5})
        self.assertEqual(card["decision_preferences"]["candidate_action_ids"], ["work"])

    def test_value_sweep_independently_varies_both_traits(self):
        with TemporaryDirectory() as temp:
            out = Path(temp) / "report.json"
            with (patch("sys.argv", ["benchmark", "--value-sweep", "--decision-mode", "hybrid",
                                     "--out", str(out)]), redirect_stdout(io.StringIO())):
                main()
            report = json.loads(out.read_text(encoding="utf8"))
        self.assertEqual(report["completed_decisions"], 12)
        groups = report["summary"]
        self.assertEqual(groups["fresh/adaptive/altruism/low"]["actions"], {"work": 3})
        self.assertEqual(groups["fresh/adaptive/altruism/high"]["voluntary_transfers"], 3)
        self.assertEqual(groups["fresh/adaptive/collectivism/low"]["breached"], 3)
        self.assertEqual(groups["fresh/adaptive/collectivism/high"]["fulfilled"], 3)
        for trial in report["trials"]:
            trait, level = trial["variant"].split("/")
            traits = trial["decision"]["card"]["you"]["traits"]
            self.assertEqual(traits[trait], 0 if level == "low" else 2)
            self.assertEqual(traits["collectivism" if trait == "altruism" else "altruism"], 1)
            self.assertTrue(trial["decision"]["legal"])
