"""The experimental CfC and its per-resident inference state."""

import json
from math import isfinite

import torch
from ncps.torch import CfCCell
from torch import nn

from .cfc_data import teacher


HIDDEN = 8
FEATURES = 8
EPOCHS = 32


class SocialCfC(nn.Module):
    def __init__(self):
        super().__init__()
        self.cell = CfCCell(FEATURES, HIDDEN, backbone_units=16)
        self.readout = nn.Linear(HIDDEN, 2)

    def step(self, features, hidden, elapsed):
        output, hidden = self.cell(features, hidden, elapsed)
        return self.readout(output).sigmoid(), hidden

    def forward(self, features, elapsed, *, reset_each_step=False):
        initial = features.new_zeros((features.shape[0], HIDDEN))
        hidden, outputs = initial, []
        for frame, gap in zip(features.unbind(dim=1), elapsed.unbind(dim=1)):
            output, hidden = self.step(frame, initial if reset_each_step else hidden, gap)
            outputs.append(output)
        return torch.stack(outputs, dim=1)


class AgentMemory:
    """One shared model, with a hidden vector and last timestamp per resident ID."""

    def __init__(self, model):
        self.model = model.eval()
        self.states = {}

    @torch.inference_mode()
    def observe(self, resident_id, profile, event):
        hidden, previous = self.states.get(resident_id, (None, 0.0))
        elapsed = event.hour - previous
        if not isfinite(elapsed) or elapsed < 0:
            raise ValueError("Event hours must be finite and nondecreasing for each resident.")
        values = event.features(profile)
        lower = (0, 0, 0, 0, -1, -1, -1, 0)
        if any(not minimum <= value <= 1 for minimum, value in zip(lower, values)):
            raise ValueError("Features must be within their declared bounds.")
        if hidden is None:
            hidden = torch.zeros(1, HIDDEN)
        output, hidden = self.model.step(torch.tensor([values], dtype=torch.float32), hidden,
                                         torch.tensor([[elapsed]], dtype=torch.float32))
        self.states[resident_id] = hidden, event.hour
        return tuple(output[0].tolist())

    def save(self, path):
        data = {resident: {"hour": hour, "hidden": hidden.tolist()[0]}
                for resident, (hidden, hour) in self.states.items()}
        path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, model, path):
        bank = cls(model)
        for resident, row in json.loads(path.read_text(encoding="utf-8")).items():
            values, hour = row["hidden"], row["hour"]
            if len(values) != HIDDEN or not all(map(isfinite, values)) or not isfinite(hour) or hour < 0:
                raise ValueError(f"Invalid saved CfC state for {resident}.")
            bank.states[resident] = torch.tensor([values], dtype=torch.float32), hour
        return bank


def tensors(sequences):
    features, gaps, labels = [], [], []
    for profile, events in sequences:
        features.append([event.features(profile) for event in events])
        hours = [0.0, *(event.hour for event in events)]
        gaps.append([[b - a] for a, b in zip(hours, hours[1:])])
        labels.append(teacher(profile, events))
    return tuple(torch.tensor(array, dtype=torch.float32) for array in (features, gaps, labels))


def fit(model, train, heldout, seed):
    inputs, gaps, labels = train
    test_inputs, test_gaps, test_labels = heldout
    loss_fn = nn.MSELoss()
    with torch.no_grad():
        initial_train = loss_fn(model(inputs, gaps), labels).item()
        initial_test = loss_fn(model(test_inputs, test_gaps), test_labels).item()
    optimizer = torch.optim.Adam(model.parameters(), lr=0.008)
    generator = torch.Generator().manual_seed(seed)
    for _ in range(EPOCHS):
        for batch in torch.randperm(len(inputs), generator=generator).split(32):
            optimizer.zero_grad(set_to_none=True)
            loss = loss_fn(model(inputs[batch], gaps[batch]), labels[batch])
            loss.backward()
            optimizer.step()
    model.eval()
    with torch.no_grad():
        test_prediction = model(test_inputs, test_gaps)
        return {"epochs": EPOCHS, "initial_train_mse": initial_train,
                "trained_train_mse": loss_fn(model(inputs, gaps), labels).item(),
                "initial_heldout_mse": initial_test,
                "trained_heldout_mse": loss_fn(test_prediction, test_labels).item(),
                "heldout_mse_by_output": (test_prediction - test_labels).square().mean(dim=(0, 1)).tolist(),
                "heldout_reset_every_event_mse": loss_fn(
                    model(test_inputs, test_gaps, reset_each_step=True), test_labels).item()}
