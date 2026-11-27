import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from agents import has_non_latin_letters
from decisions import SCHEMA_RETRY_FEEDBACK, RetryableModelError

from . import cfc_data, ollama_cards


class FrozenCardsTests(unittest.TestCase):
    def test_fixture_preserves_production_card_and_legal_actions(self):
        fresh = json.loads(json.dumps(ollama_cards.capture_cards()))
        frozen = json.loads(ollama_cards.FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(fresh, frozen)
        self.assertEqual({row["id"] for row in frozen["cards"]}, {
            f"{role}-{level}" for role in ("council", "resident") for level in ("low", "medium", "high")})
        for card in frozen["cards"]:
            with self.subTest(card=card["id"]):
                turn = ollama_cards.unpack(card)
                self.assertFalse(has_non_latin_letters(card["prompt"] + turn.card))
                policies = [ollama_cards.provider(model, card["prompt"], 20)
                            for model in (ollama_cards.GEMMA, ollama_cards.COMPACT)]
                requests = [policy.build_request(turn) for policy in policies]
                for request in requests:
                    request.pop("model")
                self.assertEqual(*requests)
                self.assertEqual(requests[0]["format"]["properties"]["action_id"]["enum"],
                                 [action["id"] for action in json.loads(turn.card)["actions"]])

    def test_production_schema_retry_and_token_counts(self):
        card = ollama_cards.capture_cards()["cards"][0]
        turn = ollama_cards.unpack(card)
        policy = ollama_cards.provider(ollama_cards.COMPACT, card["prompt"], 20)
        prompts = []

        def reply(body):
            prompts.append(body["messages"][0]["content"])
            action = "illegal" if len(prompts) == 1 else turn.actions[0].id
            return {"message": {"content": json.dumps({"action_id": action, "reason": "Preserve reserves.",
                                                       "message": ""})}, "eval_count": 17}

        with patch.object(policy, "chat", side_effect=reply):
            row = ollama_cards.sample(policy, turn)
        self.assertEqual(prompts, [card["prompt"], f"{card['prompt']}\n{SCHEMA_RETRY_FEEDBACK}"])
        self.assertEqual([attempt["status"] for attempt in row["attempts"]], ["invalid", "valid"])
        counts = ollama_cards.summarize([row])
        self.assertEqual([counts[key] for key in ("valid_first_pass", "valid_final", "retries",
                                                  "generated_tokens_total")], [0, 1, 1, 34])
        self.assertEqual(counts["wall_p95_seconds"], row["wall_seconds"])

    def test_transport_timeout_is_distinct_from_schema_failure(self):
        card = ollama_cards.capture_cards()["cards"][0]
        policy = ollama_cards.provider(ollama_cards.COMPACT, card["prompt"], 20)

        def timeout(_):
            raise RetryableModelError("timeout") from URLError(TimeoutError())

        with patch.object(policy, "chat", side_effect=timeout):
            row = ollama_cards.sample(policy, ollama_cards.unpack(card))
        counts = ollama_cards.summarize([row])
        self.assertEqual((counts["timeout"], counts["invalid"], counts["retries"]), (2, 0, 1))
        self.assertIsNone(counts["generated_tokens_total"])

    def test_unavailable_preflight_leaves_no_measurements(self):
        with patch.object(ollama_cards, "get_ollama", side_effect=URLError(PermissionError())):
            report = ollama_cards.benchmark(ollama_cards.FIXTURE, [ollama_cards.GEMMA], 20, None)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["models"], {})

    def test_benchmark_records_responses_and_loaded_memory(self):
        model = ollama_cards.COMPACT
        metadata = {"name": model, "digest": "fixture", "size": 100}
        memory = {"name": model, "size": 200, "size_vram": 120}
        endpoints = {"tags": {"models": [metadata]}, "version": {"version": "fixture"},
                     "ps": {"models": [memory]}}

        def reply(_, body):
            if not body["messages"]:
                return {}
            action = body["format"]["properties"]["action_id"]["enum"][0]
            return {"message": {"content": json.dumps({"action_id": action, "reason": "Preserve resources.",
                                                       "message": ""})}, "eval_count": 12}

        with (patch.object(ollama_cards, "get_ollama", side_effect=endpoints.__getitem__),
              patch.object(ollama_cards.OllamaPolicy, "chat", autospec=True, side_effect=reply),
              redirect_stdout(io.StringIO())):
            report = ollama_cards.benchmark(ollama_cards.FIXTURE, [model], 20, None)
        entry = report["models"][model]
        self.assertEqual(report["status"], "measured")
        self.assertEqual(entry["memory"], [memory])
        self.assertEqual(entry["summary"]["valid_first_pass"], 6)
        self.assertEqual(entry["summary"]["generated_tokens_total"], 72)
        self.assertEqual(entry["by_role"]["council"]["cards"], 3)

    def test_smoke_settles_with_resident_and_council_delegates(self):
        def reply(_, body):
            legal = body["format"]["properties"]["action_id"]["enum"]
            return {"message": {"content": json.dumps({"action_id": legal[0], "reason": "For the settlement.",
                                                       "message": ""})}}

        with patch.object(ollama_cards.OllamaPolicy, "chat", autospec=True, side_effect=reply):
            report = ollama_cards.smoke(ollama_cards.COMPACT, 20)
        self.assertEqual((report["status"], report["rounds_settled"]), ("passed", 1))
        self.assertEqual({row["role"] for row in report["rows"]}, {"resident", "council"})
        self.assertGreater(report["scripted_residents"], 0)


class SyntheticDataTests(unittest.TestCase):
    def test_splits_are_seeded_disjoint_and_bounded(self):
        train, heldout = cfc_data.datasets()
        self.assertEqual((train, heldout), cfc_data.datasets())

        def patterns(sequences):
            return {tuple(event.direction for event in events) for _, events in sequences}

        cases = tuple(cfc_data.probes().values())
        self.assertEqual((len(patterns(train)), len(patterns(heldout))), (288, 96))
        self.assertFalse(patterns(train) & patterns(heldout))
        self.assertFalse((patterns(train) | patterns(heldout)) & patterns(cases))
        for profile, events in (*train, *heldout, *cases):
            self.assertTrue(all(0 <= value <= 1 for row in cfc_data.teacher(profile, events) for value in row))
            self.assertTrue(all(a.hour < b.hour for a, b in zip(events, events[1:])))

    def test_real_ashlands_updates_and_time_independence(self):
        cases = cfc_data.probes()

        def trace(name):
            return cfc_data.baseline(*cases[name])[0]

        broken = trace("broken_promises")
        stable = trace("stable_cooperation")
        recovery = trace("recovery")
        self.assertEqual((broken[1]["integrity"], broken[2]["integrity"]), (1.3, 1.22))
        self.assertEqual((broken[-1]["trust"], stable[-1]["trust"]), (0, 1))
        self.assertGreater(recovery[-1]["trust"], recovery[3]["trust"])
        self.assertLess(trace("high_adaptability")[3]["integrity"], trace("low_adaptability")[3]["integrity"])
        self.assertEqual(trace("breaks_first")[-1], trace("breaks_late")[-1])
        self.assertEqual(trace("unseen_short_gap"), trace("unseen_long_gap"))
        self.assertNotEqual(cfc_data.teacher(*cases["unseen_short_gap"])[-1],
                            cfc_data.teacher(*cases["unseen_long_gap"])[-1])


@unittest.skipUnless(all(find_spec(name) for name in ("torch", "numpy", "ncps")),
                     "requires optional PyTorch, NumPy and ncps")
class CfCTests(unittest.TestCase):
    def test_batch_matches_interleaved_steps_and_uses_real_elapsed_time(self):
        import torch
        from .cfc_model import AgentMemory, SocialCfC, tensors

        torch.manual_seed(17)
        model = SocialCfC().eval()
        cases = cfc_data.probes()
        sequences = [cases["unseen_short_gap"], cases["unseen_long_gap"]]
        features, gaps, _ = tensors(sequences)
        with torch.inference_mode():
            expected = model(features, gaps)
        bank = AgentMemory(model)
        for index, (left, right) in enumerate(zip(sequences[0][1], sequences[1][1])):
            for agent, event in enumerate((left, right)):
                output = bank.observe(str(agent), sequences[agent][0], event)
                torch.testing.assert_close(torch.tensor(output), expected[agent, index])
        self.assertFalse(torch.equal(expected[0, -1], expected[1, -1]))
        with self.assertRaises(ValueError):
            bank.observe("0", sequences[0][0], replace(left, hour=0))

    def test_training_and_checkpoint_resume(self):
        import torch
        from .cfc_model import AgentMemory, SocialCfC, fit, tensors
        from .cfc_poc import persistence

        torch.set_num_threads(1)
        torch.manual_seed(17)
        train, test = cfc_data.datasets()
        model = SocialCfC()
        metrics = fit(model, tensors(train), tensors(test), 17)
        self.assertLess(metrics["trained_train_mse"], metrics["initial_train_mse"])
        self.assertLess(metrics["trained_heldout_mse"], metrics["initial_heldout_mse"])
        with tempfile.TemporaryDirectory() as directory:
            result = persistence(model, SocialCfC, AgentMemory, cfc_data.probes(), torch, Path(directory))
        self.assertEqual(result["agents"], 20)
        self.assertEqual(result["distinct_vectors_before_resume"], 2)
        self.assertLessEqual(result["max_resume_output_delta"], 1e-7)
        self.assertGreater(result["max_fresh_state_output_delta"], 0)
        self.assertTrue(result["weights_unchanged_during_persistence_demo"])
