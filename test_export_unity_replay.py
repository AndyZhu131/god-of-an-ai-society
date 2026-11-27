import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from agents import AgentHarness
from scenarios.ashlands.engine import AshlandsWorld, ScorePolicy
from export_unity_replay import export_replay, initial_frame


ROOT = Path(__file__).resolve().parent
FIXTURE = ROOT / "unity-client/Assets/Tests/EditMode/Fixtures/Estuary.json"


def estuary_replay():
    """Two scripted rounds using Orchard mechanics and alternate presentation content."""
    base = ROOT / "scenarios/orchard_commons"
    rules, groups, resources = [json.loads((base / name).read_text(encoding="utf8"))
                               for name in ("scenario.json", "factions.json", "resource_points.json")]
    rules["name"] = "Estuary Commons"
    groups["premise"] = "Four cooperatives share the settlement with independent residents."
    template = groups["factions"][0]
    groups["factions"] = []
    for index, (key, name) in enumerate([("ferry", "Ferry Circle"), ("quay", "Quay Council"),
                                         ("reed", "Reed Growers"), ("weavers", "Estuary Weavers")], 1):
        resident = f"R{index:02}"
        groups["factions"].append(dict(template, id=key, name=name, leader=resident, members=[resident]))
    rules["displayLabels"] = [
        {"id": "weavers", "en": "Estuary Weavers", "zh": "河口织工会", "icon": "Absent/Weavers"},
        {"id": "compassion", "en": "Consideration", "zh": "体恤"},
        {"id": "independent", "en": "Independent residents", "zh": "独立居民"},
    ]
    resources["random_spawns"] = True
    with TemporaryDirectory() as folder:
        paths = [Path(folder) / f"{name}.json" for name in ("scenario", "factions", "resources")]
        for path, content in zip(paths, (rules, groups, resources)):
            path.write_text(json.dumps(content), encoding="utf8")
        world = AshlandsWorld(6, seed=17, scenario=paths[0], factions=paths[1], resources=paths[2])
        initial = initial_frame(world)
        harness = AgentHarness(ScorePolicy())
        for _ in range(2):
            world.advance(harness)
        report = dict(world.report(), decisions=harness.export(), seed=17, model="script")
    return dict(export_replay(report), initial=initial)


class ReplayExportTests(unittest.TestCase):
    def test_estuary_fixture_matches_scripted_frames(self):
        replay = estuary_replay()
        self.assertEqual(replay, json.loads(FIXTURE.read_text(encoding="utf8")))
        first, second = replay["frames"]
        self.assertEqual(len(replay["initial"]["factions"]), 5)
        self.assertTrue(any(a["faction"] == "independent" for a in replay["initial"]["agents"]))
        self.assertTrue(first["points"])
        self.assertTrue(second["events"])
        self.assertTrue({e["id"] for e in first["events"]}.isdisjoint(e["id"] for e in second["events"]))

    def test_both_chapters_publish_display_content_and_settled_reserves(self):
        for scenario, population in (("ashlands", 20), ("orchard_commons", 5)):
            with self.subTest(scenario=scenario):
                base = ROOT / "scenarios" / scenario
                world = AshlandsWorld(population, scenario=base / "scenario.json",
                                      factions=base / "factions.json", resources=base / "resource_points.json")
                harness = AgentHarness(ScorePolicy())
                recorded = []
                for _ in range(2):
                    world.advance(harness)
                    recorded.append({k: (g["reserve"], g["reserve_policy"]) for k, g in world.groups.items()})
                replay = export_replay(dict(world.report(), decisions=harness.export()))
                for frame, reserves in zip(replay["frames"], recorded, strict=True):
                    self.assertEqual({f["id"]: (f["reserve"], f["reservePolicy"])
                                      for f in frame["factions"] if f["id"] != "independent"}, reserves)
                labels = {label["id"]: label for label in replay["displayLabels"]}
                for group in world.groups:
                    self.assertTrue(labels[group]["zh"])
                for decision in harness.export():
                    self.assertNotIn("displayLabels", json.dumps(decision["card"]))
                    card = json.dumps(decision["card"], ensure_ascii=False)
                    self.assertFalse(any(label["zh"] in card for label in labels.values()))

    def test_rounds_do_not_leak_future_relationships_or_state(self):
        report = {
            "scenario": "Test",
            "rounds": [
                {"round": n, "active": 1, "energy": n, "food": 3}
                for n in (1, 2)
            ],
            "decisions": [
                {"round": n, "resident": "R01", "card": {"you": {"group": None, "health": 3}}}
                for n in (1, 2)
            ],
            "relationship_updates": [
                {"round": 1, "observer": "R01", "other": "R02", "after": 0.2},
                {"round": 2, "observer": "R01", "other": "R02", "after": -0.3},
            ],
            "deaths": [{"round": 2, "resident": "R01"}],
        }
        first, second = export_replay(report)["frames"]
        self.assertEqual(first["agents"][0]["relationships"], [{"other": "R02", "value": 0.2}])
        self.assertEqual(second["agents"][0]["relationships"], [{"other": "R02", "value": -0.3}])
        self.assertFalse(first["agents"][0]["departed"])
        self.assertTrue(second["agents"][0]["departed"])
        self.assertEqual(first["agents"][0]["faction"], "independent")
        self.assertEqual(second["energy"], 2)

    def test_presentation_keeps_recorded_traits_and_frame_local_reserves(self):
        report = {
            "scenario": "Sample", "rules": {"displayLabels": [{"id": "care", "zh": "关怀"}]},
            "groups": {"cooperative": {"name": "Seed Cooperative", "reserve": 99}},
            "rounds": [{"round": n, "active": 1, "energy": 1, "food": 1,
                        "faction_members": {"cooperative": 1}} for n in (1, 2)],
            "decisions": [{"round": 1, "resident": "R01", "card": {"you": {"traits": {"care": 0.75}}}}],
        }
        report["rounds"][1]["faction_reserves"] = {"cooperative": {"reserve": 3, "reservePolicy": "open"}}
        replay = export_replay(report)
        first, second = replay["frames"]
        self.assertEqual(replay["displayLabels"], report["rules"]["displayLabels"])
        self.assertEqual(first["agents"][0]["traits"], [{"id": "care", "value": 0.75}])
        self.assertNotIn("reserve", first["factions"][0])
        self.assertEqual(second["factions"][0]["reserve"], 3)
        self.assertEqual(second["factions"][0]["reservePolicy"], "open")

    def test_preserves_event_and_bilingual_evidence(self):
        report = {
            "scenario": "Test",
            "rounds": [{"round": 1, "active": 0, "food": 0, "energy": 0}],
            "events": [{"round": 1, "id": "E01", "kind": "aid", "text": "Help"}],
            "round_summaries": [{"round": 1, "narration": {"headline": "Help"},
                                 "translation_zh": {"headline": "互助"}}],
        }
        frame = export_replay(report)["frames"][0]
        self.assertEqual(frame["events"][0]["id"], "E01")
        self.assertEqual(frame["summary"]["headline"], "Help")
        self.assertEqual(frame["summaryZh"]["headline"], "互助")

    def test_map_reconstructs_membership_and_resource_history(self):
        point = {"point": "P01", "type": "seed", "label": "Seed parcel",
                 "quantity": 1, "expires_after": 2}
        report = {
            "scenario": "Test",
            "rounds": [{"round": n, "active": 1, "food": 3, "energy": 3}
                       for n in (1, 2, 3)],
            "decisions": [
                {"round": 1, "resident": "R01", "card": {"you": {"group": None}}}
            ],
            "events": [
                {"round": 1, "kind": "alliance_joined", "actor": "R01", "target": "F-ARK"},
                {"round": 2, "kind": "new_resident", "actor": "R01", "target": "R02"},
            ],
            "resource_points": {"history": [
                dict(point, round=1, event="spawned"),
                dict(point, round=3, event="expired"),
            ]},
        }
        one, two, three = export_replay(report)["frames"]
        self.assertEqual(one["agents"][0]["faction"], "independent")
        self.assertEqual(one["agents"][0]["endFaction"], "F-ARK")
        self.assertEqual(one["points"][0]["status"], "new")
        self.assertEqual(two["points"][0]["status"], "active")
        self.assertEqual(three["points"][0]["status"], "expired")
        self.assertEqual(two["arrivals"], ["R02"])


if __name__ == "__main__":
    unittest.main()
