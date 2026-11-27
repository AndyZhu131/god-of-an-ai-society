"""Translate authorized settled events into bounded Ashlands personality updates."""

import json
from collections import defaultdict
from hashlib import sha256
from math import floor, fsum
from pathlib import Path

from society.decision_features import EVIDENCE_FEATURES

DEFAULT_V2_EXPERIENCE = Path(__file__).with_name("experience_v2.json")
EXPERIENCE_VERSION = "ashlands-experience-v2"


def load_experience(path, traits):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    rates = ("step", "round_cap", "anchor_resistance", "witness_weight", "group_weight",
             "relationship_weight", "affiliation_weight")
    if (not isinstance(data, dict) or set(data) != {"version", "events", *rates}
            or data["version"] != EXPERIENCE_VERSION
            or any(type(data[name]) not in (float, int) or not 0 <= data[name] <= 1 for name in rates)
            or not 0 < data["round_cap"] <= 0.08 or not 0 < data["step"] <= 0.08
            or not 0 < data["witness_weight"] < data["group_weight"] < 1
            or not isinstance(data["events"], dict) or not data["events"]):
        raise ValueError("Invalid Ashlands v2 experience configuration.")
    for rule in data["events"].values():
        if (not isinstance(rule, dict) or rule.keys() - {"traits", "direct", "group", "source_group", "evidence"}
                or any(rule.get(role) not in (None, "actor", "target") for role in ("direct", "group", "source_group"))
                or not isinstance(rule.get("traits"), dict) or not rule["traits"]
                or rule["traits"].keys() - traits
                or any(type(value) not in (int, float) or not -1 <= value <= 1 or value == 0
                       for value in rule["traits"].values())
                or ("evidence" in rule and (type(rule["evidence"]) not in (float, int)
                                            or not -1 <= rule["evidence"] <= 1))):
            raise ValueError("Invalid Ashlands v2 experience event rule.")
    return data


def experience_identity(data):
    return {"version": data["version"], "sha256": sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()}


def settle_experience(world, config, boundary, first_event):
    """Count each eligible event once for each actual observer; freeze credibility before the round."""
    recent = {event["id"]: event for event in world.events[first_event:]}
    events = {event_id: event for event_id, event in recent.items() if event["kind"] in config["events"]}
    if any(event["kind"] == "verified_account" for event in recent.values()):
        archived = {event["id"]: event for event in world.events[:first_event]
                    if event["round"] < world.tick and event["kind"] in config["events"]}
    else:
        archived = {}
    evidence = {}
    for resident, (membership, affiliation, relationships) in boundary.items():
        person = world.residents[resident]
        seen = {memory.event_id for memory in person.memories
                if memory.learned_at == world.tick and memory.source == "observed" and memory.event_id in recent}
        accounts = {source for source, row in world.verified_accounts.get(resident, {}).items()
                    if source in archived and row["delivery_event_id"] in seen}
        signals = defaultdict(list)
        indicators = defaultdict(list)
        for event_id in sorted((seen & events.keys()) | accounts):
            verified = event_id in accounts
            event = archived[event_id] if verified else events[event_id]
            rule = config["events"][event["kind"]]
            direct = not verified and resident == event.get(rule.get("direct"))
            if not direct and resident == event["actor"]:
                continue
            group = not verified and membership is not None and membership == event.get(rule.get("group"))
            source_group = event.get(rule.get("source_group"))
            source = event["target"] if direct and resident == event["actor"] else event["actor"]
            relation = relationships.get(source)
            tie = (relation.trust + relation.affinity) / 2 if relation else 0
            weight = 1.0 if direct else config["group_weight"] if group else config["witness_weight"]
            credibility = (1 + config["relationship_weight"] * tie
                           + config["affiliation_weight"] * affiliation.get(source_group or membership, 0)
                           * (group or source_group == membership and membership is not None))
            strength = weight * credibility
            for trait, direction in rule["traits"].items():
                signals[trait].append(direction * strength)
            direction = rule.get("evidence", max(rule["traits"].values(), key=abs))
            channel = ("direct" if direct else "observed") + ("_positive" if direction > 0 else "_negative")
            indicators[channel].append(abs(direction) * strength)
            if commitment := rule["traits"].get("integrity"):
                indicators["honored_commitment" if commitment > 0 else "broken_commitment"].append(
                    abs(commitment) * strength)
        evidence[resident] = tuple(min(1.0, fsum(indicators[name])) for name in EVIDENCE_FEATURES)
        updates = {}
        current, core = person.traits.to_dict(), person.template.traits.to_dict()
        for trait, contributions in signals.items():
            before = current[trait]
            change = fsum(contributions) * config["step"] * person.template.adaptability
            if (before - core[trait]) * change > 0:
                change /= 1 + config["anchor_resistance"] * abs(before - core[trait])
            # Scale the ceiling as well so a flood of events cannot erase adaptability differences.
            ceiling = floor(1000 * config["round_cap"] * min(1.0, person.template.adaptability) + 1e-9) / 1000
            change = max(-ceiling, min(ceiling, round(change, 3)))
            after = round(max(0.0, min(2.0, before + change)), 12)
            if after != before:
                updates[trait] = after
                world.emit("personality_change", resident, trait,
                           f"{resident}'s {trait} changed from {before:.3f} to {after:.3f}.",
                           audience=(resident,), details={"before": before, "after": after})
        if updates:
            person.traits = person.traits.with_values(updates)
    return evidence
