import asyncio
import threading

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.types import Command

from blackbox import Blackbox
from blackbox.langgraph import protect

CONFIG = {"configurable": {"thread_id": "t"}}
ORDER = {"messages": [("user", "restock")]}
ASK_FIRST = """
rules:
  - {name: ask, tool: pay, field: args.usd, op: gt, value: 0, effect: require_approval}
"""


class Died(BaseException):
    """As if the process had been killed: nothing between the tool and the test handles it."""


class Model(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def asks(*calls):
    return AIMessage("", tool_calls=[{"name": "pay", "args": a, "id": id} for id, a in calls])


def by_hand(tools, saver, answers):
    answers = iter(answers)
    graph = StateGraph(MessagesState)
    graph.add_node("model", lambda state: {"messages": [next(answers)]})
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", tools_condition)
    graph.add_edge("tools", "model")
    return graph.compile(checkpointer=saver)


def by_langchain(tools, saver, answers):
    return create_agent(Model(messages=iter(answers)), tools, checkpointer=saver)


@pytest.fixture(params=[by_hand, by_langchain])
def build(request):
    return request.param


@pytest.fixture
def bank(dsn, schema):
    return Bank(dsn, schema)


class Bank:
    def __init__(self, dsn, schema):
        self.dsn, self.schema = dsn, schema
        self.paid = []
        self.dies = False

    def tools(self, policy=None, **capabilities):
        """New objects each time, as in a new process. The dead one's lease lasts one second."""
        bb = Blackbox(self.dsn, policy, lease_ttl=1, schema=self.schema)

        @bb.tool(effect="write", key=lambda a: a["po"], **capabilities)
        def pay(po: str, usd: int = 5, *, idempotency_key: str) -> dict:
            """Pay an order."""
            self.paid.append({"po": po, "usd": usd, "key": idempotency_key})
            if self.dies:
                self.dies = False
                raise Died
            return self.paid[-1]

        return protect(bb, [pay])

    def find(self, key):
        return next((p for p in self.paid if p["key"] == key), None)


def questions(state):
    return [i.value for i in state["__interrupt__"]]


def answer(question, approved, **more):
    return Command(resume={"approval_id": question["approval_id"], "approved": approved, "by": "ana"} | more)


def test_a_resumed_graph_finds_the_payment(bank, build):
    saver, bank.dies = InMemorySaver(), True
    known = {"lookup": bank.find, "settles_within": 0}
    with pytest.raises(Died):
        build(bank.tools(**known), saver, [asks(("c1", {"po": "A"}))]).invoke(ORDER, CONFIG, durability="sync")
    state = build(bank.tools(**known), saver, [AIMessage("done")]).invoke(None, CONFIG)
    assert state["messages"][-1].content == "done"
    assert '"po": "A"' in state["messages"][-2].content
    assert len(bank.paid) == 1


def test_an_opaque_provider_interrupts_until_the_answer_is_valid(bank, build):
    saver, bank.dies = InMemorySaver(), True
    with pytest.raises(Died):
        build(bank.tools(), saver, [asks(("c1", {"po": "A"}))]).invoke(ORDER, CONFIG, durability="sync")
    graph = build(bank.tools(), saver, [AIMessage("done")])
    [question] = questions(graph.invoke(None, CONFIG))
    assert question["kind"] == "unknown" and question["args"] == {"po": "A", "usd": 5}
    for wrong in (
        Command(resume=True),
        answer(question | {"approval_id": "another"}, False),
        answer(question, "no"),
        answer(question, True),  # it happened, but with what result?
        answer(question, False, by=" "),
    ):
        assert questions(graph.invoke(wrong, CONFIG)) == [question]
    state = graph.invoke(answer(question, True, result=bank.paid[0]), CONFIG)
    assert state["messages"][-1].content == "done" and len(bank.paid) == 1


def test_an_answer_never_serves_for_the_next_question(bank, build, tmp_path):
    policy = tmp_path / "policy.yaml"
    policy.write_text(ASK_FIRST)
    graph = build(bank.tools(policy), InMemorySaver(), [asks(("c1", {"po": "A"})), AIMessage("done")])
    [first] = questions(graph.invoke(ORDER, CONFIG))
    assert first["kind"] == "policy" and not bank.paid
    bank.dies = True
    with pytest.raises(Died):
        graph.invoke(answer(first, True), CONFIG, durability="sync")
    [second] = questions(graph.invoke(None, CONFIG))
    assert second["kind"] == "unknown" and second["approval_id"] != first["approval_id"]
    graph.invoke(answer(second, True, result={}), CONFIG)
    assert len(bank.paid) == 1


def test_a_refused_call_reaches_the_model_as_an_error(bank, build, tmp_path):
    policy = tmp_path / "policy.yaml"
    policy.write_text(ASK_FIRST)
    graph = build(bank.tools(policy), InMemorySaver(), [asks(("c1", {"po": "A"})), AIMessage("sorry")])
    [question] = questions(graph.invoke(ORDER, CONFIG))
    state = graph.invoke(answer(question, False), CONFIG)
    assert state["messages"][-2].status == "error" and state["messages"][-1].content == "sorry"
    assert not bank.paid


def test_a_new_tool_call_for_the_same_key_does_not_pay_again(bank, build):
    # As when the checkpoint after the model was lost, or the model just asks twice.
    calls = [asks(("c1", {"po": "A"})), asks(("c2", {"po": "A"})), AIMessage("done")]
    build(bank.tools(), InMemorySaver(), calls).invoke(ORDER, CONFIG)
    assert len(bank.paid) == 1


def test_a_reused_tool_call_id_is_another_call(bank, build):
    calls = [asks(("c1", {"po": "A"})), asks(("c1", {"po": "B"})), AIMessage("done")]
    build(bank.tools(), InMemorySaver(), calls).invoke(ORDER, CONFIG)
    assert [p["po"] for p in bank.paid] == ["A", "B"]


def test_parallel_calls_each_get_their_own_answer(bank, build, tmp_path):
    policy = tmp_path / "policy.yaml"
    policy.write_text(ASK_FIRST)
    calls = [asks(*((f"c{i}", {"po": f"P{i}"}) for i in range(4))), AIMessage("done")]
    graph = build(bank.tools(policy), InMemorySaver(), calls)
    state, asked = graph.invoke(ORDER, CONFIG), 0
    while "__interrupt__" in state:
        # Everything but P2 may run.
        resume = {}
        for item in state["__interrupt__"]:
            asked += 1
            resume[item.id] = answer(item.value, item.value["args"]["po"] != "P2").resume
        assert asked < 10
        state = graph.invoke(Command(resume=resume), CONFIG)
    assert asked == 4
    assert sorted(p["po"] for p in bank.paid) == ["P0", "P1", "P3"]
    status = {m.tool_call_id: m.status for m in state["messages"] if m.type == "tool"}
    assert status == {"c0": "success", "c1": "success", "c2": "error", "c3": "success"}


def test_parallel_calls_do_not_share_a_connection(bank, build):
    calls = [asks(*((f"c{i}", {"po": f"P{i}"}) for i in range(8))), AIMessage("done")]
    state = build(bank.tools(), InMemorySaver(), calls).invoke(ORDER, CONFIG)
    assert sorted(p["po"] for p in bank.paid) == [f"P{i}" for i in range(8)]
    assert {m.status for m in state["messages"] if m.type == "tool"} == {"success"}
    assert not [t for t in threading.enumerate() if t.name.startswith("blackbox-heartbeat")]


def test_async_graph(bank, build, tmp_path):
    policy = tmp_path / "policy.yaml"
    policy.write_text(ASK_FIRST)
    graph = build(bank.tools(policy), InMemorySaver(), [asks(("c1", {"po": "A"})), AIMessage("done")])
    [question] = questions(asyncio.run(graph.ainvoke(ORDER, CONFIG)))
    state = asyncio.run(graph.ainvoke(answer(question, True), CONFIG))
    assert state["messages"][-1].content == "done" and len(bank.paid) == 1


def test_only_declared_tools_with_a_key(dsn, schema):
    bb = Blackbox(dsn, schema=schema)
    with pytest.warns(UserWarning), pytest.raises(ValueError, match="without a key"):

        @bb.tool(effect="write")
        def pay():
            """Pay."""

        protect(bb, [pay])
    with pytest.raises(TypeError, match="not declared"):
        protect(bb, [print])


def test_the_model_does_not_see_what_is_injected(bank):
    [tool] = bank.tools()
    assert tool.name == "pay" and tool.description == "Pay an order."
    assert set(tool.tool_call_schema.model_json_schema()["properties"]) == {"po", "usd"}
