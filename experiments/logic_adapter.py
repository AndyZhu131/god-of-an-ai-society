"""Encode only directly visible effects into the shipped CfC feature contracts."""

import json

from society.decision_features import ActionCandidate, DecisionContext, V1, V2, feature_schema


RESOURCE_SCALE = 4
RAIN_EFFECTS = {
    "earn": {"energy": 1 / RESOURCE_SCALE},
    "repair_roof": {"group_value": 1},
    "clear_drain": {"group_value": 1},
    "inspect": {"group_value": 1},
    "store_private": {"relief": 1},
    "store_shared": {"relief": 1},
}


def station_effects(option):
    action = option["id"]
    effects = {"energy": -option["cost"] / RESOURCE_SCALE}
    if action in ("pressure", "calibrate", "restart"):
        effects["group_value"] = 1  # One repair step, independent of its eventual value.
    if action == "restart":
        effects["benefit"] = 1  # Rescue this round is the direct effect stated by the card.
    if action == "evacuate":
        effects["relief"] = 1
    if action == "archive" or action.startswith("send_"):
        effects["coordination"] = 1  # Direct record sharing, without estimating its later use.
    if action.startswith("promise_"):
        effects["commitment"] = 1
    return effects


def encode(card_text, version):
    """Card identity, claims, event IDs, objective answers and rollouts stay outside the tensors."""
    card = json.loads(card_text)
    actions = card["legal_actions"]
    if isinstance(actions, dict):
        effects = {action: RAIN_EFFECTS[action].copy() for action in actions}
        context = {}
    else:
        effects = {option["id"]: station_effects(option) for option in actions}
        context = {"energy_pressure": 1 / max(1, card["compute_remaining"])}
    if version == V1:
        context["scarcity"] = context.get("energy_pressure", 0) / 2
    _, context_names, _, _ = feature_schema(version)
    # Each isolated snapshot is one observation for either version. The real
    # round labels the observation, while elapsed time is held constant.
    boundary = DecisionContext(card["round"], 1.0, tuple(context.get(name, 0) for name in context_names), version)
    candidates = []
    for action, values in effects.items():
        if version == V2:
            energy = values.pop("energy", 0)
            values.update(energy_gain=max(0, energy), energy_cost=max(0, -energy))
        candidates.append(ActionCandidate.from_effects(action, version=version, **values))
    return boundary, tuple(candidates)
