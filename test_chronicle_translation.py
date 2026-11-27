import json
import unittest

from society.chronicle import build_chronicle, render_chronicle
from society.chronicle_translation import event_zh, translate_summaries
from society.round_summary import RoundSummarizer


class ChronicleTranslationTests(unittest.TestCase):
    def setUp(self):
        self.state = {"round": 7, "active": 18, "groups": 3}
        self.events = [{"round": 7, "id": "E001", "kind": "leader_changed", "actor": "R05",
                        "target": "F-IRON", "text": "The Iron Compact elected R05 as leader."}]
        self.summary = RoundSummarizer().summarize(self.state, None, self.events)
        self.summary["source"] = "model"

    def test_chinese_translation_keeps_original_narration_and_evidence(self):
        original = json.loads(json.dumps(self.summary))
        received = []

        def chat(request):
            received.append(request)
            return {"message": {"content": json.dumps({"translations": [{
                "round": 7, "headline": "领导权更替",
                "points": ["本轮结束：18名活跃居民、3个组织。", "The Iron Compact 选出 R05 担任领导者。"],
            }]})}}

        translated, = translate_summaries([self.summary], "test", chat)
        self.assertEqual(self.summary, original)
        self.assertEqual(translated["narration"], original["narration"])
        self.assertEqual(translated["translation_zh"]["source"], "model")
        self.assertEqual([point["evidence_ids"] for point in translated["translation_zh"]["points"]],
                         [point["evidence_ids"] for point in original["narration"]["points"]])
        self.assertIn("The Iron Compact elected R05", received[0]["messages"][1]["content"])
        self.assertTrue(received[0]["messages"][0]["content"].isascii())
        self.assertIn("铁契争夺派", translated["translation_zh"]["points"][1]["text"])

    def test_numeric_mismatch_uses_factual_chinese_fallback(self):
        response = {"message": {"content": json.dumps({"translations": [{
            "round": 7, "headline": "领导权更替",
            "points": ["本轮结束：19名活跃居民、3个组织。", "铁契争夺派选出 R05 担任领导者。"],
        }]})}}
        translated, = translate_summaries([self.summary], "test", lambda request: response)
        self.assertEqual(translated["translation_zh"]["source"], "program")
        self.assertIn("18", translated["translation_zh"]["points"][0]["text"])
        self.assertEqual(translated["translation_zh"]["points"][1]["evidence_ids"], ["E001"])
        self.assertIsNotNone(translated["translation_zh"]["error"])

    def test_known_event_translates_and_unknown_event_preserves_source(self):
        self.assertEqual(event_zh(self.events[0]), "铁契争夺派 选出 R05 担任领导者。")
        custom = {"kind": "custom", "text": "A custom event with 12 units."}
        self.assertIn(custom["text"], event_zh(custom))

    def test_html_contains_both_languages_and_a_single_evidence_anchor(self):
        report = {"scenario": "The Ashlands", "rounds": [self.state], "events": self.events,
                  "round_summaries": [self.summary]}
        html = render_chronicle(report, build_chronicle(report, "running"))
        self.assertIn('id="lang-en"', html)
        self.assertIn('id="lang-zh"', html)
        self.assertIn("末日", event_zh({"kind": "alliance_joined", "actor": "R02",
                                       "target": "F-MUTUAL", "text": "R02 joined F-MUTUAL."}))
        self.assertIn("铁契争夺派", html)
        self.assertIn("The Iron Compact elected R05 as leader.", html)
        self.assertEqual(html.count('id="event-E001"'), 1)
        self.assertIn('sessionStorage', html)
        self.assertIn("setLanguage(language)", html)
