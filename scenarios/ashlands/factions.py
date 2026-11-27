"""Scenario-specific organizations and their abstract, bounded civic decisions."""

import json
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path
from random import Random

from agents import Action, ActionOutcome, AgentHarness, Decision, Turn
from society.characters import Attributes, Traits
from .social_dynamics import (apply_diplomacy, change_relationship, diplomacy_actions, leader_support,
                              reputation, resolve_civic_conflicts)


FACTIONS = Path(__file__).with_name("factions.json")


def initialize(world, path, seed):
    data = json.loads(Path(path).read_text(encoding="utf8"))
    world.rules["premise"] = data["premise"]
    world.rules["council_interval"] = data["council_interval"]
    world.rules["research_cost"] = data["research_cost"]
    world.rules["research_bonus"] = data["research_bonus"]
    for field in ("election_interval", "dues_interval", "dues_reserve_floor", "attribute_range"):
        world.rules[field] = data[field]
    rng = Random(seed + 400)
    for person in world.residents.values():
        person.template = replace(person.template, attributes=Attributes(
            *(rng.randint(*data["attribute_range"]) for _ in range(3))))
    for faction in data["factions"]:
        identifier = faction["id"]
        members = faction["members"]
        if (identifier in world.groups or not members or
                any(key not in world.residents or key in world.npc_ids for key in members)
                or len(members) != len(set(members))):
            raise ValueError("Initial factions need unique IDs and distinct existing residents.")
        ideology = Traits.from_dict(faction["traits"])
        world.groups[identifier] = {key: value for key, value in faction.items() if key != "id"}
        if faction["leader"] not in members:
            raise ValueError("The initial leader must be a member.")
        world.groups[identifier].update({"research_level": 0, "public_aid": 0, "established": True,
                                         "next_election": world.tick + data["election_interval"],
                                         "recall_votes": [], "leader_support": 0.5,
                                         "effective_traits": ideology.to_dict()})
        for key in members:
            world.npc_ids.add(key)
            person = world.residents[key]
            # Long-standing members partly reflect their faction's values without becoming identical.
            aligned = Traits.from_dict({trait: round((value + person.traits.to_dict()[trait]) / 2, 3)
                                        for trait, value in ideology.to_dict().items()})
            person.template = replace(person.template, traits=aligned)
            person.traits = aligned
            person.group_ids = [identifier]
            world.affiliation[key][identifier] = 0.25


def update_leadership(world):
    for identifier, group in world.groups.items():
        members = [key for key in group["members"] if world.residents[key].status == "active"]
        incumbent = group.get("leader")
        if not members:
            group["leader"] = None
            group["leader_support"] = 0.0
            group["recall_votes"] = []
            continue
        if incumbent not in members or world.tick >= group["next_election"]:
            excluded = group.pop("recall_excluded", None)
            reason = "recall" if excluded else "vacancy" if incumbent not in members else "scheduled_election"
            candidates = [key for key in members if key != excluded] or members
            ballots = {}
            for voter_id in members:
                voter = world.residents[voter_id]

                def support(candidate_id):
                    candidate = world.residents[candidate_id]
                    trust = voter.relationships.get(candidate_id)
                    similarity = 1 - sum(abs(voter.traits.to_dict()[trait] - value)
                                         for trait, value in candidate.traits.to_dict().items()) / 6
                    return (candidate.attributes.charisma / 10 + candidate.traits.integrity * 0.25
                            + (trust.trust if trust else 0) * 0.5 + similarity * 0.5
                            + (trust.affinity if trust else 0) * 0.4
                            + world.reputation.get(candidate_id, 0) * 0.25)

                ballots[voter_id] = max(candidates, key=lambda key: (support(key), key == incumbent))
            tally = Counter(ballots.values())
            winner = max(candidates, key=lambda key: (tally[key], key == incumbent,
                                                   world.residents[key].attributes.charisma))
            group["leader"] = winner
            group["next_election"] = world.tick + world.rules["election_interval"]
            group["recall_votes"] = []
            record = {"round": world.tick, "organization": identifier, "previous": incumbent, "winner": winner,
                      "ballots": ballots, "tally": dict(tally), "reason": reason}
            world.elections.append(record)
            vote_text = ", ".join(f"{candidate}={count}" for candidate, count in tally.items())
            previous = f"; previous leader {incumbent}" if incumbent and incumbent != winner else ""
            world.emit("leader_changed" if incumbent != winner else "leader_confirmed", winner, identifier,
                       f"{group['name']} elected {winner} as leader ({reason.replace('_', ' ')}{previous}; votes: {vote_text}).",
                       audience=world.active(), details=record)
        leader = world.residents[group["leader"]]
        group["effective_traits"] = {
            trait: round(value * 0.5 + sum(world.residents[key].traits.to_dict()[trait] for key in members)
                         / len(members) * 0.3 + leader.traits.to_dict()[trait] * 0.2, 3)
            for trait, value in group["traits"].items()
        }
        group["leader_support"] = leader_support(world, identifier)


def collect_dues(world, starting_membership):
    if world.tick % world.rules["dues_interval"]:
        return
    for key, group_id in starting_membership.items():
        if group_id is None or world.group_of(key) != group_id:
            continue
        group = world.groups[group_id]
        dues = group["dues"]
        if dues and world.stock[key]["food"] - dues >= world.rules["dues_reserve_floor"]:
            world.stock[key]["food"] -= dues
            group["reserve"] += dues
            event = world.emit("membership_dues", key, group_id, f"{key} paid {dues} food in membership dues.",
                               audience=group["members"])
            if group.get("leader"):
                change_relationship(world, key, group["leader"], -0.04, event)


def next_council_round(world):
    interval = world.rules.get("council_interval", 3)
    if interval is not None:
        return world.tick + (1 - world.tick) % interval


def council_turn(world, identifier, *, reserve_only=False):
    group = world.groups[identifier]
    actions = [
        Action("hold", "Keep the current policy and preserve reserves.", 0, "hold"),
        Action("policy:open", "Offer emergency food relief to nonmembers after covering members.",
               0, "policy", "open"),
        Action("policy:members", "Reserve emergency food for members only.", 0, "policy", "members"),
        Action("dues:0", "Set membership dues to zero.", 0, "dues", "0"),
        Action("dues:1", "Set membership dues to one food; members with insufficient reserves are exempt.", 0, "dues", "1"),
    ]
    cost = world.rules["research_cost"]
    if group["reserve"] >= cost and not group["research_level"]:
        actions.append(Action("invest", f"Spend {cost} reserve food on a permanent joint-production bonus.",
                              cost, "invest"))
    actions.extend(diplomacy_actions(world, identifier))
    if reserve_only:
        actions = [action for action in actions if action.kind == "hold" or
                   (action.kind == "policy" and action.target != group["reserve_policy"])]
    card = {
        "round": world.tick, "organization": identifier, "group": group,
        "leader": {"id": group["leader"], "traits": world.residents[group["leader"]].traits.to_dict(),
                   "attributes": asdict(world.residents[group["leader"]].attributes),
                   "reputation": world.reputation.get(group["leader"], 0)},
        "diplomacy": [relation for relation in world.diplomacy.values() if identifier in relation["groups"]],
        "dues_rules": {"interval": world.rules["dues_interval"], "minimum_remaining_food": world.rules["dues_reserve_floor"]},
        "members": [{"id": key, **world.stock[key]} for key in group["members"]],
        "nonmember_food_shortages": sum(world.stock[key]["food"] < world.rules["consumption"]
                                        for key in world.active() if key not in group["members"]),
        "other_organizations": {key: {"members": len(value["members"]),
                                      "reserve": value["reserve"],
                                      "reserve_policy": value.get("reserve_policy", "members")}
                                for key, value in world.groups.items() if key != identifier},
        "actions": [{"id": item.id, "label": item.label} for item in actions],
    }
    return Turn(group["leader"], json.dumps(card, separators=(",", ":")), tuple(actions), world.tick)


def scripted_council(turn):
    card = json.loads(turn.card)
    group = card["group"]
    values = group["effective_traits"]
    if (values["compassion"] >= 1.5 and group["reserve_policy"] != "open"):
        return Decision("policy:open", reason="Maintain broad emergency relief.")
    if values["compassion"] < 0.5 and group["reserve_policy"] != "members":
        return Decision("policy:members", reason="Prioritize member reserves.")
    if (values["integrity"] >= 1.5 and values["generosity"] < 1
            and card["nonmember_food_shortages"] == 0
            and all(member["food"] >= 2 for member in card["members"])
            and any(action.id == "invest" for action in turn.actions)):
        return Decision("invest", reason="Invest surplus reserves in long-term productivity.")
    return Decision("hold", reason="Keep resources and the current charter.")


def govern(world, policy, hearing=None):
    regular = next_council_round(world)
    if hearing and (regular is None or regular == world.tick):
        raise ValueError("An early hearing requires a later ordinary review.")
    if not hearing and regular != world.tick:
        return
    turns = {group["leader"]: council_turn(world, key, reserve_only=bool(hearing))
             for key, group in world.groups.items()
             if group.get("established") and group["members"] and group["leader"]
             and (not hearing or key == hearing["effect"]["targetId"])}
    if not turns:
        if hearing:
            raise ValueError("The requested council could not convene.")
        return
    harness = AgentHarness.wrap(policy or scripted_council)
    choices = harness.collect(turns.values())
    outcomes = {}
    disputes = set()
    for leader, choice in choices.items():
        action = turns[leader].action_for(choice)
        if action is None:
            if hearing:
                raise ValueError("The hearing did not return a legal reserve-policy decision.")
            outcomes[leader] = ActionOutcome(choice.action_id, "invalid")
            continue
        key = json.loads(turns[leader].card)["organization"]
        group = world.groups[key]
        events = []
        previous_policy = group["reserve_policy"]
        if action.kind == "policy" and group["reserve_policy"] != action.target:
            group["reserve_policy"] = action.target
            events.append(world.emit("faction_policy", leader, key,
                                     f"{group['name']} changed its reserve policy to {action.target}.",
                                     audience=world.active()))
        elif action.kind == "invest":
            group["reserve"] -= action.cost
            group["research_level"] = 1
            events.append(world.emit("faction_research", leader, key,
                                     f"{group['name']} invested in joint production.", audience=world.active()))
            reputation(world, leader, 0.07, events[-1])
        elif action.kind == "dues" and group["dues"] != int(action.target):
            group["dues"] = int(action.target)
            events.append(world.emit("faction_dues_changed", leader, key,
                                     f"{group['name']} set membership dues to {action.target} food.",
                                     audience=world.active()))
        elif action.kind in ("pact", "diplomatic_aid", "dispute"):
            events, status = apply_diplomacy(world, key, leader, action)
            if action.kind == "dispute" and status == "applied":
                disputes.add((key, action.target))
            outcomes[leader] = ActionOutcome(action.id, status, tuple(events))
            continue
        if hearing:
            result = group["reserve_policy"]
            verb = "retained" if result == previous_policy else "adopted"
            events.append(world.emit("hearing_decision", leader, key,
                                     f"{group['name']} {verb} the {result} reserve policy.",
                                     audience=world.active()))
            world.events[-1].update(sourceEventId=hearing["eventId"], actionId=action.id,
                                    previousPolicy=previous_policy, settledPolicy=result)
        outcomes[leader] = ActionOutcome(action.id, "applied", tuple(events))
    resolve_civic_conflicts(world, disputes)
    harness.settle(outcomes)
