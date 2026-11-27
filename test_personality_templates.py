import unittest
from dataclasses import replace
from pathlib import Path

from society.characters import Traits, load_templates


class PersonalityTemplateTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parent / "society" / "data" / "personality_templates.json"
        self.templates = load_templates(path)

    def test_templates_have_only_general_traits_and_no_hidden_goals(self):
        self.assertEqual(len(self.templates), 12)
        for template in self.templates.values():
            with self.subTest(template=template.id):
                self.assertEqual(set(template.traits.to_dict()), {"compassion", "generosity", "integrity"})
                self.assertEqual(template.name, "Resident")
                self.assertFalse(template.goals)
                self.assertFalse(template.principles)
                self.assertEqual(template.create("actor").model_state(0)["traits"], template.traits.to_dict())

    def test_endpoints_isolate_each_trait(self):
        neutral = self.templates["neutral"]
        for trait in neutral.traits.to_dict():
            for level, value in (("low", 0), ("high", 2)):
                with self.subTest(trait=trait, level=level):
                    template = self.templates[f"{trait}_{level}"]
                    self.assertEqual(template, replace(neutral, id=template.id,
                                                       traits=neutral.traits.with_values({trait: value})))

    def test_adaptability_pair_has_identical_personality_and_initial_state(self):
        adaptive = self.templates["adaptive_idealist"]
        steadfast = self.templates["steadfast_idealist"]
        self.assertGreater(adaptive.adaptability, steadfast.adaptability)
        self.assertEqual(steadfast, replace(adaptive, id=steadfast.id, adaptability=steadfast.adaptability))
        actor = adaptive.create("actor")
        actor.traits = Traits(compassion=1, generosity=1.8, integrity=1.8)
        self.assertEqual(adaptive.traits.compassion, 1.8)
        self.assertEqual(steadfast.create("other").traits.compassion, 1.8)


if __name__ == "__main__":
    unittest.main()
