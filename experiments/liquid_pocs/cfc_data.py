"""Synthetic promise timelines and the production Ashlands experience baseline."""

from dataclasses import dataclass, replace
from math import exp
from random import Random
from time import perf_counter_ns

from scenarios.ashlands.engine import AshlandsWorld
from society.characters import Relationship


@dataclass(frozen=True)
class Profile:
    compassion: float = 0.75
    generosity: float = 0.55
    integrity: float = 0.65
    adaptability: float = 1.0
    initial_trust: float = 0.0
    initial_affinity: float = 0.0

    def features(self):
        return (self.compassion, self.generosity, self.integrity, self.adaptability / 1.5,
                self.initial_trust, self.initial_affinity)


@dataclass(frozen=True)
class Event:
    hour: float
    direction: int
    scarcity: float

    def features(self, profile):
        return (*profile.features(), self.direction, self.scarcity)


def bounded(value):
    return max(0.0, min(1.0, value))


def teacher(profile, events):
    """Generate bounded labels from a hand-written, time-sensitive trace."""
    prior = bounded(0.5 + 0.32 * profile.initial_trust + 0.12 * profile.initial_affinity
                    + 0.08 * (profile.integrity - 0.5))
    trust, threat, last = prior, 0.0, 0.0
    adaptation = 0.55 + 0.45 * profile.adaptability / 1.5
    result = []
    for event in events:
        elapsed = event.hour - last
        last = event.hour
        trust = prior + (trust - prior) * exp(-elapsed / 10)
        threat *= exp(-elapsed / 7)
        if event.direction < 0:
            trust -= adaptation * (0.12 + 0.12 * event.scarcity) * trust
            threat += adaptation * (0.27 + 0.18 * event.scarcity) * (1 - threat)
        elif event.direction > 0:
            trust += adaptation * (0.23 + 0.07 * profile.compassion) * (1 - trust)
            threat *= 1 - adaptation * (0.26 + 0.10 * profile.generosity)
        caution = bounded(0.10 + 0.48 * (1 - trust) + 0.37 * threat + 0.10 * event.scarcity)
        result.append((trust, caution))
    return result


def probes():
    """Hold out the complete event patterns used by these probes from training."""
    normal = Profile()

    def events(directions, last_gap=1.0):
        return tuple(Event(index + (last_gap - 1 if index == len(directions) else 0), direction, 0.6)
                     for index, direction in enumerate(directions, 1))

    recovery = events((-1, -1, -1, -1, 1, 1, 1, 1))
    short_gap = events((-1, -1, -1, 1, 1, -1, 1, 0))
    return {
        "broken_promises": (normal, events((-1,) * 8)),
        "stable_cooperation": (normal, events((1,) * 8)),
        "recovery": (normal, recovery),
        "low_adaptability": (replace(normal, adaptability=0.2), recovery),
        "high_adaptability": (replace(normal, adaptability=1.5), recovery),
        "breaks_first": (normal, events((-1, 1, -1, -1, 1, 1, -1, 0))),
        "breaks_late": (normal, events((-1, 1, 1, 1, -1, -1, -1, 0))),
        "unseen_short_gap": (normal, short_gap),
        "unseen_long_gap": (normal, events(tuple(event.direction for event in short_gap), 6.0)),
    }


def datasets(seed=17):
    rng = Random(seed)
    used_patterns = {tuple(event.direction for event in events) for _, events in probes().values()}

    def sequences(count):
        result = []
        while len(result) < count:
            bias = rng.choice((0.15, 0.33, 0.55, 0.75))
            pattern = tuple(rng.choices((-1, 0, 1), (bias, 0.15, 0.85 - bias), k=8))
            if pattern in used_patterns:
                continue
            used_patterns.add(pattern)
            profile = Profile(*(rng.uniform(0.1, 0.95) for _ in range(3)), rng.uniform(0.2, 1.5),
                              rng.uniform(-0.7, 0.7), rng.uniform(-0.7, 0.7))
            hour, timeline = 0.0, []
            for direction in pattern:
                hour += rng.choice((0.25, 0.5, 1.0, 2.0, 4.0))
                timeline.append(Event(hour, direction, rng.uniform(0, 1)))
            result.append((profile, tuple(timeline)))
        return result

    return sequences(288), sequences(96)


def baseline(profile, events):
    """Replay the same scripted evidence through AshlandsWorld.experience."""
    world = AshlandsWorld(population=2)
    observer, actor = "R01", "R02"
    person = world.residents[observer]
    person.template = replace(person.template, adaptability=profile.adaptability)
    person.traits = person.traits.with_values({"compassion": 2 * profile.compassion,
                                               "generosity": 2 * profile.generosity,
                                               "integrity": 2 * profile.integrity})
    person.relationships[actor] = Relationship(trust=profile.initial_trust, affinity=profile.initial_affinity)
    trace, durations = [], []
    for index, event in enumerate(events, 1):
        world.tick = index
        cause = None
        if event.direction:
            cause = world.emit("promise_evidence", actor, observer,
                               "The partner kept the promise." if event.direction > 0
                               else "The partner broke the promise.")
        start = perf_counter_ns()
        if cause is not None:
            world.experience(observer, actor, "integrity", event.direction, cause)
        relation = person.relationships[actor]
        trust = (relation.trust + 1) / 2
        trace.append({"trust": trust, "caution_proxy": 1 - trust, "affinity": relation.affinity,
                      "integrity": person.traits.integrity})
        durations.append(perf_counter_ns() - start)
    return trace, durations
