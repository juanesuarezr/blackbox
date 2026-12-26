"""Every journal here is written by the real executor, and compared with the tables it left."""

import copy
from dataclasses import replace
from decimal import Decimal

import pytest
from test_executor import (
    IDEMPOTENT,
    PO,
    TIMEOUT,
    Provider,
    ex,  # noqa: F401
    status_error,
)
from test_models import MESSAGES, server  # noqa: F401

from blackbox import ModelsExhausted, PolicyDenied, ToolFailed
from blackbox.models import complete
from blackbox_engine.executor import Executor, Nondeterministic
from blackbox_engine.timetravel import RunState, WaitingFor, reconstruct
from blackbox_engine.types import Lease, OpStatus, RunPaused, RunStatus, StoreUnavailable


def check(store, run_id):
    """Compare the state now with the tables, and every earlier one with itself. Returns all."""
    events, run = store.events(run_id), store.get_run(run_id)
    untouched = copy.deepcopy(events)
    states = [reconstruct(events, seq) for seq in range(len(events) + 1)]
    for seq, state in enumerate(states):
        assert state == reconstruct(events[:seq]) and state.seq == seq
        assert (state.waiting_for is not None) == state.status.startswith(("WAITING", "NEEDS"))
        for call in state.calls:
            assert call.ended_at is None or call.ended_at >= call.started_at
            assert (call.ended_at is not None) == (call.status in ("COMMITTED", "FAILED", "DENIED"))
            assert (call.source is not None) == (call.status == "COMMITTED")
    assert states[0] == RunState() and events == untouched

    now = states[-1]
    assert now == reconstruct(events) == reconstruct(events, 10**9)
    assert (now.status, now.epoch) == (run.status, run.lease_epoch)
    assert (now.result, now.error) == (run.result, run.error)
    counted = Executor(store, None, Lease(run_id, "", run.lease_epoch))
    assert now.model_cost_usd == counted._model_cost
    assert now.spend_usd == sum(counted._spend.values())
    for call in now.calls:
        op = store.get_op(call.tool, call.key) if call.effect == "write" else None
        if op is None or (op.run_id, op.position) != (run_id, call.position):
            continue
        # A human cleared it, and then the policy denied sending it again.
        assert call.status == op.status or (call.status, op.status) == ("DENIED", "CLEARED")
        assert call.attempts == op.attempts
        if op.status == OpStatus.COMMITTED:
            assert call.result == op.result
    return states


def statuses(states, position=0):
    """The successive statuses of a call, without repetitions."""
    seen = []
    for state in states:
        for call in state.calls:
            if call.position == position and seen[-1:] != [call.status]:
                seen.append(str(call.status))
    return seen


def test_plain_calls_and_result(ex):
    provider, executor = Provider({"stock": 3}), ex.run("r", ex.policy)
    executor.call(provider.tool(effect="read"), PO, 0)
    executor.call(provider.tool(spend=lambda a: a["amount"]), PO, 1)
    ex.store.finish(executor._lease, RunStatus.COMPLETED, {"ok": True})
    final = check(ex.store, "r")[-1]
    read, write = final.calls
    assert (read.effect, read.key, read.attempts, read.result) == ("read", None, None, {"stock": 3})
    assert (write.tool, write.key, write.attempts, write.source) == ("pay", "po:1", 1, "call")
    assert write.args == PO and write.policy["decision"] == "allow"
    assert final.spend_usd == 10 and final.result == {"ok": True}


def test_crash_then_lookup(ex):
    provider, executor = Provider(("effect", SystemExit())), ex.run("r")
    tool = provider.tool(lookup=provider.lookup, settles_within=5)
    with pytest.raises(SystemExit):
        executor.call(tool, PO, 0)
    assert check(ex.store, "r")[-1].calls[0].status == OpStatus.STARTED
    ex.crash(executor).call(tool, PO, 0)
    states = check(ex.store, "r")
    assert statuses(states) == ["STARTED", "UNKNOWN", "COMMITTED"]
    call = states[-1].calls[0]
    assert (states[-1].epoch, call.source, call.attempts) == (2, "lookup", 1)
    assert "interrupted" in call.error


def test_unknown_then_resent(ex):
    provider = Provider(TIMEOUT)
    ex.run("r").call(provider.tool(**IDEMPOTENT), PO, 0)
    states = check(ex.store, "r")
    assert statuses(states) == ["STARTED", "UNKNOWN", "STARTED", "COMMITTED"]
    assert states[-1].calls[0].attempts == 2


@pytest.mark.parametrize("happened", [True, False])
def test_human_resolves_an_unknown(ex, happened):
    provider = Provider(TIMEOUT)
    with pytest.raises(RunPaused):
        ex.run("r").call(provider.tool(), PO, 0)
    paused = check(ex.store, "r")[-1]
    approval = ex.store.list_approvals()[0]
    assert paused.waiting_for == WaitingFor("unknown", 0, "pay", "po:1", approval.reason, approval.id)
    ex.decide(happened, "receipt" if happened else None)
    check(ex.store, "r")
    ex.run("r").call(provider.tool(), PO, 0)
    states = check(ex.store, "r")
    middle = ["COMMITTED"] if happened else ["CLEARED", "STARTED", "COMMITTED"]
    assert statuses(states) == ["STARTED", "UNKNOWN", "NEEDS_HUMAN", *middle]
    assert states[-1].calls[0].source == ("human" if happened else "call")


@pytest.mark.parametrize("approved", [True, False])
def test_policy_approval(ex, approved):
    tool, args = Provider().tool(), PO | {"amount": 200}
    with pytest.raises(RunPaused):
        ex.run("r", ex.policy).call(tool, args, 0)
    waiting = check(ex.store, "r")[-1].waiting_for
    assert (waiting.kind, waiting.position, waiting.key) == ("policy", 0, "po:1")
    ex.decide(approved)
    executor = ex.run("r", ex.policy)
    if approved:
        executor.call(tool, args, 0)
    else:
        with pytest.raises(PolicyDenied):
            executor.call(tool, args, 0)
    end = ["STARTED", "COMMITTED"] if approved else ["DENIED"]
    assert statuses(check(ex.store, "r")) == ["PENDING", "WAITING_APPROVAL", "PENDING", *end]


def test_policy_denial(ex):
    with pytest.raises(PolicyDenied):
        ex.run("r", ex.policy).call(Provider().tool(), PO | {"amount": 501}, 0)
    call = check(ex.store, "r")[-1].calls[0]
    assert (call.status, call.attempts, call.policy["rule"]) == ("DENIED", 0, "max")


@pytest.mark.parametrize("approved", [True, False])
def test_conflict(ex, approved):
    tool, args = Provider().tool(), PO | {"amount": 99}
    ex.run("other").call(tool, PO, 0)
    with pytest.raises(RunPaused):
        ex.run("r").call(tool, args, 0)
    ex.decide(approved, "use this" if approved else None)
    executor = ex.run("r")
    if approved:
        executor.call(tool, args, 0)
    else:
        with pytest.raises(ToolFailed):
            executor.call(tool, args, 0)
    states = check(ex.store, "r")
    end = "COMMITTED" if approved else "FAILED"
    assert statuses(states) == ["CONFLICT", "NEEDS_HUMAN", "PENDING", end]
    assert states[-1].calls[0].source == ("human" if approved else None)
    check(ex.store, "other")


def test_waits_for_another_run_and_shares_its_result(ex):
    provider = Provider(TIMEOUT)
    for run_id in ("first", "second"):
        with pytest.raises(RunPaused):
            ex.run(run_id).call(provider.tool(), PO, 0)
    # The journal has nothing about the call that waits, as nothing was sent.
    assert check(ex.store, "second")[-1].waiting_for == WaitingFor("operation")
    ex.decide(True, "paid")
    ex.run("second").call(provider.tool(), PO, 0)
    call = check(ex.store, "second")[-1].calls[0]
    assert (call.source, call.result, call.attempts) == ("operation", "paid", 0)

    args = {"po": 2, "amount": 200}
    with pytest.raises(RunPaused):
        ex.run("waits", ex.policy).call(provider.tool(), args, 0)
    ex.decide(True)
    with pytest.raises(SystemExit):  # another run sends it while the human thinks
        ex.run("busy").call(Provider(SystemExit()).tool(), args, 0)
    with pytest.raises(RunPaused):
        ex.run("waits", ex.policy).call(provider.tool(), args, 0)
    assert check(ex.store, "waits")[-1].waiting_for == WaitingFor("operation", 0, "pay", "po:2")


def test_takeover_of_a_finished_run(ex):
    provider, first = Provider(SystemExit()), ex.run("first")
    with pytest.raises(SystemExit):
        first.call(provider.tool(**IDEMPOTENT), PO, 0)
    ex.store.finish(first._lease, RunStatus.FAILED, error="gone")
    ex.run("second").call(provider.tool(**IDEMPOTENT), PO, 0)
    states = check(ex.store, "second")
    assert statuses(states) == ["UNKNOWN", "STARTED", "COMMITTED"]
    assert states[-1].calls[0].attempts == 2
    assert check(ex.store, "first")[-1].calls[0].status == OpStatus.STARTED


def test_attempts_are_our_own_until_the_outcome_when_another_run_was_cleared(ex):
    provider = Provider(TIMEOUT)
    with pytest.raises(RunPaused):
        ex.run("first").call(provider.tool(), PO, 0)
    ex.decide(False)
    ex.run("second").call(provider.tool(), PO, 0)
    states = check(ex.store, "second")
    # The documented limit: call_started does not tell that another run had sent it before.
    assert [state.calls[0].attempts for state in states if state.calls] == [1, 2]


def test_cleared_then_denied(ex):
    provider, first = Provider(SystemExit()), ex.run()
    args = PO | {"amount": 501}
    with pytest.raises(SystemExit):
        first.call(provider.tool(**IDEMPOTENT), args, 0)
    ex.store.finish(first._lease, RunStatus.FAILED)
    with pytest.raises(RunPaused):
        ex.run("r", ex.policy).call(provider.tool(**IDEMPOTENT), args, 0)
    ex.decide(False)
    with pytest.raises(PolicyDenied):
        ex.run("r", ex.policy).call(provider.tool(**IDEMPOTENT), args, 0)
    assert statuses(check(ex.store, "r")) == ["UNKNOWN", "NEEDS_HUMAN", "CLEARED", "DENIED"]


def test_rejected_then_nondeterministic(ex):
    executor = ex.run("r")
    with pytest.raises(ToolFailed):
        executor.call(Provider(status_error(422)).tool(spend=lambda a: 10), PO, 0)
    failed = check(ex.store, "r")[-1]
    assert failed.calls[0].status == OpStatus.FAILED and "422" in failed.calls[0].error
    assert failed.spend_usd == 0
    with pytest.raises(Nondeterministic):
        ex.crash(executor).call(Provider().tool(), PO | {"amount": 11}, 0)
    final = check(ex.store, "r")[-1]
    assert final.status == RunStatus.NONDETERMINISTIC and "other arguments" in final.error


@pytest.mark.parametrize("with_policy", [True, False])
def test_model_fallback(ex, server, with_policy):
    executor = ex.run("r", ex.policy if with_policy else None)
    providers = [server.provider("a", "slow", "not json"), server.provider("b")]
    complete(executor, 0, [replace(providers[0], timeout=2), providers[1]], MESSAGES, lambda a: a)
    with pytest.raises(ModelsExhausted):
        complete(executor, 1, [server.provider("c", 503)], MESSAGES, lambda a: a)
    states = check(ex.store, "r")
    good, bad = states[-1].calls
    assert (good.provider, good.model, good.attempts) == ("b", "b-1", 3)
    assert (good.input_tokens, good.output_tokens) == (3000, 1500)
    assert good.cost_usd == states[-1].model_cost_usd == Decimal("0.018")
    assert good.result == {"tool": "pay"} and good.args == {"messages": MESSAGES}
    assert (good.ended_at - good.started_at).total_seconds() >= 0.6  # the slow answer counts
    assert (bad.status, bad.input_tokens, bad.cost_usd) == ("FAILED", None, 0)


def test_postgres_retry_journals_an_event_twice(ex, monkeypatch):
    append, failures = ex.store.append, iter([True])

    def commit_then_fail(lease, type, *args):
        append(lease, type, *args)
        if type == "call_committed" and next(failures, False):
            raise StoreUnavailable

    monkeypatch.setattr(ex.store, "append", commit_then_fail)
    ex.run("r").call(Provider().tool(effect="read"), PO, 0)
    assert [e.type for e in ex.store.events("r")].count("call_committed") == 2
    check(ex.store, "r")

