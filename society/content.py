"""Validated, declarative workshop content and supported effect definitions."""

import json
import math
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from string import Formatter

from agents import has_non_latin_letters
from .characters import bounded, nonnegative_integer, required_text


DEFAULT_CONTENT_PATH = Path(__file__).parent / "data" / "workshop_values.json"
LEGACY_CONTENT_PATH = DEFAULT_CONTENT_PATH.with_name("workshop.json")
VALUES_AID_CONTENT_PATH = DEFAULT_CONTENT_PATH.with_name("workshop_values_mutual_aid.json")
WORLD_RULE_FIELDS = frozenset(
    ("workshop_capacity", "work_yield", "evidence_before_trait_change", "breach_step", "cooperation_step")
)


def english(text: str, field: str) -> None:
    required_text(text, field)
    if has_non_latin_letters(text):
        raise ValueError(f"{field} must use English model-facing text.")


def finite(value: float, field: str) -> None:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number.")


def identifier(value: str, field: str) -> None:
    required_text(value, field)
    if not value.isascii() or not value.replace("_", "").isalnum():
        raise ValueError(f"{field} must contain only ASCII letters, digits, and underscores.")


@dataclass(frozen=True)
class ActionDefinition:
    id: str
    kind: str
    label: str
    wood_delta: int | str
    uses_workshop: bool
    tags: tuple[str, ...] = ()
    event: str = ""

    def __post_init__(self) -> None:
        identifier(self.id, "action.id")
        english(self.label, "action.label")
        if self.kind not in {"wait", "work", "fulfill", "transfer"} or type(self.uses_workshop) is not bool:
            raise ValueError("Unknown action operation or invalid workshop requirement.")
        if self.kind == "wait" and (type(self.wood_delta) is not int or self.wood_delta != 0 or self.uses_workshop):
            raise ValueError("Wait cannot change wood or use a workshop place.")
        if self.kind == "fulfill" and (self.wood_delta != "-commitment_amount" or self.uses_workshop):
            raise ValueError("Fulfillment transfers the due amount without workshop production.")
        if self.kind == "work" and type(self.wood_delta) is not int and self.wood_delta != "work_yield":
            raise ValueError("Work requires a fixed integer wood delta or work_yield.")
        if self.kind == "transfer":
            if type(self.wood_delta) is not int or self.wood_delta >= 0 or self.uses_workshop:
                raise ValueError("A transfer requires a negative integer wood delta and no workshop place.")
            identifier(self.event, "transfer event")
            if self.event in {"promise", "fulfilled", "breached", "blocked", "technical_failure"}:
                raise ValueError("A transfer cannot emit a reserved commitment event.")
        elif self.event:
            raise ValueError("Custom events require a transfer action.")
        for tag in self.tags:
            identifier(tag, "action.tag")
        for _, field, spec, conversion in Formatter().parse(self.label):
            if field is not None and (field not in {"work_yield", "wood_delta", "amount", "recipient"}
                                      or spec or conversion):
                raise ValueError(f"Unsupported action label placeholder: {field}")
            if self.kind not in {"fulfill", "transfer"} and field in {"amount", "recipient"}:
                raise ValueError("Target label fields require a fulfillment or transfer action.")

    def delta(self, work_yield: int, amount: int = 0) -> int:
        if self.wood_delta == "work_yield":
            return work_yield
        if self.wood_delta == "-commitment_amount":
            return -amount
        return self.wood_delta


class WorkshopContent:
    """Load content once, validate it, and retain a saveable copy."""

    def __init__(self, data: dict):
        if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
                or data["schema_version"] != 1):
            raise ValueError("Unsupported workshop content schema version.")
        self._data = deepcopy(data)
        self.world = self._data["world"]
        if any("tags" in entry and not isinstance(entry["tags"], list) for entry in self._data["actions"]):
            raise ValueError("Action tags must be an array.")
        self.actions = tuple(ActionDefinition(**{**entry, "tags": tuple(entry.get("tags", ()))})
                             for entry in self._data["actions"])
        self.action_by_id = {entry.id: entry for entry in self.actions}
        self.traits = self._data["traits"]
        self.trait_scale = self._data["trait_scale"]
        self.experience = self._data["experience"]
        self.preferences = self._data["preferences"]
        self.repair_cases = self._data["repair_cases"]
        self.benchmark = self._data.get("benchmark", {})
        self.comparison_trait = self.benchmark.get("comparison_trait", next(iter(self.traits), ""))
        self.comparison_principle = self.benchmark.get("comparison_principle", "honour_commitments")
        self.validate()

    def validate(self) -> None:
        for field in ("name", "deadline", "description"):
            english(self.world[field], f"world.{field}")
        if set(self.world["defaults"]) != WORLD_RULE_FIELDS:
            raise ValueError("World defaults must define all supported numeric rules.")
        for field in ("workshop_capacity", "work_yield", "evidence_before_trait_change"):
            value = self.world["defaults"][field]
            nonnegative_integer(value, field)
            if not value:
                raise ValueError(f"{field} must be positive.")
        for field in ("breach_step", "cooperation_step"):
            bounded(self.world["defaults"][field], field)
        if len(self.actions) != len(self.action_by_id):
            raise ValueError("Action IDs must be unique.")
        for required in ("wait", "work", "fulfill"):
            if required not in self.action_by_id or self.action_by_id[required].kind != required:
                raise ValueError(f"Workshop content requires the {required} action.")
        if self.action_by_id["work"].delta(self.world["defaults"]["work_yield"]) < 0:
            raise ValueError("The base work action must remain affordable with no wood.")
        if not self.traits or self.comparison_trait not in self.traits:
            raise ValueError("Content needs defined traits and a valid benchmark comparison trait.")
        if self.benchmark.get("template_set", "values") not in {"legacy", "values"}:
            raise ValueError("Unknown benchmark template set.")
        identifier(self.comparison_principle, "benchmark comparison principle")
        for trait, definition in self.traits.items():
            identifier(trait, "trait ID")
            if trait in {"extra", "entries"}:
                raise ValueError("Reserved trait ID.")
            english(definition["description"], "trait description")
            bounded(definition["default"], "default trait")
        if set(self.trait_scale) != {"0", "1", "2"}:
            raise ValueError("Trait scale must describe 0, 1, and 2.")
        for description in self.trait_scale.values():
            english(description, "trait description")
        belief = self.experience["belief"]
        identifier(belief["id"], "belief.id")
        english(belief["description"], "belief.description")
        for field in ("prior_successes", "prior_total"):
            nonnegative_integer(belief[field], field)
        if not 0 < belief["prior_total"] or belief["prior_successes"] > belief["prior_total"]:
            raise ValueError("Belief priors must describe a valid fraction.")
        verified_events = {"fulfilled", "breached"} | {action.event for action in self.actions if action.event}
        for kind, rule in self.experience["events"].items():
            if kind not in verified_events:
                raise ValueError(f"Experience rule has no verified event source: {kind}")
            bounded(rule["trust_delta"], "trust_delta", -2, 2)
            if type(rule["belief_success"]) is not bool:
                raise ValueError("belief_success must be Boolean.")
            changed = set()
            for change in rule["trait_changes"]:
                trait = change["trait"]
                if trait not in self.traits or trait in changed:
                    raise ValueError(f"Unknown or duplicate trait change: {trait}")
                changed.add(trait)
                rate = change["rate"]
                if type(rate) is str:
                    if rate not in {"breach_step", "cooperation_step"}:
                        raise ValueError(f"Unknown trait rate rule: {rate}")
                else:
                    bounded(rate, "trait rate")
                finite(change["factor"], "trait factor")
                if change.get("resistance_principle"):
                    identifier(change["resistance_principle"], "resistance principle")
            emotion = rule["emotion"]
            identifier(emotion["id"], "emotion.id")
            bounded(emotion["intensity"], "emotion intensity")
            nonnegative_integer(emotion["duration"], "emotion duration")
        margin = self.preferences["choice_margin"]
        finite(margin, "choice margin")
        if margin < 0:
            raise ValueError("Choice margin cannot be negative.")
        scopes = self.preferences.get("value_scopes", {})
        for name, scope in scopes.items():
            identifier(name, "value scope")
            finite(scope["base"], "scope base weight")
            for field, weight in scope.get("trait_weights", {}).items():
                if field not in self.traits:
                    raise ValueError(f"Unknown trait in scope: {field}")
                finite(weight, "scope trait weight")
            for field, weight in scope.get("goal_weights", {}).items():
                identifier(field, "scope goal")
                finite(weight, "scope goal weight")
            for field, weight in scope.get("principle_weights", {}).items():
                identifier(field, "scope principle")
                finite(weight, "scope principle weight")
        components = set()
        for component in self.preferences["components"]:
            name, source = component["id"], component["source"]
            field = component.get("field")
            identifier(name, "preference component")
            if source != "constant":
                identifier(field, "preference field")
            if name in components or source not in {"effect_number", "effect_category", "trait", "principle",
                                                     "goal", "constant"}:
                raise ValueError(f"Unknown or duplicate preference component: {name}")
            components.add(name)
            if "scope" in component and component["scope"] not in scopes:
                raise ValueError(f"Unknown value scope: {component['scope']}")
            if source == "trait" and field not in self.traits:
                raise ValueError(f"Unknown trait: {field}")
            if source == "effect_number" and field not in {"wood_after_success", "wood_given"}:
                raise ValueError(f"Unknown numeric effect: {field}")
            if source == "effect_category" and field != "home_repair_result":
                raise ValueError(f"Unknown categorical effect: {field}")
            if source == "effect_category":
                for value in component["values"].values():
                    finite(value, "category score")
            else:
                finite(component["weight"], "preference weight")
            if "when" in component:
                condition = component["when"]
                if set(condition) != {"effect", "contains"}:
                    raise ValueError("A score condition needs effect and contains fields.")
                if condition["effect"] not in {"due_promise_results", "tags"}:
                    raise ValueError("A condition must refer to a supported collection effect.")
                required_text(condition["contains"], "condition.contains")
        if not components or not self.repair_cases:
            raise ValueError("Content needs preference components and at least one repair case.")
        for case_id, case in self.repair_cases.items():
            identifier(case_id, "repair case")
            english(case["description"], "repair description")
            nonnegative_integer(case["wood_required"], "repair wood requirement")
            for result in (case["success"], case["failure"]):
                identifier(result, "repair result")
                for component in self.preferences["components"]:
                    if (component["source"] == "effect_category" and component["field"] == "home_repair_result"
                            and result not in component["values"]):
                        raise ValueError(f"Missing preference score for repair result: {result}")

    def to_dict(self) -> dict:
        return deepcopy(self._data)


def load_content(path: Path = DEFAULT_CONTENT_PATH) -> WorkshopContent:
    try:
        return WorkshopContent(json.loads(path.read_text(encoding="utf8")))
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError(f"Invalid workshop content: {error}") from error


DEFAULT_CONTENT = load_content()
LEGACY_CONTENT = load_content(LEGACY_CONTENT_PATH)
