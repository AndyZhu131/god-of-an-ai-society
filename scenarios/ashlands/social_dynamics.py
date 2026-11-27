"""Bounded interpersonal and civic consequences for the settlement."""

from dataclasses import replace

from agents import Action
from society.characters import Relationship


def clamp(value):
    return round(max(-1, min(1, value)), 3)


def change_relationship(world, observer, other, delta, cause):
    if observer == other or observer not in world.residents or other not in world.residents:
        return
    person = world.residents[observer]
    old = person.relationships.get(other, Relationship())
    after = clamp(old.affinity + delta)
    if after == old.affinity:
        return
    person.relationships[other] = replace(old, affinity=after)
    world.relationship_updates.append({"round": world.tick, "observer": observer, "other": other,
                                       "before": old.affinity, "after": after, "cause": cause})
    if (old.affinity < 0.5 <= after or old.affinity > -0.5 >= after
            or old.affinity >= 0.5 > after or old.affinity <= -0.5 < after):
        world.emit("relationship_changed", observer, other,
                   f"{observer}'s affinity toward {other} changed from {old.affinity:.3f} to {after:.3f}.",
                   audience=(observer,), details={"before": old.affinity, "after": after, "cause": cause})


def reputation(world, resident, delta, cause=None):
    before = world.reputation.get(resident, 0.0)
    after = clamp(before + delta)
    world.reputation[resident] = after
    if before != after:
        world.reputation_updates.append({"round": world.tick, "resident": resident,
                                         "before": before, "after": after, "cause": cause})


def diplomacy_record(world, first, second):
    pair = sorted((first, second))
    key = "|".join(pair)
    return world.diplomacy.setdefault(key, {"groups": pair, "affinity": 0.0, "pact": False, "offers": []})


def diplomacy_actions(world, identifier):
    group = world.groups[identifier]
    for other, rival in world.groups.items():
        if other == identifier or not rival["members"]:
            continue
        relation = diplomacy_record(world, identifier, other)
        if not relation["pact"] and identifier not in relation["offers"]:
            yield Action(f"pact:{other}", f"Offer a mutual cooperation pact to {other}; both must consent.",
                         0, "pact", other)
        if group["reserve"] > 0:
            yield Action(f"aid:{other}", f"Contribute one reserve food to {other} as diplomatic aid.",
                         1, "diplomatic_aid", other)
            yield Action(f"dispute:{other}", f"Register an abstract civic dispute with {other}; costs one reserve food.",
                         1, "dispute", other)


def apply_diplomacy(world, organization, leader, action):
    other = action.target
    relation = diplomacy_record(world, organization, other)
    group, rival = world.groups[organization], world.groups[other]
    events = []
    if action.kind == "pact":
        if organization not in relation["offers"]:
            relation["offers"].append(organization)
        events.append(world.emit("pact_offered", organization, other,
                                 f"{organization} offered a cooperation pact to {other}.", audience=world.active()))
        if set(relation["offers"]) == set(relation["groups"]):
            relation["pact"] = True
            relation["affinity"] = clamp(relation["affinity"] + 0.3)
            relation["offers"] = []
            events.append(world.emit("faction_pact", organization, other,
                                     f"{organization} and {other} formed a cooperation pact.", audience=world.active()))
            reputation(world, leader, 0.1, events[-1])
    elif action.kind == "diplomatic_aid":
        if group["reserve"] < 1:
            return events, "contested"
        group["reserve"] -= 1
        rival["reserve"] += 1
        relation["affinity"] = clamp(relation["affinity"] + 0.2)
        events.append(world.emit("diplomatic_aid", organization, other,
                                 f"{organization} gave one reserve food to {other}.", audience=world.active()))
        reputation(world, leader, 0.08, events[-1])
        if rival.get("leader"):
            change_relationship(world, rival["leader"], leader, 0.2, events[-1])
    elif action.kind == "dispute":
        if group["reserve"] < 1:
            return events, "contested"
        group["reserve"] -= 1
        relation["affinity"] = clamp(relation["affinity"] - 0.3)
        relation["pact"] = False
        relation["offers"] = []
        events.append(world.emit("faction_dispute", organization, other,
                                 f"{organization} registered a civic dispute with {other}, ending any pact.",
                                 audience=world.active()))
        reputation(world, leader, -0.05, events[-1])
        if rival.get("leader"):
            change_relationship(world, rival["leader"], leader, -0.3, events[-1])
    return events, "applied"


def resolve_civic_conflicts(world, disputes):
    """Reciprocal disputes create an abstract game disruption, not a physical combat system."""
    for first, second in sorted(disputes):
        if first >= second or (second, first) not in disputes:
            continue
        for identifier in (first, second):
            group = world.groups[identifier]
            group["disrupted_until"] = world.tick + 1
            for resident in group["members"]:
                world.affiliation[resident][identifier] = max(0, world.affiliation[resident][identifier] - 0.1)
        world.emit("faction_conflict", first, second,
                   f"{first} and {second} entered an abstract civic conflict; cohesion fell and joint production bonuses were suspended through next round.",
                   audience=world.active())


def resolve_pact_relief(world):
    for relation in world.diplomacy.values():
        if not relation["pact"]:
            continue
        first, second = relation["groups"]
        for donor, receiver in ((first, second), (second, first)):
            source, target = world.groups[donor], world.groups[receiver]
            if (source["members"] and target["members"] and source["reserve"] >= 2 and target["reserve"] == 0
                    and any(world.stock[key]["food"] == 0 for key in target["members"])):
                source["reserve"] -= 1
                target["reserve"] += 1
                world.emit("pact_relief", donor, receiver, f"{donor} transferred one reserve food to {receiver} under their pact.",
                           audience=world.active())


def leader_support(world, identifier):
    group = world.groups[identifier]
    leader = group.get("leader")
    members = group["members"]
    if not leader or not members:
        return 0.0
    votes = []
    for member in members:
        relation = world.residents[member].relationships.get(leader, Relationship())
        votes.append(max(0, min(1, 0.5 + 0.25 * relation.affinity + 0.15 * relation.trust
                                + 0.1 * world.reputation.get(leader, 0))))
    return round(sum(votes) / len(votes), 3)


def record_recall(world, member, group_id):
    group = world.groups[group_id]
    leader = group.get("leader")
    if member not in group["members"] or not leader or member == leader:
        return None
    votes = group.setdefault("recall_votes", [])
    if member not in votes:
        votes.append(member)
    return world.emit("recall_vote", member, group_id, f"{member} voted to recall {leader}.",
                      audience=group["members"])


def resolve_recalls(world):
    for identifier, group in world.groups.items():
        leader = group.get("leader")
        votes = [key for key in group.get("recall_votes", []) if key in group["members"] and key != leader]
        group["recall_votes"] = votes
        if leader in group["members"] and len(votes) > len(group["members"]) / 2:
            group["recall_excluded"] = leader
            group["next_election"] = world.tick
            group["recall_votes"] = []
            event = world.emit("leader_recalled", leader, identifier, f"{identifier} recalled {leader} by a majority vote.",
                               audience=world.active(), details={"votes": votes, "members": len(group["members"])})
            reputation(world, leader, -0.2, event)
