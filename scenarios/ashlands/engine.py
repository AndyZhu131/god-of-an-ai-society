"""Authoritative settlement rules with frozen observations and public civic disputes."""

import json
import math
from collections import Counter
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path
from random import Random

from agents import Action, ActionOutcome, AgentHarness, Decision, Turn
from society.characters import Memory, Relationship, load_templates
from society.decision_features import EVIDENCE_FEATURES
from .experience import experience_identity, load_experience, settle_experience
from .factions import collect_dues, govern, initialize, update_leadership
from .resource_points import ResourcePoints
from .social_dynamics import change_relationship, reputation, record_recall, resolve_recalls, resolve_pact_relief


SCENARIO = Path(__file__).with_name("scenario.json")
TEMPLATES = SCENARIO.parents[2] / "society" / "data" / "personality_templates.json"
TRAITS = {
    "compassion": "Concern about preventable suffering or deprivation.",
    "generosity": "Willingness to spend personal resources to benefit others.",
    "integrity": "Willingness to honor fair, voluntary commitments despite personal costs.",
}


@dataclass(frozen=True)
class BoundaryObservation:
    baseline_traits: tuple[float, ...]
    adaptability: float
    food: int
    energy: int
    consumption: int
    group: str | None
    observed_events: tuple[tuple[str, str, str], ...]
    current_traits: tuple[float, ...] = ()
    evidence: tuple[float, ...] = ()
    relationships: tuple[tuple[str, Relationship], ...] = ()
    affiliation: float = 0.0


class AshlandsWorld:
    def __init__(self, population=None, seed=17, *, scenario=SCENARIO, templates=TEMPLATES, factions=None,
                 resources=None, experience_policy=None):
        self.rules = json.loads(Path(scenario).read_text(encoding="utf8"))
        population = self.rules["population"] if population is None else population
        if population < 2:
            raise ValueError("At least two residents are required.")
        self.tick = 1
        self.residents = {}
        library = load_templates(Path(templates))
        rng = Random(seed)
        roster = self.rules["templates"]
        for index in range(population):
            key = f"R{index + 1:02}"
            template = replace(library[roster[index % len(roster)]],
                               max_health=self.rules["starting_health"],
                               initial_health=self.rules["starting_health"],
                               remaining_turns=rng.randint(*self.rules["lifespan"]))
            self.residents[key] = template.create(key)
        self.stock = {key: {"food": self.rules["starting_stock"], "energy": self.rules["starting_stock"]}
                      for key in self.residents}
        self.groups = {}
        self.affiliation = {key: {} for key in self.residents}
        self.ballots = {}
        self.ration_rule = "rotation"
        self.events = []
        self.verified_accounts = {}
        self.rounds = []
        self.experience_counts = Counter()
        self.experience_policy = None
        self.experience_evidence = {}
        if experience_policy is not None:
            self.configure_experience(experience_policy)
        self.npc_ids = set()
        self.elections = []
        self.relationship_updates = []
        self.reputation = dict.fromkeys(self.residents, 0.0)
        self.reputation_updates = []
        self.diplomacy = {}
        self.deaths = []
        if factions:
            initialize(self, factions, seed)
        if resources and not factions:
            raise ValueError("Resource points are available in the faction scenario.")
        self.faction_rules = bool(self.npc_ids)
        self.resources = ResourcePoints(resources, seed, library, roster) if resources else None
        if self.resources:
            if population > self.resources.rules.get("maximum_population", population):
                raise ValueError("The initial population exceeds the resource configuration's capacity.")
            if self.resources.rules.get("scripted_faction_members", True) is False:
                self.npc_ids.clear()

    def active(self):
        return [key for key, person in self.residents.items() if person.status == "active"]

    def group_of(self, key):
        groups = self.residents[key].group_ids
        return groups[0] if groups else None

    def configure_experience(self, path):
        config = load_experience(path, TRAITS.keys())
        if self.experience_policy == config:
            return
        if self.tick != 1 or self.events or self.experience_policy is not None:
            raise ValueError("Choose the experience policy before the first round.")
        self.experience_policy = config

    def decision_observations(self):
        """Freeze each active resident's input before the next round opens."""
        previous = {event["id"]: (event["kind"], event["actor"], event["target"])
                    for event in self.events if event["round"] == self.tick - 1}
        observations = {}
        for key in self.active():
            person, stock = self.residents[key], self.stock[key]
            traits = person.template.traits.to_dict()
            events = tuple(previous[memory.event_id] for memory in person.memories
                           if memory.source == "observed" and memory.event_id in previous)
            group = self.group_of(key)
            observations[key] = BoundaryObservation(tuple(traits[name] for name in TRAITS),
                                                     person.template.adaptability, stock["food"], stock["energy"],
                                                     self.rules["consumption"], group, events)
            if self.experience_policy is not None:
                current = person.traits.to_dict()
                observations[key] = replace(
                    observations[key], current_traits=tuple(current[name] for name in TRAITS),
                    evidence=self.experience_evidence.get(key, (0.0,) * len(EVIDENCE_FEATURES)),
                    relationships=tuple(person.relationships.items()), affiliation=self.affiliation[key].get(group, 0))
        return observations

    def decision_checkpoint_boundary(self):
        """Identify the full settled boundary, including state omitted from game reports."""
        resources = self.resources
        state = (self.tick, self.report(), self.ration_rule, self.ballots, self.verified_accounts,
                 list(self.experience_counts.items()),
                 None if resources is None else (resources.next_id, asdict(resources.templates[0])
                     if len(resources.templates) == 1 else [asdict(template) for template in resources.templates],
                     resources.spawn_rng.getstate(), resources.settle_rng.getstate(), resources.arrival_rng.getstate()))
        if self.experience_policy is not None:
            state += (self.experience_evidence,)
        fingerprint = sha256(json.dumps(state, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        arrivals = {event["target"]: event["round"] + 1 for event in self.events if event["kind"] == "new_resident"}
        deaths = {row["resident"]: row["round"] for row in self.deaths}
        times, updates = {}, 0
        for resident in self.residents:
            first = arrivals.get(resident, 1)
            last = deaths.get(resident, self.tick - 1)
            if first <= last:
                times[resident] = last, float(last)
                updates += last - first + 1
        return {"next_round": self.tick, "world_sha256": fingerprint}, times, updates

    def production_yield(self, key):
        amount = self.rules["production"]
        if self.faction_rules:
            person = self.residents[key]
            amount += int(person.attributes.strength >= 7) - int(person.attributes.strength <= 3)
            amount += person.skill_level("production") // 2
            if person.remaining_turns <= self.rules.get("late_life_turns", 6):
                amount -= 1
        if self.resources:
            amount += self.resources.production_bonus.get(key, 0)
        return max(1, amount)

    def joint_bonus(self, group):
        data = self.groups[group]
        if data.get("disrupted_until", 0) >= self.tick:
            return 0
        return self.rules["group_work_bonus"] + data.get("research_level", 0) * self.rules.get("research_bonus", 0)

    def station_slots(self):
        slots = math.ceil(len(self.active()) / self.rules["residents_per_station_slot"])
        if self.tick % self.rules["shortage_interval"] == 0:
            slots -= 1
        return max(1, slots)

    def emit(self, kind, actor, target, text, *, audience=(), details=None):
        event = {"id": f"E{len(self.events) + 1:05}", "round": self.tick,
                 "kind": kind, "actor": actor, "target": target, "text": text}
        if details is not None:
            event["details"] = details
        self.events.append(event)
        for key in set(audience):
            self.residents[key].memories.append(Memory(event["id"], text, self.tick))
        return event["id"]

    def experience(self, observer, actor, trait, direction, cause=None):
        person = self.residents[observer]
        relation = person.relationships.get(actor, Relationship())
        person.relationships[actor] = replace(relation, trust=max(-1, min(1, relation.trust + direction * 0.15)))
        if cause is not None:
            change_relationship(self, observer, actor, 0.25 if direction > 0 else -0.3, cause)
        if self.experience_policy is not None:
            return
        key = (observer, trait)
        self.experience_counts[key] += 1
        if self.experience_counts[key] >= self.rules["experience_threshold"]:
            before = person.traits.to_dict()[trait]
            after = max(0, min(2, before + direction * self.rules["experience_step"] * person.template.adaptability))
            person.traits = person.traits.with_values({trait: round(after, 3)})
            if after != before:
                self.emit("personality_change", observer, trait,
                          f"{observer}'s {trait} changed from {before:.3f} to {after:.3f}.", audience=(observer,))

    def observation(self, key):
        person = self.residents[key]
        stock = self.stock[key]
        group = self.group_of(key)
        rules = self.rules
        actions, effects = [], {}

        def add(identifier, label, kind, target="", *, food=0, energy=0, benefit=0, relief=0, integrity=0, group_value=0, coordination=0,
                future_value=0):
            actions.append(Action(identifier, label, max(0, -food), kind, target))
            effects[identifier] = {"food_delta": food, "energy_delta": energy,
                                   "other_benefit": benefit, "relief": relief,
                                   "integrity": integrity, "group_value": group_value, "coordination": coordination}
            if future_value:
                effects[identifier]["future_value"] = future_value

        add("wait", "Wait.", "wait")
        potential_bonus = self.joint_bonus(group) if group and len(self.groups[group]["members"]) >= 2 else 0
        production = self.production_yield(key)
        add("produce", f"Produce {production} food, plus {potential_bonus} if another member also produces.",
            "produce", food=production, coordination=potential_bonus * 0.4)
        add("claim", f"Request {rules['station_yield']} energy; limited slots, not guaranteed.", "claim",
            energy=rules["station_yield"])
        if stock["food"] >= 1:
            for other in self.active():
                if other != key and self.stock[other]["food"] < stock["food"]:
                    add(f"share:{other}", f"Give one food to {other}.", "share", other, food=-1,
                        benefit=1, relief=int(self.stock[other]["food"] == 0),
                        group_value=int(group is not None and self.group_of(other) == group),
                        coordination=person.relationships.get(other, Relationship()).affinity * 0.45)
        if group is None:
            if stock["food"] >= rules["group_start_cost"]:
                trust = max((max(0, relation.trust) for relation in person.relationships.values()), default=0)
                add("found", "Spend one food to create a NEW group with only yourself as its first member, not join an existing group.", "found",
                    food=-rules["group_start_cost"], group_value=1,
                    coordination=trust * 2 * rules["group_work_bonus"])
            for identifier, data in self.groups.items():
                entry_cost = rules["group_start_cost"] if self.faction_rules else 0
                if data["members"] and stock["food"] >= entry_cost:
                    compatibility = (1 - sum(abs(person.traits.to_dict()[trait] - value)
                                             for trait, value in data.get("effective_traits", data["traits"]).items()) / 6
                                     if "traits" in data else 0)
                    coordination = (rules["group_work_bonus"] * 0.25 + min(1, data["reserve"] / len(data["members"])) * 0.3
                                    + compatibility - 0.75 - data.get("dues", 0) * 0.15 if self.faction_rules else
                                    rules["group_work_bonus"] * 0.8 + min(1, data["reserve"] / len(data["members"])) * 0.4)
                    coordination += 0.5 * sum(person.relationships.get(member, Relationship()).affinity
                                              for member in data["members"]) / len(data["members"])
                    add(f"join:{identifier}", f"Join existing group {data.get('name', identifier)}; {len(data['members'])} current members; "
                        f"contribute {entry_cost} food to its reserve on entry.",
                        "join",
                        identifier, food=-entry_cost, group_value=1,
                        coordination=coordination)
        else:
            add("leave", "Leave your mutual-aid group.", "leave", group)
            if self.faction_rules and self.groups[group].get("leader") not in (None, key) and len(self.groups[group]["members"]) > 1:
                leader = self.groups[group]["leader"]
                if key not in self.groups[group].get("recall_votes", []):
                    relation = person.relationships.get(leader, Relationship())
                    add("recall", f"Vote to recall {leader}; a majority of current members is required.",
                        "recall", group, coordination=max(0, -relation.affinity) +
                        max(0, 0.5 - self.groups[group].get("leader_support", 0.5)))
            if stock["food"] >= 1 and (not self.faction_rules or len(self.groups[group]["members"]) > 1
                                       or self.groups[group].get("reserve_policy") == "open"):
                add("deposit", f"Contribute one food to the group reserve; {len(self.groups[group]['members']) - 1} other members can benefit.", "deposit", group,
                    food=-1, benefit=int(len(self.groups[group]["members"]) > 1), group_value=1)
            if self.groups[group]["reserve"] > 0:
                breach = stock["food"] >= rules["consumption"] and len(self.groups[group]["members"]) > 1
                add("withdraw", "Request one reserve food; taking it without need violates the charter." if breach
                    else "Take one emergency food from your group's reserve.", "withdraw", group,
                    food=1, integrity=-int(breach), group_value=-int(breach))
        for rule in ("rotation", "need"):
            add(f"vote:{rule}", f"Record a public vote for {rule} energy priority.", "vote", rule)
        if self.resources:
            for identifier, label, food, future in self.resources.options(self, key):
                add(f"collect:{identifier}", f"{label} Only one claimant succeeds if contested.", "collect",
                    identifier, food=food, future_value=future,
                    benefit=int(self.resources.points[identifier]["type"] == "population"))

        def supply_value(current, delta):
            # Extra stocks have diminishing value; urgent shortages matter most.
            def value(amount):
                return sum(1.4 if i < 2 else 0.45 if i < 5 else 0.12 for i in range(max(0, amount)))
            return value(current + delta) - value(current)

        scores = {}
        for identifier, effect in effects.items():
            own = supply_value(stock["food"], effect["food_delta"]) + supply_value(stock["energy"], effect["energy_delta"])
            if identifier.startswith("collect:"):
                own = (own + effect.get("future_value", 0)) * 0.7
            if identifier == "claim":
                own *= min(1, self.station_slots() / max(1, sum(
                    self.stock[other]["energy"] <= stock["energy"] for other in self.active())))
            # A choice that leaves an urgent need unmet has a real health cost.
            missing = sum(stock[resource] + effect[f"{resource}_delta"] < rules["consumption"]
                          for resource in ("food", "energy"))
            own -= 1.5 * missing
            traits = person.traits
            group_weight = 0.45 + self.affiliation[key].get(group, 0)
            components = {"personal": round(own, 3),
                          "generosity": round(traits.generosity * 0.7 * effect["other_benefit"], 3),
                          "compassion": round(traits.compassion * effect["relief"], 3),
                          "integrity": round(traits.integrity * effect["integrity"], 3),
                          "affiliation": round(group_weight * effect["group_value"], 3),
                          "coordination": round(effect["coordination"], 3)}
            scores[identifier] = {"components": components, "total": round(sum(components.values()), 3)}
        best = max(value["total"] for value in scores.values())
        candidates = [a.id for a in actions if best - scores[a.id]["total"] <= rules["choice_margin"] + 1e-9]
        card = {
            "scenario": rules["premise"], "round": self.tick,
            "you": {"id": key, "health": person.health, "turns_remaining": person.remaining_turns,
                    "traits": person.traits.to_dict(), "stock": stock, "group": group,
                    "affiliation": self.affiliation[key], "program_npc": key in self.npc_ids},
            "trait_scale": "0 to 2; higher means stronger tendency.", "trait_definitions": TRAITS,
            "public_residents": [{"id": other, "food": self.stock[other]["food"],
                                  "energy": self.stock[other]["energy"], "group": self.group_of(other)}
                                 for other in self.active() if other != key],
            "groups": self.groups, "energy_station": {"slots": self.station_slots(), "yield": rules["station_yield"],
                                                       "priority": self.ration_rule, "votes": dict(Counter(self.ballots.values()))},
            "charter": "Open membership. Reserve food is for members with less than one food; taking shared food while stocked breaches the charter. Members jointly producing food earn a bonus.",
            "consumption": {"food": rules["consumption"], "energy": rules["consumption"]},
            "trust": {other: value.trust for other, value in person.relationships.items()},
            "relationships": {other: value.affinity for other, value in person.relationships.items()},
            "relationship_scale": "-1 hostile, 0 neutral, +1 close; trust is tracked separately.",
            "recent_observed_events": [memory.description for memory in person.memories[-5:]],
            "actions": [{"id": action.id, "label": action.label, "effects": effects[action.id]} for action in actions],
            "decision_preferences": {"scores": scores, "candidate_action_ids": candidates},
        }
        if key in self.verified_accounts:
            card["verified_accounts"] = list(self.verified_accounts[key].values())
        if self.faction_rules:
            card["you"]["attributes"] = asdict(person.attributes)
            card["you"]["skill_levels"] = {skill: person.skill_level(skill) for skill in person.skill_experience}
            card["you"]["age"] = person.age
            card["you"]["reputation"] = self.reputation.get(key, 0.0)
            card["you"]["life_stage"] = "late life" if person.remaining_turns <= rules.get("late_life_turns", 6) else "adult"
            card["attribute_rules"] = "Strength affects food production; intelligence affects skill experience; charisma affects election support. The listed action effects already include current bonuses."
        if self.resources:
            card["public_resource_points"] = self.resources.visible_points(self, key, public=True)
            restricted = self.resources.visible_points(self, key, public=False)
            if restricted:
                card["group_resource_points"] = restricted
            card["you"]["production_bonus"] = self.resources.production_bonus.get(key, 0)
            card["you"]["utility_supplies"] = self.resources.equipment.get(key, 0)
        return Turn(key, json.dumps(card, separators=(",", ":")), tuple(actions), self.tick)

    def advance(self, policy, council=None, *, round_setup=None, additional_point_slots=0, on_settlement=None):
        if self.experience_policy is not None:
            first_event = len(self.events)
            experience_boundary = {key: (self.group_of(key), self.affiliation[key].copy(),
                                         self.residents[key].relationships.copy()) for key in self.active()}
        if self.resources:
            self.resources.begin_round(self, additional_slots=additional_point_slots)
        intervention = round_setup(self) if round_setup is not None else None
        if self.faction_rules:
            update_leadership(self)
            hearing = intervention if intervention and intervention["effect"]["kind"] == "reserve_hearing" else None
            govern(self, council, hearing)
        harness = AgentHarness.wrap(policy)
        keys = self.active()
        starting_membership = {key: self.group_of(key) for key in keys}
        turns = {key: self.observation(key) for key in keys}
        decisions = harness.collect(turns.values())
        if on_settlement:
            on_settlement()
        chosen = {key: turns[key].action_for(decisions[key]) for key in keys}
        outcomes = {}
        pending_arrivals = []
        # Rotate tie order so fixed resident IDs do not always win the limited slots.
        order = keys[(self.tick - 1) % len(keys):] + keys[:(self.tick - 1) % len(keys)] if keys else []
        claims = [key for key in order if chosen[key] and chosen[key].kind == "claim"]
        if self.ration_rule == "need":
            claims.sort(key=lambda key: self.stock[key]["energy"])
        allowed = set(claims[:self.station_slots()])
        point_winners = self.resources.allocate(chosen) if self.resources else {}
        producers = Counter(self.group_of(key) for key in keys if chosen[key] and chosen[key].kind == "produce")
        for key in order:
            action = chosen[key]
            if action is None:
                outcomes[key] = ActionOutcome(decisions[key].action_id, "invalid")
                continue
            kind, target = action.kind, action.target
            events = []
            status = "applied"
            stock = self.stock[key]
            if kind == "produce":
                stock["food"] += self.production_yield(key)
                group = self.group_of(key)
                if group and producers[group] >= 2 and self.joint_bonus(group):
                    stock["food"] += self.joint_bonus(group)
                    events.append(self.emit("joint_production", key, group,
                                            f"{key} earned a joint production bonus.", audience=self.groups[group]["members"]))
                    for other in keys:
                        if other != key and starting_membership[other] == group and chosen[other] and chosen[other].kind == "produce":
                            change_relationship(self, key, other, 0.08, events[-1])
                if self.faction_rules and self.residents[key].gain_skill("production", source="production"):
                    level = self.residents[key].skill_level("production")
                    events.append(self.emit("skill_level_up", key, "production",
                                            f"{key} reached production skill level {level}.", audience=(key,)))
            elif kind == "claim":
                if key in allowed:
                    stock["energy"] += self.rules["station_yield"]
                else:
                    status = "contested"
                    events.append(self.emit("allocation_denied", key, "station", f"{key}'s energy request exceeded capacity.", audience=(key,)))
            elif kind == "collect":
                if point_winners.get(target) == key:
                    if self.resources.points[target]["type"] == "population" and not self.resources.legacy_population:
                        pending_arrivals.append((key, action))
                        continue
                    events.extend(self.resources.collect(self, key, target))
                else:
                    status = "contested"
                    events.append(self.emit("resource_contested", key, target,
                                            f"{key}'s request for {target} did not win the draw.", audience=(key,)))
            elif kind == "share":
                stock["food"] -= 1
                self.stock[target]["food"] += 1
                events.append(self.emit("aid", key, target, f"{key} gave one food to {target}.", audience=(key, target)))
                self.experience(target, key, "generosity", 1, events[-1])
                change_relationship(self, key, target, 0.05, events[-1])
                reputation(self, key, 0.05, events[-1])
            elif kind == "found":
                group = f"G-{key}-{self.tick}"
                stock["food"] -= self.rules["group_start_cost"]
                self.groups[group] = {"members": [key], "reserve": self.rules["group_start_cost"]}
                if self.faction_rules:
                    self.groups[group].update({"name": f"New group of {key}", "traits": self.residents[key].traits.to_dict(),
                                               "doctrine": "A new voluntary mutual-aid group.", "reserve_policy": "members",
                                               "research_level": 0, "public_aid": 0, "established": False,
                                               "leader": key, "dues": 0,
                                               "recall_votes": [], "leader_support": 0.5,
                                               "next_election": self.tick + self.rules["election_interval"],
                                               "effective_traits": self.residents[key].traits.to_dict()})
                self.residents[key].group_ids = [group]
                self.affiliation[key][group] = 0.25
                events.append(self.emit("group_founded", key, group, f"{key} founded {group}.", audience=keys))
            elif kind == "join":
                if self.faction_rules:
                    stock["food"] -= action.cost
                    self.groups[target]["reserve"] += action.cost
                self.groups[target]["members"].append(key)
                self.residents[key].group_ids = [target]
                self.affiliation[key][target] = 0.25
                events.append(self.emit("alliance_joined", key, target, f"{key} joined {target}.", audience=keys))
            elif kind == "leave":
                self.groups[target]["members"].remove(key)
                self.residents[key].group_ids = []
                events.append(self.emit("alliance_left", key, target, f"{key} left {target}.", audience=keys))
            elif kind == "deposit":
                stock["food"] -= 1
                self.groups[target]["reserve"] += 1
                events.append(self.emit("contribution", key, target, f"{key} contributed one food to {target}.",
                                        audience=self.groups[target]["members"]))
                for member in self.groups[target]["members"]:
                    change_relationship(self, member, key, 0.05, events[-1])
                if len(self.groups[target]["members"]) > 1:
                    reputation(self, key, 0.03, events[-1])
            elif kind == "withdraw":
                group = self.groups[target]
                if group["reserve"] <= 0:
                    status = "contested"
                else:
                    group["reserve"] -= 1
                    # Judge charter compliance using the round-start stock.
                    card = json.loads(turns[key].card)
                    breach = (card["you"]["stock"]["food"] >= self.rules["consumption"]
                              and len(card["groups"][target]["members"]) > 1)
                    stock["food"] += 1
                    events.append(self.emit("betrayal" if breach else "reserve_aid", key, target,
                                            f"{key} withdrew group food {'despite having food' if breach else 'in need'}.",
                                            audience=group["members"]))
                    if breach:
                        reputation(self, key, -0.2, events[-1])
                        for member in group["members"]:
                            if member != key:
                                self.experience(member, key, "integrity", -1, events[-1])
                                self.affiliation[member][target] = max(0, self.affiliation[member][target] - 0.15)
            elif kind == "vote":
                self.ballots[key] = target
                events.append(self.emit("civic_vote", key, target, f"{key} voted for {target} energy priority.", audience=keys))
            elif kind == "recall":
                event = record_recall(self, key, target)
                if event:
                    events.append(event)
                else:
                    status = "contested"
            outcomes[key] = ActionOutcome(action.id, status, tuple(events))
        votes = Counter(self.ballots[key] for key in keys if key in self.ballots)
        if votes:
            rule, count = votes.most_common(1)[0]
            if count >= 2 and count > len([key for key in keys if key in self.ballots]) / 2 and self.ration_rule != rule:
                self.ration_rule = rule
                self.emit("policy_changed", "council", rule, f"Public votes changed energy priority to {rule}.", audience=keys)
        if self.faction_rules:
            collect_dues(self, starting_membership)
            resolve_recalls(self)
            resolve_pact_relief(self)
        for key in order:
            person, stock = self.residents[key], self.stock[key]
            group = self.group_of(key)
            if stock["food"] < self.rules["consumption"] and group and self.groups[group]["reserve"] > 0:
                self.groups[group]["reserve"] -= 1
                stock["food"] += 1
                self.affiliation[key][group] = min(1, self.affiliation[key][group] + 0.1)
                event = self.emit("mutual_aid", key, group, f"{group} covered {key}'s food shortage.", audience=self.groups[group]["members"])
                leader = self.groups[group].get("leader")
                if leader:
                    change_relationship(self, key, leader, 0.2, event)
                    reputation(self, leader, 0.05, event)
        # Existing members receive aid first. Open-charter factions can then relieve outsiders.
        for identifier, group in self.groups.items():
            if not group["members"] or group.get("reserve_policy") != "open":
                continue
            for key in order:
                if group["reserve"] <= 0:
                    break
                if key not in group["members"] and self.stock[key]["food"] < self.rules["consumption"]:
                    group["reserve"] -= 1
                    self.stock[key]["food"] += 1
                    group["public_aid"] += 1
                    event = self.emit("faction_public_aid", identifier, key, f"{group['name']} provided emergency food to {key}.",
                                      audience=keys)
                    if group.get("leader"):
                        change_relationship(self, key, group["leader"], 0.2, event)
                        reputation(self, group["leader"], 0.05, event)
        for key in order:
            person, stock = self.residents[key], self.stock[key]
            group = self.group_of(key)
            shortages = [resource for resource, amount in stock.items() if amount < self.rules["consumption"]]
            for resource in stock:
                stock[resource] = max(0, stock[resource] - self.rules["consumption"])
            if shortages:
                if not self.resources or not self.resources.protect(self, key):
                    person.health = max(0, person.health - 1)
                    self.emit("deprivation", key, "", f"{key} lacked food or energy.", audience=(key,))
            person.remaining_turns -= 1
            if self.tick % self.rules.get("aging_interval", 6) == 0:
                person.age += 1
            if person.remaining_turns == self.rules.get("late_life_turns", 6) and self.faction_rules:
                self.emit("aging", key, "", f"{key} entered the late-life stage; production ability declined.",
                          audience=(key,))
            if person.health == 0 or person.remaining_turns == 0:
                person.status = "dead"
                cause = ("food_and_energy_shortage" if len(shortages) > 1 else
                         f"{shortages[0]}_shortage" if shortages else "health_depletion") if person.health == 0 else "natural_lifespan"
                if group:
                    self.groups[group]["members"].remove(key)
                    person.group_ids = []
                description = "natural lifespan expiry" if cause == "natural_lifespan" else cause.replace("_", " ")
                event = self.emit("death", key, cause, f"{key} died from {description}.", audience=keys,
                                  details={"cause": cause, "age": person.age, "group": group})
                self.deaths.append({"round": self.tick, "resident": key, "cause": cause, "event": event})
        if self.faction_rules:
            update_leadership(self)
        for key, action in pending_arrivals:
            events = self.resources.collect(self, key, action.target)
            if not events:
                events = [self.emit("resource_contested", key, action.target,
                                    f"{action.target} could not admit a resident.",
                                    audience=(key,), details={"reason": "population_capacity"})]
                outcomes[key] = ActionOutcome(action.id, "contested", tuple(events))
            else:
                outcomes[key] = ActionOutcome(action.id, "applied", tuple(events))
        if self.resources:
            self.resources.replenish(self)
        if self.experience_policy is not None:
            self.experience_evidence = settle_experience(self, self.experience_policy, experience_boundary, first_event)
        harness.settle(outcomes)
        self.rounds.append({"round": self.tick, "active": len(self.active()), "groups": len([g for g in self.groups.values() if g["members"]]),
                            "food": sum(self.stock[key]["food"] for key in self.active()),
                            "energy": sum(self.stock[key]["energy"] for key in self.active()),
                            "ration_rule": self.ration_rule, "actions": dict(Counter(o.action_id.split(":")[0] for o in outcomes.values()))})
        self.rounds[-1]["faction_reserves"] = {
            key: {"reserve": group["reserve"], "reservePolicy": group["reserve_policy"]}
            for key, group in self.groups.items() if "reserve" in group and "reserve_policy" in group
        }
        if self.faction_rules:
            self.rounds[-1]["faction_members"] = {key: len(group["members"]) for key, group in self.groups.items()}
            self.rounds[-1]["independent_active"] = sum(self.group_of(key) is None for key in self.active())
            self.rounds[-1]["leaders"] = {key: group["leader"] for key, group in self.groups.items()}
            self.rounds[-1]["leader_support"] = {key: group["leader_support"] for key, group in self.groups.items()}
        if self.resources:
            self.rounds[-1]["resource_points_remaining"] = len(self.resources.points)
            self.rounds[-1]["population_total"] = len(self.residents)
        self.tick += 1

    def report(self):
        report = {"scenario": self.rules["name"], "rules": self.rules, "rounds": self.rounds, "events": self.events,
                "event_counts": dict(Counter(event["kind"] for event in self.events)),
                "groups": self.groups, "stock": self.stock, "affiliation": self.affiliation, "npc_ids": sorted(self.npc_ids),
                "residents": {key: person.to_dict() for key, person in self.residents.items()}}
        if self.resources:
            report["resource_points"] = self.resources.report()
        if self.faction_rules:
            report["elections"] = self.elections
            report["diplomacy"] = self.diplomacy
        report.update({"relationship_updates": self.relationship_updates, "reputation": self.reputation,
                       "reputation_updates": self.reputation_updates,
                       "deaths": self.deaths})
        if self.experience_policy is not None:
            report["experience_policy"] = {"identity": experience_identity(self.experience_policy),
                                           "config": self.experience_policy}
        return report


class ScorePolicy:
    """Deterministic scoring baseline or selective model delegation."""

    def __init__(self, delegate=None, mode="hybrid", npc_ids=()):
        self.delegate, self.mode = delegate, mode
        self.program_decisions = 0
        self.model_decisions = 0
        self.npc_ids = frozenset(npc_ids)
        self.npc_decisions = 0

    def __call__(self, turn):
        data = json.loads(turn.card)
        preferences = data["decision_preferences"]
        candidates = preferences["candidate_action_ids"]
        is_npc = turn.resident_id in self.npc_ids or data["you"].get("program_npc", False)
        if is_npc:
            self.npc_decisions += 1
        if (is_npc or self.delegate is None
                or (self.mode == "hybrid" and len(candidates) == 1)):
            self.program_decisions += 1
            selected = max(preferences["scores"], key=lambda identifier: preferences["scores"][identifier]["total"])
            return Decision(selected, reason="Highest deterministic preference score.")
        if self.mode == "hybrid":
            turn = replace(turn, actions=tuple(a for a in turn.actions if a.id in candidates))
            data["actions"] = [a for a in data["actions"] if a["id"] in candidates]
        if self.mode == "model":
            data.pop("decision_preferences")
        else:
            # Retain the full breakdown in the harness trace, not in the model's limited context.
            data["decision_preferences"] = {"scores": {
                item["id"]: preferences["scores"][item["id"]]["total"] for item in data["actions"]
            }}
        turn = replace(turn, card=json.dumps(data, separators=(",", ":")))
        self.model_decisions += 1
        return self.delegate(turn)
