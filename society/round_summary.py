"""Evidence-linked summaries of completed simulation rounds."""

import json
from collections import Counter
from time import perf_counter

from agents import has_non_latin_letters
from decisions import ModelUnavailable


IMPORTANT_EVENTS = (
    "player_grant", "death", "faction_conflict", "leader_recalled", "betrayal", "leader_changed", "faction_pact",
    "group_founded", "alliance_left", "alliance_joined",
    "faction_policy", "faction_dues_changed", "policy_changed", "faction_research",
    "departure", "new_resident", "personality_change", "skill_level_up", "faction_public_aid",
    "mutual_aid", "aid", "resource_collected", "membership_dues", "resource_spawned",
    "deprivation", "allocation_denied", "resource_contested", "resource_expired",
    "faction_dispute", "pact_relief", "diplomatic_aid", "pact_offered", "relationship_changed",
    "aging", "recall_vote", "contribution", "joint_production", "leader_confirmed",
)
PRIORITY = {kind: index for index, kind in enumerate(IMPORTANT_EVENTS)}
STATE_FIELDS = ("active", "groups", "food", "energy", "independent_active", "population_total",
                "faction_members", "leaders", "leader_support", "ration_rule", "resource_points_remaining")
STATE_LABELS = {"active": "active residents", "groups": "active groups", "food": "active residents' food stocks",
                "energy": "active residents' energy stocks",
                "population_total": "registered residents including departed residents"}
MAX_HIGHLIGHTS = 8
PROMPT = """You are a historical narrator for a fictional society simulation.
Write a concise English round summary for a player, not a character decision.
Only describe the supplied, settled facts. Do not invent motives, causal links, events, or numbers.
Individual event facts are selected examples, not the complete event log. Use the round counts fact
for totals. When mentioning only some named examples, say "including" rather than implying a total.
Prioritize changes in leadership, groups, public policy, population, cooperation, and important resources.
Include an end-of-round population or group-state point when those facts are available.
Write a short headline and 1 to 4 short points. Each point must reference the IDs of facts that support it.
Use evidence_ids for references; do not repeat the IDs inside the text.
Return the required JSON object. Do not include any additional text."""
SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "points": {"type": "array", "minItems": 1, "maxItems": 4, "items": {
            "type": "object", "properties": {
                "text": {"type": "string"}, "evidence_ids": {"type": "array", "items": {"type": "string"},
                                                            "minItems": 1, "maxItems": 6}
            }, "required": ["text", "evidence_ids"], "additionalProperties": False
        }},
    },
    "required": ["headline", "points"],
    "additionalProperties": False,
}


def extract_digest(state, previous, events):
    """Keep all event IDs and counts, but send only bounded highlights to the narrator."""
    number = state["round"]
    round_events = [event for event in events if event["round"] == number]
    counts = Counter(event["kind"] for event in round_events)
    metrics = {key: state[key] for key in STATE_FIELDS if key in state}
    changes = {key: value - previous[key] for key, value in metrics.items()
               if previous and type(value) is int and type(previous.get(key)) is int}
    state_id, count_id = f"R{number:03}:STATE", f"R{number:03}:COUNTS"
    state_text = "End-of-round state: " + ", ".join(
        f"{STATE_LABELS.get(key, key.replace('_', ' '))}={json.dumps(value, separators=(',', ':'))}"
        for key, value in metrics.items())
    if changes:
        state_text += ". Changes since previous round: " + ", ".join(
            f"{STATE_LABELS.get(key, key.replace('_', ' '))}={delta:+d}" for key, delta in changes.items())
    ranked = sorted(round_events, key=lambda event: PRIORITY.get(event["kind"], len(PRIORITY)))
    highlights = []
    represented = Counter()
    for event in ranked:
        if represented[event["kind"]] < 2 and len(highlights) < MAX_HIGHLIGHTS:
            highlights.append(event)
            represented[event["kind"]] += 1
    if len(highlights) < MAX_HIGHLIGHTS:
        selected_ids = {event["id"] for event in highlights}
        highlights.extend(event for event in ranked if event["id"] not in selected_ids)
        highlights = highlights[:MAX_HIGHLIGHTS]
    highlighted_counts = Counter(event["kind"] for event in highlights)
    count_text = "Complete event counts (individual facts below are selected examples): " + (
        ", ".join(f"{kind.replace('_', ' ')}={count}" +
                  (f" ({highlighted_counts[kind]} individual examples provided)"
                   if highlighted_counts[kind] < count else "")
                  for kind, count in counts.items()) or "none")
    facts = [{"id": state_id, "kind": "round_state", "text": state_text},
             {"id": count_id, "kind": "round_counts", "text": count_text}]
    facts.extend({key: event[key] for key in ("id", "kind", "text", "actor", "target", "details") if key in event}
                 for event in highlights)
    return {"round": number, "state": metrics, "changes": changes, "event_counts": dict(counts),
            "event_ids": [event["id"] for event in round_events],
            "highlight_event_ids": [event["id"] for event in highlights], "facts": facts}


def program_narration(digest):
    facts = digest["facts"]
    headline = (facts[2]["kind"].replace("_", " ").capitalize() if len(facts) > 2 else "No recorded events")
    state = digest["state"]
    overview = []
    if "active" in state:
        delta = digest["changes"].get("active")
        change = f" ({delta:+d} since the previous round)" if delta else ""
        overview.append(f"{state['active']} active residents{change}")
    if "groups" in state:
        overview.append(f"{state['groups']} active groups")
    if "food" in state:
        overview.append(f"{state['food']} food")
    if "energy" in state:
        overview.append(f"{state['energy']} energy")
    text = "End of round: " + ", ".join(overview) + "." if overview else facts[0]["text"]
    points = [{"text": text, "evidence_ids": [facts[0]["id"]]}]
    points.extend({"text": fact["text"], "evidence_ids": [fact["id"]]} for fact in facts[2:5])
    return {"headline": headline, "points": points}


def validate_narration(data, digest):
    if not isinstance(data, dict) or set(data) != {"headline", "points"}:
        raise ValueError("Invalid narration object.")
    if not isinstance(data["headline"], str) or not 0 < len(data["headline"].strip()) <= 120:
        raise ValueError("Invalid headline.")
    if has_non_latin_letters(data["headline"]):
        raise ValueError("Expected an English headline.")
    points = data["points"]
    if not isinstance(points, list) or not 1 <= len(points) <= 4:
        raise ValueError("Expected one to four summary points.")
    allowed = {fact["id"] for fact in digest["facts"]}
    for point in points:
        if not isinstance(point, dict) or set(point) != {"text", "evidence_ids"}:
            raise ValueError("Invalid summary point.")
        if not isinstance(point["text"], str) or not 0 < len(point["text"].strip()) <= 300:
            raise ValueError("Invalid summary text.")
        if has_non_latin_letters(point["text"]):
            raise ValueError("Expected an English summary point.")
        refs = point["evidence_ids"]
        if (not isinstance(refs, list) or not 1 <= len(refs) <= 6 or
                any(not isinstance(ref, str) or ref not in allowed for ref in refs)):
            raise ValueError("Summary refers to unknown or missing evidence.")
    return data


class RoundSummarizer:
    """Optional narration uses one bounded model request; failures preserve the program summary."""

    def __init__(self, model=None, chat=None):
        self.model = model
        self.chat = chat

    def summarize(self, state, previous, events):
        started = perf_counter()
        digest = extract_digest(state, previous, events)
        narration = program_narration(digest)
        result = {"round": digest["round"], "digest": digest, "narration": narration,
                  "source": "program", "error": None, "model": self.model if self.chat else None}
        if self.chat:
            prompt = PROMPT
            if "player_grant" in digest["event_counts"]:
                prompt += (" Treat a player grant and later choices as separate facts. "
                           "Pooled reserves do not track which exact units were later used.")
            request = {"model": self.model, "stream": False, "think": False, "keep_alive": "5m",
                       "options": {"num_ctx": 4096, "num_predict": 512, "temperature": 0.2},
                       "format": SCHEMA,
                       "messages": [{"role": "system", "content": prompt},
                                    {"role": "user", "content": json.dumps({
                                        "round": digest["round"], "facts": digest["facts"]
                                    }, separators=(",", ":"))}]}
            try:
                response = self.chat(request)
                if not isinstance(response, dict):
                    raise ValueError("Narrator returned a non-object response.")
                result["model_usage"] = {"input_tokens": response.get("prompt_eval_count"),
                                         "output_tokens": response.get("eval_count"),
                                         "finish_reason": response.get("done_reason")}
                data = json.loads(response["message"]["content"])
                result["narration"] = validate_narration(data, digest)
                result["source"] = "model"
            except (ModelUnavailable, KeyError, TypeError, ValueError) as error:
                result["error"] = str(error)
        result["seconds"] = round(perf_counter() - started, 3)
        return result
