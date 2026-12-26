# With LangGraph

LangGraph saves a checkpoint after each step of the graph. If a process dies inside a step, the resumed graph runs that
step again, and its tools with it. It cannot know that the payment inside already happened.

`protect` turns tools declared with `@bb.tool` into LangGraph tools that recover:

```python
from langchain.agents import create_agent
from blackbox.langgraph import protect

@bb.tool(effect="write", key=lambda a: a["order_id"], lookup=find_payment, settles_within="30s")
def pay_supplier(order_id: str, amount_usd: int, *, idempotency_key: str) -> dict:
    """Pay the supplier of an order."""
    ...

agent = create_agent(model, protect(bb, [pay_supplier]), checkpointer=checkpointer)
```

They also work in a `ToolNode` of your own graph. See it with a real `SIGKILL`:
`uv run python examples/langgraph-agent/main.py` pays twice with LangGraph alone and one time with `protect`.

## How it works

Each tool call is a BLACKBOX run of its own, named after the thread, the task and the tool call. A resumed graph makes
the same call, finds that run, and gets its saved result or its recovery. So:

- The graph does not have to be deterministic, and its tools may run in parallel.
- Your model calls stay in LangGraph. BLACKBOX does not record them or give them a fallback here.
- Going back to an old checkpoint and running the same call again returns the saved result.

If the process dies before LangGraph saves the answer of the model, the model is asked again and makes a new tool call.
Then the `key` is what stops a second payment, so `protect` refuses a write without one. If the new call has the same
key and other arguments, BLACKBOX asks a person. Use `durability="sync"` to make this less likely.

## When it needs a person

The graph stops with `interrupt()`. The value says what is being asked:

```python
state = agent.invoke(None, config)
question = state["__interrupt__"][0].value
# {"approval_id": "...", "kind": "unknown", "question": "Did this call happen?",
#  "tool": "pay_supplier", "args": {...}, "reason": "..."}

agent.invoke(Command(resume={
    "approval_id": question["approval_id"],
    "approved": True,       # it happened, or for kind "policy": it may run
    "by": "ana",
    "result": {"id": "..."},  # only to confirm that an "unknown" call happened
}), config)
```

An incomplete answer, or one for another question, asks again. An answer given in the BLACKBOX dashboard counts too: then
resume the graph with any value.

## Limits

- A policy limit over a run, such as `run.spend_usd`, sees one tool call at a time, not the whole thread.
- After a crash, the resumed graph waits for the dead worker's lease to expire, 10 s by default.
- A tool call opens its own Postgres connection.
- A call that failed for certain, or that the policy denied, reaches the model as a tool error.
- Arguments must be plain JSON values: no Pydantic models, dates or decimals.
- `redact` hides arguments in the journal of the call, but not in the input of its run or in LangGraph's checkpoints.
- Tested with LangGraph 1.2.0, 1.3.0 and 1.3.6. The [guarantees](guarantees.md) are the same as without LangGraph.
