"""Project Ashlands observations and route the tested hybrid CfC decisions."""

import json
import os
from contextlib import contextmanager, nullcontext
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile

from agents import Decision
from society.decision_features import ActionCandidate, DecisionContext, V1, V2

from .engine import ScorePolicy


def bounded(value):
    return max(0.0, min(1.0, value))


def pressure(stock, floor=1):
    return bounded(1 - stock / (4 * floor))


def buffer_pressure(stock, floor):
    return floor / max(floor, stock)


def context_for(resident, number, observation, version=V1):
    if version == V2:
        traits = tuple(value / 2 for value in (*observation.baseline_traits, *observation.current_traits))
        return DecisionContext(number, float(number), (
            *traits, min(1.5, observation.adaptability) / 1.5,
            buffer_pressure(observation.food, observation.consumption),
            buffer_pressure(observation.energy, observation.consumption),
            observation.affiliation, *observation.evidence), V2)
    group = observation.group
    evidence = []
    for kind, actor, target in observation.observed_events:
        if ((kind in {"aid", "faction_public_aid"} and target == resident)
                or (kind == "mutual_aid" and actor == resident)
                or (kind in {"contribution", "joint_production"} and actor != resident)
                or (group is not None and kind in {"faction_pact", "diplomatic_aid", "pact_relief"} and group == target)):
            evidence.append(1)
        elif ((kind == "betrayal" and actor != resident)
              or (group is not None and kind in {"faction_dispute", "faction_conflict"} and group in (actor, target))):
            evidence.append(-1)
    direction = mean(evidence) if evidence else 0.0
    food = pressure(observation.food, observation.consumption)
    energy = pressure(observation.energy, observation.consumption)
    traits = tuple(value / 2 for value in observation.baseline_traits)
    return DecisionContext(number, float(number),
                           (*traits, min(1.5, observation.adaptability) / 1.5, 0.0, 0.0,
                            direction, (food + energy) / 2, food, energy))


def council_effects(card, action):
    group, kind, target = card["group"], action.kind, action.target
    relation = next((row for row in card["diplomacy"] if target in row["groups"]), {})
    if kind == "hold":
        return {}
    if kind == "policy":
        if target == group["reserve_policy"]:
            return {}
        need = bounded(card["nonmember_food_shortages"] / 3)
        if target == "open":
            return dict(benefit=0.2 * need, relief=need, exposure=0.25 if group["reserve"] <= 1 else 0.1)
        return dict(food=0.15 * need, benefit=-0.2 * need, relief=-need)
    if kind == "dues":
        delta = int(target) - group["dues"]
        return dict(food=0.2 * delta, benefit=-0.22 * delta, group_value=0.3 * delta,
                    exposure=max(delta, 0) * (0.35 if any(m["food"] < 2 for m in card["members"]) else 0.25))
    if kind == "invest":
        return dict(food=-action.cost / 4, group_value=0.6, future=1.0,
                    exposure=0.55 if group["reserve"] <= action.cost else 0.2)
    if kind == "pact":
        offer = target in relation.get("offers", [])
        return dict(coordination=0.75 if offer else 0.4, future=0.45 if offer else 0.22,
                    exposure=0.15 + max(0, -relation.get("affinity", 0)))
    if kind == "diplomatic_aid":
        recipient = card["other_organizations"][target]
        return dict(food=-action.cost / 4, benefit=0.5, coordination=0.35,
                    recipient_need=0.4 * pressure(recipient["reserve"]), exposure=0.25)
    if kind == "dispute":
        return dict(food=-action.cost / 4, benefit=-0.3, coordination=-0.6, exposure=0.75)
    raise ValueError(f"Missing council semantics for {kind!r}.")


def candidates_for(turn, version=V1, observation=None):
    """Validate the frozen card against the actual legal menu before encoding effects."""
    card = json.loads(turn.card)
    rows = {row["id"]: row for row in card["actions"]}
    legal = {action.id for action in turn.actions}
    if (not legal or len(legal) != len(turn.actions) or len(rows) != len(card["actions"])
            or rows.keys() != legal):
        raise ValueError("The frozen card must describe each legal action exactly once.")
    council = "leader" in card
    if card["leader" if council else "you"]["id"] != turn.resident_id or card["round"] != turn.round_number:
        raise ValueError("The frozen card belongs to another resident or round.")
    people = {person["id"]: person for person in card.get("public_residents", ())}
    if version == V2:
        if observation is None or not observation.current_traits:
            raise ValueError("CfC v2 requires a frozen v2 boundary observation.")
        relationships = dict(observation.relationships)
        recent_helpers = {actor for kind, actor, target in observation.observed_events
                          if kind == "aid" and target == turn.resident_id}
    for action in turn.actions:
        person = None
        if council:
            effects = council_effects(card, action)
        else:
            row = rows[action.id]["effects"]
            person = people.get(action.target) if row["other_benefit"] > 0 else None
            need = pressure(person["food"], card["consumption"]["food"]) if person else 0.0
            exposure = {"claim": 1 - card["energy_station"]["slots"] / max(1, len(people) + 1),
                        "collect": 0.45}.get(action.kind, 0.0)
            effects = dict(food=row["food_delta"] / 4, energy=row["energy_delta"] / 4,
                           benefit=row["other_benefit"] * 0.5, relief=row["relief"],
                           commitment=row["integrity"], group_value=row["group_value"],
                           coordination=row["coordination"], future=row.get("future_value", 0),
                           exposure=bounded(exposure), recipient_need=need)
        if version == V2:
            food, energy = effects.pop("food", 0), effects.pop("energy", 0)
            effects.update(food_gain=max(0, food), food_cost=max(0, -food),
                           energy_gain=max(0, energy), energy_cost=max(0, -energy))
            if person:
                relation = relationships.get(action.target)
                if action.kind == "share":
                    effects["coordination"] = (relation.affinity if relation else 0) * 0.45
                effects.update(target_trust=relation.trust if relation else 0,
                               target_affinity=relation.affinity if relation else 0,
                               target_obligation=float(action.target in recent_helpers
                                                       or bool(relation and relation.obligations)),
                               shared_affiliation=observation.affiliation
                               if observation.group and person["group"] == observation.group else 0)
            elif council and action.target in card["other_organizations"]:
                relation = next((row for row in card["diplomacy"] if action.target in row["groups"]), {})
                effects.update(target_affinity=relation.get("affinity", 0),
                               target_obligation=float(bool(relation.get("pact"))))
        yield ActionCandidate.from_effects(action.id, version=version, **effects)


class CfCPolicy(ScorePolicy):
    """A run's memory and traces. Resident and council share one boundary update."""

    def __init__(self, npc_ids=(), *, version=V1):
        from society.cfc import CfCMemory

        super().__init__(self.resident, npc_ids=npc_ids)
        self.memory = CfCMemory(version)
        self.identity = self.memory.identity
        self.observations = {}
        self.contexts = {}
        self.resident_factors = self.council_factors = None
        self.council_decisions = 0

    @contextmanager
    def round_scope(self, number, observations):
        if self.contexts:
            raise RuntimeError("A CfC round is already open.")
        contexts = {key: context_for(key, number, row, self.memory.version) for key, row in observations.items()}
        previous = self.memory.states.copy(), self.memory.updates
        counters = self.program_decisions, self.model_decisions, self.npc_decisions, self.council_decisions
        try:
            for resident, context in contexts.items():
                self.memory.observe(resident, context)
            self.contexts = contexts
            self.observations = observations
            yield
        except BaseException:
            self.memory.states, self.memory.updates = previous
            self.program_decisions, self.model_decisions, self.npc_decisions, self.council_decisions = counters
            raise
        finally:
            self.contexts = {}
            self.observations = {}
            self.resident_factors = self.council_factors = None

    def __call__(self, turn):
        self.resident_factors = None
        return super().__call__(turn)

    def rank(self, turn):
        context = self.contexts.get(turn.resident_id)
        if context is None or context.round_number != turn.round_number:
            raise RuntimeError("CfC decision has no observation from the current round boundary.")
        candidates = candidates_for(turn, self.memory.version, self.observations[turn.resident_id])
        action_id, factors = self.memory.rank(turn.resident_id, context, candidates)
        return Decision(action_id), factors

    def resident(self, turn):
        decision, self.resident_factors = self.rank(turn)
        return decision

    def council(self, turn):
        decision, self.council_factors = self.rank(turn)
        self.council_decisions += 1
        return decision

    def resident_details(self):
        return ({"backend": "script"} if self.resident_factors is None else
                {"backend": "cfc", "decision_factors": self.resident_factors})

    def council_details(self):
        return {"backend": "cfc", "decision_factors": self.council_factors}

    def save_state(self, world, path):
        """Export a local model-only sidecar after the matching world has settled."""
        if self.contexts:
            raise ValueError("CfC state can only be saved at a settled boundary.")
        self.check_world(world)
        boundary, times, updates = world.decision_checkpoint_boundary()
        state = self.memory.export()
        if (state["updates"] != updates or
                {key: (row["round"], row["timestamp"]) for key, row in state["residents"].items()} != times):
            raise ValueError("CfC memory does not match the settled world.")
        path = Path(path)
        with NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as output:
            pending = Path(output.name)
            try:
                json.dump({"boundary": boundary, **state}, output, allow_nan=False, indent=2)
                output.write("\n")
                output.close()
                os.replace(pending, path)
            finally:
                output.close()
                pending.unlink(missing_ok=True)

    def load_state(self, world, path):
        if self.contexts:
            raise ValueError("CfC state can only be loaded at a settled boundary.")
        boundary, times, updates = world.decision_checkpoint_boundary()
        state = json.loads(Path(path).read_text(encoding="utf-8"))
        if (isinstance(state, dict) and
                (state.get("state_version") != self.memory.state_version or state.get("model") != self.identity)):
            raise ValueError("Incompatible CfC checkpoint version or weights.")
        self.check_world(world)
        if not isinstance(state, dict) or state.get("boundary") != boundary:
            raise ValueError("CfC checkpoint does not belong to this settled world.")
        self.memory.restore(state, times, updates)

    def check_world(self, world):
        if (self.memory.version == V2) != (world.experience_policy is not None):
            raise ValueError("CfC model version does not match the world's experience policy.")


def decision_round(world, harness):
    """Use the same pre-round snapshot for both policy windows."""
    policy = getattr(harness, "policy", None)
    if not isinstance(policy, CfCPolicy):
        return nullcontext()
    policy.check_world(world)
    harness.trace_details = policy.resident_details
    return policy.round_scope(world.tick, world.decision_observations())
