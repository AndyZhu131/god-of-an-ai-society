"""Build a Unity-friendly, read-only replay from a simulation report."""

import argparse
import json
from collections import defaultdict
from pathlib import Path


DEFAULT_OUTPUT = Path(__file__).parent / "unity-client/Assets/Resources/Replay/ashlands.json"


def replay_point(identifier, point):
    result = {"id": identifier, "type": point["type"], "label": point["label"],
              "quantity": point["quantity"], "expiresAfter": point["expires_after"]}
    if "group_access" in point:
        result["groupAccess"] = point["group_access"]
    return result


def replay_traits(values):
    return [{"id": key, "value": value} for key, value in values.items()]


def initial_frame(world):
    active = world.active()
    agents = []
    for key in active:
        person = world.residents[key]
        group = world.group_of(key) or "independent"
        agents.append({"id": key, "faction": group, "endFaction": group,
                       "health": person.health, "life": person.remaining_turns, **world.stock[key],
                       **person.traits.to_dict(), "traits": replay_traits(person.traits.to_dict()), "npc": key in world.npc_ids, "relationships": []})
    factions = [{"id": key, "name": group["name"], "members": len(group["members"]),
                 "leader": group["leader"], "reserve": group["reserve"], "reservePolicy": group["reserve_policy"]}
                for key, group in sorted(world.groups.items())]
    factions.append({"id": "independent", "name": "Independent residents",
                     "members": sum(world.group_of(key) is None for key in active)})
    points = [dict(replay_point(key, point), status="active")
              for key, point in (world.resources.points.items() if world.resources else ())]
    return {
        "round": 0, "active": len(active), "population": len(world.residents),
        "food": sum(world.stock[key]["food"] for key in active),
        "energy": sum(world.stock[key]["energy"] for key in active),
        "resources": len(points), "agents": agents, "factions": factions, "points": points,
        "events": [], "arrivals": [], "deaths": [], "relationshipChanges": 0,
        "premise": world.rules["premise"],
        "stationSlots": world.station_slots(), "stationYield": world.rules["station_yield"],
    }


def export_replay(report):
    events = defaultdict(list)
    decisions = defaultdict(list)
    updates = defaultdict(list)
    deaths = defaultdict(list)
    resource_history = defaultdict(list)
    summaries = {item["round"]: item for item in report.get("round_summaries", [])}
    for item in report.get("events", []):
        record = {key: item.get(key, "") for key in ("id", "kind", "actor", "target", "text")}
        record.update({key: item[key] for key in ("phase", "sequence", "audience", "commandId", "sourceEventId",
                                                  "actionId", "previousPolicy", "settledPolicy") if key in item})
        if item["kind"] in ("player_grant", "reserve_hearing", "verified_account"):
            record["effect"] = item["details"]
        events[item["round"]].append(record)
    for item in report.get("decisions", []):
        decisions[item["round"]].append(item)
    for item in report.get("relationship_updates", []):
        updates[item["round"]].append(item)
    for item in report.get("deaths", []):
        deaths[item["round"]].append(item["resident"])
    for item in report.get("resource_points", {}).get("history", []):
        resource_history[item["round"]].append(item)

    relationships = {}
    active_points = {}
    frames = []
    for state in sorted(report["rounds"], key=lambda item: item["round"]):
        number = state["round"]
        for change in updates[number]:
            relationships[(change["observer"], change["other"])] = change["after"]
        membership = {}
        arrivals = []
        for event in events[number]:
            if event["kind"] in ("alliance_joined", "group_founded"):
                membership[event["actor"]] = event["target"]
            elif event["kind"] == "alliance_left":
                membership[event["actor"]] = "independent"
            elif event["kind"] == "new_resident":
                arrivals.append(event["target"])
        removed_points = []
        spawned_points = set()
        for entry in resource_history[number]:
            point = entry["point"]
            record = replay_point(point, entry)
            status = entry["event"]
            if status == "spawned":
                active_points[point] = record
                spawned_points.add(point)
            elif status in ("collected", "expired"):
                active_points.pop(point, None)
                removed_points.append(dict(record, status=status))
        points = [
            dict(record, status="new" if point in spawned_points else "active")
            for point, record in sorted(active_points.items())
        ] + removed_points
        agents = []
        for entry in decisions[number]:
            card = entry["card"]["you"]
            resident = entry["resident"]
            traits = card.get("traits", {})
            stock = card.get("stock", {})
            agents.append({
                "id": resident,
                "faction": card.get("group") or "independent",
                "endFaction": membership.get(resident, card.get("group") or "independent"),
                "health": card.get("health", 0),
                "life": card.get("turns_remaining", 0),
                "food": stock.get("food", 0),
                "energy": stock.get("energy", 0),
                "npc": card.get("program_npc", False),
                "traits": replay_traits(traits),
                "compassion": traits.get("compassion", 0),
                "generosity": traits.get("generosity", 0),
                "integrity": traits.get("integrity", 0),
                "action": entry.get("decision", {}).get("action_id", ""),
                "reason": entry.get("decision", {}).get("reason", ""),
                "departed": resident in deaths[number],
                "relationships": [
                    {"other": other, "value": value}
                    for (observer, other), value in sorted(relationships.items())
                    if observer == resident
                ],
            })
            accounts = entry["card"].get("verified_accounts")
            if accounts:
                agents[-1]["verifiedAccounts"] = [
                    {"round": account["source_round"], "eventId": account["source_event_id"], "text": account["fact"]}
                    for account in accounts
                ]
        factions = []
        faction_counts = state.get("faction_members", {})
        faction_ids = set(faction_counts)
        faction_ids.update(agent["faction"] for agent in agents)
        faction_ids.update(agent["endFaction"] for agent in agents)
        faction_ids.discard("independent")
        for identifier in sorted(faction_ids):
            group = report.get("groups", {}).get(identifier, {})
            factions.append({
                "id": identifier, "name": group.get("name", identifier),
                **state.get("faction_reserves", {}).get(identifier, {}),
                "members": faction_counts.get(identifier, 0), "leader": state.get("leaders", {}).get(identifier) or "",
                "support": state.get("leader_support", {}).get(identifier, 0),
            })
        factions.append({
            "id": "independent", "name": "Independent residents",
            "members": state.get("independent_active", 0), "leader": "", "support": 0,
        })
        # Keep evidence IDs and existing translations; never infer missing translations.
        summary = summaries.get(number, {})
        frames.append({
            "round": number, "active": state["active"], "food": state["food"],
            "energy": state["energy"], "population": state.get("population_total", state["active"]),
            "resources": state.get("resource_points_remaining", 0),
            "factions": factions, "agents": agents, "events": events[number],
            "points": points, "arrivals": arrivals,
            "relationshipChanges": len(updates[number]),
            "deaths": deaths[number],
            "summary": summary.get("narration") or {},
            "summaryZh": summary.get("translation_zh") or {},
        })
    return {
        "schemaVersion": 1, "scenario": report["scenario"],
        "seed": report.get("seed", 0), "model": report.get("model", ""),
        "frames": frames, "presentationVersion": 1, "displayLabels": report.get("rules", {}).get("displayLabels", []),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    payload = export_replay(json.loads(args.report.read_text(encoding="utf-8")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Exported {len(payload['frames'])} rounds to {args.output}")


if __name__ == "__main__":
    main()
