"""Public, bounded resource opportunities in the fictional settlement."""

import json
from dataclasses import replace
from pathlib import Path
from random import Random

from society.characters import Attributes


RESOURCE_POINTS = Path(__file__).with_name("resource_points.json")
LEGACY_RESOURCE_POINTS = Path(__file__).with_name("resource_points_legacy.json")


class ResourcePoints:
    def __init__(self, path, seed, library, roster):
        self.rules = json.loads(Path(path).read_text(encoding="utf8"))
        # Keep the archived comparison's report and checkpoint schema intact.
        self.legacy_population = self.rules.pop("legacy_population", False)
        self.replenishment = self.rules.get("population_replenishment")
        if self.replenishment is not None:
            limit = self.rules.get("maximum_population", 0)
            target = self.replenishment.get("target")
            if (type(target) is not int or not 1 <= target <= limit
                    or any(type(self.replenishment.get(key)) is not int or self.replenishment[key] < 1
                           for key in ("interval", "maximum_arrivals"))):
                raise ValueError("Population replenishment requires a target within capacity and positive cadence and batch size.")
        self.spawn_rng = Random(seed + 100)
        self.settle_rng = Random(seed + 200)
        self.arrival_rng = Random(seed + 300)
        template_ids = roster if "population" in self.rules["types"] or self.replenishment else ("neutral",)
        if "newcomer_template" in self.rules:
            template_ids = (self.rules["newcomer_template"],)
        self.templates = tuple(library[key] for key in template_ids)
        self.points = {}
        self.next_id = 1
        self.production_bonus = {}
        self.equipment = {}
        self.history = []

    def free_slots(self, tick):
        return self.rules["maximum_active_points"] - sum(point["expires_after"] >= tick for point in self.points.values())

    def population_slots(self, world, *, claiming=None):
        if not (active := world.active()):
            return 0
        occupied = len(world.residents) if self.legacy_population else len(active)
        reserved = sum(key != claiming and point["type"] == "population" and point["expires_after"] >= world.tick
                       for key, point in self.points.items())
        return self.rules["maximum_population"] - occupied - reserved

    def begin_round(self, world, *, additional_slots=0):
        for key, point in tuple(self.points.items()):
            if point["expires_after"] < world.tick:
                del self.points[key]
                self.history.append({"round": world.tick, "point": key, **point, "event": "expired"})
                world.emit("resource_expired", "", key, f"{key} expired unclaimed.")
        if not self.rules.get("random_spawns", True):
            return
        limit = self.rules["maximum_active_points"]
        minimum = 1 if not self.points else 0
        amount = min(limit - len(self.points) - additional_slots, self.spawn_rng.randint(minimum, limit))
        for _ in range(amount):
            types = self.rules["types"]
            choices = [kind for kind in types if kind != "population" or self.population_slots(world) > 0]
            if not choices:
                break
            kind = self.spawn_rng.choices(choices, weights=[types[key]["weight"] for key in choices])[0]
            key = self.add_point(world, kind, types[kind]["label"], types[kind]["quantity"])
            world.emit("resource_spawned", "", key, f"{self.points[key]['label']} appeared at {key}.")

    def add_point(self, world, kind, label, quantity, *, group=None):
        if len(self.points) >= self.rules["maximum_active_points"]:
            raise ValueError("No resource opportunity slot is available.")
        if kind == "population" and self.population_slots(world) <= 0:
            raise ValueError("No population capacity is available for a new arrival point.")
        key = f"P{self.next_id:03}"
        self.next_id += 1
        point = {"type": kind, "label": label, "quantity": quantity,
                 "expires_after": world.tick + self.rules["point_lifetime"] - 1}
        if group is not None:
            point["group_access"] = group
        self.points[key] = point
        self.history.append({"round": world.tick, "point": key, **point, "event": "spawned"})
        return key

    def visible_points(self, world, resident, *, public):
        if public:
            return {key: point for key, point in self.points.items() if "group_access" not in point}
        group = world.group_of(resident)
        return {key: point for key, point in self.points.items() if group and point.get("group_access") == group}

    def options(self, world, resident):
        for key, point in self.points.items():
            if "group_access" in point and world.group_of(resident) != point["group_access"]:
                continue
            kind, quantity = point["type"], point["quantity"]
            if kind == "food":
                yield key, f"Collect {quantity} food.", quantity, 0
            elif kind == "seed" and self.production_bonus.get(resident, 0) < self.rules["maximum_seed_bonus"]:
                horizon = world.residents[resident].remaining_turns
                expected_production_value = min(6, horizon / 4) * 0.4
                bonus = min(quantity, self.rules["maximum_seed_bonus"] - self.production_bonus.get(resident, 0))
                yield key, f"Collect seeds for +{bonus} food per future production action.", 0, expected_production_value * bonus
            elif kind == "equipment" and self.equipment.get(resident, 0) < self.rules["maximum_equipment"]:
                urgent = min(world.stock[resident].values()) <= 1 or world.residents[resident].health <= 1
                yield key, "Collect utility supplies that cancel one future resource-shortage health penalty.", 0, 1.8 if urgent else 1.1
            elif (kind == "population" and point["expires_after"] >= world.tick
                  and self.population_slots(world, claiming=key) > 0):
                role = " NPC" if self.legacy_population else ""
                yield key, f"Welcome one independent newcomer{role}; no ownership or guaranteed membership.", 0, 0.5

    def allocate(self, chosen):
        winners = {}
        for key in self.points:
            claimants = [resident for resident, action in chosen.items()
                         if action is not None and action.kind == "collect" and action.target == key]
            if claimants:
                winners[key] = self.settle_rng.choice(claimants)
        return winners

    def collect(self, world, resident, key):
        point = self.points[key]
        if point["type"] == "population" and (point["expires_after"] < world.tick
                                               or self.population_slots(world, claiming=key) <= 0):
            return []
        point = self.points.pop(key)
        kind, quantity = point["type"], point["quantity"]
        self.history.append({"round": world.tick, "point": key, **point, "event": "collected", "resident": resident})
        events = [world.emit("resource_collected", resident, key,
                             f"{resident} collected {point['label']} at {key}.",
                             audience=world.groups[point["group_access"]]["members"] if "group_access" in point else world.active())]
        if kind == "food":
            world.stock[resident]["food"] += quantity
        elif kind == "seed":
            self.production_bonus[resident] = min(self.rules["maximum_seed_bonus"],
                                                   self.production_bonus.get(resident, 0) + quantity)
        elif kind == "equipment":
            self.equipment[resident] = min(self.rules["maximum_equipment"], self.equipment.get(resident, 0) + quantity)
        elif kind == "population":
            events.append(self._welcome(world, resident))
        return events

    def replenish(self, world):
        policy = self.replenishment
        if policy is None or world.tick % policy["interval"]:
            return
        count = min(policy["maximum_arrivals"], policy["target"] - len(world.active()), self.population_slots(world))
        for _ in range(count):
            self._welcome(world)

    def _welcome(self, world, resident=""):
        new_id = f"R{len(world.residents) + 1:02}"
        base = self.templates[0] if len(self.templates) == 1 else self.arrival_rng.choice(self.templates)
        template = replace(base, max_health=world.rules["starting_health"],
                           initial_health=world.rules["starting_health"],
                           remaining_turns=self.arrival_rng.randint(*world.rules["lifespan"]),
                           attributes=Attributes(*(self.arrival_rng.randint(*world.rules["attribute_range"]) for _ in range(3))))
        world.residents[new_id] = template.create(new_id)
        world.stock[new_id] = dict.fromkeys(("food", "energy"), self.rules["newcomer_stock"])
        world.affiliation[new_id] = {}
        world.reputation[new_id] = 0.0
        if self.legacy_population:
            world.npc_ids.add(new_id)
        source = f"{resident} welcomed" if resident else "The settlement welcomed"
        return world.emit("new_resident", resident, new_id,
                          f"{source} {new_id}, an independent resident who can act next round.",
                          audience=world.active(),
                          details=None if self.legacy_population else {"source": "random" if resident else "scheduled"})

    def protect(self, world, resident):
        if self.equipment.get(resident, 0) <= 0:
            return False
        self.equipment[resident] -= 1
        world.emit("equipment_used", resident, "", f"{resident} used utility supplies to avoid a health penalty.",
                   audience=(resident,))
        return True

    def report(self):
        return {"rules": self.rules, "active_points": self.points,
                "production_bonus": self.production_bonus, "equipment": self.equipment, "history": self.history}
