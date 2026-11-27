"""Observer-only chapter questions and keepsakes built from settled evidence."""

from collections import Counter

from .interventions import _label, valid_id


def event_reference(event):
    return {"round": event["round"], "eventId": event["id"], "text": event["text"]}


def outsider_relief(world, initial):
    return [event_reference(event) for event in world.events if event["kind"] == "faction_public_aid"]


def independent_survival(world, initial):
    starters = [agent["id"] for agent in initial["agents"] if agent["faction"] == "independent"]
    joined = {event["actor"] for event in world.events if event["kind"] in {"alliance_joined", "group_founded"}}
    survivors = set(world.active()) - joined
    round_number = len(world.rounds)
    return [{"round": round_number, "subjectId": key,
             "text": f"{key} started independent, stayed unaffiliated and is still active."}
            for key in starters if key in survivors and world.group_of(key) is None]


LENSES = {
    "outsider_relief": (outsider_relief, "No organization recorded an emergency food transfer to a nonmember.",
                       "Emergency food reached nonmembers through organization reserves ({count} recorded transfers)."),
    "independent_survival": (independent_survival, "No starting independent stayed unaffiliated and survived.",
                            "Some starting independents stayed unaffiliated and survived ({count} residents)."),
}

DEEDS = {
    "aid": "Personal food gift",
    "contribution": "Voluntary reserve contribution",
    "faction_public_aid": "Emergency relief to a nonmember",
    "diplomatic_aid": "Food gift to another organization",
    "pact_relief": "Relief under a pact",
}
RESERVE_OUTFLOWS = {"faction_public_aid", "diplomatic_aid", "pact_relief",
                    "mutual_aid", "reserve_aid", "betrayal", "faction_dispute"}


def load_questions(rules):
    questions = rules.get("questions")
    if not isinstance(questions, list) or not 1 <= len(questions) <= 16:
        raise ValueError("A Live chapter requires between 1 and 16 authored questions.")
    result = {}
    for question in questions:
        if not isinstance(question, dict) or set(question) != {"id", "lens", "label"}:
            raise ValueError("Questions require an ID, a supported lens and localized labels.")
        identifier, lens, labels = question["id"], question["lens"], question["label"]
        if (not valid_id(identifier) or identifier in result or not isinstance(lens, str) or lens not in LENSES
                or not isinstance(labels, dict) or set(labels) != {"en", "zh"}
                or not _label(labels["en"], english=True) or not _label(labels["zh"])):
            raise ValueError("Invalid or duplicate chapter question.")
        result[identifier] = {"id": identifier, "lens": lens, "label": labels["en"], "labelZh": labels["zh"]}
    return result


def chapter_record(world, replay, question, finished):
    evaluate, negative, positive = LENSES[question["lens"]]
    findings = evaluate(world, replay["initial"]) if replay["frames"] else []
    counts = Counter(event["kind"] for event in world.events)
    grants = [frame["receipt"] for frame in replay["frames"]
              if frame.get("receipt", {}).get("action") == "grant"]
    record = {
        "findings": findings,
        "grantCount": len(grants),
        "influenceSpent": sum(grant["cost"] for grant in grants),
        "personalGifts": counts["aid"],
        "voluntaryContributions": counts["contribution"],
        "reserveSpent": sum(counts[kind] for kind in RESERVE_OUTFLOWS)
                        + counts["faction_research"] * world.rules.get("research_cost", 0),
    }
    if finished:
        deeds = [{"id": event["id"], "name": DEEDS[event["kind"]], "evidence": event_reference(event)}
                 for event in world.events if event["kind"] in DEEDS]
        empty = {"id": "none", "name": "No deed kept" if deeds else "No qualifying practice emerged"}
        record.update(
            answer=positive.format(count=len(findings)) if findings else negative,
            endReason="All residents departed." if not world.active() else "Round limit reached.",
            survivors=world.active(),
            organizations=[{"id": key, "name": group["name"], "members": len(group["members"]),
                            "reserve": group["reserve"]} for key, group in sorted(world.groups.items())],
            entries=[empty, *deeds],
        )
    return record
