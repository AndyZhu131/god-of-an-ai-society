"""Visible game facts and a bounded local transition model."""

from dataclasses import asdict, dataclass
from functools import lru_cache


SLOTS = 5
ALL_ROUNDS = 15
SLOT_FIELDS = ("done", "promised", "goal_reward", "producer_present", "minimum_cost", "maximum_direct_reward",
               "eligibility", *(f"requires_slot_{index}" for index in range(SLOTS)))
FEATURE_NAMES = ("stock", "turns_remaining", "stock_terminal_value",
                 *(f"slot_{index}_{field}" for index in range(SLOTS) for field in SLOT_FIELDS),
                 "action_cost", "action_gain", "action_direct_reward",
                 *(f"action_available_at_offset_{index}" for index in range(4)),
                 *(f"action_{field}_slot_{index}"
                   for field in ("requires", "completes", "unavailable_when_done") for index in range(SLOTS)))
FEATURE_COUNT = len(FEATURE_NAMES)


@dataclass(frozen=True)
class Move:
    key: str
    cost: int = 0
    gain: int = 0
    reward: int = 0
    requires: int = 0
    completes: int = 0
    once: int = 0
    rounds: int = ALL_ROUNDS
    uncertain: bool = False


@dataclass(frozen=True)
class Game:
    stock: int
    left: int
    done: int
    promised: int
    goals: tuple
    moves: tuple
    stock_value: int = 0
    scheduled: Move | None = None

    def menu(self):
        return tuple(m.key for m in self.moves if available(m, self.stock, self.done, 0))

    def dump(self):
        return asdict(self)

    @classmethod
    def load(cls, row):
        return cls(**(row | {"moves": tuple(Move(**move) for move in row["moves"]),
                             "goals": tuple(row["goals"]),
                             "scheduled": Move(**row["scheduled"]) if row["scheduled"] else None}))


def available(move, stock, done, offset):
    return (bool(move.rounds & (1 << offset)) and stock >= move.cost
            and move.requires & done == move.requires and not move.once & done)


def apply(move, stock, done):
    return stock - move.cost + move.gain, done | move.completes


def bits(mask):
    return tuple(float(bool(mask & (1 << i))) for i in range(SLOTS))


def encode(game, keys):
    """Encode local slot relationships and rule inputs. Keys only index and align rows."""
    by_key = {move.key: move for move in game.moves}
    done, promised = bits(game.done), bits(game.promised)
    catalog = (*game.moves, *((game.scheduled,) if game.scheduled else ()))
    graph = []
    for i, (complete, promise, value) in enumerate(zip(done, promised, game.goals, strict=True)):
        producers = [m for m in catalog if m.completes & (1 << i)]
        # The candidate retains its exact cost and dependencies. These slot summaries use only option rules.
        if producers:
            shared = producers[0].requires
            for move in producers[1:]:
                shared &= move.requires
            graph.extend((complete, promise, value / 16, 1., min(m.cost for m in producers) / 8,
                          max(m.reward for m in producers) / 16,
                          max(.5 if m.uncertain else 1. for m in producers), *bits(shared)))
        else:
            graph.extend((complete, promise, value / 16, 0., 0., 0., 0., *bits(0)))
    prefix = (game.stock / 8, game.left / 4, game.stock_value, *graph)
    return [(*prefix, m.cost / 8, m.gain / 8, m.reward / 16,
             *(float(bool(m.rounds & (1 << offset))) for offset in range(4)),
             *bits(m.requires), *bits(m.completes), *bits(m.once)) for m in map(by_key.__getitem__, keys)]


def search(game, horizon, keys=None, *, assume_eligible=False):
    """Return conditional projected scores. Never consult the simulation or a learned target."""
    if not 1 <= horizon <= 4 or not 1 <= game.left <= 4:
        raise ValueError("Local game projections require one to four rounds.")
    horizon = min(horizon, game.left)
    keys = game.menu() if keys is None else keys
    schedule = game.scheduled

    def transition(move, stock, done, offset):
        old = done
        stock, done = apply(move, stock, done)
        # A scheduled external attempt checks the round-start tasks, independently of our action.
        if (schedule and (not schedule.uncertain or assume_eligible)
                and available(schedule, 0, old, offset)):
            done |= schedule.completes
        return stock, done

    @lru_cache(maxsize=None)
    def future(stock, done, offset):
        if offset == horizon:
            return stock * game.stock_value + sum(value for i, value in enumerate(game.goals) if done & (1 << i))
        return max(move.reward + future(*transition(move, stock, done, offset), offset + 1)
                   for move in game.moves if available(move, stock, done, offset))

    return {m.key: m.reward + future(*transition(m, game.stock, game.done, 0), 1)
            for m in game.moves if m.key in keys and available(m, game.stock, game.done, 0)}


def plan(game, horizon, scores):
    """Prefer a robust game-score maximizer, then break ties with the actual CfC preferences."""
    low = search(game, horizon, scores)
    if low.keys() != scores.keys():
        raise ValueError("Planner and ranker must see the same legal menu.")
    robust = {key for key in low if low[key] == max(low.values())}
    high = None
    if game.scheduled and game.scheduled.uncertain:
        high = search(game, horizon, scores, assume_eligible=True)
        robust.intersection_update(key for key in high if high[key] == max(high.values()))
    picked = min(robust, key=lambda key: (-scores[key], key)) if robust else None
    return picked, {"horizon": min(horizon, game.left), "eligible_unconfirmed": high is not None,
                    "projected_scores": low, "projected_scores_if_eligible": high,
                    "robust_best_actions": sorted(robust)}
