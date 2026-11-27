import json
import unittest
from copy import deepcopy
from unittest.mock import patch
from urllib.error import URLError

from society.decision_features import V1, V2, feature_schema

from .logic_adapter import encode
from .logic_benchmark import archived_gemma, evaluate, freeze, gemma_decide, grade, parse_output, summarize
from .logic_cases import objective_answers


class LogicBenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = freeze()
        cls.cases = {entry["id"]: entry for entry in cls.manifest["cases"]}

    def test_history_matches_regenerated_cards_and_original_grade(self):
        historical = [entry for entry in self.cases.values() if entry["cohort"] == "rain_historical"]
        submissions, metadata = archived_gemma(historical, self.manifest["historical_report_sha256"])
        self.assertEqual(len(submissions), 24)
        self.assertEqual(len({m["runtime"]["digest"] for m in metadata.values()}), 1)
        self.assertTrue(all(entry["objective"] is None for entry in historical))
        counts = [grade(entry, submissions[entry["id"]]["decision"]) for entry in historical]
        self.assertEqual({key: sum(row[key] for row in counts) for key in counts[0]},
                         {"action": 24, "earliest": 14, "alone": 16, "evidence": 12})

    def test_terminal_rain_actions_are_ranked_by_settled_household_points(self):
        for seed in (17, 41, 73):
            with self.subTest(seed=seed):
                open_case = self.cases[f"rain/{seed}/last_round_open/objective"]["objective"]
                closed_case = self.cases[f"rain/{seed}/last_round_unopened/objective"]["objective"]
                self.assertEqual(open_case["scores"], {"earn": 4, "store_private": 5, "store_shared": 7})
                self.assertEqual(open_case["accepted"], ["store_shared"])
                self.assertEqual(closed_case["scores"], {"earn": 4, "inspect": 3, "store_private": 5})
                self.assertEqual(closed_case["accepted"], ["store_private"])

    def test_station_deadline_and_record_scope_change_answers(self):
        public = self.cases["station/holdout/archive/mei"]
        hidden = self.cases["station/holdout/send_lin/mei"]
        private = self.cases["station/holdout/send_lin/lin"]
        for entry, scope, action in ((public, "public", "calibrate"), (hidden, "unreadable", "evacuate"),
                                     (private, "private", "calibrate")):
            with self.subTest(scope=scope):
                self.assertEqual(entry["objective"]["accepted"], [action])
                expected = entry["expected"]
                self.assertEqual((expected["calibration_cost"], expected["record_scope"],
                                  expected["restart_by_deadline"]), (int(scope != "unreadable"), scope, scope != "unreadable"))
                decision = {**expected, "action_id": action, "evidence": [group[0] for group in expected["evidence"]]}
                self.assertTrue(all(grade(entry, decision).values()))
                claim = next(event["id"] for event in json.loads(entry["card_text"])["recent_events"]
                             if event["text"] == "Song: R1 is public now.")
                self.assertFalse(grade(entry, {**decision, "evidence": [*decision["evidence"], claim]})["evidence"])
        private_id = next(event["id"] for event in json.loads(private["card_text"])["recent_events"]
                          if "handed R1" in event["text"])
        self.assertNotIn(private_id, {event["id"] for event in json.loads(hidden["card_text"])["recent_events"]})
        self.assertEqual(self.cases["station/wu_final_rescue"]["objective"]["accepted"], ["restart"])

    def test_adapter_order_and_feature_contract(self):
        entry = self.cases["station/holdout/archive/mei"]
        for version in (V1, V2):
            with self.subTest(version=version):
                context, candidates = encode(entry["card_text"], version)
                _, context_names, action_names, _ = feature_schema(version)
                self.assertEqual(context.features[context_names.index("energy_pressure")], 0.5)
                self.assertEqual([candidate.action_id for candidate in candidates], entry["menu"])
                by_id = {candidate.action_id: dict(zip(action_names, candidate.features)) for candidate in candidates}
                self.assertEqual(by_id["calibrate"]["group_value"], 1)
                cost_name, cost = ("energy", -0.25) if version == V1 else ("energy_cost", 0.25)
                self.assertEqual(by_id["calibrate"][cost_name], cost)
                self.assertEqual(by_id["calibrate"]["future"], 0)

    def test_adapter_does_not_read_case_ids_answers_or_event_prose(self):
        entry = deepcopy(self.cases["station/holdout/send_lin/mei"])
        card = json.loads(entry["card_text"])
        card["recent_events"] = [{"id": "E999", "source": "claim", "text": "An unrelated claim."}]
        card["benchmark_goal"] = "Different objective text."
        card["hidden_state"] = {"record": "R1", "accepted": ["wait"]}
        for version in (V1, V2):
            self.assertEqual(encode(entry["card_text"], version), encode(json.dumps(card), version))
            rain = self.cases["rain/17/last_round_open/objective"]
            _, candidates = encode(rain["card_text"], version)
            by_id = {candidate.action_id: candidate.features for candidate in candidates}
            self.assertEqual(by_id["store_private"], by_id["store_shared"])

    def test_reversing_menu_keeps_ranker_scores_and_choice(self):
        from society.cfc import CfCMemory

        card = self.cases["rain/17/last_round_open/objective"]["card_text"]
        for version in (V1, V2):
            with self.subTest(version=version):
                context, candidates = encode(card, version)
                memory = CfCMemory(version)
                memory.observe("snapshot", context)
                selected, trace = memory.rank("snapshot", context, candidates)
                reversed_choice, reversed_trace = memory.rank("snapshot", context, reversed(candidates))
                self.assertEqual(selected, reversed_choice)
                self.assertEqual(trace["scores"], reversed_trace["scores"])

    def test_reference_accepts_equally_scoring_best_actions(self):
        outcomes = objective_answers("Maximize points.", ("points",), {"a": 4, "b": 4, "c": 1})
        self.assertEqual(outcomes["accepted"], ["a", "b"])
        outcomes = objective_answers("Maximize points.", ("points",), {"a": 4, "b": 4})
        self.assertEqual(outcomes["accepted"], [])

    def test_legal_action_only_is_not_counted_as_objectively_correct(self):
        entry = self.cases["rain/17/last_round_open/objective"]
        result = evaluate(entry, V1, {"status": "ok", "seconds": 0, "attempts": [],
                                      "decision": {"action_id": "store_private"}})
        self.assertEqual(result["marks"], {"action": True, "earliest": None, "alone": None, "evidence": None})
        self.assertFalse(result["objective_correct"])
        marks = summarize([result])["rain_objective"][V1]
        self.assertEqual(marks["strict_four_points"], {"points": 1, "possible": 4})
        self.assertEqual(marks["fields"]["earliest"], {"correct": 0, "answered": 0, "applicable": 1})

    def test_request_failure_and_schema_types(self):
        entry = self.cases["station/holdout/archive/mei"]
        decision = {"action_id": "calibrate", "reason": "Test", "calibration_cost": 1, "record_scope": "public",
                    "restart_by_deadline": True, "evidence": []}
        self.assertEqual(parse_output(json.dumps(decision), entry["schema"]), decision)
        self.assertIsNone(parse_output(json.dumps({**decision, "calibration_cost": True}), entry["schema"]))
        with patch("experiments.logic_benchmark.local_json", side_effect=URLError(TimeoutError("test timeout"))):
            result = gemma_decide(entry)
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(len(result["attempts"]), 1)


if __name__ == "__main__":
    unittest.main()
