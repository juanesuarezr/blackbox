"""A purchase agent whose payment succeeds but whose answer gets lost.

Without BLACKBOX the agent cannot know whether it paid. Here it pays exactly one time, because
the provider ignores a repeated idempotency key and BLACKBOX always resends the same one.

    docker compose up -d --wait postgres
    uv run python examples/financial-agent/main.py
"""

import os
import uuid

from blackbox import Blackbox

DSN = os.environ.get("BLACKBOX_DSN", "postgresql://blackbox:blackbox@127.0.0.1:54329/blackbox")

bb = Blackbox(DSN)
payments = {}  # the ledger of a fake payment provider, by idempotency key


@bb.tool(effect="read")
def get_quote(sku: str, quantity: int) -> dict:
    return {"supplier": "acme", "total_usd": 100 * quantity}


@bb.tool(effect="write", key=lambda args: args["order_id"], idempotent=True)
def pay_supplier(order_id: str, supplier: str, amount_usd: int, *, idempotency_key: str) -> dict:
    if idempotency_key in payments:
        return payments[idempotency_key]
    payments[idempotency_key] = {"supplier": supplier, "amount_usd": amount_usd}
    raise TimeoutError("the provider charged us, but its answer never arrived")


@bb.agent
def purchase_agent(order: dict) -> dict:
    quote = get_quote(order["sku"], order["quantity"])
    return pay_supplier(order["id"], quote["supplier"], quote["total_usd"])


if __name__ == "__main__":
    order = {"id": f"PO-{uuid.uuid4().hex[:8]}", "sku": "WIDGET", "quantity": 100}
    run = bb.start(purchase_agent, order)
    print(f"Run {run.run_id}: {run.status}, {run.result}")
    print(f"Payments made: {len(payments)}")
