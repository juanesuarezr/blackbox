"""Two agents, in two processes, try to pay the same order at the same time.

The provider would accept both payments. BLACKBOX sends one: the business key belongs to the first
agent that saves its intention, and the other waits for the result and returns it.

    docker compose up -d --wait postgres
    uv run python examples/multi-agent/main.py
"""

import multiprocessing
import os
import time
import uuid

from blackbox import Blackbox

DSN = os.environ.get("BLACKBOX_DSN", "postgresql://blackbox:blackbox@127.0.0.1:54329/blackbox")

bb = Blackbox(DSN)
ledger = None  # of a fake payment provider, shared by both processes


@bb.tool(effect="write", key=lambda args: args["order_id"])
def pay_supplier(order_id: str, amount_usd: int) -> dict:
    payment = {"id": uuid.uuid4().hex[:8], "amount_usd": amount_usd, "paid_by": os.getpid()}
    ledger.put(payment)
    time.sleep(0.5)  # a slow answer, so that the other agent asks meanwhile
    return payment


@bb.agent
def purchase_agent(order: dict) -> dict:
    return pay_supplier(order["id"], order["amount_usd"])


def work(order, payments, together):
    global ledger
    ledger = payments
    together.wait(30)
    run = bb.start(purchase_agent, order)
    print(f"Process {os.getpid()}: {run.status}, {run.result}", flush=True)


if __name__ == "__main__":
    order = {"id": f"PO-{uuid.uuid4().hex[:8]}", "amount_usd": 10_000}
    context = multiprocessing.get_context("spawn")
    payments, together = context.SimpleQueue(), context.Barrier(2)
    agents = [context.Process(target=work, args=(order, payments, together)) for _ in range(2)]
    for agent in agents:
        agent.start()
    for agent in agents:
        agent.join()
    made = 0
    while not payments.empty():
        payments.get()
        made += 1
    print(f"Payments made: {made}")
    if any(agent.exitcode for agent in agents):
        raise SystemExit("an agent failed")
