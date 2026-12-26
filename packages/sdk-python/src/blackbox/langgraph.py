"""LangGraph tools whose external actions survive a crash. Needs `blackbox-recovery[langgraph]`."""

import copy
import inspect
import threading
import time
import typing
from collections.abc import Callable, Iterable
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool, ToolException
from langgraph.prebuilt import ToolRuntime
from langgraph.types import interrupt

from blackbox_engine.executor import ResultNotSerializable, ToolFailed
from blackbox_engine.store import Store
from blackbox_engine.types import ApprovalConflict, RunStatus

from .client import POLL, Blackbox, InvalidResult

QUESTIONS = {"policy": "May this call run?", "unknown": "Did this call happen?"}
PAUSED = (RunStatus.WAITING_APPROVAL, RunStatus.NEEDS_HUMAN)

_asking = threading.Lock()


def protect(bb: Blackbox, tools: Iterable[Callable]) -> list[BaseTool]:
    """Turn functions declared with `@bb.tool` into tools for a ToolNode or `create_agent`.

    Each tool call is a run of its own, named after the thread, the task and the call. A graph
    resumed from its checkpoint makes the same call again, and gets its saved outcome or its
    recovery instead of a second effect. So the graph itself need not be deterministic, and its
    tool calls may run in parallel.

    A graph can also lose its last checkpoint and ask the model again. Then only the `key` tells
    that the action is the same, so a write without a key is refused.

    When BLACKBOX needs a person, the graph stops with `interrupt()`. Its value has the
    `approval_id`, `kind`, `question`, `tool`, `args` and `reason`. Resume it with

        Command(resume={"approval_id": ..., "approved": True, "by": "ana", "result": {...}})

    `result` is needed only to confirm that an "unknown" call did happen. Any other answer asks
    again. An answer given in the dashboard counts too: then resume the graph with any value.

    A call that failed for certain or was denied reaches the model as a tool error. A policy
    limit over a whole run, such as `run.spend_usd`, sees one call at a time here.
    """
    return [_protect(bb, tool) for tool in tools]


def _protect(bb: Blackbox, tool: Callable) -> BaseTool:
    spec = getattr(tool, "blackbox_spec", None)
    if spec is None:
        raise TypeError(f"{tool!r} is not declared with @bb.tool")
    if spec.effect == "write" and spec.key is None:
        raise ValueError(f"{spec.name} writes without a key, so a repeated call cannot be recognized")

    def once(args: dict) -> dict:
        try:
            return {"result": tool(**args)}
        except (ToolFailed, InvalidResult, ResultNotSerializable) as error:
            return {"error": str(error)}

    once.__name__ = f"langgraph:{spec.name}"
    bb.agent(once)

    def call(runtime: ToolRuntime, **args: Any) -> Any:
        if not runtime.tool_call_id:
            raise ValueError(f"{spec.name} needs the id of its tool call: run it in a ToolNode")
        place = runtime.config.get("configurable", {})
        run_id = f"langgraph:{place.get('thread_id', '')}:{place.get('checkpoint_ns', '')}:{runtime.tool_call_id}"
        # Tool calls run in several threads, and a Store belongs to one.
        own = copy.copy(bb)
        own._store = Store(bb._dsn, bb._schema)
        try:
            return _finish(own, once.__name__, args, run_id)
        finally:
            own._store.close()

    hints = typing.get_type_hints(tool, include_extras=True)
    parameters = [
        p.replace(annotation=hints.get(name, Any), kind=inspect.Parameter.KEYWORD_ONLY)
        for name, p in inspect.signature(tool).parameters.items()
        if name != "idempotency_key"
    ]
    runtime = inspect.Parameter("runtime", inspect.Parameter.KEYWORD_ONLY, annotation=ToolRuntime)
    call.__signature__ = inspect.Signature([*parameters, runtime])
    call.__annotations__ = {p.name: p.annotation for p in (*parameters, runtime)}
    return StructuredTool.from_function(
        call, name=spec.name, description=inspect.getdoc(tool), handle_tool_error=True
    )


def _finish(bb: Blackbox, agent: str, args: dict, run_id: str) -> Any:
    while True:
        run = bb.start(bb._agents[agent], args, run_id)
        if run.status == RunStatus.COMPLETED:
            if "error" in run.result:
                raise ToolException(run.result["error"])
            return run.result["result"]
        if run.status in PAUSED:
            _ask(bb._store, run_id)
        elif run.status in (RunStatus.FAILED, RunStatus.NONDETERMINISTIC):
            raise RuntimeError(f"run {run_id} is {run.status}: {bb._store.get_run(run_id).error}")
        else:
            time.sleep(POLL)  # a dead worker's lease has to expire, or another run has the key


def _ask(store: Store, run_id: str) -> None:
    asked = [e.data for e in store.events(run_id) if e.type == "approval_requested"][-1]
    question = {name: asked[name] for name in ("approval_id", "kind", "tool", "args", "reason")}
    question["question"] = QUESTIONS[asked["kind"]]
    # LangGraph replays the answers of a task in order, and the parallel calls of a ToolNode share
    # them. So each answer says which question it is for, and whoever gets it records it.
    with _asking:
        while store.get_run(run_id).status in PAUSED:
            _decide(store, interrupt(question))


def _decide(store: Store, answer: Any) -> None:
    """Record a valid answer. Ignore another, since raising would raise again on every resume."""
    if not isinstance(answer, dict):
        return
    approval_id, approved, by = (answer.get(name) for name in ("approval_id", "approved", "by"))
    if not isinstance(approval_id, str) or not isinstance(approved, bool):
        return
    if not isinstance(by, str) or not by.strip():
        return
    try:
        store.decide_approval(approval_id, approved, by, answer.get("note") or "", answer.get("result"))
    except (KeyError, ValueError, ApprovalConflict):
        pass  # unknown, without the result it needs, or already answered
