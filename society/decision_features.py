"""Ordered, scenario-independent float features for the released CfC ranker."""

from dataclasses import dataclass
from math import isfinite


CONTEXT_FEATURES = (
    "compassion", "generosity", "integrity", "adaptability", "initial_trust",
    "initial_affinity", "observed_direction", "scarcity", "food_pressure", "energy_pressure",
)
ACTION_FEATURES = (
    "food", "energy", "benefit", "relief", "commitment", "group_value",
    "coordination", "future", "exposure", "recipient_need",
)
ESTIMATES = ("trust", "caution")
V1, V2 = "cfc-v1", "cfc-v2"
TRAIT_FEATURES = CONTEXT_FEATURES[:3]
EVIDENCE_FEATURES = ("direct_positive", "direct_negative", "observed_positive", "observed_negative",
                     "honored_commitment", "broken_commitment")
V2_CONTEXT = (*(f"core_{name}" for name in TRAIT_FEATURES), *(f"current_{name}" for name in TRAIT_FEATURES),
              "adaptability", "food_pressure", "energy_pressure", "affiliation", *EVIDENCE_FEATURES)
V2_ACTION = ("food_gain", "food_cost", "energy_gain", "energy_cost", *ACTION_FEATURES[2:],
             "target_trust", "target_affinity", "target_obligation", "shared_affiliation", "assistance_cost")
FEATURE_SCHEMAS = {
    V1: ("cfc-features-v1", CONTEXT_FEATURES, ACTION_FEATURES, ESTIMATES),
    V2: ("cfc-features-v2", V2_CONTEXT, V2_ACTION, ("cooperation", "reliability")),
}


def feature_schema(version):
    try:
        return FEATURE_SCHEMAS[version]
    except KeyError as error:
        raise ValueError(f"Unknown CfC model version {version!r}.") from error


def vector(values, size, *, minimum=-1.0, maximum=1.0):
    """Reject malformed, nonfinite, or out-of-schema input before tensor conversion."""
    if (not isinstance(values, (tuple, list)) or len(values) != size
            or any(type(value) not in (int, float) or not minimum <= value <= maximum
                   or not isfinite(value) for value in values)):
        raise ValueError(f"Expected {size} finite numeric values in [{minimum}, {maximum}].")
    return tuple(values)


@dataclass(frozen=True)
class DecisionContext:
    round_number: int
    timestamp: float
    features: tuple[float, ...]
    version: str = V1

    def __post_init__(self):
        if (type(self.round_number) is not int or self.round_number < 1
                or type(self.timestamp) not in (int, float) or not 0 < self.timestamp <= 3.4e38):
            raise ValueError("Expected a positive round and finite float32 timestamp.")
        object.__setattr__(self, "features", vector(self.features, len(feature_schema(self.version)[1])))


@dataclass(frozen=True)
class ActionCandidate:
    action_id: str
    features: tuple[float, ...]
    version: str = V1

    def __post_init__(self):
        if not isinstance(self.action_id, str) or not self.action_id:
            raise ValueError("Each candidate needs a nonempty action ID.")
        object.__setattr__(self, "features", vector(self.features, len(feature_schema(self.version)[2])))

    @classmethod
    def from_effects(cls, action_id, *, version=V1, **effects):
        names = feature_schema(version)[2]
        if effects.keys() - set(names):
            raise ValueError("Unknown action effect.")
        values = vector(tuple(effects.get(name, 0.0) for name in names), len(names),
                        minimum=float("-inf"), maximum=float("inf"))
        values = tuple(max(-1.0, min(1.0, value)) for value in values)
        if version == V2 and "assistance_cost" not in effects:
            clipped = dict(zip(names, values))
            values = (*values[:-1], clipped["food_cost"] * max(0, clipped["benefit"], clipped["relief"]))
        return cls(action_id, values, version)
