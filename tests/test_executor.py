import json
import re
import socket
import threading
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from itertools import chain
from types import SimpleNamespace
from urllib.parse import quote, quote_plus

import httpx
import psycopg
import pytest

from blackbox_engine import executor as executor_module
from blackbox_engine.executor import (
    Executor,
    Nondeterministic,
    PolicyDenied,
    ResultNotSerializable,
    ToolFailed,
)
from blackbox_engine.recovery import ToolSpec
from blackbox_engine.store import Store
from blackbox_engine.types import (
    Halt,
    LeaseLost,
    OpStatus,
    RunPaused,
    RunStatus,
    StoreUnavailable,
)
from blackbox_policy import Policy

TIMEOUT = httpx.ReadTimeout("no answer")
REFUSED = httpx.ConnectError("refused", request=httpx.Request("POST", "http://provider/payments"))
IDEMPOTENT = {"idempotent": True}
POLICY = """
rules:
  - {name: ask, tool: pay, field: args.amount, op: gt, value: 100, effect: require_approval}
  - {name: max, tool: pay, field: args.amount, op: gt, value: 500, effect: deny}
  - {name: total, tool: pay, field: run.spend_usd, op: gt, value: 150, effect: deny}
  - {name: model, tool: model, field: run.model_cost_usd, op: gt, value: 1, effect: deny}
"""


def status_error(status, method="POST"):
    request = httpx.Request(method, "http://provider/payments")
    return httpx.HTTPStatusError(
        f"HTTP {status}", request=request, response=httpx.Response(status, request=request)
    )


class Provider:
    """Counts effects. Each call takes the next step of the script; the default succeeds."""

    def __init__(self, *script):
        self.script = list(script)
        self.sent = []  # idempotency key of each call
        self.effects = []  # args of each effect
        self.lookups = []

    def pay(self, args, key):
        self.sent.append(key)
        step = self.script.pop(0) if self.script else "ok"
        if isinstance(step, tuple):  # the effect happens, and then the error
            self.effects.append(args)
            step = step[1]
        elif step == "ok":
            self.effects.append(args)
            return {"payment": len(self.effects)}
        if callable(step):
            return step(args)
        if isinstance(step, BaseException):
            raise step
        return step

    def lookup(self, key):
        self.lookups.append(key)
        return {"found": key} if self.effects else None

    def tool(self, **options):
        options = {"key": lambda a: f"po:{a['po']}"} | options
        return ToolSpec("pay", self.pay, options.pop("effect", "write"), **options)


@pytest.fixture
def ex(dsn, schema, monkeypatch, tmp_path):
    """Runs executors as successive or competing workers would, each with its own claim."""
    monkeypatch.setattr(executor_module, "BACKOFF", (0.01,) * 4)
    monkeypatch.setattr(executor_module, "SAVE_BACKOFF", (0.05,) * 3)
    monkeypatch.setattr(executor_module, "WAIT_FOR_OTHER_RUN", 0.3)
    (tmp_path / "policy.yaml").write_text(POLICY)
    policy = Policy.from_yaml(tmp_path / "policy.yaml")
    store = Store(dsn, schema)
    store.migrate()

    def run(run_id=None, policy=None, ttl=30):
        """An executor for a new run, or for one that is claimable again."""
        run_id = store.create_run("agent", {}, run_id)
        lease = store.claim("worker", ttl, run_id)
        assert lease is not None
        return Executor(store, policy, lease)

    def crash(executor):
        """The worker is gone: its lease expires and another one claims the run."""
        store.heartbeat(executor._lease, 0)
        return run(executor._lease.run_id, executor._policy)

    def before_and_after_crash(executor):
        yield executor
        yield crash(executor)

    def decide(approved, result=None):
        store.decide_approval(store.list_approvals()[0].id, approved, "ana", "note", result)

    yield SimpleNamespace(
        store=store,
        run=run,
        crash=crash,
        before_and_after_crash=before_and_after_crash,
        decide=decide,
        policy=policy,
        op=lambda key="po:1": store.get_op("pay", key),
        types=lambda e: [event.type for event in store.events(e._lease.run_id)],
        status=lambda e: store.get_run(e._lease.run_id).status,
        dsn=dsn,
        schema=schema,
    )
    store.close()


PO = {"po": 1, "amount": 10}


# The protocol


def test_intent_is_committed_before_the_call(ex):
    seen = []

    def look(args):
        with psycopg.connect(ex.dsn, options=f"-c search_path={ex.schema}") as conn:
            seen.append(conn.execute("SELECT status, generation FROM operations").fetchone())
        return "paid"

    provider = Provider(look)
    assert ex.run().call(provider.tool(), PO, 0) == "paid"
    assert seen == [("STARTED", 1)]
    assert provider.sent == ["pay:po:1:g1"]
    assert ex.op().status == OpStatus.COMMITTED


def test_no_call_when_store_is_down(ex, monkeypatch):
    provider, executor = Provider(), ex.run()
    monkeypatch.setattr(ex.store, "_dsn", "postgresql://127.0.0.1:1/none")
    ex.store.close()
    with pytest.raises(StoreUnavailable):
        executor.call(provider.tool(), PO, 0)
    assert provider.sent == []


def test_no_call_when_the_intent_is_not_confirmed(ex, monkeypatch):
    provider, executor, append = Provider(), ex.run(), ex.store.append

    def landed_but_unconfirmed(*args):
        append(*args)
        raise StoreUnavailable("connection lost")

    monkeypatch.setattr(ex.store, "append", landed_but_unconfirmed)
    with pytest.raises(StoreUnavailable):
        executor.call(provider.tool(), PO, 0)
    assert provider.sent == []
    assert ex.op().status == OpStatus.STARTED


def test_no_call_when_lease_expired(ex):
    provider, executor = Provider(), ex.run(ttl=0)
    with pytest.raises(LeaseLost):
        executor.call(provider.tool(), PO, 0)
    assert provider.sent == []


@pytest.mark.parametrize("landed", [True, False])
def test_result_survives_a_short_outage(ex, monkeypatch, landed):
    provider, executor, append = Provider(), ex.run(), ex.store.append
    outages = [1, 1]

    def flaky(lease, type, *args):
        if type == "call_committed" and outages:
            outages.pop()
            if landed and not outages:
                append(lease, type, *args)
            raise StoreUnavailable("restarting")
        return append(lease, type, *args)

    monkeypatch.setattr(ex.store, "append", flaky)
    assert executor.call(provider.tool(), PO, 0) == {"payment": 1}
    assert len(provider.effects) == 1
    assert ex.op().status == OpStatus.COMMITTED
    assert ex.types(executor).count("call_committed") == 1


def test_failure_saved_in_doubt_is_raised_although_another_run_goes_on(ex, monkeypatch):
    provider, executor, append = Provider(status_error(422)), ex.run(), ex.store.append

    def landed_but_unconfirmed(lease, type, *args):
        append(lease, type, *args)
        if type == "call_failed":
            monkeypatch.setattr(ex.store, "append", append)
            assert ex.run().call(provider.tool(), PO, 0) == {"payment": 1}
            raise StoreUnavailable("connection lost")

    monkeypatch.setattr(ex.store, "append", landed_but_unconfirmed)
    messages = []
    for worker in ex.before_and_after_crash(executor):
        with pytest.raises(ToolFailed, match="422") as failure:
            worker.call(provider.tool(), PO, 0)
        messages.append(str(failure.value))
    assert messages[0] == messages[1]
    assert provider.sent == ["pay:po:1:g1", "pay:po:1:g2"]
    assert ex.op().status == OpStatus.COMMITTED


def test_replay_returns_the_same_without_calling(ex):
    provider, executor = Provider(lambda args: {1: (2, 3)}), ex.run()
    first = executor.call(provider.tool(), PO, 0)
    assert first == {"1": [2, 3]}
    assert ex.crash(executor).call(provider.tool(), PO, 0) == first
    assert len(provider.sent) == 1


def test_default_key_is_the_position(ex):
    provider, executor = Provider(), ex.run("r")
    executor.call(provider.tool(key=None), PO, 0)
    executor.call(provider.tool(key=None), PO, 1)
    assert provider.sent == ["pay:r:0:g1", "pay:r:1:g1"]


@pytest.mark.parametrize("key", [None, "", 7])
def test_invalid_key_is_refused(ex, key):
    provider, executor = Provider(), ex.run()
    with pytest.raises(ValueError):
        executor.call(provider.tool(key=lambda a: key), PO, 0)
    assert provider.sent == []


def test_mutating_arguments_does_not_change_the_resend(ex):
    def spoil(args):
        args.clear()
        raise TIMEOUT

    provider, args = Provider(spoil), dict(PO)
    ex.run().call(provider.tool(**IDEMPOTENT), args, 0)
    assert provider.effects == [PO] and args == PO


# Unknown outcomes


def test_timeout_after_effect_adopts_lookup_result(ex):
    provider = Provider(("effect", TIMEOUT))
    result = ex.run().call(provider.tool(lookup=provider.lookup, settles_within=5), PO, 0)
    assert result == {"found": "pay:po:1:g1"}
    assert len(provider.effects) == 1
    assert ex.op().status == OpStatus.COMMITTED


def test_not_found_is_only_trusted_after_settling(ex):
    provider = Provider(TIMEOUT)
    started = time.monotonic()
    ex.run().call(provider.tool(lookup=provider.lookup, settles_within=0.4), PO, 0)
    assert time.monotonic() - started >= 0.4
    assert len(provider.lookups) == 2 and len(provider.effects) == 1


def test_effect_that_appears_while_settling_is_adopted(ex):
    provider = Provider(TIMEOUT)

    def lookup(key):
        found = provider.lookup(key)
        provider.effects.append("late")
        return found

    ex.run().call(provider.tool(lookup=lookup, settles_within=0.2), PO, 0)
    assert len(provider.sent) == 1


def test_failing_lookup_escalates(ex):
    def lookup(key):
        provider.lookups.append(key)
        raise status_error(503)

    provider, executor = Provider(TIMEOUT), ex.run()
    with pytest.raises(RunPaused):
        executor.call(provider.tool(lookup=lookup, settles_within=0), PO, 0)
    assert len(provider.lookups) == 5 and len(provider.sent) == 1
    assert ex.op().status == OpStatus.NEEDS_HUMAN


def test_failed_lookup_never_counts_as_not_found(ex):
    answers = [None, status_error(503), {"found": 1}]

    def lookup(key):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    provider = Provider(("effect", TIMEOUT))
    result = ex.run().call(provider.tool(lookup=lookup, settles_within=0.1), PO, 0)
    assert result == {"found": 1} and len(provider.sent) == 1


def test_idempotent_timeout_resends_with_the_same_key(ex):
    provider = Provider(TIMEOUT, status_error(503))
    ex.run().call(provider.tool(**IDEMPOTENT), PO, 0)
    assert provider.sent == ["pay:po:1:g1"] * 3


def test_unknown_outcomes_stop_after_max_attempts(ex):
    provider, executor = Provider(*[TIMEOUT] * 9), ex.run()
    with pytest.raises(RunPaused):
        executor.call(provider.tool(**IDEMPOTENT), PO, 0)
    assert len(provider.sent) == 5
    assert ex.op().status == OpStatus.NEEDS_HUMAN


def test_opaque_timeout_pauses_and_never_resends(ex):
    provider, executor = Provider(("effect", TIMEOUT)), ex.run()
    with pytest.raises(RunPaused):
        executor.call(provider.tool(), PO, 0)
    assert len(provider.effects) == 1
    assert ex.op().status == OpStatus.NEEDS_HUMAN
    assert ex.status(executor) == RunStatus.NEEDS_HUMAN


def test_error_with_nul_still_pauses(ex):
    provider, executor = Provider(("effect", ValueError("bad\0byte"))), ex.run()
    with pytest.raises(RunPaused):
        executor.call(provider.tool(), PO, 0)
    assert ex.op().status == OpStatus.NEEDS_HUMAN
    assert ex.status(executor) == RunStatus.NEEDS_HUMAN


@pytest.fixture
def refused_url():
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    return f"http://127.0.0.1:{port}/"  # nobody listens there any more


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_refused_redirect_after_a_charge_is_not_a_refused_payment(ex, refused_url, status):
    charges = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            charges.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            self.send_header("Location", refused_url)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    def pay(args, key):
        httpx.post(url, json=args, follow_redirects=True, trust_env=False).raise_for_status()

    executor = ex.run()
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/payments"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with pytest.raises(RunPaused):
            executor.call(ToolSpec("pay", pay, "write", key=lambda a: "po:1"), PO, 0)
        server.shutdown()
    assert len(charges) == 1
    assert ex.types(executor)[-2:] == ["call_unknown", "approval_requested"]
    assert ex.op().status == OpStatus.NEEDS_HUMAN


@pytest.mark.parametrize("status", [404, 429])
def test_failed_receipt_after_a_charge_is_not_a_failed_payment(ex, status):
    charges = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            charges.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.reply(201)

        def do_GET(self):
            self.reply(status)

        def reply(self, status):
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    def pay(args, key):
        httpx.post(url, json=args, trust_env=False).raise_for_status()
        return httpx.get(f"{url}/receipt", trust_env=False).raise_for_status().json()

    executor = ex.run()
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/payments"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with pytest.raises(RunPaused):
            executor.call(ToolSpec("pay", pay, "write", key=lambda a: "po:1"), PO, 0)
        server.shutdown()
    assert len(charges) == 1
    assert ex.types(executor)[-2:] == ["call_unknown", "approval_requested"]
    assert ex.op().status == OpStatus.NEEDS_HUMAN


def test_refused_connection_is_known_not_to_be_sent(ex, refused_url):
    def pay(args, key):
        attempts.append(key)
        httpx.post(refused_url, json=args, follow_redirects=True, trust_env=False)

    attempts = []
    with pytest.raises(ToolFailed, match="ConnectError"):
        ex.run().call(ToolSpec("pay", pay, "write", key=lambda a: "po:1"), PO, 0)
    assert len(attempts) == 5 and ex.op().status == OpStatus.FAILED


def test_lookup_before_a_resend_says_nothing_about_it(ex):
    provider = Provider(TIMEOUT, ("effect", TIMEOUT))
    started = time.monotonic()
    ex.run().call(provider.tool(lookup=provider.lookup, settles_within=1), PO, 0)
    assert len(provider.effects) == 1
    assert time.monotonic() - started < 1.8  # looked up at once, not after settling again


def test_human_says_happened_returns_supplied_result(ex):
    provider, executor = Provider(("effect", TIMEOUT)), ex.run("r")
    with pytest.raises(RunPaused):
        executor.call(provider.tool(), PO, 0)
    ex.decide(True, {"payment": "from the bank"})
    assert ex.run("r").call(provider.tool(), PO, 0) == {"payment": "from the bank"}
    assert len(provider.sent) == 1


def test_human_says_not_happened_resends_once(ex):
    provider, executor = Provider(TIMEOUT), ex.run("r")
    with pytest.raises(RunPaused):
        executor.call(provider.tool(), PO, 0)
    ex.decide(False)
    assert ex.run("r").call(provider.tool(), PO, 0) == {"payment": 1}
    assert len(provider.sent) == 2


# Known failures


@pytest.mark.parametrize("error", [REFUSED, status_error(429)])
def test_no_effect_is_retried_then_failed(ex, error):
    provider, executor = Provider(error, error), ex.run()
    assert executor.call(provider.tool(), PO, 0) == {"payment": 1}
    assert len(provider.sent) == 3
    provider.script = [error] * 9
    with pytest.raises(ToolFailed):
        executor.call(provider.tool(), {"po": 2}, 1)
    assert len(provider.sent) == 3 + 5
    assert ex.op("po:2").status == OpStatus.FAILED


@pytest.mark.parametrize("later", [REFUSED, status_error(422), status_error(429)])
def test_later_failure_does_not_disprove_an_unknown_attempt(ex, later):
    provider, executor = Provider(("effect", TIMEOUT), *[later] * 9), ex.run()
    with pytest.raises(RunPaused):
        executor.call(provider.tool(**IDEMPOTENT), PO, 0)
    assert ex.op().status == OpStatus.NEEDS_HUMAN and ex.op().generation == 1
    assert "call_failed" not in ex.types(executor)
    assert set(provider.sent) == {"pay:po:1:g1"}


def test_later_failure_does_not_disprove_an_attempt_before_a_crash(ex):
    provider, executor = Provider(("effect", KeyboardInterrupt()), *[REFUSED] * 9), ex.run()
    with pytest.raises(KeyboardInterrupt):
        executor.call(provider.tool(**IDEMPOTENT), PO, 0)
    with pytest.raises(RunPaused):
        ex.crash(executor).call(provider.tool(**IDEMPOTENT), PO, 0)
    assert ex.op().status == OpStatus.NEEDS_HUMAN


def test_settled_lookup_makes_a_later_rejection_definitive(ex):
    provider = Provider(TIMEOUT, status_error(422))
    with pytest.raises(ToolFailed):
        ex.run().call(provider.tool(lookup=provider.lookup, settles_within=0), PO, 0)
    assert ex.op().status == OpStatus.FAILED


def test_rejected_then_corrected_uses_new_generation(ex):
    provider, executor = Provider(status_error(422)), ex.run()
    with pytest.raises(ToolFailed, match="422"):
        executor.call(provider.tool(), {"po": 1, "amount": -1}, 0)
    assert executor.call(provider.tool(), PO, 1) == {"payment": 1}
    assert provider.sent == ["pay:po:1:g1", "pay:po:1:g2"]

    again = ex.crash(executor)
    with pytest.raises(ToolFailed, match="422"):
        again.call(provider.tool(), {"po": 1, "amount": -1}, 0)
    assert again.call(provider.tool(), PO, 1) == {"payment": 1}
    assert len(provider.sent) == 2


# Crashes and other runs


@pytest.mark.parametrize("interruption", [KeyboardInterrupt(), SystemExit(), Halt()])
def test_interrupted_call_stays_started_and_is_not_resent_blindly(ex, interruption):
    provider, executor = Provider(("effect", interruption)), ex.run()
    with pytest.raises(type(interruption)):
        executor.call(provider.tool(), PO, 0)
    assert ex.op().status == OpStatus.STARTED

    with pytest.raises(RunPaused):
        ex.crash(executor).call(provider.tool(), PO, 0)
    assert len(provider.sent) == 1
    assert ex.op().status == OpStatus.NEEDS_HUMAN


def test_own_started_operation_is_looked_up_after_a_crash(ex):
    provider, executor = Provider(("effect", SystemExit())), ex.run()
    tool = provider.tool(lookup=provider.lookup, settles_within=5)
    with pytest.raises(SystemExit):
        executor.call(tool, PO, 0)
    assert ex.crash(executor).call(tool, PO, 0) == {"found": "pay:po:1:g1"}
    assert len(provider.sent) == 1


@pytest.mark.parametrize("capability", ["opaque", "queryable", "idempotent"])
def test_operation_of_a_finished_run_is_reconciled(ex, capability):
    provider, first, second = Provider(("effect", SystemExit())), ex.run(), ex.run()
    with pytest.raises(SystemExit):
        first.call(provider.tool(), PO, 0)
    ex.store.finish(first._lease, RunStatus.FAILED, error="agent died")

    if capability == "opaque":
        with pytest.raises(RunPaused):
            second.call(provider.tool(), PO, 3)
        assert ex.status(second) == RunStatus.NEEDS_HUMAN
    elif capability == "queryable":
        second.call(provider.tool(lookup=provider.lookup, settles_within=5), PO, 3)
    else:
        second.call(provider.tool(**IDEMPOTENT), PO, 3)
        assert provider.sent == ["pay:po:1:g1"] * 2
        return
    assert len(provider.sent) == 1


def test_takeover_between_reading_and_sending_is_not_a_blind_send(ex, monkeypatch):
    provider, first, second = Provider(("effect", SystemExit())), ex.run(), ex.run()
    get_op = ex.store.get_op

    def rival_acts_after_the_first_read(*args):
        op = get_op(*args)
        monkeypatch.setattr(ex.store, "get_op", get_op)
        with pytest.raises(SystemExit):
            first.call(provider.tool(), PO, 0)
        ex.store.finish(first._lease, RunStatus.FAILED)
        return op

    monkeypatch.setattr(ex.store, "get_op", rival_acts_after_the_first_read)
    with pytest.raises(RunPaused):
        second.call(provider.tool(), PO, 0)
    assert len(provider.sent) == 1


def test_same_key_from_second_run_returns_first_result(ex):
    provider = Provider()
    first = ex.run().call(provider.tool(), PO, 0)
    assert ex.run().call(provider.tool(), PO, 0) == first
    assert len(provider.effects) == 1


def test_operation_of_an_active_run_is_waited_for(ex):
    provider, first, second = Provider(("effect", SystemExit())), ex.run(), ex.run("second")
    tool = provider.tool(lookup=provider.lookup, settles_within=5)
    with pytest.raises(SystemExit):
        first.call(tool, PO, 0)
    with pytest.raises(RunPaused):
        second.call(tool, PO, 0)
    assert ex.status(second) == RunStatus.WAITING_OPERATION
    assert ex.op().run_id == first._lease.run_id

    result = ex.crash(first).call(tool, PO, 0)
    time.sleep(1)
    assert ex.run("second").call(tool, PO, 0) == result
    assert len(provider.sent) == 1


def test_run_waits_while_a_human_decides_for_another(ex):
    provider, first, second = Provider(("effect", TIMEOUT)), ex.run("first"), ex.run("second")
    for executor in (first, second):
        with pytest.raises(RunPaused):
            executor.call(provider.tool(), PO, 0)
    assert ex.status(second) == RunStatus.WAITING_OPERATION
    ex.decide(True, "paid")
    assert ex.run("second").call(provider.tool(), PO, 0) == "paid"
    assert ex.run("first").call(provider.tool(), PO, 0) == "paid"
    assert len(provider.sent) == 1


@pytest.mark.parametrize("approved", [True, False])
def test_same_key_different_args_escalates(ex, approved):
    provider, second = Provider(), ex.run("second")
    ex.run().call(provider.tool(), PO, 0)
    before, other = ex.op(), {"po": 1, "amount": 99}
    with pytest.raises(RunPaused):
        second.call(provider.tool(), other, 0)
    assert ex.status(second) == RunStatus.NEEDS_HUMAN

    ex.decide(approved, "use this" if approved else None)
    second = ex.run("second")
    for executor in (second, second):
        if approved:
            assert executor.call(provider.tool(), other, 0) == "use this"
        else:
            with pytest.raises(ToolFailed):
                executor.call(provider.tool(), other, 0)
    assert ex.op() == before and len(provider.sent) == 1


@pytest.mark.parametrize("change", ["args", "tool", "key"])
def test_mismatch_with_the_journal_ends_the_run(ex, change):
    provider, executor = Provider(), ex.run()
    executor.call(provider.tool(), PO, 0)
    tool, args = provider.tool(), PO
    if change == "args":
        args = {"po": 1, "amount": 11}
    elif change == "tool":
        tool = ToolSpec("refund", provider.pay, "write", key=tool.key)
    else:
        tool = provider.tool(key=lambda a: "other")
    again = ex.crash(executor)
    with pytest.raises(Nondeterministic):
        again.call(tool, args, 0)
    assert ex.status(again) == RunStatus.NONDETERMINISTIC
    assert len(provider.sent) == 1


# Policy


def test_policy_deny_makes_no_call(ex):
    provider, executor = Provider(), ex.run(policy=ex.policy)
    for worker in ex.before_and_after_crash(executor):
        with pytest.raises(PolicyDenied, match="max"):
            worker.call(provider.tool(), {"po": 1, "amount": 501}, 0)
    assert provider.sent == [] and ex.op() is None
    assert ex.types(executor).count("policy_decided") == 1


@pytest.mark.parametrize("approved", [True, False])
def test_policy_approval_pauses_then_runs_after_approval(ex, approved):
    provider, executor = Provider(TIMEOUT), ex.run("r", ex.policy)
    tool, args = provider.tool(**IDEMPOTENT), {"po": 1, "amount": 200}
    with pytest.raises(RunPaused):
        executor.call(tool, args, 0)
    assert provider.sent == [] and ex.status(executor) == RunStatus.WAITING_APPROVAL
    ex.decide(approved)
    executor = ex.run("r", ex.policy)
    if approved:
        assert executor.call(tool, args, 0) == {"payment": 1}
        assert len(provider.sent) == 2
    else:
        with pytest.raises(PolicyDenied, match="ana"):
            executor.call(tool, args, 0)
        assert provider.sent == []
    assert ex.types(executor).count("policy_decided") == 1
    assert len(ex.store.list_approvals()) == 1


def test_denied_resend_of_an_unknown_operation_escalates(ex):
    provider, first, second = Provider(("effect", SystemExit())), ex.run(), ex.run("r", ex.policy)
    tool, args = provider.tool(**IDEMPOTENT), {"po": 1, "amount": 501}
    with pytest.raises(SystemExit):
        first.call(tool, args, 0)
    ex.store.finish(first._lease, RunStatus.FAILED)
    with pytest.raises(RunPaused):
        second.call(tool, args, 0)
    assert ex.op().status == OpStatus.NEEDS_HUMAN and len(provider.sent) == 1
    ex.decide(False)
    with pytest.raises(PolicyDenied):
        ex.run("r", ex.policy).call(tool, args, 0)
    assert len(provider.sent) == 1


def spending(provider, **options):
    return provider.tool(spend=lambda a: Decimal(a["amount"]), **options)


def test_run_spend_counts_each_key_once_and_survives_a_restart(ex):
    provider = Provider(TIMEOUT, status_error(422))
    executor = ex.run(policy=ex.policy)
    tool = spending(provider)
    with pytest.raises(ToolFailed):  # no effect: not spent
        executor.call(spending(Provider(status_error(422))), {"po": 9, "amount": 90}, 0)
    executor.call(spending(Provider(TIMEOUT), idempotent=True), {"po": 1, "amount": 80}, 1)
    executor.call(tool, {"po": 1, "amount": 80}, 2)  # the same payment again
    provider.script = []
    executor.call(tool, {"po": 2, "amount": 70}, 3)
    for worker in ex.before_and_after_crash(executor):
        with pytest.raises(PolicyDenied, match="total"):
            worker.call(tool, {"po": 3, "amount": 1}, 4)
    assert len(provider.sent) == 1


def test_interrupted_and_cleared_writes_count_as_spend(ex):
    provider, executor = Provider(TIMEOUT), ex.run("r", ex.policy)
    with pytest.raises(RunPaused):
        executor.call(spending(provider), {"po": 1, "amount": 100}, 0)
    ex.decide(False)
    with pytest.raises(PolicyDenied, match="total"):
        ex.run("r", ex.policy).call(spending(provider), {"po": 2, "amount": 60}, 1)


@pytest.mark.parametrize("amount", ["-1", "nan", "inf", "x", None])
def test_invalid_spend_is_denied(ex, amount):
    provider, executor = Provider(), ex.run(policy=ex.policy)
    with pytest.raises(PolicyDenied, match="total"):
        executor.call(provider.tool(spend=lambda a: amount), PO, 0)
    assert provider.sent == []


def test_model_cost_is_limited_through_the_building_blocks(ex):
    model, executor = ToolSpec("model", None, "read"), ex.run(policy=ex.policy)
    call = executor.open(model, {"messages": []}, 0)
    executor.authorize(call)
    executor.record(call, "model_committed", cost_usd="1.01", response={})
    executor = ex.crash(executor)
    assert "model_committed" in executor.open(model, {"messages": []}, 0).recorded
    with pytest.raises(PolicyDenied, match="model"):
        executor.authorize(executor.open(model, {"messages": []}, 1))


# Data


@pytest.mark.parametrize("value", [object(), {1, 2}, float("nan")])
def test_unserializable_args_fail_before_intent(ex, value):
    provider, executor = Provider(), ex.run()
    with pytest.raises((TypeError, ValueError)):
        executor.call(provider.tool(), {"po": 1, "x": value}, 0)
    assert provider.sent == [] and ex.op() is None
    assert ex.types(executor) == ["run_created", "run_claimed"]


class Unprintable:
    def __repr__(self):
        raise RuntimeError


def nested(depth):
    value = []
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize(
    "value,text",
    [
        ({1}, "{1}"),
        (float("nan"), "nan"),
        (Unprintable(), "<"),
        (nested(2000), "[[["),  # json can encode it, but Python code cannot walk it
        (nested(100_000), "<list>"),
    ],
    ids=["set", "nan", "unprintable", "deep", "very deep"],
)
def test_unserializable_result_is_committed_not_resent(ex, value, text):
    def effect(args):
        provider.effects.append(args)
        return value

    provider = Provider(effect)
    for worker in chain(ex.before_and_after_crash(ex.run()), [ex.run()]):
        with pytest.raises(ResultNotSerializable, match=re.escape(text)):
            worker.call(provider.tool(**IDEMPOTENT), PO, 0)
    assert len(provider.effects) == 1
    assert ex.op().status == OpStatus.COMMITTED
    assert text in str(ex.op().result)


def test_redacted_field_never_reaches_database(ex):
    secret, cvv = "tok/4242 4242'4242", "737"
    args = PO | {"card": {"token": secret, "cvv": cvv}, "note": f"use {secret}"}
    options = {"redact": frozenset({"card"})}
    leak = ValueError(f"bad card {secret} {cvv} at /pay?t=tok%2F4242%204242%274242 {secret!r}")

    def lookup(key):
        raise leak

    executor = ex.run("r", ex.policy)
    echo = Provider(lambda a: {"echo": [a["card"], f"charged {a['card']['token']}"]})
    result = executor.call(echo.tool(**options), args, 0)
    assert result == {"echo": [{"token": "[REDACTED]", "cvv": "[REDACTED]"}, "charged [REDACTED]"]}
    assert ex.crash(executor).call(echo.tool(**options), args, 0) == result
    assert echo.sent == ["pay:po:1:g1"]

    executor = ex.run("s", ex.policy)
    with pytest.raises(RunPaused):  # asks for approval
        executor.call(echo.tool(**options), args | {"po": 2, "amount": 101}, 0)
    executor = ex.run("t")
    with pytest.raises(RunPaused):  # escalates with both errors in the reason
        executor.call(Provider(leak).tool(lookup=lookup, **options), args | {"po": 3}, 0)
    with pytest.raises(ToolFailed):
        ex.run("u").call(Provider(*[leak] * 5).tool(effect="read", **options), args, 0)

    with psycopg.connect(ex.dsn, options=f"-c search_path={ex.schema}") as conn:
        for table in ("runs", "events", "operations", "approvals"):
            rows = conn.execute(f"SELECT to_json(t)::text FROM {table} t").fetchall()
            text = str([row[0].encode().decode("unicode_escape") for row in rows])
            assert rows and "4242 4242" not in text and "4242%20" not in text
            assert f'"{cvv}"' not in text and f" {cvv} " not in text


def test_encoded_redacted_field_never_reaches_database(ex):
    secret = 'clé "de" paiement/99887766'
    forms = [
        quote(secret, safe=""),
        quote_plus(secret),
        json.dumps(secret),
        json.dumps(secret, ensure_ascii=False),
        repr(secret),
    ]
    options = {"redact": frozenset({"token"})}
    args = PO | {"token": secret}
    for number, form in enumerate(forms):
        args["po"] = number
        echo = Provider(lambda a: f"body {form} end")
        assert ex.run().call(echo.tool(**options), args, 0).count("[REDACTED]") == 1
        args["po"] = f"error {number}"
        with pytest.raises(RunPaused):
            ex.run().call(Provider(ValueError(f"body {form} end")).tool(**options), args, 0)

    with psycopg.connect(ex.dsn, options=f"-c search_path={ex.schema}") as conn:
        for table in ("runs", "events", "operations", "approvals"):
            rows = conn.execute(f"SELECT to_json(t)::text FROM {table} t").fetchall()
            assert rows and "99887766" not in str(rows)  # the part no encoding changes


def test_redacted_arguments_still_distinguish_calls(ex):
    provider, tool_options = Provider(), {"redact": frozenset({"token"})}
    ex.run().call(provider.tool(**tool_options), PO | {"token": "a"}, 0)
    with pytest.raises(RunPaused):
        ex.run().call(provider.tool(**tool_options), PO | {"token": "b"}, 0)


def test_key_from_a_redacted_field_is_refused(ex):
    provider = Provider()
    tool = provider.tool(key=lambda a: a["token"], redact=frozenset({"token"}))
    with pytest.raises(ValueError, match="redacted"):
        ex.run().call(tool, {"token": "secret"}, 0)
    assert provider.sent == []


# Reads


def test_read_is_journaled_and_retried(ex):
    provider, executor = Provider(TIMEOUT, status_error(503), {"stock": 3}), ex.run()
    tool = provider.tool(effect="read")
    assert executor.call(tool, PO, 0) == {"stock": 3}
    assert ex.crash(executor).call(tool, PO, 0) == {"stock": 3}
    assert provider.sent == [None] * 3 and ex.op() is None


@pytest.mark.parametrize("error,calls", [(TIMEOUT, 5), (status_error(404, "GET"), 1)])
def test_failed_read_raises_the_same_on_replay(ex, error, calls):
    provider, executor = Provider(*[error] * 5), ex.run()
    tool = provider.tool(effect="read")
    messages = []
    for worker in ex.before_and_after_crash(executor):
        with pytest.raises(ToolFailed) as failure:
            worker.call(tool, PO, 0)
        messages.append(str(failure.value))
    assert messages[0] == messages[1] and len(provider.sent) == calls
