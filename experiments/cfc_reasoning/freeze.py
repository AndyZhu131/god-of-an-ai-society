"""Freeze independently authored game layouts and exhaustive evaluation answers."""

import argparse
import hashlib
import itertools
import json
from pathlib import Path
from random import Random

from .game import Game, Move


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REFERENCES = ("ashlands_cfc_v2_controlled.json", "experiments/logic_benchmark_run/fixtures.json",
              "society/model_assets/cfc-v2.pt", "society/model_assets/cfc-v2.json",
              "scenarios/ashlands/resource_points_pressure.json", "scenarios/ashlands/experience_v2.json",
              "experiments/cfc_reasoning/PROTOCOL.md")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def oracle(game):
    """Enumerate literal sequences independently of the planner's transition and cache."""
    results = {}
    for sequence in itertools.product(game.moves, repeat=game.left):
        inventory = game.stock
        finished = {i for i in range(5) if game.done & 2**i}
        total = 0
        for turn, action in enumerate(sequence):
            unmet = any(action.requires & 2**i and i not in finished for i in range(5))
            repeated = any(action.once & 2**i for i in finished)
            if unmet or repeated or action.cost > inventory or not action.rounds & 2**turn:
                break
            inventory += action.gain - action.cost
            finished.update(i for i in range(5) if action.completes & 2**i)
            total += action.reward
        else:
            total += sum(game.goals[i] for i in finished) + inventory * game.stock_value
            first = sequence[0].key
            results[first] = max(results.get(first, total), total)
    return results


def cards():
    rng = Random(648725)
    layouts = ("split-workshop", "shared-tool", "closing-gate", "double-delivery", "scarce-fuel", "reported-work")
    for family, layout in enumerate(layouts):
        for index in range(12):
            a, b, c, d, e = rng.sample([1, 2, 4, 8, 16], 5)
            stock, left = (1 + index % 4, (2, 3, 4)[index % 3])
            done = a if index % 4 == 3 else 0
            promised = (b if index % 2 else a | b) & ~done
            goals = [0] * 5
            goals[c.bit_length() - 1] = (9, 10, 14, 15)[index % 4]
            goals[d.bit_length() - 1] = (3, 6, 5)[index % 3]
            req_c = (a | b, b, a, a | b, b, a | b)[family]
            req_b = (0, a, 0, 0, a, 0)[family]
            req_d = (b, a, b, e, 0, b)[family]
            moves = [Move("wait"), Move("supply", gain=(1, 3, 2)[index % 3]),
                     Move("fallback", reward=(1, 2, 3, 4)[(index + family) % 4]),
                     Move("prepare", cost=(1, 3, 0)[index % 3], completes=a, once=a,
                          rounds=3 if family == 2 else 15),
                     Move("assemble", cost=(2, 4, 1)[(index + family) % 3], requires=req_b, completes=b, once=b),
                     Move("finish", cost=(0, 2, 3, 1)[index % 4], requires=req_c, completes=c, once=c),
                     Move("deliver", cost=index % 2, requires=req_d, completes=d, once=d),
                     Move("salvage", cost=1, gain=3 if family == 4 else 0, reward=0 if family == 4 else 2,
                          completes=e, once=e, rounds=5 if family == 2 else 15)]
            if family == 5 and index % 3 == 1:
                done |= b
                promised &= ~b
            rng.shuffle(moves)
            game = Game(stock, left, done, promised, tuple(goals), tuple(moves), stock_value=int(family == 4))
            scores = oracle(game)
            if set(scores) != set(game.menu()) or len(set(scores.values())) < 2:
                raise ValueError(f"Non-discriminating or inconsistent evaluation menu: {layout}/{index}")
            yield {"id": f"{layout}/{index:02}", "layout": layout, "game": game.dump(), "menu": list(game.menu()),
                   "scores": scores, "accepted": [key for key, score in scores.items() if score == max(scores.values())]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = list(cards())
    with args.out.open("x", encoding="utf-8") as output:
        json.dump({"seed": 648725, "references": {name: digest(ROOT / name) for name in REFERENCES},
                   "cases": rows}, output, indent=2)
        output.write("\n")
    print(f"Froze {len(rows)} cases at {args.out}")


if __name__ == "__main__":
    main()
