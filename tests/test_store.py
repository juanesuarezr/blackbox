import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from blackbox_engine.store import Store
from blackbox_engine.types import (
    ApprovalConflict,
    LeaseLost,
    OpChange,
    OpConflict,
    OpStatus,
    RunConflict,
    RunStatus,
    StoreUnavailable,
)


@pytest.fixture
def make_store(dsn, schema):
    stores = []

    def make():
        stores.append(Store(dsn, schema))
        return stores[-1]

    make().migrate()
    yield make
    for store in stores:
        store.close()


@pytest.fixture
def store(make_store):
    return make_store()


@pytest.fixture
def raw(dsn, schema):
    with psycopg.connect(dsn, options=f"-c search_path={schema}") as conn:
        yield conn
        conn.rollback()


def race(*calls):
    """Run the calls at the same time and return each result or exception."""
    barrier = threading.Barrier(len(calls))

    def run(call):
        barrier.wait()
        try:
            return call()
        except (Exception, LeaseLost, StoreUnavailable) as error:
            return error

    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(run, calls))


def leased(store, ttl=30, **run):
    run_id = store.create_run("agent", {}, **run)
    return store.claim("worker", ttl, run_id)


def op(status, result=None, args_hash="h", key="po:1"):
    return OpChange("pay", key, args_hash, OpStatus(status), result)


def start(store, lease, position=0, **kwargs):
    return store.append(lease, "call_started", {}, position, op("STARTED", **kwargs), True)


def insert_op(raw, lease):
    """Create the operation of a rival run and leave it uncommitted."""
    raw.execute(
        "INSERT INTO operations (tool, business_key, run_id, position, args_hash, status)"
        " VALUES ('pay', 'po:1', %s, 0, 'h', 'STARTED')",
        [lease.run_id],
    )


def wait_until_blocked(raw):
    """Return the pid of the backend that waits for a lock held by `raw`."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        row = raw.execute(
            "SELECT pid FROM pg_stat_activity WHERE pg_backend_pid() = ANY(pg_blocking_pids(pid))"
        ).fetchone()
        if row:
            return row[0]
        time.sleep(0.01)
    raise AssertionError("nothing blocked")


# Runs


def test_migrate_is_repeatable_and_safe_to_race(make_store):
    assert race(*[make_store().migrate for _ in range(4)]) == [None] * 4


def test_same_run_id_same_input_returns_same_run(store):
    first = store.create_run("agent", {"b": (1, 2), "a": 1}, "r1", {"lane": "x"})
    assert store.create_run("agent", {"a": 1, "b": [1, 2]}, "r1") == first == "r1"
    assert len(store.events("r1")) == 1
    assert store.get_run("r1").labels == {"lane": "x"}


@pytest.mark.parametrize("agent,input", [("agent", {"a": 2}), ("agent", {"a": True}), ("b", {"a": 1})])
def test_same_run_id_other_input_raises_RunConflict(store, agent, input):
    store.create_run("agent", {"a": 1}, "r1")
    with pytest.raises(RunConflict):
        store.create_run(agent, input, "r1")


def test_concurrent_create_with_same_id_makes_one_run(make_store):
    stores = [make_store() for _ in range(4)]
    assert race(*[lambda s=s: s.create_run("agent", {}, "r1") for s in stores]) == ["r1"] * 4
    assert len(stores[0].events("r1")) == 1


def test_missing_run_is_a_KeyError(store):
    with pytest.raises(KeyError):
        store.get_run("nope")


def test_list_runs_newest_first(store):
    ids = [store.create_run("agent", {}) for _ in range(3)]
    assert [r.run_id for r in store.list_runs()] == ids[::-1]
    assert len(store.list_runs(limit=2)) == 2


# Leases


def test_only_one_of_two_workers_claims(make_store):
    a, b = make_store(), make_store()
    for _ in range(20):
        run_id = a.create_run("agent", {})
        leases = race(lambda: a.claim("a", 30), lambda: b.claim("b", 30))
        [lease] = [lease for lease in leases if lease is not None]
        assert lease.run_id == run_id


def test_two_workers_claim_two_runs(make_store):
    a, b = make_store(), make_store()
    ids = {a.create_run("agent", {}), a.create_run("agent", {})}
    leases = [a.claim("a", 30), b.claim("b", 30)]
    assert {lease.run_id for lease in leases} == ids


def test_claim_can_be_limited_to_some_agents(store):
    store.create_run("a", {})
    wanted = store.create_run("b", {})
    assert store.claim("w", 30, agents=["c"]) is None
    assert store.claim("w", 30, agents=["b", "c"]).run_id == wanted
    assert store.claim("w", 30, agents=["b", "c"]) is None


def test_expired_lease_is_reclaimed_with_higher_epoch(store):
    old = leased(store, ttl=0.05)
    time.sleep(0.1)
    new = store.claim("b", 5)
    assert (new.run_id, new.epoch) == (old.run_id, old.epoch + 1)


def test_heartbeat_extends_the_lease(store):
    lease = leased(store, ttl=0.3)
    store.heartbeat(lease, 30)
    time.sleep(0.4)
    assert store.claim("b", 5) is None


def test_stale_epoch_cannot_write(store):
    old = leased(store, ttl=0.05)
    time.sleep(0.1)
    # The same owner name on purpose: only the epoch may tell them apart.
    new = store.claim("worker", 30)
    seen = store.events(old.run_id)
    for write in (
        lambda: store.append(old, "call_committed", {}),
        lambda: store.heartbeat(old, 5),
        lambda: store.finish(old, RunStatus.COMPLETED),
        lambda: store.request_approval(old, 0, "pay", {}, "why", "policy"),
    ):
        with pytest.raises(LeaseLost):
            write()
    assert store.events(old.run_id) == seen
    store.append(new, "note", {})


def test_require_live_needs_an_unexpired_lease(store):
    lease = leased(store, ttl=0.05)
    time.sleep(0.1)
    with pytest.raises(LeaseLost):
        start(store, lease)
    assert store.get_op("pay", "po:1") is None
    store.append(lease, "note", {})  # nobody took over, so recording an outcome is still valid


def test_takeover_and_late_append_never_both_win(make_store):
    a, b = make_store(), make_store()
    for _ in range(20):
        old = leased(a, ttl=0.001)
        time.sleep(0.005)
        late, new = race(lambda: a.append(old, "late", {}), lambda: b.claim("b", 30, old.run_id))
        types = [e.type for e in a.events(old.run_id)]
        if isinstance(late, LeaseLost):
            assert new and "late" not in types
        else:  # the append held the row: the claim skipped it or came after
            assert types[2] == "late"


def test_terminal_and_paused_runs_are_not_claimable(store):
    for status in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.NONDETERMINISTIC):
        lease = leased(store, ttl=0.01)
        store.finish(lease, status, {"ok": 1}, "boom\x00")
        run = store.get_run(lease.run_id)
        assert (run.status, run.result, run.error) == (status, {"ok": 1}, "boom\x00")
        with pytest.raises(LeaseLost):
            store.append(lease, "after_finish", {})
    for kind in ("policy", "unknown"):
        store.request_approval(leased(store, ttl=0.01), 0, "pay", {}, "why", kind)
    time.sleep(0.05)
    assert store.claim("b", 5) is None


def test_waiting_operation_is_claimable_after_wake(store):
    lease = leased(store)
    store.finish(lease, RunStatus.WAITING_OPERATION, wake_after=0.2)
    assert store.claim("b", 5) is None
    time.sleep(0.25)
    assert store.claim("b", 5).epoch == lease.epoch + 1


@pytest.mark.parametrize(
    "status,wake_after",
    [("WAITING_OPERATION", None), ("COMPLETED", 1), ("NEEDS_HUMAN", None),
     ("WAITING_APPROVAL", None), ("RUNNING", None), ("PENDING", None)],
)
def test_finish_rejects_states_that_would_strand_the_run(store, status, wake_after):
    with pytest.raises(ValueError):
        store.finish(leased(store), RunStatus(status), wake_after=wake_after)


# Journal


def test_sequence_has_no_gaps(make_store):
    store, other = make_store(), make_store()
    lease = leased(store)
    race(*[
        lambda s=s, n=n: [s.append(lease, "note", {"n": n}) for _ in range(10)]
        for n, s in enumerate([store, store, other, other])  # shared across threads on purpose
    ])
    with pytest.raises(ValueError):
        store.append(lease, "bad", {"x": float("nan")})
    store.append(lease, "note", {})
    events = store.events(lease.run_id)
    assert [e.seq for e in events] == list(range(1, 44))  # created, claimed, 40 notes, last note
    assert store.events(lease.run_id, after=41) == events[41:]


def test_event_and_op_change_are_atomic(store):
    lease = leased(store)
    start(store, lease)
    before = store.events(lease.run_id), store.get_op("pay", "po:1")
    with pytest.raises(TypeError):
        store.append(lease, "call_committed", {}, 0, op("COMMITTED", result=object()))
    with pytest.raises(OpConflict):
        store.append(lease, "call_committed", {}, 0, op("COMMITTED", args_hash="other"))
    with pytest.raises(ValueError):
        store.append(lease, "call_committed", {}, 0, op("COMMITTED", key="never-started"))
    assert (store.events(lease.run_id), store.get_op("pay", "po:1")) == before


def test_stored_json_keeps_key_order_and_number_types(store):
    lease = leased(store)
    data = {"b": 1e22, "a": "\x00\ud800", "c": 1.0}
    store.append(lease, "note", data)
    stored = store.events(lease.run_id)[-1].data
    assert repr(stored) == repr(data)


def test_commits_are_synchronous(store):
    with store._tx() as conn:
        assert conn.execute("SHOW synchronous_commit").fetchone()["synchronous_commit"] == "on"


# Operations


def test_op_lifecycle_counts_sends(store):
    lease = leased(store)
    start(store, lease)
    first = store.get_op("pay", "po:1")
    assert (first.status, first.generation, first.attempts) == ("STARTED", 1, 1)
    store.append(lease, "call_unknown", {}, 0, op("UNKNOWN"))
    start(store, lease)
    second = store.get_op("pay", "po:1")
    assert (second.generation, second.attempts) == (1, 2)
    assert second.first_sent_at == first.first_sent_at < second.last_sent_at <= store.now()
    store.append(lease, "call_committed", {}, 0, op("COMMITTED", {"id": 7}))
    assert store.get_op("pay", "po:1").result == {"id": 7}
    # A retry after an ambiguous StoreUnavailable finds its own earlier commit.
    with pytest.raises(OpConflict) as conflict:
        store.append(lease, "call_committed", {}, 0, op("COMMITTED", {"id": 7}))
    assert (conflict.value.op.run_id, conflict.value.op.status) == (lease.run_id, "COMMITTED")


def test_unknown_never_becomes_failed_directly(store):
    lease = leased(store)
    start(store, lease)
    store.append(lease, "call_unknown", {}, 0, op("UNKNOWN"))
    with pytest.raises(OpConflict):
        store.append(lease, "call_failed", {}, 0, op("FAILED"))


def test_two_runs_racing_for_one_key_have_one_winner(make_store):
    a, b = make_store(), make_store()
    for n in range(20):
        la, lb = leased(a), leased(b)
        results = race(lambda: start(a, la, key=f"k{n}"), lambda: start(b, lb, key=f"k{n}"))
        [loser] = [i for i, r in enumerate(results) if isinstance(r, OpConflict)]
        winner = (la, lb)[1 - loser]
        assert results[1 - loser] == 3
        assert results[loser].op.run_id == winner.run_id
        assert len(a.events((la, lb)[loser].run_id)) == 2  # the loser wrote nothing


@pytest.mark.parametrize("rival_commits", [True, False])
def test_insert_waits_for_an_uncommitted_rival(store, raw, rival_commits):
    mine, rival = leased(store), leased(store)
    insert_op(raw, rival)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(start, store, mine)
        try:
            wait_until_blocked(raw)
        finally:
            raw.commit() if rival_commits else raw.rollback()
        if rival_commits:
            with pytest.raises(OpConflict):
                future.result(5)
        else:
            future.result(5)
    assert store.get_op("pay", "po:1").run_id == (rival if rival_commits else mine).run_id


def test_lease_that_expires_during_the_wait_cannot_start(store, raw):
    lease, rival = leased(store, ttl=1), leased(store)
    insert_op(raw, rival)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(start, store, lease)
        try:
            wait_until_blocked(raw)
            time.sleep(1.1)
        finally:
            raw.rollback()
        with pytest.raises(LeaseLost):
            future.result(5)
    assert store.get_op("pay", "po:1") is None
    assert len(store.events(lease.run_id)) == 2


def test_sent_time_is_not_older_than_the_wait(store, raw):
    lease, rival = leased(store), leased(store)
    insert_op(raw, rival)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(start, store, lease)
        try:
            wait_until_blocked(raw)
            time.sleep(0.2)
            released = raw.execute("SELECT clock_timestamp()").fetchone()[0]
        finally:
            raw.rollback()
        future.result(5)
    sent = store.get_op("pay", "po:1")
    assert released <= sent.first_sent_at <= sent.last_sent_at


def test_failed_op_is_taken_over_with_higher_generation_by_one_run(make_store):
    a, b = make_store(), make_store()
    first = leased(a)
    start(a, first)
    a.append(first, "call_failed", {}, 0, op("FAILED"))
    la, lb = leased(a), leased(b)
    results = race(
        lambda: start(a, la, 3, args_hash="fixed"), lambda: start(b, lb, 3, args_hash="fixed")
    )
    [loser] = [i for i, r in enumerate(results) if isinstance(r, OpConflict)]
    taken = a.get_op("pay", "po:1")
    assert taken.run_id == (la, lb)[1 - loser].run_id
    assert (taken.position, taken.args_hash, taken.generation, taken.attempts) == (3, "fixed", 2, 1)


@pytest.mark.parametrize("status", ["STARTED", "UNKNOWN", "COMMITTED"])
def test_live_or_committed_op_of_another_run_is_protected(store, status):
    owner, other = leased(store), leased(store)
    start(store, owner)
    if status != "STARTED":
        store.append(owner, "outcome", {}, 0, op(status))
    for change in ("STARTED", "UNKNOWN", "COMMITTED", "FAILED"):
        with pytest.raises(OpConflict):
            store.append(other, "x", {}, 0, op(change))
    assert store.get_op("pay", "po:1").run_id == owner.run_id


def test_unresolved_op_of_a_dead_run_can_be_recovered(store):
    owner, other = leased(store), leased(store)
    start(store, owner)
    store.finish(owner, RunStatus.NONDETERMINISTIC)
    with pytest.raises(OpConflict):
        start(store, other, args_hash="different")
    # Whoever read "no operation" must learn about the doubt before it can send or reject.
    for blind in ("STARTED", "FAILED"):
        with pytest.raises(OpConflict):
            store.append(other, "x", {}, 4, op(blind))
    store.append(other, "call_unknown", {}, 4, op("UNKNOWN"))
    start(store, other, 4)
    recovered = store.get_op("pay", "po:1")
    assert (recovered.run_id, recovered.position) == (other.run_id, 4)
    assert (recovered.generation, recovered.attempts) == (1, 2)


def test_lookup_result_of_a_dead_run_can_be_adopted(store):
    owner, other = leased(store), leased(store)
    start(store, owner)
    store.finish(owner, RunStatus.NONDETERMINISTIC)
    store.append(other, "call_committed", {}, 4, op("COMMITTED", "found"))
    assert store.get_op("pay", "po:1").result == "found"


# Approvals


def escalate(store):
    lease = leased(store)
    start(store, lease)
    store.append(lease, "call_unknown", {}, 0, op("UNKNOWN"))
    return lease, store.request_approval(lease, 0, "pay", {"amount": 1}, "timeout", "unknown")


def test_policy_approval_pauses_then_resumes(store):
    lease = leased(store)
    approval = store.request_approval(lease, 2, "pay", {"amount": 1}, "big", "policy")
    assert store.get_run(lease.run_id).status is RunStatus.WAITING_APPROVAL
    assert store.get_decision(lease.run_id, 2, "policy") is None
    with pytest.raises(ValueError):
        store.decide_approval(approval, True, "ana", result={"x": 1})
    store.decide_approval(approval, False, "ana", "too much")
    decision = store.get_decision(lease.run_id, 2, "policy")
    assert (decision.approved, decision.decided_by, decision.note) == (False, "ana", "too much")
    assert store.get_decision(lease.run_id, 2, "unknown") is None
    assert store.claim("b", 5).run_id == lease.run_id
    types = [e.type for e in store.events(lease.run_id)]
    assert types == ["run_created", "run_claimed", "approval_requested", "approval_decided", "run_claimed"]


def test_human_says_it_happened(store):
    lease, approval = escalate(store)
    assert store.get_run(lease.run_id).status is RunStatus.NEEDS_HUMAN
    assert store.get_op("pay", "po:1").status is OpStatus.NEEDS_HUMAN
    with pytest.raises(ValueError):
        store.decide_approval(approval, True, "ana")  # the result is required
    store.decide_approval(approval, True, "ana", result={"id": 7})
    resolved = store.get_op("pay", "po:1")
    assert (resolved.status, resolved.result) == ("COMMITTED", {"id": 7})
    assert store.claim("b", 5).run_id == lease.run_id


def test_human_says_it_did_not_happen(store):
    lease, approval = escalate(store)
    store.decide_approval(approval, False, "ana")
    assert store.get_op("pay", "po:1").status is OpStatus.CLEARED
    start(store, store.claim("b", 5))
    resent = store.get_op("pay", "po:1")
    assert (resent.status, resent.generation, resent.attempts) == ("STARTED", 1, 2)


def test_waiting_runs_wake_on_the_decision_and_only_one_resends(make_store):
    a, b = make_store(), make_store()
    owner, approval = escalate(a)
    waiter = leased(a)
    with pytest.raises(OpConflict) as conflict:
        start(a, waiter)
    assert conflict.value.op.status is OpStatus.NEEDS_HUMAN
    a.finish(waiter, RunStatus.WAITING_OPERATION, wake_after=3600)
    assert a.claim("w", 5) is None
    a.decide_approval(approval, False, "ana")
    la, lb = a.claim("a", 30, owner.run_id), b.claim("b", 30, waiter.run_id)
    results = race(lambda: start(a, la), lambda: start(b, lb))
    assert sum(isinstance(r, OpConflict) for r in results) == 1
    assert a.get_op("pay", "po:1").attempts == 2


def test_unknown_approval_without_an_own_op_leaves_the_rival_op_alone(store):
    owner, other = leased(store), leased(store)
    start(store, owner)
    approval = store.request_approval(other, 0, "pay", {}, "same key, other args", "unknown")
    store.decide_approval(approval, True, "ana", result="r")
    assert store.get_op("pay", "po:1").status is OpStatus.STARTED
    assert store.get_decision(other.run_id, 0, "unknown").result == "r"


def test_approval_can_be_decided_once(make_store):
    a, b = make_store(), make_store()
    for _ in range(10):
        lease = leased(a)
        approval = a.request_approval(lease, 0, "pay", {}, "why", "policy")
        results = race(
            lambda: a.decide_approval(approval, True, "ana"),
            lambda: b.decide_approval(approval, False, "bob"),
        )
        [loser] = [i for i, r in enumerate(results) if isinstance(r, ApprovalConflict)]
        assert results[1 - loser] is None
        assert a.get_decision(lease.run_id, 0, "policy").approved is (loser == 1)
        assert [e.type for e in a.events(lease.run_id)].count("approval_decided") == 1


def test_approval_text_survives_any_string(store):
    text = "boom \x00 \ud800 ñ"
    lease = leased(store)
    start(store, lease)
    approval = store.request_approval(lease, 0, "pay", {"memo": text}, text, "unknown")
    assert store.get_op("pay", "po:1").status is OpStatus.NEEDS_HUMAN
    store.decide_approval(approval, False, text, text)
    decision = store.get_decision(lease.run_id, 0, "unknown")
    assert (decision.reason, decision.decided_by, decision.note) == (text, text, text)
    assert decision.args == {"memo": text}


def test_unknown_approval_id_is_a_KeyError(store):
    with pytest.raises(KeyError):
        store.decide_approval("nope", True, "ana")


def test_list_approvals_puts_pending_first(store):
    ids = [store.request_approval(leased(store), 0, "pay", {}, "why", "policy") for _ in range(3)]
    store.decide_approval(ids[2], True, "ana")
    assert [a.id for a in store.list_approvals()] == [ids[1], ids[0], ids[2]]


# Outages


def test_dropped_idle_connection_is_replaced(store, raw):
    lease = leased(store)
    raw.execute("SELECT pg_terminate_backend(%s, 5000)", [store._conn.info.backend_pid])
    store.append(lease, "note", {})


def test_unreachable_postgres_then_recovery(store, raw, dsn):
    lease = leased(store)
    raw.execute("SELECT pg_terminate_backend(%s, 5000)", [store._conn.info.backend_pid])
    store._dsn = "postgresql://blackbox:blackbox@127.0.0.1:1/blackbox"
    for _ in range(2):
        with pytest.raises(StoreUnavailable):
            store.append(lease, "note", {})
    store._dsn = dsn
    assert store.append(lease, "note", {}) == 3


def test_connection_lost_mid_transaction_writes_nothing(store, raw):
    lease = leased(store)
    raw.execute("SELECT 1 FROM runs WHERE run_id = %s FOR UPDATE", [lease.run_id])
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(start, store, lease)
        try:
            raw.execute("SELECT pg_terminate_backend(%s)", [wait_until_blocked(raw)])
            with pytest.raises(StoreUnavailable):
                future.result(5)
        finally:
            raw.rollback()
    assert store.get_op("pay", "po:1") is None
    assert start(store, lease) == 3


FROZEN_WORKER = """
import sys
from blackbox_engine.store import Store
from blackbox_engine.types import OpChange, OpStatus, StoreUnavailable

store = Store(*sys.argv[1:])
lease = store.claim("frozen", 0.5)
try:
    with store._tx() as conn:
        store._fence(conn, lease)
        store._change_op(conn, lease.run_id, 0, OpChange("pay", "po:1", "h", OpStatus.STARTED))
        print("locked", flush=True)
        sys.stdin.readline()
        store._journal(conn, lease.run_id, "call_started", {}, 0)
except StoreUnavailable:
    print("unavailable", flush=True)
"""


def test_process_frozen_in_a_transaction_releases_its_locks(store, dsn, schema):
    run_id = store.create_run("agent", {})
    worker = subprocess.Popen(
        [sys.executable, "-c", FROZEN_WORKER, dsn, schema],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        assert worker.stdout.readline() == "locked\n"
        os.kill(worker.pid, signal.SIGSTOP)
        deadline = time.monotonic() + 5
        while (lease := store.claim("b", 30, run_id)) is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert lease is not None and lease.epoch == 2
        start(store, lease)
        os.kill(worker.pid, signal.SIGCONT)
        assert worker.communicate("go\n", timeout=5)[0] == "unavailable\n"
    finally:
        worker.kill()
        worker.communicate()
    assert store.get_op("pay", "po:1").attempts == 1
    assert [e.type for e in store.events(run_id)] == [
        "run_created", "run_claimed", "run_claimed", "call_started"
    ]


@pytest.mark.parametrize(
    "breakage", ["SET default_transaction_read_only = on", "SET search_path TO nowhere"]
)
def test_any_server_failure_halts_and_the_next_call_reconnects(store, breakage):
    lease = leased(store)
    store._conn.execute(breakage)
    with pytest.raises(StoreUnavailable):
        store.append(lease, "note", {})
    assert store.append(lease, "note", {}) == 3
