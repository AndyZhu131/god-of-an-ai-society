"""Deterministic preference scores and a bounded choice policy for the workshop."""

import json
from dataclasses import replace

from agents import Action, Decision, Policy, Turn
from .content import DEFAULT_CONTENT, WorkshopContent


class WorkshopPreferences:
    def __init__(self, content: WorkshopContent = DEFAULT_CONTENT):
        self.content = content

    def component_score(self, component: dict, person: dict, effect: dict, scopes: dict[str, float]) -> float:
        condition = component.get("when")
        if condition:
            values = effect.get(condition["effect"], ())
            if isinstance(values, dict):
                values = values.values()
            if condition["contains"] not in values:
                return 0.0
        source, field = component["source"], component.get("field")
        if source == "effect_category":
            points = component["values"][effect[field]] if field in effect else 0.0
        elif source == "constant":
            points = component["weight"]
        elif source == "effect_number":
            points = effect.get(field, 0) * component["weight"]
        elif source == "trait":
            points = person["traits"][field] * component["weight"]
        elif source == "principle":
            points = person["principles"].get(field, {}).get("strength", 0) * component["weight"]
        else:
            points = person["goals"].get(field, {}).get("priority", 0) * component["weight"]
        return round(points * scopes.get(component.get("scope"), 1), 3)

    def describe(self, card: dict, actions: tuple[Action, ...], mode: str) -> dict:
        person = card["you"]
        configuration = self.content.preferences
        margin = configuration["choice_margin"]
        scopes = {
            name: round(scope["base"]
                        + sum(person["traits"][trait] * weight for trait, weight in scope.get("trait_weights", {}).items())
                        + sum(person["goals"].get(goal, {}).get("priority", 0) * weight
                              for goal, weight in scope.get("goal_weights", {}).items())
                        + sum(person["principles"].get(principle, {}).get("strength", 0) * weight
                              for principle, weight in scope.get("principle_weights", {}).items()), 3)
            for name, scope in configuration.get("value_scopes", {}).items()
        }
        scores = {}
        for action in actions:
            effect = card["action_effects"][action.id]
            components = {
                component["id"]: self.component_score(component, person, effect, scopes)
                for component in configuration["components"]
            }
            scores[action.id] = {"components": components, "total": round(sum(components.values()), 3)}

        best = max(entry["total"] for entry in scores.values())
        preferred = [action.id for action in actions
                     if round(best - scores[action.id]["total"], 3) <= margin]
        return {
            "mode": mode,
            "choice_margin": margin,
            "component_definitions": configuration["components"],
            **({"value_scope_weights": scopes, "value_scope_definitions": configuration["value_scopes"]}
               if scopes else {}),
            "trait_descriptions": {trait: definition["description"]
                                   for trait, definition in self.content.traits.items()},
            "trait_scale": self.content.trait_scale,
            "scores": scores,
            "preferred_action_ids": preferred,
            "candidate_action_ids": preferred if mode == "hybrid" else [action.id for action in actions],
        }


class PreferencePolicy:
    """Resolve clear preferences in code; delegate close or advisory choices."""

    def __init__(self, delegate: Policy):
        self.delegate = delegate
        self.used_delegate = False

    def __call__(self, turn: Turn) -> Decision:
        self.used_delegate = False
        card = json.loads(turn.card)
        preference = card["decision_preferences"]
        candidates = tuple(action for action in turn.actions
                           if action.id in preference["candidate_action_ids"])
        if preference["mode"] == "hybrid" and len(candidates) == 1:
            action = candidates[0]
            score = preference["scores"][action.id]
            return Decision(action.id, reason=(
                f"Program-selected preference score {score['total']:.2f}; "
                f"components: {json.dumps(score['components'], separators=(',', ':'))}; "
                f"effects: {json.dumps(card['action_effects'][action.id], separators=(',', ':'))}."
            ))
        self.used_delegate = True
        choice_turn = replace(turn, actions=candidates)
        decision = self.delegate(choice_turn)
        if choice_turn.action_for(decision) is None:
            return Decision("", reason=decision.reason)
        return decision
