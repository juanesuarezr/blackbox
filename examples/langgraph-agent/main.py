"""A LangGraph agent killed right after it pays, and resumed from its checkpoint by a new process.

LangGraph saves which step the graph was in, but not whether the payment inside it happened. So
the resumed graph calls the tool again. The first time here the tool is plain, and it pays twice.
The second time it is the same tool, protected by BLACKBOX: it asks the bank and pays one time.

    docker compose up -d --wait postgres
    uv run python examples/langgraph-agent/main.py
"""

import json
import os
import signal
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from langchain_core.messages import AIMessage
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from blackbox import Blackbox
from blackbox.langgraph import protect

DSN = os.environ.get("BLACKBOX_DSN", "postgresql://blackbox:blackbox@127.0.0.1:54329/blackbox")


def payments(bank: Path) -> list[dict]:
    return [json.loads(line) for line in bank.read_text().splitlines()]


def build(bank: Path, protected: bool, checkpointer: PostgresSaver):
    bb = Blackbox(DSN, lease_ttl=2)

    def find_payment(key: str) -> dict | None:
        return next((p for p in payments(bank) if p["reference"] == key), None)

    @bb.tool(effect="write", key=lambda a: a["order_id"], lookup=find_payment, settles_within="1s")
    def pay_supplier(order_id: str, amount_usd: int, *, idempotency_key: str) -> dict:
        """Pay the supplier of an order."""
        payment = {"order_id": order_id, "amount_usd": amount_usd, "reference": idempotency_key}
        first = not payments(bank)
        with bank.open("a") as file:
            file.write(json.dumps(payment) + "\n")
        if first:
            os.kill(os.getpid(), signal.SIGKILL)  # the bank has the money, and nobody else knows
        return payment

    def pay_plain(order_id: str, amount_usd: int) -> dict:
        """Pay the supplier of an order."""
        return pay_supplier.__wrapped__(order_id, amount_usd, idempotency_key="none")

    pay_plain.__name__ = "pay_supplier"

    def model(state: MessagesState) -> dict:  # a script instead of an LLM
        if state["messages"][-1].type == "tool":
            return {"messages": [AIMessage("The supplier is paid.")]}
        args = {"order_id": state["messages"][-1].content, "amount_usd": 10_000}
        call = {"name": "pay_supplier", "args": args, "id": uuid.uuid4().hex}
        return {"messages": [AIMessage("", tool_calls=[call])]}

    graph = StateGraph(MessagesState)
    graph.add_node("model", model)
    graph.add_node("tools", ToolNode(protect(bb, [pay_supplier]) if protected else [pay_plain]))
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", tools_condition)
    graph.add_edge("tools", "model")
    return graph.compile(checkpointer=checkpointer)


def worker(bank: Path, protected: bool, order: str) -> None:
    config = {"configurable": {"thread_id": order}}
    with PostgresSaver.from_conn_string(DSN) as checkpointer:
        checkpointer.setup()
        graph = build(bank, protected, checkpointer)
        started = graph.get_state(config).next
        state = None if started else {"messages": [("user", order)]}  # None resumes the thread
        print("  " + graph.invoke(state, config, durability="sync")["messages"][-1].content)


def main() -> None:
    for protected in (False, True):
        print("LangGraph with BLACKBOX" if protected else "LangGraph alone", flush=True)
        with tempfile.TemporaryDirectory() as folder:
            bank = Path(folder, "bank.jsonl")
            bank.touch()
            args = [sys.executable, __file__, bank, str(int(protected)), f"PO-{uuid.uuid4().hex[:8]}"]
            killed = subprocess.run(args).returncode
            assert killed == -signal.SIGKILL, killed
            print("  Killed after paying. A new process resumes the thread.", flush=True)
            subprocess.run(args, check=True)
            print(f"  Payments made: {len(payments(bank))}", flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        worker(Path(sys.argv[1]), sys.argv[2] == "1", sys.argv[3])
    else:
        main()
