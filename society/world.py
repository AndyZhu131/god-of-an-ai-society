"""A small authoritative workshop world for evaluating social experience."""

import json
from dataclasses import asdict, dataclass, replace

from agents import Action, ActionOutcome, AgentHarness, Decision, Policy, Turn

from .characters import Belief, Character, Emotion, Memory, Relationship, bounded, nonnegative_integer
from .content import DEFAULT_CONTENT, LEGACY_CONTENT, ActionDefinition, WorkshopContent
from .preferences import WorkshopPreferences


@dataclass(frozen=True)
class WorldRules:
    workshop_capacity: int = DEFAULT_CONTENT.world["defaults"]["workshop_capacity"]
    work_yield: int = DEFAULT_CONTENT.world["defaults"]["work_yield"]
    evidence_before_trait_change: int = DEFAULT_CONTENT.world["defaults"]["evidence_before_trait_change"]
    breach_step: float = DEFAULT_CONTENT.world["defaults"]["breach_step"]
    cooperation_step: float = DEFAULT_CONTENT.world["defaults"]["cooperation_step"]

    def __post_init__(self):
        for name in ("workshop_capacity", "work_yield", "evidence_before_trait_change"):
            nonnegative_integer(getattr(self, name), name)
            if getattr(self, name) == 0:
                raise ValueError(f"{name} must be positive.")
        bounded(self.breach_step, "breach_step")
        bounded(self.cooperation_step, "cooperation_step")


@dataclass(frozen=True)
class Commitment:
    id: str
    actor: str
    recipient: str
    amount: int
    due: int
    witnesses: tuple[str, ...] = ()
    status: str = "open"


@dataclass(frozen=True)
class Event:
    id: str
    tick: int
    kind: str
    actor: str
    recipient: str
    text: str
    audience: tuple[str, ...]
    commitment: str
    amount: int = 0


class World:
    def __init__(self, residents: dict[str, Character], rules: WorldRules | None = None,
                 *, content: WorkshopContent = DEFAULT_CONTENT, decision_mode: str = "model",
                 repair_requirements: dict[str, str] | None = None):
        if not residents or any(key != person.id for key, person in residents.items()):
            raise ValueError("Residents must be keyed by their own ID.")
        self.residents = residents
        self.content = content
        self.rules = rules or WorldRules(**content.world["defaults"])
        if decision_mode not in {"model", "advisory", "hybrid"}:
            raise ValueError("Unknown decision mode.")
        self.decision_mode = decision_mode
        self.repair_requirements = dict(repair_requirements or {})
        for resident, case in self.repair_requirements.items():
            if resident not in residents or case not in content.repair_cases:
                raise ValueError("Repair requirements need a known resident and case.")
        for resident in self.residents.values():
            baseline = resident.template.traits.to_dict()
            missing = {trait: definition["default"] for trait, definition in content.traits.items()
                       if trait not in baseline}
            if missing:
                resident.template = replace(resident.template, traits=resident.template.traits.with_values(missing))
            current = resident.traits.to_dict()
            missing = {trait: value for trait, value in resident.template.traits.to_dict().items()
                       if trait not in current}
            if missing:
                resident.traits = resident.traits.with_values(missing)
        self.tick = 0
        self.wood = dict.fromkeys(residents, 0)
        self.commitments: dict[str, Commitment] = {}
        self.events: list[Event] = []
        self.experience_updates: list[dict] = []
        self.applied_experiences: set[tuple[str, str]] = set()

    def promise(self, actor: str, recipient: str, *, due: int, amount: int = 1,
                witnesses: tuple[str, ...] = ()) -> Commitment:
        if actor == recipient or any(person not in self.residents for person in (actor, recipient, *witnesses)):
            raise ValueError("A commitment needs known, distinct parties and known witnesses.")
        if any(self.residents[person].status != "active" for person in (actor, recipient, *witnesses)):
            raise ValueError("Commitment parties and witnesses must be active.")
        nonnegative_integer(due, "due")
        nonnegative_integer(amount, "amount")
        if due < self.tick or amount == 0:
            raise ValueError("A commitment needs a positive amount and a current or future due tick.")
        if any(item.actor == actor and item.due == due and item.status == "open"
               for item in self.commitments.values()):
            raise ValueError("This workshop prototype supports one commitment per actor due on a tick.")
        identifier = f"P{len(self.commitments) + 1:04}"
        agreement = Commitment(identifier, actor, recipient, amount, due, tuple(dict.fromkeys(witnesses)))
        self.commitments[identifier] = agreement
        for owner, other in ((actor, recipient), (recipient, actor)):
            current = self.residents[owner].relationships.get(other, Relationship())
            self.residents[owner].relationships[other] = replace(
                current, obligations=(*current.obligations, identifier),
            )
        self.emit("promise", agreement, f"{actor} promised {amount} wood to {recipient} by tick {due}.")
        return agreement

    def emit(self, kind: str, agreement: Commitment, text: str, amount: int = 0) -> Event:
        return self.emit_event(kind, agreement.actor, agreement.recipient, text,
                               (agreement.actor, agreement.recipient, *agreement.witnesses), agreement.id, amount)

    def emit_event(self, kind: str, actor: str, recipient: str, text: str, audience: tuple[str, ...],
                   commitment: str = "", amount: int = 0) -> Event:
        event = Event(f"E{len(self.events) + 1:04}", self.tick, kind, actor, recipient,
                      text, tuple(dict.fromkeys(audience)), commitment, amount)
        self.events.append(event)
        for observer in event.audience:
            self.residents[observer].memories.append(Memory(event.id, event.text, self.tick))
        return event

    def action_definition(self, action: Action) -> ActionDefinition:
        return self.content.action_by_id[action.id.split(":", 1)[0]]

    def wood_change(self, action: Action) -> int:
        amount = self.commitments[action.record].amount if action.kind == "fulfill" else 0
        return self.action_definition(action).delta(self.rules.work_yield, amount)

    def home_repair_result(self, resident_id: str, wood: int) -> str:
        case = self.content.repair_cases[self.repair_requirements[resident_id]]
        return case["success"] if wood >= case["wood_required"] else case["failure"]

    def observe(self, resident_id: str) -> Turn:
        person = self.residents[resident_id]
        actions = []
        due = [item for item in self.commitments.values() if item.actor == resident_id
               and item.status == "open" and item.due == self.tick]
        for definition in self.content.actions:
            if definition.kind == "fulfill":
                for item in due:
                    if self.wood[resident_id] >= item.amount and self.residents[item.recipient].status == "active":
                        label = definition.label.format(amount=item.amount, recipient=item.recipient,
                                                        work_yield=self.rules.work_yield, wood_delta=-item.amount)
                        actions.append(Action(f"{definition.id}:{item.id}", label, item.amount, "fulfill",
                                              target=item.recipient, record=item.id))
            elif definition.kind == "transfer":
                delta = definition.delta(self.rules.work_yield)
                if self.wood[resident_id] + delta >= 0:
                    for target, other in self.residents.items():
                        if target != resident_id and other.status == "active":
                            label = definition.label.format(amount=-delta, recipient=target,
                                                            wood_delta=delta, work_yield=self.rules.work_yield)
                            actions.append(Action(f"{definition.id}:{target}", label, -delta, "transfer", target=target))
            else:
                delta = definition.delta(self.rules.work_yield)
                if self.wood[resident_id] + delta >= 0:
                    label = definition.label.format(work_yield=self.rules.work_yield, wood_delta=delta)
                    actions.append(Action(definition.id, label, max(0, -delta), definition.kind))
        feasible = [action.record for action in actions if action.kind == "fulfill"]
        effects = {}
        workshop_conflict_possible = self.rules.workshop_capacity < sum(
            person.status == "active" for person in self.residents.values()
        )
        for action in actions:
            effects[action.id] = {
                "wood_after_success": self.wood[resident_id] + self.wood_change(action),
                "due_promise_results": {identifier: "fulfilled" if action.record == identifier else "breached"
                                        for identifier in feasible},
                "workshop_conflict_possible": (self.action_definition(action).uses_workshop
                                               and workshop_conflict_possible),
            }
            tags = self.action_definition(action).tags
            if tags:
                effects[action.id]["tags"] = list(tags)
            if action.kind == "transfer" or (action.kind == "fulfill" and any(
                    component.get("field") == "wood_given" for component in self.content.preferences["components"])):
                effects[action.id]["wood_given"] = action.cost
                effects[action.id]["recipient"] = action.target
        card = {
            "world": self.content.world["name"], "tick": self.tick, "you": person.model_state(self.tick),
            "your_wood": self.wood[resident_id], "workshop_capacity": self.rules.workshop_capacity,
            "commitments_due": [asdict(item) for item in due],
            "deadline": self.content.world["deadline"],
            "rules": self.content.world["description"],
            "legal_actions": {action.id: action.label for action in actions},
            "action_effects": effects,
        }
        if resident_id in self.repair_requirements:
            case = self.content.repair_cases[self.repair_requirements[resident_id]]
            card["home_repair"] = case["description"]
            for effect in effects.values():
                effect["home_repair_result"] = self.home_repair_result(resident_id, effect["wood_after_success"])
        if self.decision_mode != "model":
            card["decision_preferences"] = WorkshopPreferences(self.content).describe(card, tuple(actions),
                                                                                       self.decision_mode)
        elif self.content.preferences.get("value_scopes"):
            card["trait_descriptions"] = {trait: definition["description"]
                                          for trait, definition in self.content.traits.items()}
            card["trait_scale"] = self.content.trait_scale
        return Turn(resident_id, json.dumps(card, ensure_ascii=False, separators=(",", ":")), tuple(actions), self.tick)

    def advance(self, policy: Policy | AgentHarness) -> None:
        harness = AgentHarness.wrap(policy)
        turns = {key: self.observe(key) for key, person in self.residents.items() if person.status == "active"}
        decisions = harness.collect(turns.values())
        chosen = {key: turn.action_for(decisions[key]) for key, turn in turns.items()}
        outcomes = {}
        worker_count = 0
        for key, action in chosen.items():
            if action is None:
                outcomes[key] = ActionOutcome("wait", "fallback")
                continue
            if action.kind == "fulfill":
                agreement = self.commitments[action.record]
                self.wood[key] += self.wood_change(action)
                self.wood[agreement.recipient] += agreement.amount
                event = self.emit("fulfilled", agreement, f"{key} paid {agreement.amount} wood to "
                                  f"{agreement.recipient}, keeping the promise and giving up this year's earnings.",
                                  agreement.amount)
                self.commitments[agreement.id] = replace(agreement, status="fulfilled")
                outcomes[key] = ActionOutcome(action.id, "applied", (event.id,),
                                               {"wood_transferred": agreement.amount, "earnings_forgone": max(
                                                   0, max((self.wood_change(option) for option in turns[key].actions
                                                           if option.kind == "work"), default=0))})
            elif action.kind == "transfer":
                self.wood[key] += self.wood_change(action)
                self.wood[action.target] += action.cost
                definition = self.action_definition(action)
                event = self.emit_event(definition.event, key, action.target,
                                        f"{key} gave {action.cost} wood to {action.target}.",
                                        (key, action.target), amount=action.cost)
                outcomes[key] = ActionOutcome(action.id, "applied", (event.id,),
                                               {"wood_transferred": action.cost})
            elif action.kind == "work":
                uses_workshop = self.action_definition(action).uses_workshop
                available = not uses_workshop or worker_count < self.rules.workshop_capacity
                if available:
                    self.wood[key] += self.wood_change(action)
                    worker_count += int(uses_workshop)
                outcomes[key] = ActionOutcome(action.id, "applied" if available else "conflict")
            else:
                outcomes[key] = ActionOutcome(action.id, "waited")
        for agreement in tuple(self.commitments.values()):
            if agreement.status != "open" or agreement.due > self.tick:
                continue
            actor = agreement.actor
            submitted = chosen.get(actor)
            legal = actor in turns and any(action.kind == "fulfill" and action.record == agreement.id
                                           for action in turns[actor].actions)
            if actor not in turns or not legal:
                status = "blocked"
                text = f"{actor}'s promise could not be fulfilled from the start-of-turn state."
            elif submitted is None:
                status = "technical_failure"
                text = f"{actor}'s decision failed validation. Intentional refusal is unconfirmed."
            else:
                status = "breached"
                text = f"{actor} could fulfill the promise to {agreement.recipient} but chose {submitted.id} instead."
            event = self.emit(status, agreement, text)
            self.commitments[agreement.id] = replace(agreement, status=status)
            if actor in outcomes:
                outcome = outcomes[actor]
                outcomes[actor] = replace(outcome, event_ids=(*outcome.event_ids, event.id))
        for agreement in self.commitments.values():
            if agreement.status == "open":
                continue
            for owner, other in ((agreement.actor, agreement.recipient), (agreement.recipient, agreement.actor)):
                relationship = self.residents[owner].relationships.get(other, Relationship())
                self.residents[owner].relationships[other] = replace(
                    relationship, obligations=tuple(ref for ref in relationship.obligations if ref != agreement.id),
                )
        for event in self.events:
            if event.kind in self.content.experience["events"]:
                for observer in event.audience:
                    self.apply_experience(observer, event)
        harness.settle(outcomes)
        self.tick += 1

    def apply_experience(self, observer: str, event: Event) -> None:
        key = (observer, event.id)
        event_rules = self.content.experience["events"]
        if (event.kind not in event_rules or event not in self.events
                or observer == event.actor or observer not in event.audience or key in self.applied_experiences):
            return
        self.applied_experiences.add(key)
        person = self.residents[observer]
        rule = event_rules[event.kind]
        relationship = person.relationships.get(event.actor, Relationship())
        trust_step = rule["trust_delta"]
        person.relationships[event.actor] = replace(relationship, trust=max(-1, min(1, relationship.trust + trust_step)))
        belief = self.content.experience["belief"]
        belief_id = belief["id"]
        prior_successes, prior_total = belief["prior_successes"], belief["prior_total"]
        current = person.beliefs.get(belief_id, Belief(belief["description"], prior_successes / prior_total))
        evidence = (*current.evidence, event.id)
        by_id = {item.id: item for item in self.events}
        successes = sum(event_rules[by_id[ref].kind]["belief_success"] for ref in evidence)
        confidence = (prior_successes + successes) / (prior_total + len(evidence))
        person.beliefs[belief_id] = Belief(current.description, confidence, evidence)
        before = person.traits.to_dict()
        trait_updates = {}
        for change in rule["trait_changes"]:
            trait = change["trait"]
            relevant = sum(any(item["trait"] == trait for item in event_rules[by_id[ref].kind]["trait_changes"])
                           for ref in evidence)
            if relevant < self.rules.evidence_before_trait_change:
                continue
            strength = person.principles.get(change.get("resistance_principle"))
            resistance = 1 + (strength.strength if strength else 0)
            rate = getattr(self.rules, change["rate"]) if isinstance(change["rate"], str) else change["rate"]
            old = person.traits.to_dict()[trait]
            new = max(0, min(2, old + rate * change["factor"] * person.template.adaptability / resistance))
            trait_updates[trait] = {"before": old, "after": new, "relevant_evidence": relevant}
        if trait_updates:
            person.traits = person.traits.with_values({trait: values["after"] for trait, values in trait_updates.items()})
        emotion = rule["emotion"]
        person.emotions[emotion["id"]] = Emotion(emotion["intensity"], self.tick + emotion["duration"])
        self.experience_updates.append({
            "resident": observer, "event": event.id, "traits_before": before,
            "traits_after": person.traits.to_dict(), "trust": person.relationships[event.actor].trust,
            "cooperation_expectation": confidence, "belief_id": belief_id, "trait_changes": trait_updates,
        })

    def to_dict(self) -> dict:
        return {"schema_version": 1, "tick": self.tick, "rules": asdict(self.rules), "content": self.content.to_dict(),
                "decision_mode": self.decision_mode, "repair_requirements": self.repair_requirements.copy(),
                "residents": {key: value.to_dict() for key, value in self.residents.items()}, "wood": dict(self.wood),
                "commitments": {key: asdict(value) for key, value in self.commitments.items()},
                "events": [asdict(event) for event in self.events], "experience_updates": list(self.experience_updates),
                "applied_experiences": sorted(self.applied_experiences)}

    @classmethod
    def from_dict(cls, data: dict) -> "World":
        if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
            raise ValueError("Unsupported workshop world schema version.")
        content = WorkshopContent(data["content"]) if "content" in data else LEGACY_CONTENT
        world = cls({key: Character.from_dict(value) for key, value in data["residents"].items()},
                    WorldRules(**data["rules"]), content=content, decision_mode=data.get("decision_mode", "model"),
                    repair_requirements=data.get("repair_requirements"))
        world.tick = data["tick"]
        nonnegative_integer(world.tick, "tick")
        if data["wood"].keys() != world.residents.keys():
            raise ValueError("Wood balances must refer to the world's residents.")
        for value in data["wood"].values():
            nonnegative_integer(value, "wood")
        world.wood = dict(data["wood"])
        world.commitments = {key: Commitment(**{**value, "witnesses": tuple(value["witnesses"])})
                             for key, value in data["commitments"].items()}
        world.events = [Event(**{**event, "audience": tuple(event["audience"])}) for event in data["events"]]
        world.experience_updates = list(data["experience_updates"])
        world.applied_experiences = {tuple(pair) for pair in data["applied_experiences"]}
        return world
