"""Regression tests for the isolated game-policy experiment."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import torch

from experiments.logic_benchmark import grade
from society.decision_features import DecisionContext, V2

from .adapters import fictional_card, old_card, rain_forecasts, station_facts
from .evaluate import read
from .freeze import HERE, ROOT, cards
from .game import FEATURE_COUNT, Game, Move, encode, plan, search
from .model import LearnedMemory, LifeRanker, ThoughtRanker, rank
from .pressure import hashes, run


class GameRulesTests(unittest.TestCase):
    def test_promises_do_not_satisfy_preconditions_and_stock_must_be_paid(self):
        moves = (Move("wait"), Move("gather", gain=3), Move("build", cost=3, completes=1, once=1),
                 Move("deliver", requires=1, completes=2, once=2))
        setup = Game(0, 3, 0, 1, (0, 9, 0, 0, 0), moves)
        self.assertEqual(setup.menu(), ("wait", "gather"))
        self.assertEqual(search(setup, 3), {"wait": 0, "gather": 9})
        self.assertEqual(search(setup, 2), {"wait": 0, "gather": 0})
        self.assertEqual(replace(setup, done=1).menu(), ("wait", "gather", "deliver"))
        with self.assertRaises(ValueError):
            search(setup, 5)

    def test_uncertain_scheduled_worker_does_not_justify_a_gamble(self):
        game = Game(2, 2, 0, 0, (0, 8, 3, 0, 0),
                    (Move("wait"), Move("repair", completes=1, rounds=1), Move("evade", completes=4, rounds=1)),
                    scheduled=Move("conditional", requires=1, completes=2 | 4, rounds=2, uncertain=True))
        picked, report = plan(game, 2, dict.fromkeys(game.menu(), 0.))
        self.assertIsNone(picked)
        self.assertEqual(report["projected_scores"]["repair"], 0)
        self.assertEqual(report["projected_scores_if_eligible"]["repair"], 11)
        self.assertEqual(plan(game, 1, dict.fromkeys(game.menu(), 0.))[0], "evade")

    def test_planner_uses_preference_for_ties_and_keeps_the_original_menu(self):
        game = Game(1, 1, 0, 0, (0,) * 5, (Move("a", reward=2), Move("b", reward=2), Move("z", reward=1)))
        self.assertEqual(plan(game, 2, {"a": 0., "b": 1., "z": 100.})[0], "b")
        self.assertEqual(plan(game, 2, {"b": 0., "a": 0., "z": 100.})[0], "a")
        with self.assertRaises(ValueError):
            plan(game, 2, {"outside-menu": 0.})

    def test_frozen_independent_answers_match_every_full_horizon_projection(self):
        frozen = read(HERE / "fixtures.json")["cases"]
        self.assertEqual(json.loads(json.dumps(list(cards()))), frozen)
        self.assertEqual(len(frozen), 72)
        for row in frozen:
            game = Game.load(row["game"])
            self.assertEqual(row["scores"], search(game, 4), row["id"])
            self.assertEqual(tuple(row["menu"]), game.menu())

    def test_features_ignore_action_names_and_change_on_actual_facts(self):
        game = Game.load(read(HERE / "fixtures.json")["cases"][0]["game"])
        aliases = replace(game, moves=tuple(replace(move, key="alias_" + move.key) for move in game.moves))
        expected = encode(game, game.menu())
        self.assertEqual(len(expected[0]), FEATURE_COUNT)
        self.assertEqual(expected, encode(aliases, aliases.menu()))
        self.assertNotEqual(expected, encode(replace(game, promised=0), game.menu()))
        self.assertNotEqual(expected, encode(replace(game, left=game.left + 1), game.menu()))

    def test_old_cards_preserve_the_legal_menu_and_observation_scope(self):
        entries = read(ROOT / "experiments/logic_benchmark_run/fixtures.json")["cases"]
        supported = 0
        for row in entries:
            card, _, candidates, game = old_card(row["card_text"])
            self.assertEqual([item.action_id for item in candidates], row["menu"])
            if row["cohort"] != "station":
                result = {"action_id": row["menu"][0], **rain_forecasts(card)}
                marks = grade(row, result)
                self.assertTrue(marks["earliest"] and marks["alone"])
                self.assertIsNone(marks["evidence"])
                continue
            choice, projections = plan(game, 4, dict.fromkeys(row["menu"], 0.))
            supported += choice is not None
            if choice is not None:
                self.assertIn(choice, row["objective"]["accepted"])
            facts = station_facts(card, projections)
            self.assertEqual(facts["record_scope"], row["expected"]["record_scope"])
            self.assertEqual(facts["calibration_cost"], row["expected"]["calibration_cost"])
        self.assertEqual(supported, 2)


class MemoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cls.path = Path(cls.directory.name)
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(71)
            torch.save(LifeRanker(32).state_dict(), cls.path / "life-32.pt")
            torch.save(ThoughtRanker(32).state_dict(), cls.path / "task-iterative.pt")

    def test_transient_steps_never_advance_life_or_modify_another_resident(self):
        memory = LearnedMemory("iterative", self.path)
        row = read(HERE / "fixtures.json")["cases"][0]
        game = Game.load(row["game"])
        context, menu = fictional_card(game, row["menu"])
        late = DecisionContext(81, 81., context.features, V2)
        memory.observe("early", context)
        memory.observe("late", late)
        self.assertTrue(torch.equal(memory.states["early"].hidden, memory.states["late"].hidden))
        before = memory.export()
        one = rank(memory, "late", late, menu, game, 1)
        sixteen = rank(memory, "late", late, menu, game, 16)
        self.assertNotEqual(one[1]["game_values"], sixteen[1]["game_values"])
        self.assertEqual(sixteen, rank(memory, "late", late, menu, game, 16))
        self.assertEqual(memory.export(), before)
        with self.assertRaises(ValueError):
            memory.observe("late", late)

    def test_wider_life_state_roundtrip(self):
        memory = LearnedMemory("iterative", self.path)
        context = DecisionContext(2, 2., (.4,) * 16, V2)
        memory.observe("a", context)
        saved = memory.export()
        memory.states.clear()
        memory.restore(saved, {"a": (2, 2.)}, 1)
        self.assertEqual(saved, memory.export())
        with self.assertRaises(ValueError):
            memory.restore(saved, {"a": (1, 1.)}, 1)

    def test_compact_journal_replays_unmodified_pressure_engine(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            initial = run(root / "initial", "v2", None, 2)
            replay = run(root / "repeat", "v2", None, 2)
            self.assertEqual(hashes(root / "initial"), hashes(root / "repeat"))
            self.assertEqual(initial["boundary"], replay["boundary"])
            self.assertEqual(initial["completed_rounds"], 2)
            self.assertEqual(initial["llm_calls"], 0)
            self.assertEqual(initial["trait_changes"].get("cap_violations", 0), 0)
            self.assertEqual(initial["decisions"].get("invalid", 0), 0)
            for line in (root / "initial" / "rounds.jsonl").read_text(encoding="utf-8").splitlines():
                entry = json.loads(line)
                self.assertLessEqual(entry["round"]["active"] + entry["reserved_population"], 50)


if __name__ == "__main__":
    unittest.main()
