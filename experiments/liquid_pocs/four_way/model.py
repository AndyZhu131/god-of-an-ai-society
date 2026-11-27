"""Shared candidate scorer and time-aware memory for the isolated four-way POC."""

import json
from dataclasses import dataclass
from math import isfinite

import torch
from ncps.torch import CfCCell
from torch import nn


HIDDEN = 8
INPUTS = 10
EFFECTS = ("food", "energy", "benefit", "relief", "commitment", "group_value",
           "coordination", "future", "exposure", "recipient_need")


@dataclass(frozen=True)
class Frame:
    time: float
    features: tuple[float, ...]
    deterministic: tuple[float, float]


class Ranker(nn.Module):
    def __init__(self):
        super().__init__()
        self.cell = CfCCell(INPUTS, HIDDEN, backbone_units=16)
        self.psychology = nn.Linear(HIDDEN, 2)
        self.policy = nn.Sequential(nn.Linear(INPUTS + HIDDEN + 2, 24), nn.Tanh(),
                                    nn.Linear(24, len(EFFECTS)))

    def update(self, features, hidden, elapsed):
        _, hidden = self.cell(features, hidden, elapsed)
        return hidden, self.psychology(hidden).sigmoid()

    def score(self, features, hidden, psychology, candidates):
        weights = self.policy(torch.cat((features, hidden, psychology), dim=-1))
        return (weights.unsqueeze(-2) * candidates).sum(dim=-1)

    def forward(self, frames, gaps, deterministic, candidates, *, joint, reset=False):
        initial = frames.new_zeros((len(frames), HIDDEN))
        hidden = initial
        scores, psychology = [], []
        for x, gap, baseline, choices in zip(*(array.unbind(1) for array in
                                                (frames, gaps, deterministic, candidates))):
            hidden, estimates = self.update(x, initial if reset else hidden, gap)
            scores.append(self.score(x, hidden, estimates if joint else baseline, choices))
            psychology.append(estimates)
        return torch.stack(scores, dim=1), torch.stack(psychology, dim=1)


class MemoryBank:
    """One stable parameters object with an independent tensor and timestamp per agent."""

    def __init__(self, model):
        self.model = model.eval()
        self.states = {}
        self.updates = 0

    @torch.inference_mode()
    def observe(self, agent, frame):
        previous = self.states.get(agent)
        last = previous[0].time if previous else 0.0
        if not isfinite(frame.time) or frame.time <= last:
            raise ValueError("Each agent's timestamps must strictly increase.")
        hidden = previous[1] if previous else torch.zeros((1, HIDDEN))
        features = torch.tensor([frame.features], dtype=torch.float32)
        elapsed = torch.tensor([[frame.time - last]], dtype=torch.float32)
        hidden, psychology = self.model.update(features, hidden, elapsed)
        self.states[agent] = frame, hidden, psychology
        self.updates += 1
        return tuple(psychology[0].tolist())

    def psychology(self, agent):
        return tuple(self.states[agent][2][0].tolist())

    @torch.inference_mode()
    def scores(self, agent, candidates, *, joint):
        frame, hidden, psychology = self.states[agent]
        if not joint:
            psychology = torch.tensor([frame.deterministic], dtype=torch.float32)
        return self.model.score(torch.tensor([frame.features], dtype=torch.float32), hidden, psychology,
                                torch.tensor([candidates], dtype=torch.float32))[0].tolist()

    def save(self, path):
        data = {agent: {"time": frame.time, "features": frame.features, "deterministic": frame.deterministic,
                        "hidden": hidden[0].tolist(), "psychology": psychology[0].tolist()}
                for agent, (frame, hidden, psychology) in self.states.items()}
        path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, model, path):
        bank = cls(model)
        for agent, row in json.loads(path.read_text(encoding="utf-8")).items():
            frame = Frame(row["time"], tuple(row["features"]), tuple(row["deterministic"]))
            hidden, psychology = (torch.tensor([row[key]], dtype=torch.float32) for key in ("hidden", "psychology"))
            bank.states[agent] = frame, hidden, psychology
        return bank
