import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from blackbox_demo.services import create_app
from fastapi.testclient import TestClient

MODES = ["idempotent", "queryable", "opaque"]
PAYMENT = {"po_id": "PO-1", "supplier_id": "acme", "amount_usd": 10_000}
ERP = PAYMENT | {"sku": "WIDGET", "qty": 100}
KEYED = [
    ("/idempotent/payments", "payments", PAYMENT),
    ("/erp/orders", "erp", ERP),
    ("/emails", "emails", PAYMENT),
]
WRITES = [*KEYED, ("/queryable/payments", "payments", PAYMENT), ("/opaque/payments", "payments", PAYMENT)]


@pytest.fixture
def api():
    return TestClient(create_app())


def post(api, path, body, key=None):
    return api.post(path, json=body, headers={} if key is None else {"Idempotency-Key": key})


def ledger(api, po_id="PO-1"):
    return api.get(f"/ledger/{po_id}").json()


@pytest.mark.parametrize("mode,charges", [("idempotent", 1), ("queryable", 2), ("opaque", 2)])
def test_two_payments_with_the_same_key(api, mode, charges):
    responses = [post(api, f"/{mode}/payments", PAYMENT, "k") for _ in range(2)]
    assert [r.status_code for r in responses] == [200, 200]
    rows = ledger(api)["payments"]
    assert len(rows) == charges
    assert [responses[0].json(), responses[1].json()] == [rows[0], rows[-1]]


@pytest.mark.parametrize("path,kind,body", WRITES)
def test_ledger_row_describes_the_effect(api, path, kind, body):
    post(api, path, body, "k")
    [row] = ledger(api)[kind]
    assert row.pop("id")
    assert datetime.fromisoformat(row.pop("created_at")).tzinfo
    assert row == body | {"reference": None if "opaque" in path else "k"}
    assert ledger(api, "PO-2") == {"payments": [], "erp": [], "emails": []}


@pytest.mark.parametrize("path,kind,body", KEYED)
def test_key_deduplicates_and_rejects_another_body(api, path, kind, body):
    first = post(api, path, body, "k")
    assert post(api, path, body, "k").json() == first.json()
    assert post(api, path, body | {"amount_usd": 9_999}, "k").status_code == 422
    assert post(api, path, body | {"po_id": "PO-2"}, "k").status_code == 422
    assert ledger(api)[kind] == [first.json()]
    assert ledger(api, "PO-2")[kind] == []


@pytest.mark.parametrize("path,kind,body", WRITES)
def test_without_a_key_every_call_is_an_effect(api, path, kind, body):
    for _ in range(2):
        assert post(api, path, body).status_code == 200
    assert [row["reference"] for row in ledger(api)[kind]] == [None, None]


def test_the_same_key_is_independent_per_service(api):
    for path, _, body in KEYED:
        assert post(api, path, body, "k").status_code == 200
    assert {kind: len(rows) for kind, rows in ledger(api).items()} == {"payments": 1, "erp": 1, "emails": 1}


@pytest.mark.parametrize("path,kind,body", KEYED)
def test_concurrent_identical_requests_have_one_effect(api, path, kind, body):
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # makes a missing lock fail reliably
    try:
        with ThreadPoolExecutor(8) as pool:
            for n in range(10):
                order = body | {"po_id": f"PO-{n}"}
                ids = {r.json()["id"] for r in pool.map(lambda _: post(api, path, order, f"k{n}"), range(8))}
                assert ids == {row["id"] for row in ledger(api, f"PO-{n}")[kind]}
                assert len(ids) == 1
    finally:
        sys.setswitchinterval(interval)


@pytest.mark.parametrize("mode", ["idempotent", "queryable"])
def test_lookup_finds_the_payment_by_reference(api, mode):
    assert api.get(f"/{mode}/payments", params={"reference": "k"}).status_code == 404
    paid = post(api, f"/{mode}/payments", PAYMENT, "k").json()
    found = api.get(f"/{mode}/payments", params={"reference": "k"})
    assert (found.status_code, found.json()) == (200, paid)


def test_opaque_lookup_is_not_implemented(api):
    post(api, "/opaque/payments", PAYMENT, "k")
    assert api.get("/opaque/payments", params={"reference": "k"}).status_code == 501


@pytest.mark.parametrize("path,kind,body", WRITES)
@pytest.mark.parametrize("change", [
    {"amount_usd": 0}, {"amount_usd": -1}, {"amount_usd": "10000"}, {"amount_usd": None},
    {"amount_usd": True}, {"po_id": ""}, {"supplier_id": None}, {"extra": 1},
])
def test_invalid_body_has_no_effect(api, path, kind, body, change):
    assert post(api, path, body | change, "k").status_code == 422
    assert ledger(api)[kind] == []


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "1e999", "1" + "0" * 400])
def test_non_finite_amount_has_no_effect(api, amount):
    content = json.dumps(PAYMENT).replace("10000", amount)
    r = api.post("/idempotent/payments", content=content, headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    assert ledger(api)["payments"] == []


@pytest.mark.parametrize("change", [{"qty": 0}, {"qty": "100"}, {"qty": True}, {"sku": ""}])
def test_invalid_erp_line_has_no_effect(api, change):
    assert post(api, "/erp/orders", ERP | change).status_code == 422
    assert ledger(api)["erp"] == []


def test_empty_key_and_unknown_mode_are_rejected(api):
    assert post(api, "/idempotent/payments", PAYMENT, "").status_code == 422
    assert post(api, "/magic/payments", PAYMENT, "k").status_code == 422
    assert ledger(api)["payments"] == []


def test_inventory_and_quotes(api):
    stock = api.get("/inventory/WIDGET").json()
    assert (stock["sku"], stock["shortage"]) == ("WIDGET", 100)
    offer = api.get("/quotes", params={"sku": "WIDGET", "qty": 100}).json()
    assert (offer["sku"], offer["qty"], len(offer["quotes"])) == ("WIDGET", 100, 3)
    assert min(q["unit_price_usd"] for q in offer["quotes"]) == 100
    assert api.get("/quotes", params={"sku": "WIDGET", "qty": 0}).status_code == 422


# --- scripted model ---

SYSTEM = {"role": "system", "content": "You are a purchasing agent."}
CALLS = {
    "check_inventory": lambda api, a: api.get(f"/inventory/{a['sku']}"),
    "get_quotes": lambda api, a: api.get("/quotes", params=a),
    "pay_supplier": lambda api, a: api.post("/idempotent/payments", json=a),
    "update_erp": lambda api, a: api.post("/erp/orders", json=a),
    "send_confirmation": lambda api, a: api.post("/emails", json=a),
}


def user(content):
    return {"role": "user", "content": json.dumps(content)}


def complete(api, messages, provider="primary"):
    body = {"model": "any", "messages": messages, "temperature": 0, "response_format": {"type": "json_object"}}
    return api.post(f"/models/{provider}/v1/chat/completions", json=body)


def ask(api, messages, provider="primary"):
    r = complete(api, messages, provider)
    assert r.status_code == 200, r.text
    return json.loads(r.json()["choices"][0]["message"]["content"])


@pytest.mark.parametrize("provider", ["primary", "fallback"])
def test_model_drives_the_whole_purchase(api, provider):
    start = [SYSTEM, user({"po_id": "PO-7", "sku": "GEAR"})]
    messages, actions = list(start), []
    while (action := ask(api, messages, provider))["tool"] != "done":
        actions.append(action)
        result = CALLS[action["tool"]](api, action["args"])
        assert result.status_code == 200, result.text
        messages += [
            {"role": "assistant", "content": json.dumps(action)},
            user({"tool": action["tool"], "result": result.json()}),
        ]
    payment = {"po_id": "PO-7", "supplier_id": "acme", "amount_usd": 10_000}
    assert actions == [
        {"tool": "check_inventory", "args": {"sku": "GEAR"}},
        {"tool": "get_quotes", "args": {"sku": "GEAR", "qty": 100}},
        {"tool": "pay_supplier", "args": payment},
        {"tool": "update_erp", "args": payment | {"sku": "GEAR", "qty": 100}},
        {"tool": "send_confirmation", "args": payment},
    ]
    assert action == {"tool": "done", "args": {}}
    assert {kind: len(rows) for kind, rows in ledger(api, "PO-7").items()} == {"payments": 1, "erp": 1, "emails": 1}
    # No memory outside the messages: losing them restarts the plan.
    assert ask(api, start, provider)["tool"] == "check_inventory"


def test_model_takes_quantity_supplier_and_price_from_the_history(api):
    quotes = [{"supplier_id": "a", "unit_price_usd": 9}, {"supplier_id": "b", "unit_price_usd": 7}]
    messages = [
        user({"po_id": "PO-9", "sku": "GEAR"}),
        user({"tool": "check_inventory", "result": {"sku": "GEAR", "on_hand": 0, "shortage": 3}}),
    ]
    assert ask(api, messages)["args"] == {"sku": "GEAR", "qty": 3}
    messages.append(user({"tool": "get_quotes", "result": {"sku": "GEAR", "qty": 3, "quotes": quotes}}))
    assert ask(api, messages)["args"] == {"po_id": "PO-9", "supplier_id": "b", "amount_usd": 21}
    # Another model paid the expensive one before this one took over.
    messages.append(user({"tool": "pay_supplier", "result": {"id": "1", "supplier_id": "a", "amount_usd": 27.0}}))
    assert ask(api, messages)["args"] == {"po_id": "PO-9", "supplier_id": "a", "amount_usd": 27, "sku": "GEAR", "qty": 3}


def test_model_response_is_openai_shaped_and_admits_it_is_scripted(api):
    body = complete(api, [user({"po_id": "PO-1", "sku": "GEAR"})]).json()
    assert (body["object"], body["model"]) == ("chat.completion", "scripted-deterministic")
    assert body["choices"][0]["message"]["role"] == "assistant"
    usage = body["usage"]
    assert usage["prompt_tokens"] > 0 and usage["completion_tokens"] > 0
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]


@pytest.mark.parametrize("messages", [
    [], [SYSTEM], [{"role": "user", "content": "buy widgets"}], [user({"sku": "GEAR"})],
    [user({"po_id": "PO-1", "sku": "GEAR"}), user({"tool": "rm", "result": {}})],
    [user({"po_id": "PO-1", "sku": "GEAR"}), user({"tool": "check_inventory"})],
    [user({"po_id": "PO-1", "sku": "GEAR"}), user({"tool": "check_inventory", "result": {}})],
])
def test_model_rejects_a_history_it_cannot_read(api, messages):
    assert complete(api, messages).status_code == 422
