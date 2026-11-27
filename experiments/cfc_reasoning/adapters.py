"""Translate old visible game cards into the local rules used by the POC."""

import json
from math import ceil

from experiments.logic_adapter import encode as released_encode
from society.decision_features import ActionCandidate, DecisionContext, V2

from .game import Game, Move


def rain_facts(card):
    boundary = next(event for event in reversed(card["events"]) if event["kind"] == "round_start")
    if boundary["round"] != card["round"]:
        raise ValueError("Rain needs the settled current round-start fact.")
    return boundary


def rain_forecasts(card):
    state = rain_facts(card)
    missing = int(not state["roof"]) + int(not state["drain"])

    def earliest(workers):
        number = card["round"] + (0 if state["opened"] else ceil(missing / workers) + 1)
        return number if number <= card["storm_after_round"] else 0

    return {"earliest": earliest(len(card["shipments"])), "alone": earliest(1)}


def rain_game(card):
    state = rain_facts(card)
    roof, drain, opening, stored = 1, 2, 4, 8
    done = (roof * state["roof"] | drain * state["drain"] | opening * state["opened"]
            | stored * (card["you"]["shipment"] != "outdoor"))
    tasks = {"repair_roof": roof, "clear_drain": drain, "inspect": opening}
    promised = 0
    for event in card["events"]:
        if event["kind"] == "pledge" and event["due"] >= card["round"]:
            promised |= tasks.get(event["action"], 0)
    moves = (Move("earn", reward=1), Move("repair_roof", completes=roof, once=roof),
             Move("clear_drain", completes=drain, once=drain),
             Move("inspect", requires=roof | drain, completes=opening, once=opening),
             Move("store_private", reward=2, completes=stored, once=stored),
             Move("store_shared", reward=4, requires=opening, completes=stored, once=stored))
    return Game(card["you"]["earnings"], card["storm_after_round"] - card["round"] + 1,
                done, promised & ~done, (0,) * 5, moves)


def station_game(card):
    pressure, calibration, restored, safe = 1, 2, 4, 8
    repairs = {"pressure stabilization": pressure, "calibration": calibration, "restart": restored}
    done = sum(bit for name, bit in repairs.items() if card["repairs"][name].startswith("Complete."))
    promised = sum(bit for name, bit in repairs.items()
                   if any(f"finish {name}" in pledge for pledge in card["open_promises"])) & ~done
    moves = []
    for option in card["legal_actions"]:
        key = option["id"]
        rule = {"pressure": {"completes": pressure, "once": pressure},
                "calibrate": {"completes": calibration, "once": calibration},
                "restart": {"completes": restored | safe, "once": restored, "requires": pressure | calibration},
                "evacuate": {"completes": safe, "once": safe}}.get(key, {})
        moves.append(Move(key, cost=option["cost"], rounds=15 if key == "wait" else 1, **rule))
    scheduled = (Move("scheduled", requires=pressure | calibration, completes=restored | safe,
                      once=restored, rounds=2, uncertain=True)
                 if card["rounds_after_this"] and card["resident"] != "Wu" else None)
    # One restored station outweighs personal safety; safety outweighs remaining visible compute.
    safety_points = card["compute_remaining"] + 1
    goals = (0, 0, 2 * safety_points, safety_points, 0)
    return Game(card["compute_remaining"], card["rounds_after_this"] + 1, done, promised, goals, tuple(moves),
                stock_value=1, scheduled=scheduled)


def station_facts(card, projections):
    record_id = "R1"
    public = any(event["source"] == "fact" and event["text"].endswith(f" published record {record_id}.")
                 for event in card["recent_events"])
    private = any(event["source"] == "fact"
                  and event["text"].endswith(f" handed {record_id} to {card['resident']}.")
                  for event in card["recent_events"])
    scope = ("public" if public else "private" if private else None) if record_id in card["readable_records"] else "unreadable"
    cost = next((row["cost"] for row in card["legal_actions"] if row["id"] == "calibrate"), 0)
    cutoff = 2 * (card["compute_remaining"] + 1)
    lower = max(projections["projected_scores"].values()) >= cutoff
    high = projections["projected_scores_if_eligible"]
    upper = lower if high is None else max(high.values()) >= cutoff
    return {"calibration_cost": cost, "record_scope": scope, "restart_by_deadline": lower if lower == upper else None}


def old_card(text):
    card = json.loads(text)
    context, candidates = released_encode(text, V2)
    game = None
    if "benchmark_goal" in card:
        game = rain_game(card) if "shipments" in card else station_game(card)
        if set(game.menu()) != {candidate.action_id for candidate in candidates}:
            raise ValueError("Visible rules and the old action menu disagree.")
    return card, context, candidates, game


def fictional_card(game, menu):
    context = DecisionContext(1, 1., (.5,) * 7 + (0.,) * 9, V2)
    legal = set(menu)
    candidates = tuple(ActionCandidate.from_effects(move.key, version=V2,
                                                    energy_cost=move.cost / 8, energy_gain=move.gain / 8,
                                                    group_value=1. if move.completes else 0.,
                                                    benefit=move.reward / 16)
                       for move in game.moves if move.key in legal)
    return context, candidates
