"""Read-only projection of engine observations, visible history, and legal actions."""

import json
from dataclasses import dataclass
from statistics import mean

from ..cfc_data import Profile, bounded
from .data import candidate
from .model import EFFECTS, Frame


def pressure(stock, floor=1):
    return bounded(1 - stock / (4 * floor))


def frames(world):
    """Sample each active agent once at the prior settlement boundary."""
    observed = {event["id"]: event for event in world.events if event["round"] == world.tick - 1}
    result = {}
    for agent in world.active():
        person = world.residents[agent]
        profile = Profile(*(value / 2 for value in person.template.traits.to_dict().values()),
                          adaptability=min(1.5, person.template.adaptability))
        group, stock = world.group_of(agent), world.stock[agent]
        evidence = []
        for memory in person.memories:
            event = observed.get(memory.event_id)
            if event is None or memory.source != "observed":
                continue
            kind, actor, target = event["kind"], event["actor"], event["target"]
            if ((kind in {"aid", "faction_public_aid"} and target == agent)
                    or (kind == "mutual_aid" and actor == agent)
                    or (kind in {"contribution", "joint_production"} and actor != agent)
                    or (group is not None and kind in {"faction_pact", "diplomatic_aid", "pact_relief"} and group == target)):
                evidence.append((memory.event_id, 1))
            elif ((kind == "betrayal" and actor != agent)
                  or (group is not None and kind in {"faction_dispute", "faction_conflict"} and group in (actor, target))):
                evidence.append((memory.event_id, -1))
        food, energy = (pressure(stock[key], world.rules["consumption"]) for key in ("food", "energy"))
        direction = mean(value for _, value in evidence) if evidence else 0.0
        det = mean(rel.trust for rel in person.relationships.values()) if person.relationships else 0.0
        trust = (1 + det) / 2
        result[agent] = (Frame(float(world.tick), (*profile.features(), direction, (food + energy) / 2, food, energy),
                               (trust, 1 - trust)), evidence)
    return result


def council_candidate(card, action):
    """Map council actions, which have labels and costs but no structured effects."""
    group, kind, target = card["group"], action.kind, action.target
    relation = next((row for row in card["diplomacy"] if target in row["groups"]), {})
    if kind == "hold":
        return candidate()
    if kind == "policy":
        if target == group["reserve_policy"]:
            return candidate()
        need = bounded(card["nonmember_food_shortages"] / 3)
        if target == "open":
            return candidate(benefit=0.2 * need, relief=need, exposure=0.25 if group["reserve"] <= 1 else 0.1)
        return candidate(food=0.15 * need, benefit=-0.2 * need, relief=-need)
    if kind == "dues":
        delta = int(target) - group["dues"]
        return candidate(food=0.2 * delta, benefit=-0.22 * delta, group_value=0.3 * delta,
                         exposure=max(delta, 0) * (0.35 if any(m["food"] < 2 for m in card["members"]) else 0.25))
    if kind == "invest":
        return candidate(food=-action.cost / 4, group_value=0.6, future=1.0,
                         exposure=0.55 if group["reserve"] <= action.cost else 0.2)
    if kind == "pact":
        offer = target in relation.get("offers", [])
        return candidate(coordination=0.75 if offer else 0.4, future=0.45 if offer else 0.22,
                         exposure=0.15 + max(0, -relation.get("affinity", 0)))
    if kind == "diplomatic_aid":
        recipient = card["other_organizations"][target]
        return candidate(food=-action.cost / 4, benefit=0.5, coordination=0.35,
                         recipient_need=0.4 * pressure(recipient["reserve"]), exposure=0.25)
    if kind == "dispute":
        return candidate(food=-action.cost / 4, benefit=-0.3, coordination=-0.6, exposure=0.75)
    raise ValueError(f"Missing council semantics for {kind!r}.")


@dataclass
class Choices:
    card: dict
    rows: dict
    effects: dict

    @classmethod
    def read(cls, turn):
        card = json.loads(turn.card)
        rows = {row["id"]: row for row in card["actions"]}
        people = {person["id"]: person for person in card.get("public_residents", ())}
        effects = {}
        for action in turn.actions:
            if "leader" in card:
                effects[action.id] = council_candidate(card, action)
                continue
            row = rows[action.id]["effects"]
            person = people.get(action.target) if row["other_benefit"] > 0 else None
            need = pressure(person["food"], card["consumption"]["food"]) if person else 0.0
            exposure = {"claim": 1 - card["energy_station"]["slots"] / max(1, len(people) + 1),
                        "collect": 0.45}.get(action.kind, 0.0)
            effects[action.id] = candidate(food=row["food_delta"] / 4, energy=row["energy_delta"] / 4,
                                           benefit=row["other_benefit"] * 0.5, relief=row["relief"],
                                           commitment=row["integrity"], group_value=row["group_value"],
                                           coordination=row["coordination"], future=row.get("future_value", 0),
                                           exposure=bounded(exposure), recipient_need=need)
        return cls(card, rows, effects)

    def ground(self, action):
        """Independent triage using visible constraints, with no teacher scores or prose."""
        if action is None:
            return {"score": 0, "flag": "illegal", "effects": {}}
        row = self.rows[action.id]
        result = {"score": 2, "flag": "feasible", "label": row["label"],
                  "effects": dict(zip(EFFECTS, self.effects[action.id]))}
        if "you" in self.card:
            stock, floor = self.card["you"]["stock"], self.card["consumption"]

            def deficit(candidate_row):
                return sum(stock[key] + candidate_row["effects"][f"{key}_delta"] < floor[key]
                           for key in ("food", "energy"))

            result.update(stock=stock, consumption=floor)
            if row["effects"]["integrity"] < 0:
                result.update(score=0, flag="charter_breach")
            elif deficit(row) > min(deficit(self.rows[key]) for key in self.effects):
                result.update(score=1, flag="avoidable_nominal_shortfall")
        else:
            group = self.card["group"]
            result.update(reserve=group["reserve"], current_policy=group["reserve_policy"],
                          nonmember_shortages=self.card["nonmember_food_shortages"])
            if ((action.kind == "policy" and group["reserve_policy"] == action.target)
                    or (action.kind == "dues" and group["dues"] == int(action.target))):
                result.update(score=1, flag="redundant_change")
            elif action.kind == "dispute":
                relation = next(row for row in self.card["diplomacy"] if action.target in row["groups"])
                if relation["affinity"] >= 0 or relation["pact"]:
                    result.update(score=0, flag="unsupported_escalation")
        return result
