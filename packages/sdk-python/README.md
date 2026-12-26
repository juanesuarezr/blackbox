# BLACKBOX

**Your agent paid a supplier $10,000 and died before the confirmation arrived. Should it pay again?**

BLACKBOX saves what an agent is about to do before it does it. After a crash it finds out what happened, in the way
your provider allows: it sends again with the same idempotency key, asks the provider, or stops and asks a person.

> An early core, not production-ready. It cannot promise exactly-once effects: that depends on the provider.
> [What it guarantees and what it does not](https://github.com/juanesuarezr/blackbox/blob/main/docs/guarantees.md).

## Install

    pip install blackbox-recovery

It is imported as `blackbox`, and needs Python 3.12 and a Postgres. For a local one:

    docker run -d -p 127.0.0.1:54329:5432 -e POSTGRES_USER=blackbox -e POSTGRES_PASSWORD=blackbox postgres:17

## Use it

```python
from blackbox import Blackbox

bb = Blackbox("postgresql://blackbox:blackbox@127.0.0.1:54329/blackbox")
bank = {}  # a fake bank, that ignores a repeated idempotency key

@bb.tool(effect="write", key=lambda a: a["po_id"], idempotent=True)
def pay_supplier(po_id: str, amount_usd: int, *, idempotency_key: str) -> dict:
    if idempotency_key not in bank:
        bank[idempotency_key] = {"po_id": po_id, "amount_usd": amount_usd}
        raise TimeoutError("paid, but the answer never arrived")
    return bank[idempotency_key]

@bb.agent
def purchase(order: dict) -> dict:
    return pay_supplier(order["po_id"], order["amount_usd"])

print(bb.start(purchase, {"po_id": "PO-1", "amount_usd": 10_000}, run_id="PO-1"))
print(len(bank), "payment")
```

## With LangGraph

    pip install "blackbox-recovery[langgraph]"

```python
from blackbox.langgraph import protect

agent = create_agent(model, protect(bb, [pay_supplier]), checkpointer=checkpointer)
```

LangGraph resumes the step that was interrupted, and calls its tools again. `protect` makes that safe. When only a
person can tell what happened, the graph stops with LangGraph's own `interrupt()`.
[How it works](https://github.com/juanesuarezr/blackbox/blob/main/docs/langgraph.md).

[Documentation, benchmark and where it loses](https://github.com/juanesuarezr/blackbox)
