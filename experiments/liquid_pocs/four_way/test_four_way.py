import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import torch

from agents import Decision
from decisions import OllamaPolicy
from run_ashlands_live import load_world

from ..cfc_data import probes
from ..ollama_cards import FIXTURE, capture_cards, unpack
from .ashlands import Choices, frames
from .data import candidate, samples
from .model import Frame, MemoryBank, Ranker
from .run import GAME_SEEDS, Policies, ranking, run_episode


class FourWayTests(unittest.TestCase):
    def setUp(self):
        torch.set_num_threads(1)
        torch.manual_seed(17)
        self.model = Ranker()

    def frame(self, time, direction=0):
        return Frame(time, (0.7, 0.6, 0.5, 0.8, 0.0, 0.0, direction, 0.6, 0.4, 0.8), (0.5, 0.5))

    def test_candidate_permutation_and_unseen_ids_with_variable_width(self):
        bank = MemoryBank(self.model)
        bank.observe("actor", self.frame(1))
        options = {f"unfamiliar:{i}": candidate(food=i / 20, exposure=(i % 3) / 3) for i in range(17)}
        for joint in (False, True):
            def scores(rows):
                return dict(zip(rows, bank.scores("actor", list(rows.values()), joint=joint)))

            expected = scores(options)
            permuted = scores(dict(reversed(list(options.items()))))
            self.assertEqual(expected, permuted)
            self.assertEqual(ranking(expected), ranking(permuted))
            first = next(iter(options))
            self.assertEqual(scores({first: options[first]})[first], expected[first])
            self.assertEqual(ranking(dict.fromkeys(["new-b", "new-a"], 0.0)), ["new-a", "new-b"])

    def test_agent_state_is_independent_time_sensitive_and_frozen(self):
        bank, alone = MemoryBank(self.model), MemoryBank(self.model)
        original = {key: param.detach().clone() for key, param in self.model.state_dict().items()}
        bank.observe("a", self.frame(1, 1))
        lone = alone.observe("a", self.frame(1, 1))
        bank.observe("b", self.frame(1, -1))
        self.assertEqual(bank.psychology("a"), lone)
        self.assertEqual(bank.observe("a", self.frame(2, 0)), alone.observe("a", self.frame(2, 0)))
        alone.observe("b", self.frame(1, -1))
        self.assertNotEqual(bank.observe("b", self.frame(2, 0)), alone.observe("b", self.frame(6, 0)))
        with self.assertRaises(ValueError):
            bank.observe("a", self.frame(2))
        self.assertTrue(all(torch.equal(original[k], p) for k, p in self.model.state_dict().items()))

    def test_training_samples_are_seeded_and_candidate_counts_vary(self):
        cases = list(probes().values())[:2]
        left, right = samples(cases, 123), samples(cases, 123)
        self.assertTrue(all(torch.equal(a, b) for a, b in zip(left, right)))
        counts = left[-1].sum(-1)
        self.assertGreater(len(counts.unique()), 1)
        self.assertTrue(torch.isfinite(left[-2]).all())

    def test_prior_memory_visibility_and_same_round_exclusion(self):
        world = load_world("ashlands", 61)
        world.emit("betrayal", "R02", "F-MUTUAL", "R02 took reserve food despite having food.", audience=("R01",))
        self.assertEqual(frames(world)["R01"][1], [])
        world.tick += 1
        rows = frames(world)
        self.assertEqual(rows["R01"][0].features[6], -1)
        self.assertEqual(rows["R03"][0].features[6], 0)
        self.assertEqual(len(rows["R01"][1]), 1)

    def test_frozen_fixture_and_a_b_requests_preserve_schema_candidates_and_card(self):
        fixed = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(fixed, json.loads(json.dumps(capture_cards())))
        item = next(row for row in fixed["cards"] if row["id"] == "resident-high")
        turn = unpack(item)
        world = load_world("ashlands", 17)
        models = {"C": self.model, "D": self.model}
        rows = frames(world)
        requests = []

        def reply(_, body):
            requests.append(body)
            return {"message": {"content": json.dumps({"action_id": turn.actions[0].id,
                                                       "message": "", "reason": "Share available food."})}}

        with patch.object(OllamaPolicy, "chat", autospec=True, side_effect=reply):
            for mode in "ABD":
                policies = Policies(world, 17, mode, models)
                policies.prepare(rows)
                decision = policies.choose(turn, "resident", frozen=True)
                self.assertIsNotNone(turn.action_for(decision))
                if mode == "B":
                    view = policies.psychological_view(turn.resident_id)
                if mode == "D":
                    self.assertEqual(view, policies.psychological_view(turn.resident_id))
                    self.assertEqual(policies.bank.updates, len(rows))
        self.assertEqual(requests[0]["format"], requests[1]["format"])
        self.assertEqual(requests[0]["options"], requests[1]["options"])
        self.assertEqual(requests[0]["messages"][1], requests[1]["messages"][1])
        self.assertTrue(requests[1]["messages"][0]["content"].startswith(requests[0]["messages"][0]["content"]))
        self.assertIn("experimental psychology estimates", requests[1]["messages"][0]["content"])

    def test_independent_grounding_marks_council_no_op(self):
        fixed = json.loads(FIXTURE.read_text(encoding="utf-8"))["cards"]
        turn = unpack(next(card for card in fixed if card["id"] == "council-high"))
        choices = Choices.read(turn)
        self.assertEqual(choices.ground(turn.action_for(Decision("policy:open")))["flag"], "redundant_change")
        self.assertEqual(choices.ground(turn.action_for(Decision("dispute:F-ARK")))["score"], 0)
        self.assertEqual(choices.ground(turn.action_for(Decision("hold")))["score"], 2)

    def test_paired_engine_settlement_and_checkpoint_continue(self):
        models = {"C": self.model, "D": self.model}
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            torch.save(self.model.state_dict(), out / "D_weights.pt")
            results = {mode: run_episode(mode, GAME_SEEDS[0], models, out, out / f"{mode}.json", rounds=1)
                       for mode in "CD"}
            self.assertEqual(results["C"]["initial_world_sha256"], results["D"]["initial_world_sha256"])
            npcs = load_world("ashlands", GAME_SEEDS[0]).npc_ids
            for mode, row in results.items():
                self.assertEqual(len(row["rounds"]), 1)
                self.assertEqual(row["summary"]["legal_first_pass"], 23)
                self.assertEqual(row["summary"]["llm"]["calls"], 0)
                traces = json.loads((out / f"{mode}.json").read_text(encoding="utf-8"))["decisions"]
                self.assertEqual({t["resident"] for t in traces if t["role"] == "resident"
                                  and t["resident"] in npcs and t["backend"] == "deterministic"}, npcs)
                for trace in traces:
                    self.assertIn(trace["selected"]["action_id"], trace["legal_candidates"])
                    self.assertEqual(trace["selected"]["action_id"], trace["settled"]["action_id"])
            checkpoint = results["D"]["checkpoint"]
            self.assertEqual(checkpoint["max_output_delta"], 0)
            self.assertEqual(checkpoint["resumed_agents"], checkpoint["identical_rankings"])
            self.assertTrue(checkpoint["weights_unchanged"])
