import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from decisions import RetryableModelError
from run_ashlands import main as run_ashlands
from society.round_summary import RoundSummarizer, extract_digest
from summarize_rounds import main as summarize_report


class RoundSummaryTests(unittest.TestCase):
    def setUp(self):
        self.previous = {"round": 6, "active": 22, "groups": 3, "food": 100}
        self.state = {"round": 7, "active": 18, "groups": 3, "food": 159, "leaders": {"F-IRON": "R05"}}
        self.events = [{"round": 7, "id": f"E{i:03}", "kind": "joint_production", "text": "Joint production."}
                       for i in range(12)]
        self.events += [
            {"round": 7, "id": "E012", "kind": "leader_changed", "actor": "R05", "target": "F-IRON",
             "text": "The Iron Compact elected R05 as leader."},
            {"round": 7, "id": "E013", "kind": "departure", "text": "R04 left the active settlement."},
            {"round": 6, "id": "E014", "kind": "aid", "text": "Prior-round aid."},
        ]

    def test_digest_prioritizes_major_events_and_keeps_complete_counts(self):
        digest = extract_digest(self.state, self.previous, self.events)
        self.assertEqual(len(digest["event_ids"]), 14)
        self.assertEqual(digest["event_counts"]["joint_production"], 12)
        self.assertEqual(digest["changes"]["active"], -4)
        self.assertEqual(digest["highlight_event_ids"][0], "E012")
        self.assertEqual(len(digest["highlight_event_ids"]), 8)
        self.assertNotIn("E014", digest["event_ids"])
        self.assertIn("joint production=12", digest["facts"][1]["text"])
        self.assertIn("individual examples provided", digest["facts"][1]["text"])

    def test_model_receives_only_bounded_facts_and_returns_cited_points(self):
        calls = []

        def chat(request):
            calls.append(request)
            return {"message": {"content": json.dumps({
                "headline": "A new leader", "points": [
                    {"text": "R05 became the Iron Compact leader.", "evidence_ids": ["E012"]}
                ]
            })}, "prompt_eval_count": 100, "eval_count": 25}

        result = RoundSummarizer("test", chat).summarize(self.state, self.previous, self.events)
        self.assertEqual(result["source"], "model")
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0]["think"])
        facts = json.loads(calls[0]["messages"][1]["content"])["facts"]
        self.assertEqual(len(facts), 10)
        self.assertNotIn("E014", [fact["id"] for fact in facts])
        self.assertEqual(result["model_usage"]["input_tokens"], 100)

    def test_unknown_evidence_and_timeout_fall_back_without_raising(self):
        invalid = {"message": {"content": json.dumps({
            "headline": "Fabricated event", "points": [{"text": "Something happened.", "evidence_ids": ["unknown"]}]
        })}}
        untranslated = {"message": {"content": json.dumps({
            "headline": "领导权更替", "points": [{"text": "A new leader.", "evidence_ids": ["E012"]}]
        })}}
        for response in (invalid, untranslated, RetryableModelError("timeout")):
            with self.subTest(response=response):
                with patch("decisions.OllamaPolicy.chat", side_effect=[response]) as chat:
                    result = RoundSummarizer("test", chat).summarize(self.state, self.previous, self.events)
                self.assertEqual(result["source"], "program")
                self.assertIsNotNone(result["error"])
                self.assertEqual(result["narration"]["points"][1]["evidence_ids"], ["E012"])

    def test_empty_round_still_gets_state_summary(self):
        result = RoundSummarizer().summarize({"round": 1, "active": 2}, None, [])
        self.assertEqual(result["narration"]["points"], [
            {"text": "End of round: 2 active residents.", "evidence_ids": ["R001:STATE"]}
        ])

    def test_offline_cli_and_live_report_record_round_summaries(self):
        with TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            source = Path(temp) / "report.json"
            source.write_text(json.dumps({"rounds": [self.previous, self.state], "events": self.events}), encoding="utf8")
            output = Path(temp) / "summary.json"
            self.assertEqual(summarize_report([str(source), "--round", "7", "--out", str(output)]), 0)
            data = json.loads(output.read_text(encoding="utf8"))
            self.assertEqual(len(data["round_summaries"]), 1)
            self.assertEqual(data["round_summaries"][0]["digest"]["changes"]["active"], -4)
            run = Path(temp) / "live.json"
            self.assertEqual(run_ashlands(["--backend", "script", "--agents", "2", "--rounds", "2",
                                           "--out", str(run), "--no-codex"]), 0)
            self.assertEqual([item["round"] for item in json.loads(run.read_text(encoding="utf8"))["round_summaries"]], [1, 2])
