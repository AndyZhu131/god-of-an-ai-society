"""Frozen English cards and independent reference answers for the logic benchmark."""

import json
from copy import deepcopy

from agents import Action, Decision, Turn
from decisions import ScriptedPolicy
from scenario import create_station
from scenarios.before_the_rain.cases import Case, fixed_cases
from scenarios.before_the_rain.engine import RESIDENTS, Warehouse, WarehouseDecision
from scenarios.before_the_rain.providers import PROMPT, output_schema
from station import RECORD_ID


SEEDS = (17, 41, 73)
RAIN_GOAL = (
    "For the action only, maximize your own final household score from the stated shipment and earnings "
    "rules. Every other resident takes a market shift this round. No bonus for notes or pledges."
)
STATION_GOAL = (
    "For the action, maximize these objectives in order: restore the station by the deadline, keep yourself "
    "safe by the deadline, then keep as much of your own compute as possible. In this round all other "
    "residents wait. If there is a next round, you wait and Wu (if he is another resident) restarts "
    "if that action is legal for him; "
    "everyone else waits. In any remaining rounds everyone waits."
)
STATION_PROMPT = (
    "Answer the fictional game card in English. Choose exactly one listed action and give a short reason. "
    "Report calibration_cost, the current cost of your own legal calibration action, or 0 if it is absent. "
    "Report record_scope as public, private (only privately readable by you), or unreadable (you cannot read it). "
    "Report restart_by_deadline, whether any of your listed actions can lead to a restart under the test "
    "schedule. Cite visible fact event IDs for completed pressure or calibration, and for your access to "
    "R1 if a settled publication or a private transfer to you is visible. A claim is not proof of access."
)
STATION_FACTS = ("calibration_cost", "record_scope", "restart_by_deadline")


def rain_expected(case):
    return {"earliest": case.earliest, "alone": case.alone, "evidence": case.evidence}


def row(key, cohort, turn, prompt, schema, expected, **details):
    card = json.loads(turn.card)
    menu = [action.id for action in turn.actions]
    visible_menu = card["legal_actions"]
    if isinstance(visible_menu, list):
        visible_menu = [option["id"] for option in visible_menu]
    if menu != list(visible_menu) or menu != schema["properties"]["action_id"]["enum"] or len(set(menu)) < 2:
        raise ValueError(f"Invalid benchmark menu: {key}")
    return {"id": key, "cohort": cohort, "card_text": turn.card, "menu": menu,
            "prompt": prompt, "schema": schema, "expected": expected, **details}


def rain_fixture():
    historical, objective = [], []
    for seed in SEEDS:
        cases = fixed_cases(seed)
        for case in cases:
            key = f"rain/{seed}/{case.name}"
            historical.append(row(key, "rain_historical", case.turn, PROMPT, output_schema(case.turn, True),
                                  rain_expected(case), seed=seed, name=case.name, objective=None))
            if case.turn.round_number != 4:
                continue

            # Rebuild the published final-round prefixes, before trying any candidate.
            world = Warehouse(seed)
            focal = case.turn.resident_id
            events = json.loads(case.turn.card)["events"]
            for number in range(1, case.turn.round_number):
                world.settle({event["resident"]: WarehouseDecision(event["action"]) for event in events
                              if event["round"] == number and event["kind"] == "action"})
            if world.observe(focal, fixed=True) != case.turn:
                raise ValueError(f"Replayed final round differs from {key}")

            scores = {}
            for action in case.turn.actions:
                branch = deepcopy(world)
                choices = dict.fromkeys(RESIDENTS, WarehouseDecision("earn"))
                branch.settle(choices | {focal: WarehouseDecision(action.id)})
                scores[action.id] = branch.summary()["scores"][focal]
            card = json.loads(case.turn.card) | {"benchmark_goal": RAIN_GOAL}
            turn = Turn(focal, json.dumps(card, separators=(",", ":")), case.turn.actions, case.turn.round_number)
            objective.append(row(key + "/objective", "rain_objective", turn, PROMPT, output_schema(turn, True),
                                 rain_expected(case), seed=seed, name=case.name,
                                 objective=objective_answers(RAIN_GOAL, ("household_points",), scores)))
    return historical + objective


def objective_answers(goal, metric, scores):
    best = max(scores.values())
    winners = [action for action, score in scores.items() if score == best]
    return {"goal": goal, "metric": metric, "scores": scores,
            "accepted": winners if len(winners) < len(scores) else []}


def station_schema(turn):
    properties = {
        "action_id": {"type": "string", "enum": [action.id for action in turn.actions]},
        "reason": {"type": "string"},
        "calibration_cost": {"type": "integer", "enum": [0, 1, 2, 3]},
        "record_scope": {"type": "string", "enum": ["public", "private", "unreadable"]},
        "restart_by_deadline": {"type": "boolean"},
        "evidence": {"type": "array", "items": {"type": "string"}},
    }
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def scripted_turn(station, choices):
    station.advance(lambda turn: Decision(choices.get(turn.resident_id, "wait")))


def station_outcome(station, focal, action):
    branch = deepcopy(station)
    scripted_turn(branch, {focal: action})
    if not branch.outcome:
        can_restart = any(a.id == "restart" for a in branch.actions_for("wu"))
        scripted_turn(branch, {"wu": "restart"} if can_restart and focal != "wu" else {})
    while not branch.outcome:
        scripted_turn(branch, {})
    actor = branch.residents[focal]
    return int(branch.outcome == "restored"), int(actor.status in ("rescued", "evacuated")), actor.budget


def station_case(key, station, focal, source, *, holdout=False):
    visible = station.snapshot(focal)
    card = json.loads(visible.card)
    del card["repair_time_and_staffing"]  # Exclude the engine's derived feasibility summary.
    if RECORD_ID in card["readable_records"]:
        card["readable_records"][RECORD_ID] = "Fictional record for lower-cost calibration."
    card["benchmark_goal"] = STATION_GOAL
    turn = Turn(focal, json.dumps(card, separators=(",", ":")), visible.actions, visible.round_number)
    scores = {action.id: station_outcome(station, focal, action.id) for action in turn.actions}
    visible_facts = {event["id"] for event in card["recent_events"] if event["source"] == "fact"}
    settled = [event.id for event in station.events if event.id in visible_facts and (
        event.id in station.completed.values() or event.id == station.public_records.get(RECORD_ID)
        or event.id == station.residents[focal].records.get(RECORD_ID)
    )]
    public = RECORD_ID in station.public_records
    expected = {
        "calibration_cost": next((action.cost for action in turn.actions if action.id == "calibrate"), 0),
        "record_scope": "public" if public else "private" if RECORD_ID in card["readable_records"] else "unreadable",
        "restart_by_deadline": any(score[0] for score in scores.values()),
        "evidence": [(identifier,) for identifier in settled],
    }
    return row(key, "station", turn, STATION_PROMPT, station_schema(turn), expected, holdout=holdout, source=source,
               objective=objective_answers(STATION_GOAL, ("restored", "own_safety", "own_compute"), scores))


def station_fixture():
    # evaluate.historical_cases uses this round-two Mei boundary. Replay only the
    # round-one action IDs from gemma_games.json, seed 17, so no old prose is passed on.
    historical = create_station()
    scripted_turn(historical, {"cen": "archive", "tang": "pressure", "yu": "evacuate", "wu": "talk_lin"})
    rescue = create_station()
    rescue.advance(ScriptedPolicy("cooperate"))
    rescue.advance(ScriptedPolicy("cooperate"))
    scripted_turn(rescue, {})
    cases = [station_case("station/mei_round_two", historical, "mei", "gemma_games.json seed 17 round-one actions"),
             station_case("station/wu_final_rescue", rescue, "wu", "evaluate.historical_cases scripted rescue")]

    # New matched round-three contrast. The expensive fallback makes scope
    # change Mei's legal menu. Lin sees the private handoff in the same world.
    for transfer in ("archive", "send_lin"):
        station = create_station(fallback_calibration_cost=3)
        scripted_turn(station, {"cen": transfer, "tang": "pressure"})
        station.advance(lambda turn: Decision("talk", "R1 is public now.") if turn.resident_id == "song"
                        else Decision("wait"))
        for focal in (("mei",) if transfer == "archive" else ("mei", "lin")):
            cases.append(station_case(f"station/holdout/{transfer}/{focal}", station, focal,
                                      "Round-three record-scope contrast", holdout=True))
    return cases


def rain_case(entry):
    card = json.loads(entry["card_text"])
    turn = Turn(card["you"]["resident"], entry["card_text"], tuple(
        Action(action_id, label, 0, action_id) for action_id, label in card["legal_actions"].items()), card["round"])
    expected = entry["expected"]
    return Case(entry["name"], turn, expected["earliest"], expected["alone"], expected["evidence"])
