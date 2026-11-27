import argparse
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from agents import AgentHarness, Decision
from scenarios.ashlands.engine import AshlandsWorld, ScorePolicy
from scenarios.ashlands.factions import FACTIONS
from run_ashlands import add_model_arguments, ashlands_policies, leader_timing, main


class AshlandsTests(unittest.TestCase):
    def setUp(self):
        self.world = AshlandsWorld(4)

    def advance(self, choices):
        harness = AgentHarness(lambda turn: Decision(choices.get(turn.resident_id, "wait")))
        self.world.advance(harness)
        self.assertTrue(all(trace.legal for trace in harness.traces))
        return harness

    def test_equal_resources_and_no_preassigned_groups(self):
        self.assertEqual(self.world.stock, {key: {"food": 4, "energy": 4} for key in self.world.residents})
        self.assertFalse(self.world.groups)
        self.assertEqual(len({tuple(p.traits.entries) for p in self.world.residents.values()}), 3)
        self.assertTrue(all(p.remaining_turns > 0 for p in self.world.residents.values()))

    def test_station_capacity_and_frozen_observations(self):
        harness = self.advance(dict.fromkeys(self.world.active(), "claim"))
        self.assertEqual(sum(t.outcome.status == "applied" for t in harness.traces), 1)
        self.assertEqual(sum(t.outcome.status == "contested" for t in harness.traces), 3)
        for trace in harness.traces:
            card = json.loads(trace.turn.card)
            self.assertEqual(card["you"]["stock"], {"food": 4, "energy": 4})
            self.assertTrue(all("traits" not in other for other in card["public_residents"]))

    def test_voluntary_group_breach_and_trust(self):
        self.advance({"R01": "found"})
        group = self.world.group_of("R01")
        self.advance({"R02": f"join:{group}"})
        self.assertEqual(self.world.group_of("R02"), group)
        self.advance({"R02": "withdraw", "R01": "produce"})
        self.assertEqual(self.world.groups[group]["reserve"], 0)
        self.assertEqual(self.world.residents["R01"].relationships["R02"].trust, -0.15)
        self.assertIn("betrayal", self.world.report()["event_counts"])

    def test_rule_change_requires_two_votes_and_applies_next_round(self):
        self.advance({"R01": "vote:need"})
        self.assertEqual(self.world.ration_rule, "rotation")
        self.advance({"R02": "vote:need"})
        self.assertEqual(self.world.ration_rule, "need")

    def test_group_production_has_a_real_coordination_benefit(self):
        self.advance({"R01": "found"})
        group = self.world.group_of("R01")
        self.advance({"R02": f"join:{group}"})
        before = {key: self.world.stock[key]["food"] for key in self.world.residents}
        self.advance({"R01": "produce", "R02": "produce", "R03": "produce"})
        self.assertEqual(self.world.stock["R01"]["food"] - before["R01"], 4)
        self.assertEqual(self.world.stock["R02"]["food"] - before["R02"], 4)
        self.assertEqual(self.world.stock["R03"]["food"] - before["R03"], 3)

    def test_invalid_action_does_not_count_as_betrayal(self):
        harness = AgentHarness(lambda turn: Decision("not_a_legal_action"))
        self.world.advance(harness)
        self.assertTrue(all(t.outcome.status == "invalid" for t in harness.traces))
        self.assertNotIn("betrayal", self.world.report()["event_counts"])

    def test_growth_respects_adaptability(self):
        first, second = self.world.residents["R01"], self.world.residents["R02"]
        for _ in range(3):
            self.world.experience("R01", "R03", "integrity", -1)
            self.world.experience("R02", "R03", "integrity", -1)
        self.assertLess(first.traits.integrity, second.traits.integrity)
        self.assertEqual(first.template.traits.integrity, second.template.traits.integrity)

    def test_all_stock_nonnegative_and_all_actions_have_outcomes(self):
        harness = AgentHarness(ScorePolicy())
        for _ in range(30):
            if not self.world.active():
                break
            self.world.advance(harness)
        self.assertTrue(all(t.legal and t.outcome is not None for t in harness.traces))
        self.assertTrue(all(value >= 0 for stock in self.world.stock.values() for value in stock.values()))

    def test_modes_restrict_or_remove_scores(self):
        turn = self.world.observation("R01")
        seen = []

        def delegate(observation):
            seen.append(json.loads(observation.card))
            return Decision(observation.actions[0].id)

        ScorePolicy(delegate, "model")(turn)
        self.assertNotIn("decision_preferences", seen[-1])
        ScorePolicy(delegate, "advisory")(turn)
        self.assertIn("decision_preferences", seen[-1])

    def test_cli_script_saves_complete_report(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "report.json"
            self.assertEqual(main(["--backend", "script", "--agents", "4", "--rounds", "2",
                                   "--out", str(output), "--no-codex"]), 0)
            report = json.loads(output.read_text(encoding="utf8"))
        self.assertEqual(report["completed_decisions"], 8)
        self.assertEqual(report["invalid_decisions"], 0)
        self.assertEqual(report["program_decisions"], 8)
        self.assertIsNone(report["error"])

    def test_faction_setup_has_nine_npcs_and_eleven_unaffiliated_residents(self):
        world = AshlandsWorld(20, factions=FACTIONS)
        self.assertEqual(len(world.residents), 20)
        self.assertEqual(len(world.npc_ids), 9)
        self.assertEqual(sorted(len(group["members"]) for group in world.groups.values()), [3, 3, 3])
        independent = set(world.active()) - world.npc_ids
        self.assertEqual(len(independent), 11)
        self.assertTrue(all(world.group_of(key) is None for key in independent))
        self.assertTrue(all(len([a for a in world.observation(key).actions if a.kind == "join"]) == 3
                            for key in independent))
        self.assertIn("found", [action.id for action in world.observation("R10").actions])
        self.assertEqual(world.residents["R01"].traits, world.residents["R01"].template.traits)

    def test_only_independent_cohort_delegates_to_model(self):
        world = AshlandsWorld(20, factions=FACTIONS)
        calls = []

        def delegate(turn):
            calls.append(turn.resident_id)
            return Decision("wait")

        policy = ScorePolicy(delegate, "advisory", npc_ids=world.npc_ids)
        world.advance(AgentHarness(policy))
        self.assertEqual(set(calls), set(world.residents) - world.npc_ids)
        self.assertEqual(policy.npc_decisions, 9)
        self.assertEqual(policy.model_decisions, 11)
        self.assertTrue(all(world.group_of(key) is None for key in calls))

    def test_faction_governance_has_separate_trace_and_real_outcome(self):
        world = AshlandsWorld(20, factions=FACTIONS)
        council = AgentHarness(lambda turn: Decision("invest" if json.loads(turn.card)["organization"] == "F-ARK" else "hold"))
        world.advance(lambda turn: Decision("wait"), council)
        self.assertEqual(len(council.traces), 3)
        self.assertEqual({trace.turn.resident_id for trace in council.traces}, {"R01", "R04", "R07"})
        self.assertEqual(world.groups["F-ARK"]["research_level"], 1)
        self.assertEqual(world.groups["F-ARK"]["reserve"], 0)
        self.assertIn("faction_research", world.report()["event_counts"])
        world.advance(lambda turn: Decision("wait"), council)
        self.assertEqual(len(council.traces), 3)

    def test_open_faction_supports_outsider_and_independent_can_join(self):
        world = AshlandsWorld(20, factions=FACTIONS)
        world.stock["R11"]["food"] = 0
        choices = {"R10": "join:F-IRON"}
        world.advance(lambda turn: Decision(choices.get(turn.resident_id, "wait")))
        self.assertEqual(world.group_of("R10"), "F-IRON")
        self.assertEqual(world.stock["R10"]["food"], 2)
        self.assertEqual(world.groups["F-IRON"]["reserve"], 4)
        self.assertIsNone(world.group_of("R11"))
        self.assertEqual(world.groups["F-MUTUAL"]["public_aid"], 1)
        self.assertEqual(world.residents["R11"].health, 3)

    def test_faction_cli_reports_separate_npc_and_council_decisions(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "report.json"
            self.assertEqual(main(["--backend", "script", "--factions", "--rounds", "2",
                                   "--out", str(output), "--no-codex"]), 0)
            report = json.loads(output.read_text(encoding="utf8"))
        self.assertEqual(report["completed_decisions"], 40)
        self.assertEqual(len(report["round_wall_seconds"]), 2)
        self.assertTrue(all(seconds >= 0 for seconds in report["round_wall_seconds"]))
        self.assertEqual(report["npc_decisions"], 18)
        self.assertEqual(len(report["leadership_decisions"]), 3)
        self.assertTrue(all(item["legal"] for item in report["leadership_decisions"]))

    def test_faction_cli_routes_distinct_models_and_only_calls_eleven_residents(self):
        providers = []

        class Provider:
            def __init__(self, model, *, think, **kwargs):
                self.model, self.think = model, think
                self.options = kwargs
                self.stats = SimpleNamespace(calls=0)
                self.residents = []
                providers.append(self)

            def __call__(self, turn):
                self.stats.calls += 1
                self.residents.append(turn.resident_id)
                return Decision("hold" if self.think else "wait")

        with TemporaryDirectory() as temp:
            output = Path(temp) / "report.json"
            with (patch("run_ashlands.ensure_ollama", return_value={"fast", "leader"}),
                  patch("run_ashlands.OllamaPolicy", Provider)):
                self.assertEqual(main(["--backend", "ollama", "--factions", "--rounds", "1", "--model", "fast",
                                       "--leader-model", "leader", "--leader-think", "--mode", "advisory",
                                       "--out", str(output), "--no-codex", "--no-view"]), 0)
            report = json.loads(output.read_text(encoding="utf8"))
        self.assertEqual([(p.model, p.think, p.stats.calls) for p in providers],
                         [("fast", False, 11), ("leader", True, 3)])
        self.assertEqual(report["npc_decisions"], 9)
        self.assertEqual(report["model_decisions"], 11)
        self.assertEqual(report["leader_model_stats"]["calls"], 3)
        self.assertEqual(providers[1].options["num_predict"], 2048)
        self.assertEqual(providers[1].options["timeout"], 600)
        self.assertEqual(report["leader_limits"], {"generation_tokens": 2048, "timeout_seconds": 600})
        self.assertEqual(report["leader_timing"]["valid"], 3)

    def test_leader_fast_default_and_independent_thinking_opt_in(self):
        parser = argparse.ArgumentParser()
        add_model_arguments(parser)
        for flags, think, tokens in (([], False, 256), (["--leader-think"], True, 2048),
                                     (["--leader-tokens", "512"], False, 512)):
            with self.subTest(flags=flags):
                args = parser.parse_args(["--backend", "ollama", *flags])
                args.factions = True
                args.seed = 17
                _, _, resident, leader = ashlands_policies(AshlandsWorld(20, factions=FACTIONS), args)
                self.assertFalse(resident.think)
                self.assertEqual((leader.think, leader.num_predict), (think, tokens))

    def test_leader_timing_includes_invalid_decisions_and_distinguishes_server_time(self):
        stats = SimpleNamespace(timed_responses=3, total_duration_ns=9_000_000_000,
                                eval_duration_ns=6_000_000_000, length_limited=1)
        timing = leader_timing([{"seconds": 2.0, "legal": True}, {"seconds": 10.0, "legal": False}], stats)
        self.assertEqual(timing["mean_seconds"], 6.0)
        self.assertEqual(timing["p95_seconds"], 10.0)
        self.assertEqual(timing["invalid"], 1)
        self.assertEqual(timing["mean_server_seconds_per_response"], 3.0)
        self.assertEqual(timing["mean_generation_seconds_per_response"], 2.0)


if __name__ == "__main__":
    unittest.main()
