import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import torch

from agents import Action, ActionOutcome, Decision, Turn

from . import long_horizon
from .long_horizon import atomic_json, read_json, run, settled_rounds
from .long_horizon_analysis import aggregate, matched_panel, replay_memory, select_panel
from .model import Ranker
from .run import Policies


class JournalTests(unittest.TestCase):
    def setUp(self):
        torch.set_num_threads(1)
        torch.manual_seed(17)
        self.model = Ranker().eval().requires_grad_(False)

    def test_checkpoint_counts_include_all_settled_rounds(self):
        world = SimpleNamespace(tick=1, rounds=[], events=[], relationship_updates=[],
                                residents={"R01": SimpleNamespace(relationships={})}, active=lambda: ["R01"])
        world.report = lambda: {"rounds": world.rounds}
        policy = SimpleNamespace(bank=None, trace=[], update_times=[], routed_turn=None,
                                 prepare=lambda _: None, stats=lambda: {})
        action = Action("wait", "Wait", 0, "wait")

        def choose(turn, role):
            policy.trace.append({"round": turn.round_number, "resident": turn.resident_id, "role": role,
                                 "backend": "deterministic", "action_kind": "wait", "wall_seconds": 0,
                                 "legal": True, "legal_first_pass": True,
                                 "grounding": {"flag": "feasible", "score": 2}})
            return Decision(action.id)

        def advance(residents, _):
            count = (2, 1, 3)[world.tick - 1]
            turns = [Turn(f"R{i:02}", "{}", (action,), world.tick) for i in range(1, count + 1)]
            choices = residents.collect(turns)
            residents.settle({actor: ActionOutcome(choice.action_id, "applied") for actor, choice in choices.items()})
            world.rounds.append({"round": world.tick})
            world.tick += 1

        policy.choose, world.advance = choose, advance
        with (tempfile.TemporaryDirectory() as tmp, patch.object(long_horizon, "load_world", return_value=world),
              patch.object(long_horizon, "Policies", return_value=policy),
              patch.object(long_horizon, "frames", return_value={})):
            directory = Path(tmp)
            phases = []

            def record_phase(phase):
                phases.append((phase, len(settled_rounds(directory))))

            self.assertTrue(run("D", directory, None, {}, horizon=3, checkpoints=(2, 3), on_phase=record_phase))
            self.assertEqual(phases, [("game", 0), (None, 3)])
            self.assertEqual([len(row["decisions"]) for row in settled_rounds(directory)], [2, 1, 3])
            for number, expected in ((2, 3), (3, 6)):
                with self.subTest(round=number):
                    summary = read_json(directory / f"checkpoint-{number:03}.json")["cumulative_summary"]
                    self.assertEqual(summary["decisions"], expected)
                    self.assertEqual(summary["legal_final"], expected)

    def test_larger_horizon_leaves_the_first_rounds_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            short, long = Path(tmp) / "short", Path(tmp) / "long"
            self.assertTrue(run("D", short, self.model, {}, horizon=2, checkpoints=(2,)))
            self.assertTrue(run("D", long, self.model, {}, horizon=4, checkpoints=(2, 4)))
            self.assertEqual(read_json(short / "checkpoint-002.json")["world_sha256"],
                             read_json(long / "checkpoint-002.json")["world_sha256"])
            for a, b in zip(settled_rounds(short), settled_rounds(long)):
                self.assertEqual(a["timeline"], b["timeline"])
                for left, right in zip(a["decisions"], b["decisions"]):
                    self.assertEqual(left["source_card"], right["source_card"])
                    self.assertEqual(left["selected"], right["selected"])

    def test_resume_verifies_settled_rounds_and_preserves_interrupted_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            interrupted, uninterrupted = Path(tmp) / "interrupted", Path(tmp) / "full"
            original, seen = Policies.choose, 0

            def choose(policy, turn, role):
                nonlocal seen
                if turn.round_number == 3:
                    seen += 1
                    if seen == 2:
                        raise KeyboardInterrupt
                return original(policy, turn, role)

            with patch.object(Policies, "choose", choose):
                self.assertFalse(run("D", interrupted, self.model, {}, horizon=4, checkpoints=(2, 4)))
            self.assertEqual(len(settled_rounds(interrupted)), 2)
            attempt = interrupted / "attempt-003-01.jsonl"
            original_partial = attempt.read_bytes()
            self.assertEqual(len(original_partial.splitlines()), 1)
            self.assertEqual(read_json(interrupted / "progress.json")["status"], "interrupted")
            self.assertTrue(run("D", interrupted, self.model, {}, resume=True, horizon=4, checkpoints=(2, 4)))
            self.assertTrue(run("D", uninterrupted, self.model, {}, horizon=4, checkpoints=(2, 4)))
            self.assertEqual(attempt.read_bytes(), original_partial)
            self.assertTrue((interrupted / "attempt-003-02.jsonl").is_file())
            self.assertEqual([x["world_sha256"] for x in settled_rounds(interrupted)],
                             [x["world_sha256"] for x in settled_rounds(uninterrupted)])
            self.assertEqual(read_json(interrupted / "memory-004.json"), read_json(uninterrupted / "memory-004.json"))

    def test_analysis_replays_scores_and_differentiates_missing_horizon(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "run"
            self.assertTrue(run("D", directory, self.model, {}, horizon=3, checkpoints=(3,)))
            journal = settled_rounds(directory)
            self.assertEqual(aggregate(directory, journal, 3)["checkpoint_status"], "reached")
            self.assertEqual(aggregate(directory, journal, 30)["checkpoint_status"], "pending")
            diagnostic, _ = replay_memory(journal, self.model)
            expected = sum(r["summary"]["routes"]["cfc"] for r in journal)
            self.assertEqual(len(diagnostic["delegates"]), expected)
            self.assertTrue(all(not d["top_changed"] for d in diagnostic["delegates"] if d["round"] == 1))
            selected = select_panel({"A": journal, "D": journal})
            self.assertLessEqual(len(selected), 3)
            self.assertTrue(all(item[0] == "early" and item[2]["backend"] == "cfc" for item in selected))

    def test_blocked_panel_preserves_d_context_without_more_model_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            self.assertTrue(run("D", output / "D", self.model, {}, horizon=3, checkpoints=(3,)))
            (output / "A").mkdir()
            atomic_json(output / "A" / "progress.json", {"status": "failed", "error": {"message": "timed out"}})
            with patch.object(Policies, "choose", side_effect=AssertionError("Do not retry blocked generation")):
                matched_panel(output, {"A": [], "D": settled_rounds(output / "D")}, self.model)
            panel = read_json(output / "panel.json")
            self.assertEqual(panel["planned_cases"], 1)
            self.assertEqual(panel["entries"][0]["A_status"], "skipped_after_episode_failure")
            self.assertEqual(sum(role["attempts"] for role in panel["new_A_model_calls"].values()), 0)
