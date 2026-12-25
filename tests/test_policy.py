import hashlib
from decimal import Decimal

import pytest
import yaml
from blackbox_policy import Action, Policy

POLICY = """\
rules:
  - {name: payment-positive, tool: pay_supplier, field: args.amount_usd, op: lte, value: 0, effect: deny}
  - {name: payment-approval, tool: pay_supplier, field: args.amount_usd, op: gt, value: 15000, effect: require_approval}
  - {name: payment-limit, tool: pay_supplier, field: args.amount_usd, op: gt, value: 50000, effect: deny}
  - {name: supplier-allowlist, tool: pay_supplier, field: args.supplier_id, op: not_in, value: [acme], effect: deny}
  - {name: run-spend-limit, tool: pay_supplier, field: run.spend_usd, op: gt, value: 50000, effect: deny}
  - {name: model-cost-limit, tool: model, field: run.model_cost_usd, op: gt, value: 1, effect: deny}
"""
RULE = {
    "name": "limit", "tool": "pay", "field": "args.amount", "op": "gt", "value": 1, "effect": "deny",
}


@pytest.fixture
def load(tmp_path):
    def _load(text):
        path = tmp_path / "policy.yaml"
        path.write_text(text)
        return Policy.from_yaml(path)

    return _load


@pytest.fixture
def policy(load):
    return load(POLICY)


def pay(amount=10_000, *, spend="10000", **args):
    args = {"supplier_id": "acme", "amount_usd": amount} | args
    return Action("pay_supplier", args, Decimal(spend), Decimal(0))


@pytest.mark.parametrize("amount,effect", [
    (10_000, "allow"), (15_000, "allow"), (15_001, "require_approval"),
    (50_000, "require_approval"), (50_001, "deny"),
    (15_000.01, "require_approval"), (Decimal("50000.01"), "deny"),
    (-1, "deny"), (0, "deny"), (float("nan"), "deny"), (float("inf"), "deny"),
    (float("-inf"), "deny"), (Decimal("sNaN"), "deny"), pytest.param(10**5000, "deny", id="huge"),
    ("10000", "deny"), (None, "deny"), (True, "deny"), ([10_000], "deny"),
])
def test_payment_limits(policy, amount, effect):
    assert policy.evaluate(pay(amount)).effect == effect


@pytest.mark.parametrize("supplier", ["evil", "", None, ["acme"]])
def test_unlisted_supplier_is_denied(policy, supplier):
    decision = policy.evaluate(pay(supplier_id=supplier))
    assert (decision.effect, decision.rule) == ("deny", "supplier-allowlist")


@pytest.mark.parametrize("field", ["amount_usd", "supplier_id"])
def test_missing_field_is_denied(policy, field):
    action = pay()
    del action.args[field]
    assert policy.evaluate(action).effect == "deny"


@pytest.mark.parametrize("op,value", [("gt", "1"), ("lte", "1"), ("not_in", "[a]")])
def test_missing_field_is_denied_even_when_the_rule_only_asks_for_approval(load, op, value):
    policy = load(
        f"rules: [{{name: r, tool: t, field: args.x, op: {op}, value: {value}, effect: require_approval}}]"
    )
    assert policy.evaluate(Action("t", {}, Decimal(0), Decimal(0))).effect == "deny"


def test_run_spend_over_50000_is_denied(policy):
    assert policy.evaluate(pay(spend="50000")).effect == "allow"
    decision = policy.evaluate(pay(spend="50001"))
    assert (decision.effect, decision.rule) == ("deny", "run-spend-limit")


def test_model_cost_over_1_usd_is_denied(policy):
    assert policy.evaluate(Action("model", {}, Decimal(0), Decimal("1"))).effect == "allow"
    decision = policy.evaluate(Action("model", {}, Decimal(0), Decimal("1.01")))
    assert (decision.effect, decision.rule) == ("deny", "model-cost-limit")


def test_deny_wins_over_an_earlier_approval(policy):
    decision = policy.evaluate(pay(20_000, supplier_id="evil"))
    assert (decision.effect, decision.rule) == ("deny", "supplier-allowlist")


def test_decision_carries_the_file_hash(policy):
    digest = hashlib.sha256(POLICY.encode()).hexdigest()
    assert policy.evaluate(pay()).policy_hash == digest
    assert policy.evaluate(pay(-1)).policy_hash == digest


def test_unknown_op_fails_at_load(load):
    with pytest.raises(ValueError, match="op"):
        load(f"rules: [{RULE | {'op': 'gte'}}]")


@pytest.mark.parametrize("change", [
    {"effect": "allow"}, {"effect": ["deny"]}, {"field": "run.speed"}, {"field": "args."},
    {"field": 1}, {"name": ""}, {"tool": None}, {"value": "1"}, {"value": True},
    {"value": float("nan")}, {"op": "not_in"}, {"op": "not_in", "value": [1]}, {"extra": 1},
])
def test_invalid_rule_fails_at_load(load, change):
    with pytest.raises(ValueError):
        load(yaml.safe_dump({"rules": [RULE | change]}))


@pytest.mark.parametrize("text", [
    "", "[]", "rules:", "rules: {}", "rules: [1]", "rules: [", "rule: []",
    "rules: [{name: limit, tool: pay}]", f"rules: [{RULE}, {RULE}]",
    f"rules: [{RULE}]\nrules: []",
    "rules: [{name: r, tool: t, field: args.x, op: gt, value: 1, value: 9, effect: deny}]",
])
def test_invalid_file_fails_at_load(load, text):
    with pytest.raises(ValueError):
        load(text)


def test_text_amount_is_denied_even_when_the_rule_only_asks_for_approval(load):
    policy = load("rules: [{name: r, tool: t, field: args.x, op: gt, value: 1, effect: require_approval}]")
    assert policy.evaluate(Action("t", {"x": "60000"}, Decimal(0), Decimal(0))).effect == "deny"
