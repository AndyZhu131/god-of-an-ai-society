"""Experimental CPU rankers with independent resident and within-menu state."""

from dataclasses import replace
from pathlib import Path

import torch
from ncps.torch import CfCCell
from torch import nn

from society.cfc import CfCMemory, RankerV2, ResidentState, tensor
from society.decision_features import V2, V2_ACTION, V2_CONTEXT

from .game import FEATURE_COUNT, encode


OUTPUT_SCALE = 16
ARMS = {"small": (8, 1), "wide": (32, 1), "iterative": (32, 16)}


class LifeRanker(RankerV2):
    def __init__(self, width):
        super().__init__()
        if width != 8:
            self.cell = CfCCell(len(V2_CONTEXT), width, backbone_units=24)
            self.psychology = nn.Linear(width, 2)
            self.policy[0] = nn.Linear(len(V2_CONTEXT) + width + 2, 40)


class ThoughtRanker(nn.Module):
    """Refine an estimate using a gated transient state for each candidate."""

    def __init__(self, width):
        super().__init__()
        self.width = width
        self.cell = CfCCell(FEATURE_COUNT, width, backbone_units=48)
        self.readout = nn.Linear(width, 1)

    def forward(self, inputs, steps):
        hidden = inputs.new_zeros((len(inputs), self.width))
        elapsed = inputs.new_ones((len(inputs), 1))
        returns = []
        for _ in range(steps):
            _, hidden = self.cell(inputs, hidden, elapsed)
            returns.append(self.readout(hidden).squeeze(-1))
        return torch.stack(returns)


class LearnedMemory(CfCMemory):
    """Use the existing v2 trace and boundary semantics with a width-specific life state."""

    def __init__(self, arm, directory):
        super().__init__(V2)
        self.arm = arm
        self.width, self.steps = ARMS[arm]
        directory = Path(directory)
        self.model = LifeRanker(self.width)
        life_path = directory / f"life-{self.width}.pt"
        self.model.load_state_dict(torch.load(life_path, map_location="cpu", weights_only=True))
        self.model.eval().requires_grad_(False)
        from .freeze import digest
        self.identity = {**self.identity, "version": f"experiment-life-{self.width}",
                         "weights_sha256": digest(life_path), "hidden_size": self.width}
        self.thought = ThoughtRanker(self.width)
        self.thought.load_state_dict(torch.load(directory / f"task-{arm}.pt", map_location="cpu", weights_only=True))
        self.thought.eval().requires_grad_(False)

    @torch.inference_mode()
    def observe(self, resident, context):
        if resident in self.states or self.width == 8:
            return super().observe(resident, context)
        if context.version != V2:
            raise ValueError("Experimental memory requires v2 observations.")
        hidden = self.model.update(tensor(context.features), torch.zeros((1, self.width)), tensor([1.]))
        self.states[resident] = ResidentState(context.round_number, context.timestamp, hidden, context.features)
        self.updates += 1

    def restore(self, data, expected_times, expected_updates):
        # The base class validates all boundary metadata with the released width.
        rows = data.get("residents", {})
        hidden = {}
        for key, row in rows.items():
            values = row["hidden"]
            if len(values) != self.width or not all(-1 <= value <= 1 for value in values):
                raise ValueError("Invalid experimental resident state.")
            hidden[key] = tensor(values)
        adapted = {**data, "residents": {key: {**row, "hidden": row["hidden"][:8]} for key, row in rows.items()}}
        super().restore(adapted, expected_times, expected_updates)
        self.states = {key: replace(state, hidden=hidden[key]) for key, state in self.states.items()}

    @torch.inference_mode()
    def objective(self, features, steps):
        return (OUTPUT_SCALE * self.thought(features, steps)[-1]).tolist()


def rank(memory, resident, context, candidates, game=None, steps=None, prepared=None):
    candidates = tuple(candidates)
    choice, trace = memory.rank(resident, context, candidates)
    if game is None or not isinstance(memory, LearnedMemory):
        return choice, trace
    keys = tuple(row.action_id for row in candidates)
    if set(keys) != set(game.menu()):
        raise ValueError("Structured game and original policy have different legal menus.")
    steps = memory.steps if steps is None else steps
    features = torch.tensor(encode(game, keys), dtype=torch.float32) if prepared is None else prepared
    values = memory.objective(features, steps)
    scores = {key: value + .05 * trace["scores"][key] for key, value in zip(keys, values, strict=True)}
    winner = min(scores, key=lambda key: (-scores[key], key))
    if winner != choice:
        _, selected = memory.rank(resident, context, tuple(row for row in candidates if row.action_id == winner))
        trace["selected_contributions"] = selected["selected_contributions"]
    trace.update({"preference_scores": trace["scores"], "scores": scores, "game_values": dict(zip(keys, values)),
                  "thought_steps": steps, "selected_game_inputs": features[keys.index(winner)].tolist()})
    return winner, trace


def parameter_count(model):
    return sum(parameter.numel() for parameter in model.parameters())
