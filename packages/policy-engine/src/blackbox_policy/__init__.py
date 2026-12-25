"""Policy rules: a pure function from an action to allow, deny or require_approval."""

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml

RULE_KEYS = {"name", "tool", "field", "op", "value", "effect"}


class _Loader(yaml.SafeLoader):
    """PyYAML keeps the last duplicate key, which would silently drop a limit."""

    def construct_mapping(self, node, deep=False):
        keys = [str(key.value) for key, _ in node.value]
        if len(keys) != len(set(keys)):
            raise yaml.constructor.ConstructorError(None, None, "duplicate key", node.start_mark)
        return super().construct_mapping(node, deep)


@dataclass(frozen=True)
class Action:
    tool: str
    args: dict
    run_spend_usd: Decimal  # includes this action
    model_cost_usd: Decimal


@dataclass(frozen=True)
class Decision:
    effect: Literal["allow", "deny", "require_approval"]
    rule: str | None
    reason: str
    policy_hash: str


class Policy:
    def __init__(self, rules: list[dict], policy_hash: str):
        self._rules = rules
        self._hash = policy_hash

    @classmethod
    def from_yaml(cls, path: str | Path) -> "Policy":
        """Load and validate a policy file. Raises ValueError if it is invalid."""
        raw = Path(path).read_bytes()
        try:
            document = yaml.load(raw, Loader=_Loader)
        except yaml.YAMLError as error:
            raise ValueError(f"{path}: invalid YAML: {error}") from error
        if (
            not isinstance(document, dict)
            or document.keys() != {"rules"}
            or not isinstance(document["rules"], list)
        ):
            raise ValueError(f"{path}: expected a single top-level 'rules' list")
        names = set()
        for index, rule in enumerate(document["rules"]):
            try:
                _validate(rule)
            except ValueError as error:
                raise ValueError(f"{path}: rules[{index}]: {error}") from error
            if rule["name"] in names:
                raise ValueError(f"{path}: rules[{index}]: duplicate name {rule['name']!r}")
            names.add(rule["name"])
        return cls(document["rules"], hashlib.sha256(raw).hexdigest())

    def evaluate(self, action: Action) -> Decision:
        approval = None
        for rule in self._rules:
            if rule["tool"] != action.tool:
                continue
            effect, reason = _apply(rule, action)
            if effect == "deny":
                return Decision("deny", rule["name"], reason, self._hash)
            if effect == "require_approval" and approval is None:
                approval = Decision(effect, rule["name"], reason, self._hash)
        return approval or Decision("allow", None, "no rule matched", self._hash)


def _validate(rule) -> None:
    if not isinstance(rule, dict) or rule.keys() != RULE_KEYS:
        raise ValueError(f"expected exactly the keys {sorted(RULE_KEYS)}")
    for key in ("name", "tool", "field"):
        if not isinstance(rule[key], str) or not rule[key]:
            raise ValueError(f"{key} must be a non-empty string")
    field, op, value = rule["field"], rule["op"], rule["value"]
    if field not in ("run.spend_usd", "run.model_cost_usd") and not (
        field.startswith("args.") and field != "args."
    ):
        raise ValueError(f"unknown field {field!r}")
    if op in ("gt", "lte"):
        if _number(value) is None:
            raise ValueError(f"value must be a finite number for op {op}")
    elif op == "not_in":
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError("value must be a list of strings for op not_in")
    else:
        raise ValueError(f"unknown op {op!r}")
    if rule["effect"] not in ("deny", "require_approval"):
        raise ValueError(f"unknown effect {rule['effect']!r}")


def _apply(rule: dict, action: Action) -> tuple[str | None, str]:
    """Return the effect this rule has on the action (None if it does not match) and why."""
    field, op, value = rule["field"], rule["op"], rule["value"]
    if field == "run.spend_usd":
        actual = action.run_spend_usd
    elif field == "run.model_cost_usd":
        actual = action.model_cost_usd
    else:
        actual = action.args.get(field.removeprefix("args."))
    if actual is None:
        return "deny", f"{field} is missing"
    if op == "not_in":
        matched = actual not in value
    else:
        number, limit = _number(actual), _number(value)
        if number is None:
            return "deny", f"{field} is not a finite number"
        matched = number > limit if op == "gt" else number <= limit
    return (rule["effect"] if matched else None), f"{field} {op} {value}"


def _number(value) -> Decimal | None:
    """Convert a finite int, float or Decimal; None for anything else, including bool."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    # str() keeps a float's written value: 0.1 becomes 0.1, not its binary expansion.
    number = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    return number if number.is_finite() else None
