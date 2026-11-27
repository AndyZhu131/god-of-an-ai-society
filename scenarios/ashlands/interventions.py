"""Validated player grants composed from settlement effects."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from agents import has_non_latin_letters
from .factions import council_turn, next_council_round


ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def valid_id(value):
    return isinstance(value, str) and ID_PATTERN.fullmatch(value) is not None


def positive_int(value, maximum):
    return type(value) is int and 1 <= value <= maximum


def _food_reserve(world, effect):
    world.groups[effect["targetId"]]["reserve"] += effect["amount"]
    return {}


def _resource_opportunity(world, effect):
    group = effect["targetId"] if effect["access"] == "group" else None
    point = world.resources.add_point(world, effect["resourceType"], effect["targetLabel"],
                                      effect["amount"], group=group)
    return {"pointId": point}


GRANT_HANDLERS = {"faction_food_reserve": _food_reserve, "resource_opportunity": _resource_opportunity}


@dataclass(frozen=True)
class Interventions:
    charges: int
    powers: tuple

    @classmethod
    def load(cls, path, world):
        data = json.loads(Path(path).read_text(encoding="utf8"))
        if not isinstance(data, dict) or not positive_int(data.get("charges"), 10):
            raise ValueError("Intervention content requires a valid starting influence balance.")
        powers = data.get("powers")
        if not isinstance(powers, list) or not powers:
            raise ValueError("Intervention content requires a list of powers.")
        ids = set()
        for power in powers:
            if not isinstance(power, dict):
                raise ValueError("Each power must be an object.")
            identifier, labels, cost, amount, resource, targets = (
                power.get(key) for key in ("id", "label", "cost", "amount", "resource", "targets"))
            if (not valid_id(identifier) or identifier in ids or not isinstance(labels, dict)
                    or set(labels) != {"en", "zh"} or not _label(labels["en"], english=True)
                    or not _label(labels["zh"]) or not positive_int(cost, data["charges"])):
                raise ValueError("Invalid intervention power ID, label or cost.")
            ids.add(identifier)
            if "kind" in power:
                if (set(power) != {"kind", "id", "label", "cost"} or
                        power["kind"] not in ("reserve_hearing", "verified_account")):
                    raise ValueError("Unsupported intervention definition.")
                continue
            if (not positive_int(amount, 20) or not isinstance(resource, str)
                    or not isinstance(targets, list) or not targets):
                raise ValueError("Invalid grant amount, resource or target list.")
            target_ids = set()
            for target in targets:
                if not isinstance(target, dict):
                    raise ValueError("Each grant target must be an object.")
                target_id, kind, access = (target.get(key) for key in ("id", "kind", "access"))
                if (not valid_id(target_id) or target_id in target_ids or not isinstance(kind, str)
                        or kind not in GRANT_HANDLERS):
                    raise ValueError("Grant targets require unique IDs and a supported effect kind.")
                target_ids.add(target_id)
                if kind == "faction_food_reserve":
                    if resource != "food" or access != "reserve" or target_id not in world.groups:
                        raise ValueError("Faction reserves hold food and require an existing faction.")
                elif (resource not in {"food", "seed"} or world.resources is None
                      or resource not in world.resources.rules["types"]
                      or not positive_int(world.resources.rules.get("maximum_active_points"), 20)
                      or not positive_int(world.resources.rules.get("point_lifetime"), 20)
                      or not (access == "group" and target_id in world.groups
                              or access == "public" and target_id not in world.groups
                              and _label(target.get("label"), english=True))):
                    raise ValueError("Resource grants need a supported type and a public site or eligible group.")
        return cls(data["charges"], tuple(powers))

    def options(self, world, charges):
        options = []
        for power in self.powers:
            if power["cost"] > charges:
                continue
            if "kind" in power:
                choices = hearing_options(world) if power["kind"] == "reserve_hearing" else account_options(world)
                for target_key, effect, description, terms in choices:
                    options.append({"id": f"{power['id']}:{target_key}", "powerId": power["id"],
                                    "label": power["label"]["en"], "labelZh": power["label"]["zh"],
                                    "cost": power["cost"], "effect": effect,
                                    "description": description, "accessTerms": terms})
                continue
            for target in power["targets"]:
                target_id, kind, access = (target[key] for key in ("id", "kind", "access"))
                group = world.groups.get(target_id)
                if access != "public" and (not group or not group["members"]):
                    continue
                if kind == "resource_opportunity" and world.resources.free_slots(world.tick) < 1:
                    continue
                name = target["label"] if access == "public" else group["name"]
                amount, resource = power["amount"], power["resource"]
                if access == "reserve":
                    description = f"Deposit {amount} food into the reserve controlled by {name}."
                    terms = ("The current policy covers members first, then eligible outsiders."
                             if group["reserve_policy"] == "open" else "The current emergency relief policy covers members.")
                    terms += " Later decisions and settlement rules govern use."
                else:
                    description = f"Place {amount} units of {resource} at a new resource opportunity for {name}."
                    terms = ("Any resident with an eligible collection action can request it."
                             if access == "public" else "Only eligible group members can request it.")
                    terms += f" It expires after round {world.tick + world.resources.rules['point_lifetime'] - 1} if unclaimed."
                    if world.resources.rules.get("random_spawns", True):
                        terms += " Uses one slot that could otherwise go to a random resource point."
                options.append({
                    "id": f"{power['id']}:{target_id}", "powerId": power["id"],
                    "label": power["label"]["en"], "labelZh": power["label"]["zh"], "cost": power["cost"],
                    "description": description, "accessTerms": terms,
                    "effect": {"kind": kind, "resourceType": resource, "amount": amount,
                               "targetId": target_id, "targetLabel": name, "access": access},
                })
        return options


def _label(value, *, english=False):
    return (isinstance(value, str) and 0 < len(value) <= 100 and value == value.strip() and value.isprintable()
            and (not english or not has_non_latin_letters(value)))


def hearing_options(world):
    ordinary = next_council_round(world)
    if not world.faction_rules or ordinary is None or ordinary <= world.tick:
        return
    active = set(world.active())
    for key, group in world.groups.items():
        if (not valid_id(key) or not group.get("established") or group.get("leader") not in active
                or group["leader"] not in group["members"] or group["reserve_policy"] not in ("open", "members")):
            continue
        turn = council_turn(world, key, reserve_only=True)
        if len(turn.actions) >= 2:
            yield (key, {"kind": "reserve_hearing", "targetId": key, "targetLabel": group["name"],
                         "access": "council", "ordinaryRound": ordinary},
                   f"Give {group['name']} a reserve-policy review in round {world.tick}, before round {ordinary}.",
                   "The council may keep or change its policy. The hearing supplies no food.")


def account_options(world):
    active = world.active()
    known = {key: {memory.event_id for memory in world.residents[key].memories}
                  | world.verified_accounts.get(key, {}).keys() for key in active}
    records = 0
    for event in reversed(world.events):
        if event["kind"] != "aid" or event["round"] >= world.tick:
            continue
        recipients = [key for key in active if event["id"] not in known[key]
                      and valid_id(f"{event['id']}-{key}")]
        if not recipients:
            continue
        source = event["id"]
        fact = f"{event['actor']} gave one food to {event['target']} in round {event['round']}."
        for key in recipients:
            yield (f"{source}-{key}", {"kind": "verified_account", "targetId": key, "targetLabel": key,
                                       "access": "named resident", "sourceEventId": source,
                                       "sourceRound": event["round"], "fact": fact},
                   f"Deliver record {source} to {key}: {fact}",
                   f"Only {key} learns this account before choosing an action. Their response is their own.")
        records += 1
        if records == 2:
            return


def settle_grant(world, option, command_id):
    effect = option["effect"]
    kind, target = effect["kind"], effect["targetId"]
    actual = effect.copy()
    if kind == "reserve_hearing":
        audience = list(world.groups[target]["members"])
        text = f"The player called an early reserve-policy review for {effect['targetLabel']}."
    elif kind == "verified_account":
        source = effect["sourceEventId"]
        if source in world.verified_accounts.get(target, {}):
            raise ValueError("The recipient already learned this account.")
        audience = [target]
        text = f"{target} learned verified account {source}: {effect['fact']}"
    else:
        actual.update(GRANT_HANDLERS[kind](world, effect))
        kind = "player_grant"
        audience = list(world.groups[target]["members"]) if effect["access"] == "group" else world.active()
        if "pointId" in actual:
            target = actual["pointId"]
            text = (f"Player opened resource opportunity {target} for {effect['targetLabel']}: "
                    f"{effect['amount']} units of {effect['resourceType']}.")
        else:
            text = f"Player deposited {effect['amount']} food into the reserve controlled by {effect['targetLabel']}."
    event_id = world.emit(kind, "player", target, text, audience=audience, details=actual)
    world.events[-1].update(phase="intervention", sequence=len(world.events),
                            audience=audience, commandId=command_id)
    if kind == "verified_account":
        world.verified_accounts.setdefault(target, {})[source] = {
            "source_event_id": source, "source_round": effect["sourceRound"],
            "delivery_event_id": event_id, "fact": effect["fact"]}
    return {"optionId": option["id"], "cost": option["cost"], "effect": actual, "eventId": event_id}
