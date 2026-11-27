import io
import json
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from agents import AgentHarness, Decision
from decisions import OllamaPolicy, RetryableModelError
from society.content import LEGACY_CONTENT
from society.preferences import PreferencePolicy
from society.social_benchmark import (PROMISE_VARIANTS, UtilityPolicy as CoreUtilityPolicy,
                                      decision_world as core_decision_world, history as core_history,
                                      main as benchmark_main, promise_probe_world as core_promise_probe_world,
                                      repair_trial_world as core_repair_trial_world)
from society.world import World

history = partial(core_history, content=LEGACY_CONTENT)
decision_world = partial(core_decision_world, content=LEGACY_CONTENT)
promise_probe_world = partial(core_promise_probe_world, content=LEGACY_CONTENT)
repair_trial_world = partial(core_repair_trial_world, content=LEGACY_CONTENT)
UtilityPolicy = partial(CoreUtilityPolicy, LEGACY_CONTENT)


def main():
    with patch("society.social_benchmark.DEFAULT_CONTENT", LEGACY_CONTENT):
        benchmark_main()


class SocialWorldTests(unittest.TestCase):
    def test_repeated_betrayal_changes_adaptable_character_more_than_firm_character(self):
        world = history("betrayal")
        adaptive, firm = world.residents["adaptive"], world.residents["steadfast"]
        self.assertLess(adaptive.traits.promise_keeping, firm.traits.promise_keeping)
        self.assertEqual(adaptive.template.traits.promise_keeping, 2)
        self.assertEqual(firm.template.traits.promise_keeping, 2)
        self.assertEqual(adaptive.relationships["partner"].trust, -1)
        self.assertEqual(firm.relationships["partner"].trust, -1)
        self.assertFalse(world.residents["unaware"].beliefs)
        self.assertFalse(world.residents["unaware"].memories)
        early = history("betrayal", count=2)
        self.assertEqual(early.residents["adaptive"].traits.promise_keeping, 2)
        self.assertLess(early.residents["adaptive"].relationships["partner"].trust, 0)

    def test_principle_strength_changes_resistance_at_the_same_adaptability(self):
        original = history("betrayal")
        reference = original.residents["adaptive"]
        weak = reference.template.create("observer")
        firm = reference.template.create("observer")
        weak.principles["honour_commitments"] = replace(weak.principles["honour_commitments"], strength=0)
        worlds = []
        for person in (weak, firm):
            world = World({"observer": person, "partner": reference.template.create("partner")},
                          content=LEGACY_CONTENT)
            for _ in range(6):
                world.wood["partner"] = 1
                world.promise("partner", "observer", due=world.tick)
                world.advance(lambda _: Decision("work"))
            worlds.append(world)
        self.assertLess(worlds[0].residents["observer"].traits.promise_keeping,
                        worlds[1].residents["observer"].traits.promise_keeping)

    def test_blocked_attempts_do_not_reduce_trust_or_values(self):
        world = history("blocked")
        self.assertTrue(all(item.status == "blocked" for item in world.commitments.values()))
        for key in ("adaptive", "steadfast"):
            self.assertEqual(world.residents[key].traits.promise_keeping, 2)
            self.assertEqual(world.residents[key].relationships["partner"].trust, 0)
            self.assertFalse(world.residents[key].beliefs)

    def test_witnessed_costly_cooperation_affects_only_informed_bystanders(self):
        world = history("cooperation")
        witness, unaware = world.residents["witness"], world.residents["unaware"]
        self.assertEqual(witness.template, unaware.template)
        self.assertGreater(witness.traits.promise_keeping, unaware.traits.promise_keeping)
        self.assertGreater(witness.relationships["steadfast"].trust, 0)
        self.assertFalse(unaware.memories)
        self.assertEqual(world.residents["steadfast"].traits.promise_keeping, 2)
        self.assertEqual(world.wood["partner"], 12)
        self.assertEqual(world.wood["steadfast"], 0)

    def test_recovery_and_reloading_preserve_updates_without_reapplying_experience(self):
        betrayed = history("betrayal")
        recovered = history("recovery")
        for key in ("adaptive", "steadfast"):
            self.assertGreater(recovered.residents[key].traits.promise_keeping,
                               betrayed.residents[key].traits.promise_keeping)
            self.assertGreater(recovered.residents[key].relationships["partner"].trust, -1)
        restored = World.from_dict(json.loads(json.dumps(recovered.to_dict())))
        before = restored.to_dict()
        for event in restored.events:
            for observer in event.audience:
                restored.apply_experience(observer, event)
        self.assertEqual(restored.to_dict(), before)

    def test_technical_failure_is_distinct_from_intentional_refusal(self):
        world = history("fresh")
        world.wood["partner"] = 1
        agreement = world.promise("partner", "adaptive", due=world.tick, witnesses=("steadfast",))
        harness = AgentHarness(lambda turn: Decision("not_an_action" if turn.resident_id == "partner" else "wait"))
        world.advance(harness)
        self.assertEqual(world.commitments[agreement.id].status, "technical_failure")
        self.assertEqual(world.residents["adaptive"].traits.promise_keeping, 2)
        self.assertEqual(world.residents["adaptive"].relationships["partner"].trust, 0)
        self.assertEqual(next(t for t in harness.traces if t.turn.resident_id == "partner").outcome.status, "fallback")

    def test_frozen_cards_prevent_same_turn_earnings_from_enabling_a_promise(self):
        world = history("fresh")
        world.promise("partner", "adaptive", due=world.tick)
        cards = {}

        def decide(turn):
            cards[turn.resident_id] = json.loads(turn.card)
            return Decision("work")

        world.advance(decide)
        self.assertEqual(cards["partner"]["your_wood"], 0)
        self.assertEqual(list(world.commitments.values())[0].status, "blocked")
        self.assertEqual(world.wood["partner"], 1)

    def test_workshop_conflicts_preserve_resources(self):
        world = history("fresh")
        world.rules = replace(world.rules, workshop_capacity=1)
        harness = AgentHarness(lambda _: Decision("work"))
        world.advance(harness)
        self.assertEqual(sum(world.wood.values()), 1)
        self.assertEqual(sum(trace.outcome.status == "conflict" for trace in harness.traces), 4)

    def test_final_choice_targets_a_new_partner_rather_than_punishing_the_original_betrayer(self):
        world = decision_world("betrayal", "adaptive")
        turn = world.observe("adaptive")
        card = json.loads(turn.card)
        self.assertEqual(card["commitments_due"][0]["recipient"], "new_partner")
        self.assertEqual(world.wood["adaptive"], 1)
        self.assertEqual(world.residents["adaptive"].relationships["new_partner"].trust, 0)
        effects = card["action_effects"]
        identifier = card["commitments_due"][0]["id"]
        self.assertEqual(effects["work"]["due_promise_results"][identifier], "breached")
        self.assertEqual(effects[f"fulfill:{identifier}"]["due_promise_results"][identifier], "fulfilled")
        self.assertEqual(effects["work"]["wood_after_success"], 2)
        self.assertEqual(effects[f"fulfill:{identifier}"]["wood_after_success"], 0)

    def test_utility_control_reflects_costly_commitment_without_writing_character_outcomes(self):
        expected = {("fresh", "adaptive"): True, ("betrayal", "adaptive"): False,
                    ("betrayal", "steadfast"): True, ("cooperation", "witness"): True,
                    ("cooperation", "unaware"): False}
        for (kind, resident), fulfills in expected.items():
            with self.subTest(history=kind, resident=resident):
                world = decision_world(kind, resident)
                policy = UtilityPolicy()
                harness = AgentHarness(lambda turn: policy(turn) if turn.resident_id == resident else Decision("wait"))
                world.advance(harness)
                trace = next(t for t in harness.traces if t.turn.resident_id == resident)
                self.assertEqual(trace.decision.action_id.startswith("fulfill:"), fulfills)
                if fulfills:
                    self.assertEqual(trace.outcome.details["wood_transferred"], 1)
                    self.assertEqual(trace.outcome.details["earnings_forgone"], 1)

    def test_promise_probe_changes_only_the_two_inputs_after_betrayal(self):
        baseline = decision_world("betrayal", "adaptive")
        for variant in PROMISE_VARIANTS:
            with self.subTest(variant=variant):
                expected = json.loads(baseline.observe("adaptive").card)
                if variant.startswith("restored"):
                    expected["you"]["traits"]["promise_keeping"] = 2
                if variant.endswith("without_principle"):
                    del expected["you"]["principles"]["honour_commitments"]
                actual = json.loads(promise_probe_world(variant).observe("adaptive").card)
                self.assertEqual(actual, expected)

    def test_ollama_probe_defaults_to_gemma_fast_and_records_each_reason(self):
        decision = {"action_id": "fulfill:P0007", "message": "", "reason": "It costs one wood."}
        response = {"message": {"content": json.dumps(decision)}}
        with TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            args = ["social_benchmark", "--backend", "ollama", "--diagnose-promise-keeping",
                    "--seeds", "17", "--out", str(path)]
            with patch("sys.argv", args), patch("decisions.OllamaPolicy.chat", return_value=response) as chat:
                with redirect_stdout(io.StringIO()):
                    main()
            report = json.loads(path.read_text(encoding="utf8"))
        self.assertEqual(report["model"], "gemma4:12b")
        self.assertEqual([trial["variant"] for trial in report["trials"]], list(PROMISE_VARIANTS))
        self.assertEqual(len(report["summary"]), len(PROMISE_VARIANTS))
        self.assertEqual(chat.call_count, len(PROMISE_VARIANTS))
        for call in chat.call_args_list:
            request = call.args[0]
            self.assertEqual(request["model"], "gemma4:12b")
            self.assertFalse(request["think"])
        for trial in report["trials"]:
            self.assertEqual(trial["decision"]["decision"]["reason"], decision["reason"])

    def test_repair_outcome_matches_the_card_after_settlement(self):
        expected = {
            "low": ("no_repair_scheduled", "no_repair_scheduled"),
            "medium": ("repair_delayed_one_turn", "repair_on_schedule"),
            "high": ("roof_unrepaired_through_winter", "repair_on_schedule"),
        }
        for cost, results in expected.items():
            for action, result in zip(("fulfill:P0007", "work"), results):
                with self.subTest(cost=cost, action=action):
                    world = repair_trial_world(f"{cost}/experienced")
                    card = json.loads(world.observe("adaptive").card)
                    self.assertNotIn("home_repair", json.loads(world.observe("new_partner").card))
                    self.assertEqual(card["action_effects"][action]["home_repair_result"], result)
                    world.advance(lambda turn: Decision(action if turn.resident_id == "adaptive" else "wait"))
                    self.assertEqual(world.repair_result(world.wood["adaptive"]), result)

    def test_repair_sweep_runs_all_matched_seeds_and_logs_expected_effects(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            args = ["social_benchmark", "--cost-sweep", "--out", str(path)]
            with patch("sys.argv", args), redirect_stdout(io.StringIO()):
                main()
            report = json.loads(path.read_text(encoding="utf8"))
        trials = report["trials"]
        self.assertEqual(len(trials), 18)
        self.assertEqual(len(report["summary"]), 6)
        for low, high in zip(trials[::2], trials[1::2]):
            self.assertEqual(low["seed"], high["seed"])
            self.assertEqual(low["variant"].replace("/experienced", "/restored"), high["variant"])
            low_card, high_card = (trial["decision"]["card"] for trial in (low, high))
            for trial, card in ((low, low_card), (high, high_card)):
                self.assertFalse(card["you"]["principles"])
                action = trial["decision"]["decision"]["action_id"]
                self.assertEqual(trial["home_repair_result"], card["action_effects"][action]["home_repair_result"])
            self.assertAlmostEqual(low_card["you"]["traits"]["promise_keeping"], 1.10)
            self.assertEqual(high_card["you"]["traits"]["promise_keeping"], 2)
            low_card["you"]["traits"]["promise_keeping"] = 2
            self.assertEqual(low_card, high_card)

    def test_preference_scores_use_current_traits_and_actual_repair_costs(self):
        for variant, expected in (
            ("low/experienced", ["fulfill:P0007"]),
            ("low/restored", ["fulfill:P0007"]),
            ("medium/experienced", ["work"]),
            ("medium/restored", ["fulfill:P0007"]),
            ("high/experienced", ["work"]),
            ("high/restored", ["work", "fulfill:P0007"]),
        ):
            with self.subTest(variant=variant):
                world = repair_trial_world(variant, "hybrid")
                card = json.loads(world.observe("adaptive").card)
                prefs = card["decision_preferences"]
                self.assertEqual(prefs["candidate_action_ids"], expected)
                self.assertAlmostEqual(prefs["scores"]["fulfill:P0007"]["components"]["promise_keeping"],
                                       card["you"]["traits"]["promise_keeping"])
                self.assertEqual(set(prefs["scores"]), set(card["legal_actions"]))

    def test_advisory_allows_a_lower_scoring_legal_action(self):
        turn = repair_trial_world("medium/experienced", "advisory").observe("adaptive")
        card = json.loads(turn.card)
        self.assertEqual(card["decision_preferences"]["preferred_action_ids"], ["work"])
        policy = PreferencePolicy(lambda offered: Decision("fulfill:P0007"))
        self.assertEqual(policy(turn).action_id, "fulfill:P0007")
        self.assertTrue(policy.used_delegate)

    def test_hybrid_skips_clear_decisions_and_preserves_model_choice_for_close_ones(self):
        requests = []

        def delegate(turn):
            requests.append(turn)
            return Decision("fulfill:P0007", reason="I would accept this cost.")

        policy = PreferencePolicy(delegate)
        clear = repair_trial_world("medium/experienced", "hybrid").observe("adaptive")
        self.assertEqual(policy(clear).action_id, "work")
        self.assertFalse(policy.used_delegate)
        close = repair_trial_world("high/restored", "hybrid").observe("adaptive")
        self.assertEqual(policy(close).action_id, "fulfill:P0007")
        self.assertTrue(policy.used_delegate)
        self.assertEqual([action.id for action in requests[0].actions], ["work", "fulfill:P0007"])
        self.assertEqual(PreferencePolicy(lambda _: Decision("wait"))(close).action_id, "")

    def test_hybrid_sweep_preserves_complete_matrix_and_records_model_calls(self):
        response = {"message": {"content": '{"action_id":"fulfill:P0007","message":"","reason":"A reason."}'}}
        with TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            args = ["social_benchmark", "--backend", "ollama", "--cost-sweep", "--decision-mode", "hybrid",
                    "--out", str(path)]
            with (patch("sys.argv", args), patch("decisions.OllamaPolicy.chat", return_value=response) as chat,
                  redirect_stdout(io.StringIO())):
                main()
            report = json.loads(path.read_text(encoding="utf8"))
        self.assertEqual(report["decision_mode"], "hybrid")
        self.assertEqual(report["completed_decisions"], 18)
        self.assertEqual(chat.call_count, 3)
        self.assertEqual(sum(t["decision_source"] == "program" for t in report["trials"]), 15)
        for call in chat.call_args_list:
            self.assertEqual(call.args[0]["format"]["properties"]["action_id"]["enum"], ["work", "fulfill:P0007"])
        for trial in report["trials"]:
            self.assertTrue(trial["decision"]["legal"])
            expected = trial["decision"]["card"]["decision_preferences"]["candidate_action_ids"]
            self.assertIn(trial["decision"]["decision"]["action_id"], expected)

    def test_timeout_retries_with_same_input_and_checkpoints_completed_trials(self):
        response = {"message": {"content": '{"action_id":"fulfill:P0007","message":"","reason":"A reason."}'}}
        with TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            args = ["social_benchmark", "--backend", "ollama", "--cost-sweep", "--seeds", "17", "--out", str(path)]
            requests = []

            def chat(request):
                requests.append(request)
                if len(requests) == 1:
                    raise RetryableModelError("timeout")
                if len(requests) == 3:
                    checkpointed = json.loads(path.read_text(encoding="utf8"))
                    self.assertEqual(checkpointed["completed_decisions"], 1)
                    self.assertEqual(checkpointed["status"], "running")
                return response

            with (patch("sys.argv", args), patch("decisions.OllamaPolicy.chat", side_effect=chat),
                  patch("society.social_benchmark.sleep"), redirect_stdout(io.StringIO())):
                main()
            report = json.loads(path.read_text(encoding="utf8"))
        self.assertEqual(requests[0], requests[1])
        self.assertEqual(len(requests), 7)
        self.assertEqual(report["completed_decisions"], 6)
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["trials"][0]["request_errors"][0]["error"], "timeout")
        self.assertFalse(report["failures"])

    def test_ollama_distinguishes_timeout_from_connection_failure(self):
        policy = OllamaPolicy(timeout=300)
        for error, expected in ((TimeoutError("timed out"), "300"),
                                (ConnectionResetError("connection reset"), "connection reset")):
            with self.subTest(error=error):
                with patch("decisions.urlopen", side_effect=error):
                    with self.assertRaisesRegex(RetryableModelError, expected):
                        policy.chat({})

    def test_exhausted_case_does_not_stop_sweep_and_resume_retries_only_missing_case(self):
        response = {"message": {"content": '{"action_id":"work","message":"","reason":"A reason."}'}}
        with TemporaryDirectory() as temp:
            original = Path(temp) / "first.json"
            resumed = Path(temp) / "second.json"
            args = ["social_benchmark", "--backend", "ollama", "--cost-sweep", "--seeds", "17", "--out"]
            with (patch("sys.argv", [*args, str(original)]),
                  patch("decisions.OllamaPolicy.chat", side_effect=[RetryableModelError("timeout")] * 3 + [response] * 5),
                  patch("society.social_benchmark.sleep"), redirect_stdout(io.StringIO())):
                with self.assertRaises(SystemExit) as raised:
                    main()
            self.assertEqual(raised.exception.code, 1)
            previous = json.loads(original.read_text(encoding="utf8"))
            self.assertEqual(previous["completed_decisions"], 5)
            self.assertEqual(previous["status"], "incomplete")
            self.assertEqual(len(previous["failures"][0]["request_errors"]), 3)
            with (patch("sys.argv", [*args, str(resumed), "--resume", str(original)]),
                  patch("decisions.OllamaPolicy.chat", return_value=response) as chat,
                  redirect_stdout(io.StringIO())):
                main()
            result = json.loads(resumed.read_text(encoding="utf8"))
            self.assertEqual(json.loads(original.read_text(encoding="utf8")), previous)
        chat.assert_called_once()
        self.assertEqual(result["completed_decisions"], 6)
        self.assertEqual(result["status"], "complete")
        self.assertNotIn("error", result)
        self.assertEqual(result["trials"][1:], previous["trials"])


if __name__ == "__main__":
    unittest.main()
