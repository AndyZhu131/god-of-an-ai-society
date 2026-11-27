"""CPU inference for the released CfC weights. Import only when CfC is enabled."""

import json
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path

try:
    import torch
    from ncps.torch import CfCCell
    from torch import nn
except (ImportError, OSError) as error:
    raise RuntimeError("CfC requires the CPU dependencies in requirements-cfc.txt. "
                       "Run python -m pip install -r requirements-cfc.txt.") from error

from .decision_features import ACTION_FEATURES, CONTEXT_FEATURES, ESTIMATES, V1, V2, feature_schema, vector


HIDDEN = 8
DEVICE = "cpu"
WEIGHTS_SHA256 = "893ecbf54e4c46851d5921a569c1a353c37e55bdd935ce5fc4731d21c12f5bc8"
ASSETS = Path(__file__).with_name("model_assets")
STATE_VERSION = 1


def model_identity(version=V1):
    schema = feature_schema(version)[0]
    if version == V2:
        return dict(load_model(version).identity)
    return {"version": version, "feature_schema": schema, "weights_sha256": WEIGHTS_SHA256, "device": DEVICE}


class Ranker(nn.Module):
    def __init__(self):
        super().__init__()
        inputs = len(CONTEXT_FEATURES)
        self.cell = CfCCell(inputs, HIDDEN, backbone_units=16)
        self.psychology = nn.Linear(HIDDEN, len(ESTIMATES))
        self.policy = nn.Sequential(nn.Linear(inputs + HIDDEN + len(ESTIMATES), 24), nn.Tanh(),
                                    nn.Linear(24, len(ACTION_FEATURES)))

    def update(self, features, hidden, elapsed):
        _, hidden = self.cell(features, hidden, elapsed)
        return hidden

    def terms(self, features, hidden, estimates, candidates):
        weights = self.policy(torch.cat((features, hidden, estimates), dim=-1))
        return weights.unsqueeze(-2) * candidates


class RankerV2(Ranker):
    def __init__(self):
        nn.Module.__init__(self)
        _, context, actions, estimates = feature_schema(V2)
        self.cell = CfCCell(len(context), HIDDEN, backbone_units=24)
        self.psychology = nn.Linear(HIDDEN, len(estimates))
        self.policy = nn.Sequential(nn.Linear(len(context) + HIDDEN + len(estimates), 40), nn.Tanh(),
                                    nn.Linear(40, len(actions)))


@lru_cache(maxsize=2)
def load_model(version=V1):
    """Verify the shipped bytes and schema before deserializing the state_dict."""
    schema, context, actions, estimates = feature_schema(version)
    try:
        manifest = json.loads((ASSETS / f"{version}.json").read_text(encoding="utf-8"))
        digest = WEIGHTS_SHA256 if version == V1 else manifest["weights_sha256"]
        identity = {"version": version, "feature_schema": schema, "weights_sha256": digest, "device": DEVICE}
        expected = {**identity, "context_features": list(context), "action_features": list(actions),
                    "estimates": list(estimates), "hidden_size": HIDDEN}
        if not isinstance(manifest, dict) or any(manifest.get(key) != value for key, value in expected.items()):
            raise ValueError("The packaged model manifest does not match the inference schema.")
        weights = (ASSETS / f"{version}.pt").read_bytes()
        if sha256(weights).hexdigest() != identity["weights_sha256"]:
            raise ValueError("The packaged weights failed their SHA-256 check.")
        # The checkpoint supplies every parameter. Leave the host's RNG stream intact.
        with torch.random.fork_rng(devices=[]), torch.device(DEVICE):
            model = (Ranker() if version == V1 else RankerV2()).to(device=DEVICE, dtype=torch.float32)
        model.load_state_dict(torch.load(BytesIO(weights), map_location=DEVICE, weights_only=True), strict=True)
        model.identity = identity
        return model.eval().requires_grad_(False)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        raise RuntimeError(f"Could not start {version}: {error}") from error


def tensor(values):
    return torch.tensor([values], dtype=torch.float32, device=DEVICE)


@dataclass(frozen=True)
class ResidentState:
    round_number: int
    timestamp: float
    hidden: torch.Tensor
    features: tuple[float, ...] | None = None


class CfCMemory:
    """One hidden vector per resident. Rank any number of legal menus on one update."""

    def __init__(self, version=V1):
        self.version = version
        self.model = load_model() if version == V1 else load_model(version)
        self.identity = dict(self.model.identity)
        self.state_version = STATE_VERSION if version == V1 else 2
        _, self.context_names, self.action_names, self.estimate_names = feature_schema(version)
        self.states = {}
        self.updates = 0

    @torch.inference_mode()
    def observe(self, resident, context):
        if context.version != self.version:
            raise ValueError("CfC context schema does not match the model version.")
        previous = self.states.get(resident)
        last = previous.timestamp if previous else 0.0
        if previous and (context.round_number <= previous.round_number or context.timestamp <= last):
            raise ValueError("Each resident's context round and timestamp must strictly increase.")
        hidden = previous.hidden if previous else torch.zeros((1, HIDDEN), dtype=torch.float32, device=DEVICE)
        # New v2 arrivals start with one observation's elapsed time, independent of the colony's age.
        elapsed = 1.0 if previous is None and self.version == V2 else context.timestamp - last
        hidden = self.model.update(tensor(context.features), hidden, tensor([elapsed]))
        self.states[resident] = ResidentState(context.round_number, context.timestamp, hidden, context.features)
        self.updates += 1

    @torch.inference_mode()
    def rank(self, resident, context, candidates):
        candidates = tuple(candidates)
        if context.version != self.version or any(candidate.version != self.version for candidate in candidates):
            raise ValueError("CfC context or candidate schema does not match the model version.")
        ids = [candidate.action_id for candidate in candidates]
        if not ids or len(set(ids)) != len(ids):
            raise ValueError("CfC requires a nonempty menu with unique action IDs.")
        state = self.states.get(resident)
        if (state is None or (state.round_number, state.timestamp, state.features)
                != (context.round_number, context.timestamp, context.features)):
            raise ValueError("CfC requires an observed context from the current decision boundary.")
        estimates = self.model.psychology(state.hidden).sigmoid()
        terms = self.model.terms(tensor(context.features), state.hidden, estimates,
                                 tensor([candidate.features for candidate in candidates]))[0]
        scores = dict(zip(ids, terms.sum(dim=-1).tolist()))
        selected = min(range(len(ids)), key=lambda index: (-scores[ids[index]], ids[index]))
        return ids[selected], {
            "learned_estimates": dict(zip(self.estimate_names, estimates[0].tolist())),
            "context": dict(zip(self.context_names, context.features)),
            "scores": scores,
            "selected_contributions": dict(zip(self.action_names, terms[selected].tolist())),
        }

    def export(self):
        return {"state_version": self.state_version, "model": self.identity, "updates": self.updates,
                "residents": {resident: {"round": state.round_number, "timestamp": state.timestamp,
                                         "hidden": state.hidden[0].tolist()}
                              for resident, state in self.states.items()}}

    def restore(self, data, expected_times, expected_updates):
        if (not isinstance(data, dict) or type(data.get("state_version")) is not int
                or data["state_version"] != self.state_version or data.get("model") != self.identity):
            raise ValueError("Incompatible CfC checkpoint version or weights.")
        rows, updates = data.get("residents"), data.get("updates")
        if not isinstance(rows, dict) or rows.keys() != expected_times.keys():
            raise ValueError("CfC checkpoint residents do not match the settled world.")
        if type(updates) is not int or updates != expected_updates:
            raise ValueError("Invalid CfC checkpoint update count.")
        restored = {}
        for resident, row in rows.items():
            if not isinstance(row, dict) or set(row) != {"round", "timestamp", "hidden"}:
                raise ValueError(f"Invalid CfC checkpoint record for {resident}.")
            if (type(row["round"]) is not int or type(row["timestamp"]) not in (int, float)
                    or (row["round"], row["timestamp"]) != expected_times[resident]):
                raise ValueError(f"CfC checkpoint time does not match the settled world for {resident}.")
            hidden = vector(row["hidden"], HIDDEN)
            restored[resident] = ResidentState(row["round"], row["timestamp"], tensor(hidden))
        self.states, self.updates = restored, updates
