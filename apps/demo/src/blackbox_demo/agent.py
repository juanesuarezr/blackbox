"""The purchase agent. Every variant runs this same function; only its Runtime differs."""

import json
import threading
from collections.abc import Callable
from typing import Any, Protocol

STEPS = ("check_inventory", "get_quotes", "pay_supplier", "update_erp", "send_confirmation")

SYSTEM = """You restock a warehouse. Reply with one JSON object: {"tool": ..., "args": {...}}.
Use each tool once, in this order. Their results arrive as user messages.
1. check_inventory {"sku"}: tells the shortage.
2. get_quotes {"sku", "qty"}: qty is the shortage.
3. pay_supplier {"po_id", "supplier_id", "amount_usd"}: choose the lowest unit_price_usd \
first, then its supplier_id. amount_usd is qty times that lowest price. A higher price is a mistake.
4. update_erp {"po_id", "supplier_id", "amount_usd", "sku", "qty"}: what was paid and bought.
5. send_confirmation {"po_id", "supplier_id", "amount_usd"}: what was paid.
Once all five have a result, reply {"tool": "done", "args": {}}."""

context_lost = threading.Event()  # set by the worker's SIGUSR1 handler


class Runtime(Protocol):
    def tool(self, name: str, args: dict) -> Any: ...

    def model(self, messages: list[dict], validate: Callable[[dict], dict]) -> dict: ...

    def step(self, name: str, fn: Callable[[], Any]) -> Any: ...


def purchase_agent(order: dict, rt: Runtime) -> dict:
    start = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": json.dumps(order)},
    ]
    messages, results = list(start), {}
    while True:
        if rt.step("context_lost", _take_context_loss):
            messages, results = list(start), {}
        action = rt.model(messages, lambda answer: _validate(answer, order, results))
        if action["tool"] == "done":
            return {"po_id": order["po_id"], "payment_id": results["pay_supplier"]["id"]}
        result = results[action["tool"]] = rt.tool(action["tool"], action["args"])
        messages += [
            {"role": "assistant", "content": json.dumps(action)},
            {"role": "user", "content": json.dumps({"tool": action["tool"], "result": result})},
        ]


def _take_context_loss() -> bool:
    if not context_lost.is_set():
        return False
    context_lost.clear()
    return True


def _validate(answer: dict, order: dict, results: dict) -> dict:
    """The model picks the supplier. Everything else has one right value, so demand it."""
    tool = next((step for step in STEPS if step not in results), "done")
    if answer.get("tool") != tool:
        raise ValueError(f"expected {tool}, got {answer.get('tool')!r}")
    given = answer.get("args")
    if not isinstance(given, dict):
        raise ValueError("args must be an object")
    if tool == "done":
        args = {}
    elif tool == "check_inventory":
        args = {"sku": order["sku"]}
    else:
        qty = results["check_inventory"]["shortage"]
        if tool == "get_quotes":
            args = {"sku": order["sku"], "qty": qty}
        else:
            prices = {q["supplier_id"]: q["unit_price_usd"] for q in results["get_quotes"]["quotes"]}
            supplier = results.get("pay_supplier", given).get("supplier_id")
            if supplier not in prices:
                raise ValueError(f"{supplier!r} did not quote")
            args = {
                "po_id": order["po_id"],
                "supplier_id": supplier,
                "amount_usd": qty * prices[supplier],
            }
            if tool == "update_erp":
                args |= {"sku": order["sku"], "qty": qty}
    if given != args:
        raise ValueError(f"{tool}: expected {args}, got {given}")
    return {"tool": tool, "args": args}
