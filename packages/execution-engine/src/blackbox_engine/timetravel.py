"""Rebuilds the state of a run at any point of its journal. It only reads events."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from .types import Event, OpStatus, RunStatus


@dataclass
class CallState:
    """One call of the agent, at its position.

    `status` is an OpStatus, or one of these, which have no row in the operations table:
        PENDING           known to the journal but not sent, or a read or model call in progress
        WAITING_APPROVAL  the policy asks a human before sending
        CONFLICT          its key was already used with other arguments
        DENIED            by the policy, or by the human it asked

    `source` tells where the result comes from: this call, a lookup, the operation of another
    call with the same key, or a human. `error` is the last one, kept after a recovery.

    `attempts` counts sends of a write, or answers asked to a model. It is None for a read or a
    step, whose retries are not journaled. The sends of another run whose operation this one took
    are included once an event tells them: a resend after a human cleared that operation counts
    as 1 until it has an outcome. A read or step without a policy leaves one single
    event, so it starts and ends at the same time.

    Tokens add up every answer of the call, and are None if no provider reported them.
    """

    position: int
    tool: str
    effect: Literal["read", "write"] | None
    key: str | None
    args: dict | None
    status: str
    started_at: datetime
    ended_at: datetime | None = None
    attempts: int | None = None
    error: str | None = None
    result: Any = None
    source: Literal["call", "lookup", "operation", "human"] | None = None
    policy: dict | None = None  # decision, rule, reason and policy_hash
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: Decimal = Decimal(0)


@dataclass
class WaitingFor:
    """What a paused run waits for: a human ("policy" or "unknown") or another run ("operation").

    The call fields are None if the journal does not tell which call waits.
    """

    kind: Literal["policy", "unknown", "operation"]
    position: int | None = None
    tool: str | None = None
    key: str | None = None
    reason: str | None = None
    approval_id: str | None = None


@dataclass
class RunState:
    seq: int = 0  # of the last event applied
    status: RunStatus = RunStatus.PENDING
    epoch: int = 0
    calls: list[CallState] = field(default_factory=list)  # by position
    model_cost_usd: Decimal = Decimal(0)
    spend_usd: Decimal = Decimal(0)
    waiting_for: WaitingFor | None = None
    result: Any = None
    error: str | None = None


def reconstruct(events: list[Event], upto: int | None = None) -> RunState:
    """The state after the event with seq `upto`, or after the last one.

    Pure: `events` is the journal of one run from its beginning, in order, and is not changed.
    The state shares its args and results with it.
    """
    state = RunState()
    calls: dict[int, CallState] = {}
    spend: dict[tuple[str, str], Decimal] = {}
    for event in events:
        if upto is not None and event.seq > upto:
            break
        state.seq = event.seq
        data = event.data
        if event.position is not None:
            call = calls.get(event.position)
            if call is None:
                call = calls[event.position] = CallState(
                    position=event.position,
                    tool=data["tool"],
                    effect=data.get("effect"),
                    key=data["business_key"],
                    args=data.get("args"),
                    status="PENDING",
                    started_at=event.at,
                    attempts=0 if data.get("effect") == "write" else None,
                )
            _apply(call, event)
        # As the executor counts them: the last amount of each key wins.
        if data.get("spend_usd") is not None:
            spend[data["tool"], data["business_key"]] = Decimal(data["spend_usd"])
        if data.get("cost_usd") is not None:
            state.model_cost_usd += Decimal(str(data["cost_usd"]))

        match event.type:
            case "run_claimed":
                state.status, state.epoch = RunStatus.RUNNING, data["epoch"]
                state.waiting_for = None
            case "approval_requested":
                state.status = RunStatus(data["status"])
                state.waiting_for = WaitingFor(
                    data["kind"],
                    call.position,
                    call.tool,
                    call.key,
                    data["reason"],
                    data["approval_id"],
                )
            case "approval_decided":
                state.status, state.waiting_for = RunStatus.PENDING, None
            case "run_finished":
                state.status = RunStatus(data["status"])
                state.result, state.error = data["result"], data["error"]
                if state.status == RunStatus.WAITING_OPERATION:
                    state.waiting_for = WaitingFor("operation")
                    last = calls[max(calls)] if calls else None
                    if last is not None and last.ended_at is None:
                        state.waiting_for = WaitingFor(
                            "operation", last.position, last.tool, last.key
                        )
    state.calls = [calls[position] for position in sorted(calls)]
    state.spend_usd = sum(spend.values(), Decimal(0))
    return state


def _apply(call: CallState, event: Event) -> None:
    data = event.data
    match event.type:
        case "policy_decided":
            call.policy = {k: data[k] for k in ("decision", "rule", "reason", "policy_hash")}
        case "call_started":
            call.status = OpStatus.STARTED
            call.attempts = (call.attempts or 0) + 1
            call.error = data["previous_error"] or call.error
        case "call_unknown":
            call.status, call.error = OpStatus.UNKNOWN, data["error"]
        case "call_conflict":
            call.status = "CONFLICT"
            call.error = f"key already used with other arguments by run {data['other_run']}"
        case "approval_requested":
            unknown = data["kind"] == "unknown"
            call.status = OpStatus.NEEDS_HUMAN if unknown else "WAITING_APPROVAL"
        case "approval_decided":
            if data["business_key"] is None:  # it resolves no operation: the run goes on with it
                call.status = "PENDING"
            elif data["approved"]:
                call.status, call.ended_at = OpStatus.COMMITTED, event.at
                call.result, call.source = data["result"], "human"
            else:
                call.status = OpStatus.CLEARED
        case "call_committed":
            call.status, call.result = OpStatus.COMMITTED, data["result"]
            call.ended_at = call.ended_at or event.at
            # After a human confirmed it, the executor finds it in the operation.
            call.source = call.source or data["source"]
        case "call_failed":
            call.status, call.error, call.ended_at = OpStatus.FAILED, data["error"], event.at
        case "call_denied":
            call.status, call.error, call.ended_at = "DENIED", data["reason"], event.at
        case "model_fallback" | "model_committed":
            _apply_answer(call, event)
    # Of this generation, which other runs may have shared, so better than our own count.
    if data.get("attempts") is not None:
        call.attempts = data["attempts"]


def _apply_answer(call: CallState, event: Event) -> None:
    data = event.data
    if call.attempts is None:
        # Without a policy this is the first event, written once the answer had arrived.
        asked_at = event.at - timedelta(milliseconds=data["latency_ms"])
        call.started_at = min(call.started_at, asked_at)
    call.attempts = (call.attempts or 0) + 1
    call.provider, call.model = data["provider"], data["model"]
    if data["input_tokens"] is not None:
        call.input_tokens = (call.input_tokens or 0) + data["input_tokens"]
        call.output_tokens = (call.output_tokens or 0) + data["output_tokens"]
    call.cost_usd += Decimal(str(data["cost_usd"]))
    if event.type == "model_fallback":
        call.error = data["reason"]
    else:
        call.status, call.result, call.source = OpStatus.COMMITTED, data["response"], "call"
        call.ended_at = event.at
