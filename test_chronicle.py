import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from generate_chronicle import main as generate
from run_ashlands import main as run
from society.chronicle import build_chronicle, ensure_round_summaries, render_chronicle


class ChronicleTests(unittest.TestCase):
    def report(self):
        return {
            "scenario": "<Ashlands>", "requested_rounds": 6,
            "rounds": [{"round": number, "active": 20 - number, "groups": 3} for number in range(1, 7)],
            "events": [
                {"round": 1, "id": "E001", "kind": "alliance_joined", "actor": "R01", "target": "F-ARK",
                 "text": "R01 joined F-ARK."},
                {"round": 6, "id": "E002", "kind": "leader_changed", "actor": "R02", "target": "F-ARK",
                 "text": "R02 became leader."},
                {"round": 6, "id": "E003", "kind": "aid", "actor": "R02", "target": "R01",
                 "text": "<script>alert('not executable')</script>"},
                {"round": 7, "id": "E004", "kind": "departure", "text": "Unsettled round."},
            ],
        }

    def test_chapters_and_milestones_count_only_completed_rounds(self):
        report = self.report()
        chronicle = build_chronicle(report)
        self.assertEqual(chronicle["completed_rounds"], 6)
        self.assertEqual([(chapter["first_round"], chapter["last_round"]) for chapter in chronicle["chapters"]],
                         [(1, 5), (6, 6)])
        self.assertEqual([event["id"] for event in chronicle["milestones"]], ["E001", "E002"])
        self.assertNotIn("departure", chronicle["event_counts"])

    def test_html_has_every_round_and_event_evidence_and_escapes_text(self):
        report = self.report()
        report["round_summaries"] = ensure_round_summaries(report)
        html = render_chronicle(report, build_chronicle(report, "running"))
        for number in range(1, 7):
            self.assertIn(f'id="round-{number}"', html)
        for event_id in ("E001", "E002", "E003"):
            self.assertIn(f'id="event-{event_id}"', html)
        self.assertIn('href="#event-E002"', html)
        self.assertIn('id="fact-R006:STATE"', html)
        self.assertNotIn('id="event-E004"', html)
        self.assertNotIn("<script>alert(", html)
        self.assertIn("&lt;script&gt;alert", html)
        self.assertIn("&lt;Ashlands&gt;", html)
        self.assertIn('http-equiv="refresh"', html)
        self.assertNotIn('http-equiv="refresh"', render_chronicle(report, build_chronicle(report, "finished")))

    def test_offline_chronicle_and_live_runner_print_full_summaries(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "old.json"
            source.write_text(json.dumps(self.report()), encoding="utf8")
            captured = io.StringIO()
            with redirect_stdout(captured):
                self.assertEqual(generate([str(source)]), 0)
            self.assertTrue((root / "old_chronicle.html").is_file())
            self.assertIn("R02 became leader.", captured.getvalue())
            self.assertIn("Major milestones:", captured.getvalue())
            output = root / "live.json"
            captured = io.StringIO()
            with redirect_stdout(captured), patch("run_ashlands.webbrowser.open", return_value=True) as browser:
                self.assertEqual(run(["--backend", "script", "--agents", "2", "--rounds", "2",
                                      "--out", str(output), "--no-codex", "--view"]), 0)
            report = json.loads(output.read_text(encoding="utf8"))
            self.assertEqual(report["chronicle"]["status"], "finished")
            self.assertEqual(report["chronicle"]["completed_rounds"], 2)
            self.assertEqual(len(report["round_summaries"]), 2)
            html = (root / "live_chronicle.html").read_text(encoding="utf8")
            self.assertIn('id="round-2"', html)
            self.assertNotIn('http-equiv="refresh"', html)
            self.assertIn("End of round: 2 active residents", captured.getvalue())
            browser.assert_called_once_with((root / "live_chronicle.html").resolve().as_uri())
