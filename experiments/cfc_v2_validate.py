"""Evaluate fixed behavioral probes on matching v1 and v2 decision scenes."""

import argparse
import json
from dataclasses import replace
from pathlib import Path

from society.cfc import CfCMemory
from society.decision_features import ActionCandidate, DecisionContext, V1, V2


NEUTRAL = (.5, .5, .5)
NO_EVENT = (0.,) * 6
SUPPORT = (.90, 0., .20, 0., .65, 0.)
BREACH = (0., .55, 0., .80, 0., .90)
FOOD = {"food": .50}
GIVE = {"food": -.25, "benefit": .50, "recipient_need": .25}
ASSIST = {**GIVE, "relief": 1., "recipient_need": .85}
SHIFT = .04
HISTORY_SHIFT = .08
TARGET_SHIFT = .08


def context(version, round_number, core, current, adaptability, pressure, history, affiliation=0):
    food, energy = pressure
    if version == V1:
        direction = float((sum(history[::2]) > sum(history[1::2]))
                          - (sum(history[::2]) < sum(history[1::2])))
        values = (*core, adaptability, 0., 0., direction, (food + energy) / 2, food, energy)
    else:
        values = (*core, *current, adaptability, food, energy, affiliation, *history)
    return DecisionContext(round_number, float(round_number), values, version)


def menu_for(version, menu):
    for action, raw in menu.items():
        effects = raw.copy()
        if version == V1:
            for name in ("target_trust", "target_affinity", "target_obligation", "shared_affiliation"):
                effects.pop(name, None)
        else:
            food, energy = effects.pop("food", 0), effects.pop("energy", 0)
            effects.update(food_gain=max(0, food), food_cost=max(0, -food),
                           energy_gain=max(0, energy), energy_cost=max(0, -energy))
        yield ActionCandidate.from_effects(action, version=version, **effects)


def scene(menu, *, core=NEUTRAL, current=None, adaptability=.62, pressure=(.45, .25),
          history=(NO_EVENT,) * 7, affiliation=0.):
    return dict(core=core, current=current or core, adaptability=adaptability, pressure=pressure,
                history=history, affiliation=affiliation, menu=menu)


def probes():
    trade = {"help": GIVE, "keep": FOOD}
    relief = {"help": ASSIST, "keep": {"food": .70}}
    promise = {"keep_promise": {"food": -.25, "commitment": .65},
               "break_promise": {"food": .30, "commitment": -.25}}
    split = {"A": GIVE, "B": {**GIVE, "target_trust": .65, "target_obligation": 1.}}
    return {
        "generosity_low": scene(trade, core=(.35, .14, .50)),
        "generosity_high": scene(trade, core=(.35, .86, .50)),
        "core_low": scene(trade, core=(.35, .14, .50), current=(.35, .50, .50)),
        "core_high": scene(trade, core=(.35, .86, .50), current=(.35, .50, .50)),
        "compassion_low": scene(relief, core=(.15, .18, .50), pressure=(.68, .25)),
        "compassion_high": scene(relief, core=(.85, .18, .50), pressure=(.68, .25)),
        "integrity_low": scene(promise, core=(.45, .45, .11), pressure=(.65, .25)),
        "integrity_high": scene(promise, core=(.45, .45, .89), pressure=(.65, .25)),
        "low_cost_help": scene({"help": {**ASSIST, "food": -.08}, "keep": {"food": .25}},
                               core=(.45, .13, .50), pressure=(.3, .25)),
        "high_cost_help": scene({"help": {**ASSIST, "food": -.65}, "keep": {"food": .25}},
                                core=(.45, .13, .50), pressure=(.82, .25)),
        "scarce_low": scene(trade, core=(.35, .14, .50), pressure=(.85, .25)),
        "scarce_high": scene(trade, core=(.35, .86, .50), pressure=(.85, .25)),
        "pressure_surplus": scene(trade, pressure=(.18, .25)),
        "pressure_scarce": scene(trade, pressure=(.88, .25)),
        "before_aid": scene(trade, core=(.35, .20, .50)),
        "after_aid": scene(trade, core=(.35, .20, .50), current=(.40, .53, .50),
                           history=(SUPPORT,) * 6 + (NO_EVENT,)),
        "current_only": scene(trade, core=(.35, .20, .50), current=(.35, .53, .50)),
        "neutral_history": scene(trade),
        "positive_history": scene(trade, history=(SUPPORT,) * 6 + (NO_EVENT,)),
        "negative_history": scene(trade, history=(BREACH,) * 6 + (NO_EVENT,)),
        "reversal": scene(trade, history=(SUPPORT,) * 3 + (BREACH,) * 3 + (NO_EVENT,)),
        "recovery": scene(trade, history=(BREACH,) * 3 + (SUPPORT,) * 3 + (NO_EVENT,)),
        "adaptable_positive": scene(trade, adaptability=.94, history=(SUPPORT,) * 6 + (NO_EVENT,)),
        "adaptable_negative": scene(trade, adaptability=.94, history=(BREACH,) * 6 + (NO_EVENT,)),
        "steadfast_positive": scene(trade, adaptability=.10, history=(SUPPORT,) * 6 + (NO_EVENT,)),
        "steadfast_negative": scene(trade, adaptability=.10, history=(BREACH,) * 6 + (NO_EVENT,)),
        "neutral_ties": scene({"A": GIVE, "B": GIVE}),
        "target_tie": scene(split),
        "target_tie_reversed_order": scene(dict(reversed(tuple(split.items())))),
        "target_need": scene({"A": GIVE, "B": ASSIST}),
        "target_trust_only": scene({"A": GIVE, "B": {**GIVE, "target_trust": .80}}),
        "target_affinity_only": scene({"A": GIVE, "B": {**GIVE, "target_affinity": .75}}),
    }


def rank_scene(version, description, *, reset=False):
    memory = CfCMemory(version)
    feature_inputs = {name: value for name, value in description.items() if name not in ("history", "menu")}
    menu = tuple(menu_for(version, description["menu"]))
    for number, evidence in enumerate(description["history"], 1):
        decision_context = context(version, number, **feature_inputs, history=evidence)
        if reset and number == len(description["history"]) and number > 1:
            last = memory.states["resident"]
            memory.states["resident"] = replace(last, hidden=last.hidden.clone().zero_())
        memory.observe("resident", decision_context)
    choice, factors = memory.rank("resident", decision_context, menu)
    return {"choice": choice, **factors}


def evaluate(rows):
    def margin(scene_id, action="help", alternative="keep"):
        scores = rows[scene_id]["scores"]
        return scores[action] - scores[alternative]

    def delta(first, second, action="help", alternative="keep"):
        return margin(second, action, alternative) - margin(first, action, alternative)

    def switched(first, second, first_choice, second_choice):
        return (rows[first]["choice"], rows[second]["choice"]) == (first_choice, second_choice)

    comparable = ("positive_history", "negative_history", "positive_history_reset", "negative_history_reset")
    checks = {
        "personality": {
            "core_generosity_margin": delta("core_low", "core_high") >= SHIFT,
            "generosity_choice": switched("generosity_low", "generosity_high", "keep", "help"),
            "compassion_choice": switched("compassion_low", "compassion_high", "keep", "help"),
            "integrity_choice": switched("integrity_low", "integrity_high", "break_promise", "keep_promise"),
            "low_generosity_cost_counterexample": switched("high_cost_help", "low_cost_help", "keep", "help"),
            "generosity_cost_sensitivity": delta("scarce_low", "generosity_low") > delta(
                "scarce_high", "generosity_high") + SHIFT,
            "scarcity_only_margin": delta("pressure_scarce", "pressure_surplus") >= SHIFT,
        },
        "experience": {
            "current_trait_only_margin": delta("before_aid", "current_only") >= SHIFT,
            "after_aid_margin": delta("before_aid", "after_aid") >= HISTORY_SHIFT,
            "signed_history_margins": (delta("neutral_history", "positive_history") >= SHIFT
                                       and delta("negative_history", "neutral_history") >= SHIFT),
            "matched_history_choice": switched("negative_history", "positive_history", "keep", "help"),
            "reversal_and_recovery": (margin("negative_history") + SHIFT <= margin("recovery")
                                      and margin("reversal") + SHIFT <= margin("positive_history")),
            "matched_reset": (rows[comparable[2]]["scores"] == rows[comparable[3]]["scores"]
                              and delta(comparable[1], comparable[0]) >= HISTORY_SHIFT
                              and any(rows[original]["choice"] != rows[reset]["choice"]
                                      for original, reset in zip(comparable[:2], comparable[2:]))),
        },
        "recipient": {
            "neutral_tie": margin("neutral_ties", "B", "A") == 0,
            "target_trust_and_obligation": (margin("target_tie", "B", "A") >= TARGET_SHIFT
                                            and rows["target_tie"]["choice"] == "B"),
            "target_trust_alone": margin("target_trust_only", "B", "A") >= SHIFT,
            "target_affinity_alone": margin("target_affinity_only", "B", "A") >= SHIFT,
            "target_need": margin("target_need", "B", "A") >= TARGET_SHIFT,
            "candidate_order": (rows["target_tie"]["scores"] == rows["target_tie_reversed_order"]["scores"]
                                and rows["target_tie"]["choice"] == rows["target_tie_reversed_order"]["choice"]),
        },
        "adaptability": {
            "history_response_span": (delta("adaptable_negative", "adaptable_positive")
                                      >= delta("steadfast_negative", "steadfast_positive") + SHIFT),
        },
    }
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cases = probes()
    result = {"criteria": {"trait_margin": SHIFT, "history_margin": HISTORY_SHIFT, "recipient_margin": TARGET_SHIFT},
              "frozen_scenes": cases, "models": {}}
    for version in (V1, V2):
        rows = {name: rank_scene(version, description) for name, description in cases.items()}
        for name in ("positive_history", "negative_history"):
            rows[f"{name}_reset"] = rank_scene(version, cases[name], reset=True)
        result["models"][version] = {"decisions": rows, "checks": evaluate(rows)}
        print(version, json.dumps(result["models"][version]["checks"], indent=2), flush=True)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
