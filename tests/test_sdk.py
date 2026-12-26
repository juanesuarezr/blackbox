import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import psycopg
import pytest
from pydantic import BaseModel

from blackbox import (
    Blackbox,
    InvalidResult,
    ResultNotSerializable,
    RunConflict,
    RunStatus,
    ToolFailed,
)
from blackbox.client import _seconds
from blackbox_engine import executor as executor_module
from blackbox_engine.store import Store
from blackbox_engine.types import LeaseLost, StoreUnavailable

KEY = {"key": lambda a: f"po:{a['po']}"}


class Receipt(BaseModel):
    id: int
    paid_at: datetime


@pytest.fixture
def make(dsn, schema, monkeypatch):
    monkeypatch.setattr(executor_module, "BACKOFF", (0.01,) * 4)
    monkeypatch.setattr(executor_module, "SAVE_BACKOFF", (0.05,) * 3)
    made = []

    def make(**options):
        made.append(Blackbox(dsn, schema=schema, **{"lease_ttl": 30} | options))
        return made[-1]

    yield make
    for bb in made:
        bb._store.close()


@pytest.fixture
def bb(make):
    return make()


@pytest.fixture
def db(dsn, schema):
    store = Store(dsn, schema)
    store.migrate()

    def expire(run_id):
        with psycopg.connect(dsn, options=f"-c search_path={schema}") as conn:
            conn.execute("UPDATE runs SET lease_expires_at = now() WHERE run_id = %s", [run_id])

    yield SimpleNamespace(
        store=store,
        expire=expire,
        types=lambda run_id: [event.type for event in store.events(run_id)],
    )
    store.close()


def crash_then_resume(bb, db, agent, input={}):
    """The agent must raise KeyboardInterrupt the first time, as if its process had died."""
    with pytest.raises(KeyboardInterrupt):
        bb.start(agent, input, "r")
    assert db.store.get_run("r").status == RunStatus.RUNNING
    assert bb.resume("r") is None  # the dead worker's lease is still valid
    db.expire("r")
    return bb.resume("r")


def dies_once():
    alive = iter([False])

    def die():
        if not next(alive, True):
            raise KeyboardInterrupt

    return die


# Replay


def test_replay_does_not_repeat_completed_calls(bb, db):
    effects, die = [], dies_once()

    @bb.tool(effect="read")
    def quote(sku):
        effects.append("quote")
        return 100

    @bb.tool(effect="write", **KEY)
    def pay(po, amount):
        effects.append("pay")
        return {"amount": amount}

    @bb.agent
    def buy(order):
        paid = pay(order["po"], quote("W"))
        die()
        return paid

    result = crash_then_resume(bb, db, buy, {"po": 1})
    assert (result.run_id, result.status, result.result) == ("r", "COMPLETED", {"amount": 100})
    assert effects == ["quote", "pay"]


@pytest.mark.parametrize("change", ["args", "tool", "early return", "early error"])
def test_changed_replay_is_nondeterministic(bb, db, change):
    effects, first = [], []

    @bb.tool(effect="read")
    def look(sku):
        effects.append(sku)

    @bb.tool(effect="read")
    def other(sku):
        effects.append(sku)

    @bb.agent
    def agent(order):
        if not first:
            first.append(1)
            look("a")
            raise KeyboardInterrupt
        if change == "args":
            look("b")
        elif change == "tool":
            other("a")
        elif change == "early error":
            raise ValueError("boom")
        return "done"

    result = crash_then_resume(bb, db, agent)
    assert (result.status, result.result) == ("NONDETERMINISTIC", None)
    assert effects == ["a"]
    error = db.store.get_run("r").error
    assert "position" in error and ("boom" in error) == (change == "early error")


@pytest.mark.parametrize("ending", ["return", "error"])
def test_run_cannot_finish_with_an_interrupted_write_it_no_longer_makes(bb, db, ending):
    effects = []

    @bb.tool(effect="write", **KEY)
    def pay(po):
        effects.append(po)
        raise KeyboardInterrupt

    @bb.agent
    def agent(order):
        if not effects:
            pay(1)
        if ending == "error":
            raise ValueError("boom")
        return "done"

    result = crash_then_resume(bb, db, agent)
    assert (result.status, result.result) == ("NONDETERMINISTIC", None)
    assert db.store.get_op("pay", "po:1").status == "STARTED" and effects == [1]


def test_step_value_is_stable_across_replay(bb, db):
    die = dies_once()

    @bb.agent
    def agent(order):
        value = bb.step("random", lambda: (time.time_ns(), 1))
        seen.append(value)
        die()
        return value

    seen = []
    result = crash_then_resume(bb, db, agent)
    assert seen[0] == seen[1] == result.result
    assert isinstance(seen[0], list)


def test_failed_step_runs_once_and_fails_again_on_replay(bb, db):
    ran, seen, die = [], [], dies_once()

    def broken():
        ran.append(1)
        raise ValueError("boom")

    @bb.agent
    def agent(order):
        with pytest.raises(ToolFailed) as error:
            bb.step("broken", broken)
        seen.append(str(error.value))
        die()

    assert crash_then_resume(bb, db, agent).status == "COMPLETED"
    assert ran == [1]
    assert seen == ["ValueError: boom"] * 2


def test_step_value_must_be_json(bb, db):
    @bb.agent
    def agent(order):
        return bb.step("now", datetime.now)

    assert bb.start(agent, {}, "r").status == "FAILED"
    assert "not JSON serializable" in db.store.get_run("r").error


# Stopping the agent


@pytest.mark.parametrize("swallow", [Exception, BaseException])
def test_agent_cannot_swallow_a_pause(bb, db, swallow):
    effects, caught = [], []

    @bb.tool(effect="write", **KEY)
    def pay(po):
        effects.append(po)
        raise httpx.ReadTimeout("no answer")

    @bb.agent
    def agent(order):
        for po in (1, 2, 3):
            try:
                pay(po)
            except swallow as error:
                caught.append(error)
        return "all paid"

    result = bb.start(agent, {})
    assert (result.status, result.result) == ("NEEDS_HUMAN", None)
    assert effects == [1]
    if swallow is BaseException:
        assert len(caught) == 3 and len(set(map(id, caught))) == 1

    db.store.decide_approval(db.store.list_approvals()[0].id, True, "ana", result={"id": 1})
    effects.clear()
    assert bb.resume(result.run_id).status == "NEEDS_HUMAN"  # for the second payment
    assert effects == [2]


def test_interruption_swallowed_during_a_call_does_not_complete_the_run(bb, db):
    @bb.tool(effect="write", **KEY)
    def pay(po):
        raise KeyboardInterrupt

    @bb.agent
    def agent(order):
        try:
            pay(1)
        except BaseException:
            return "paid"

    with pytest.raises(KeyboardInterrupt):
        bb.start(agent, {}, "r")
    assert db.store.get_run("r").status == RunStatus.RUNNING


def test_lost_lease_leaves_the_run_to_its_new_owner(bb, db):
    effects = []

    @bb.tool(effect="write", **KEY)
    def pay(po):
        effects.append(po)

    @bb.agent
    def agent(order):
        db.expire("r")
        assert db.store.claim("other", 30, "r")
        try:
            pay(1)
        except BaseException as error:
            assert isinstance(error, LeaseLost)
        return "paid"

    assert bb.start(agent, {}, "r").status == "RUNNING"
    assert effects == []
    assert db.store.get_run("r").lease_owner == "other"


def test_store_failure_leaves_the_run_to_be_claimed_again(bb, db, monkeypatch):
    @bb.agent
    def agent(order):
        return "done"

    with monkeypatch.context() as patch:
        patch.setattr(bb._store, "finish", fails(StoreUnavailable("down")))
        with pytest.raises(StoreUnavailable):
            bb.start(agent, {}, "r")
    db.expire("r")
    assert bb.start(agent, {}, "r").status == "COMPLETED"


def fails(error):
    def fail(*args, **kwargs):
        raise error

    return fail


def test_agent_exception_marks_run_failed(bb, db):
    @bb.agent
    def agent(order):
        raise ValueError("boom")

    result = bb.start(agent, {})
    assert (result.status, result.result) == ("FAILED", None)
    assert db.store.get_run(result.run_id).error == "ValueError: boom"


def test_agent_result_that_is_not_json_marks_run_failed(bb):
    @bb.agent
    def agent(order):
        return object()

    assert bb.start(agent, {}).status == "FAILED"


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, SystemExit])
def test_interruption_propagates_and_leaves_the_run_claimable(bb, db, interruption):
    @bb.agent
    def agent(order):
        raise interruption

    with pytest.raises(interruption):
        bb.start(agent, {}, "r")
    assert db.store.get_run("r").status == RunStatus.RUNNING


@pytest.fixture
def shop(bb):
    """An agent that pays, runs `interrupt` in its first pass, and ships while cleaning up."""

    def shop(interrupt, cleanup="finally"):
        effects, passes = [], []

        @bb.tool(effect="write", **KEY)
        def pay(po):
            effects.append("pay")

        @bb.tool(effect="write", **KEY)
        def ship(po):
            effects.append("ship")

        @bb.agent
        def agent(order):
            passes.append(1)
            try:
                try:
                    pay(1)
                    if len(passes) == 1:
                        interrupt()
                except BaseException:
                    if cleanup == "converted":
                        raise ValueError("cleanup")
                    raise
            finally:
                ship(1)

        return agent, effects

    return shop


def ctrl_c():
    signal.raise_signal(signal.SIGINT)


@pytest.mark.parametrize("cleanup", ["finally", "converted"])
@pytest.mark.parametrize("interrupt", [ctrl_c, sys.exit])
def test_interrupted_agent_makes_no_calls_while_cleaning_up(bb, db, shop, interrupt, cleanup):
    agent, effects = shop(interrupt, cleanup)
    with pytest.raises((KeyboardInterrupt, SystemExit)):
        bb.start(agent, {}, "r")
    assert effects == ["pay"]
    db.expire("r")
    assert bb.resume("r").status == "COMPLETED"
    assert effects == ["pay", "ship"]


def test_second_ctrl_c_interrupts_the_run_of_a_worker(bb, db, shop):
    agent, effects = shop(lambda: (ctrl_c(), ctrl_c()))
    db.store.create_run("agent", {}, "r")
    with pytest.raises(KeyboardInterrupt):
        bb.work()
    assert effects == ["pay"]
    db.expire("r")
    assert bb.resume("r").status == "COMPLETED"
    assert effects == ["pay", "ship"]


def test_run_started_while_handling_an_interruption_works(bb, shop):
    agent, effects = shop(lambda: None)
    try:
        raise KeyboardInterrupt
    except KeyboardInterrupt:
        assert bb.start(agent, {}).status == "COMPLETED"
    assert effects == ["pay", "ship"]


def test_agent_that_exits_fails_its_run_and_not_the_worker(bb, db, shop):
    agent, effects = shop(lambda: sys.exit(3))
    db.store.create_run("agent", {}, "r")
    bb.work(once=True)
    run = db.store.get_run("r")
    assert (run.status, run.error) == ("FAILED", "SystemExit: 3")
    assert effects == ["pay"]


def test_signal_that_exits_stops_the_worker_and_not_the_run(bb, db, shop):
    before = signal.signal(signal.SIGTERM, lambda number, frame: sys.exit(5))
    try:
        shop(lambda: [signal.raise_signal(signal.SIGTERM) for _ in range(2)])
        db.store.create_run("agent", {}, "r")
        with pytest.raises(SystemExit):
            bb.work()
    finally:
        signal.signal(signal.SIGTERM, before)
    assert db.store.get_run("r").status == "RUNNING"


def test_write_that_exits_is_not_hidden_by_a_failed_run(bb, db):
    @bb.tool(effect="write", **KEY)
    def pay(po):
        sys.exit(3)

    @bb.agent
    def agent(order):
        pay(1)

    db.store.create_run("agent", {}, "r")
    with pytest.raises(SystemExit):
        bb.work(once=True)
    db.expire("r")
    bb.work(once=True)
    assert db.store.get_run("r").status == "NEEDS_HUMAN"


# Tools


def test_write_tool_without_key_warns(bb):
    with pytest.warns(UserWarning, match="pay.*key"):

        @bb.tool(effect="write")
        def pay(po): ...


def test_tool_outside_a_run_raises(bb):
    effects = []

    @bb.tool(effect="read")
    def look():
        effects.append(1)

    for call in (look, lambda: bb.step("look", look)):
        with pytest.raises(RuntimeError, match="outside a run"):
            call()
    assert effects == []


def test_tool_inside_another_tool_raises(bb, db):
    effects = []

    @bb.tool(effect="write", **KEY)
    def pay(po):
        effects.append(po)

    @bb.agent
    def agent(order):
        bb.step("wrapper", lambda: pay(1))

    assert bb.start(agent, {}, "r").status == "FAILED"
    assert "inside another" in db.store.get_run("r").error
    assert effects == []


def test_wrong_arguments_are_a_type_error_and_record_nothing(bb, db):
    @bb.tool(effect="write", **KEY)
    def pay(po, *, idempotency_key): ...

    @bb.agent
    def agent(order):
        for wrong in ({"order": 1}, {}, {"po": 1, "idempotency_key": "mine"}, {"po": object()}):
            with pytest.raises(TypeError):
                pay(**wrong)

    assert bb.start(agent, {}, "r").status == "COMPLETED"
    assert db.types("r") == ["run_created", "run_claimed", "run_finished"]


def test_defaults_are_journaled_and_the_key_is_injected(bb, db):
    seen = []

    @bb.tool(effect="write", **KEY)
    def pay(po, currency="USD", *, idempotency_key):
        seen.append(idempotency_key)

    @bb.agent
    def agent(order):
        pay(1)

    assert bb.start(agent, {}, "r").status == "COMPLETED"
    assert seen == ["pay:po:1:g1"]
    [started] = [e for e in db.store.events("r") if e.type == "call_started"]
    assert started.data["args"] == {"po": 1, "currency": "USD"}


def test_result_is_the_same_model_on_replay_and_from_lookup(bb, db):
    die, seen = dies_once(), []
    receipt = Receipt(id=1, paid_at=datetime(2026, 1, 2))

    @bb.tool(effect="write", **KEY)
    def pay(po) -> Receipt:
        return receipt

    @bb.tool(effect="write", lookup=lambda key: receipt, **KEY)
    def pay_slowly(po) -> Receipt:
        raise httpx.ReadTimeout("no answer")

    @bb.agent
    def agent(order):
        seen.extend([pay(1), pay_slowly(1)])
        die()
        return seen[0]

    result = crash_then_resume(bb, db, agent)
    assert seen == [receipt] * 4
    assert result.result == {"id": 1, "paid_at": "2026-01-02T00:00:00"}


def test_wrong_return_type_is_reported(bb, db):
    effects, seen, die = [], [], dies_once()

    @bb.tool(effect="write", **KEY)
    def pay(po) -> Receipt:
        effects.append(po)
        return {"id": "many"}

    @bb.agent
    def agent(order):
        with pytest.raises(InvalidResult, match="pay.*recorded") as error:
            pay(1)
        seen.append(str(error.value))
        die()

    assert crash_then_resume(bb, db, agent).status == "COMPLETED"
    assert effects == [1]
    assert seen[0] == seen[1]
    assert db.store.get_op("pay", "po:1").status == "COMMITTED"


def test_unserializable_result_is_recorded(bb, db):
    @bb.tool(effect="write", **KEY)
    def pay(po):
        return object()

    @bb.agent
    def agent(order):
        with pytest.raises(ResultNotSerializable):
            pay(1)

    assert bb.start(agent, {}).status == "COMPLETED"
    assert db.store.get_op("pay", "po:1").status == "COMMITTED"


def test_invalid_declarations_are_rejected(bb):
    async def coroutine(): ...
    def generator():
        yield
    def variadic(**values): ...
    def model(): ...
    def fine(): ...

    for fn in (coroutine, generator, variadic, model):
        with pytest.raises((TypeError, ValueError)):
            bb.tool(effect="read")(fn)
    with pytest.raises(TypeError):
        bb.agent(coroutine)
    with pytest.raises(TypeError):
        bb.tool(effect="read", redact="token")  # would redact the names t, o, k, e and n
    with pytest.raises(ValueError):
        bb.tool(effect="wirte")
    bb.agent(fine)
    bb.tool(effect="read")(fine)
    other = eval("lambda: None")
    other.__name__ = "fine"
    for register in (bb.agent, bb.tool(effect="read")):
        register(fine)
        with pytest.raises(ValueError, match="already"):
            register(other)


def test_durations():
    assert [_seconds(v) for v in (2, 0.5, "250ms", "5s", "1.5m", "24h")] == [
        2, 0.5, 0.25, 5, 90, 86400,
    ]
    for wrong in ("5", "5 days", "-1s", -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            _seconds(wrong)


# Runs


def test_start_again_returns_the_same_run(bb):
    ran = []

    @bb.agent
    def agent(order):
        ran.append(order)
        return order

    first = bb.start(agent, {"po": 1}, "r", {"lane": "a"})
    assert bb.start(agent, {"po": 1}, "r") == first
    assert ran == [{"po": 1}]
    with pytest.raises(RunConflict):
        bb.start(agent, {"po": 2}, "r")


def test_start_does_not_run_what_another_worker_is_running(make):
    a, b = make(), make()
    started, finish, ran = threading.Event(), threading.Event(), []

    def agent(order):
        ran.append(1)
        started.set()
        finish.wait(10)

    a.agent(agent)
    b.agent(agent)
    thread = threading.Thread(target=a.start, args=(agent, {}, "r"))
    thread.start()
    started.wait(10)
    try:
        assert b.start(agent, {}, "r").status == "RUNNING"
    finally:
        finish.set()
        thread.join()
    assert b.start(agent, {}, "r").status == "COMPLETED"
    assert ran == [1]


def test_unknown_agents_and_runs(bb, db):
    db.store.create_run("elsewhere", {}, "r")
    with pytest.raises(ValueError, match="elsewhere"):
        bb.resume("r")
    with pytest.raises(ValueError):
        bb.start(lambda order: None, {})
    with pytest.raises(KeyError):
        bb.resume("missing")
    assert db.store.get_run("r").status == "PENDING"


def test_runs_cannot_be_nested(bb, db):
    @bb.agent
    def child(order):
        return "child"

    @bb.agent
    def parent(order):
        nested = (
            lambda: bb.start(child, {}, "child"),
            lambda: bb.resume("child"),
            lambda: bb.work(once=True),
        )
        for call in nested:
            with pytest.raises(RuntimeError, match="plain function"):
                call()
        return child({})

    db.store.create_run("child", {}, "child")
    assert bb.start(parent, {}).result == "child"
    assert db.store.get_run("child").status == "PENDING"


@pytest.mark.parametrize("outage", [False, True])
def test_long_call_keeps_lease_alive(make, db, monkeypatch, outage):
    bb = make(lease_ttl=1.2)
    if outage:
        heartbeat, failures = Store.heartbeat, iter([StoreUnavailable("down")])

        def flaky(*args):
            for failure in failures:
                raise failure
            heartbeat(*args)

        monkeypatch.setattr(Store, "heartbeat", flaky)
    stolen = []

    @bb.tool(effect="write", **KEY)
    def pay(po):
        for _ in range(25):
            time.sleep(0.1)
            stolen.append(db.store.claim("thief", 30))
        return "paid"

    @bb.agent
    def agent(order):
        return pay(1)

    assert bb.start(agent, {}).result == "paid"
    assert set(stolen) == {None}
    assert not [t for t in threading.enumerate() if t.name.startswith("blackbox-heartbeat")]


# Processes

SCRIPT = """
import os, signal, time
from pathlib import Path
from blackbox import Blackbox

bb = Blackbox({dsn!r}, schema={schema!r}, lease_ttl=30)
ledger = Path({ledger!r})

@bb.tool(effect="write", key=lambda a: a["po"],
         lookup=lambda key: ledger.read_text() if ledger.exists() else None)
def pay(po):
    with ledger.open("a") as file:
        file.write("paid ")
    {after}
    return "answered"

@bb.agent
def buy(order):
    return pay(order["po"])

if __name__ == "__main__":
    print(bb.start(buy, {{"po": "1"}}, "r"))
"""


@pytest.fixture
def script(dsn, schema, tmp_path):
    def write(after):
        values = {"dsn": dsn, "schema": schema, "ledger": str(tmp_path / "ledger")}
        path = tmp_path / "shop.py"
        path.write_text(SCRIPT.format(after=after, **values))
        return path

    return write


def test_sigkill_after_effect_then_resume(db, script, tmp_path):
    command = [sys.executable, script("os.kill(os.getpid(), signal.SIGKILL)")]
    assert subprocess.run(command, timeout=30).returncode == -signal.SIGKILL
    assert db.store.get_op("pay", "1").status == "STARTED"
    db.expire("r")
    again = subprocess.run(command, timeout=30, capture_output=True, text=True)
    assert again.returncode == 0, again.stderr
    run = db.store.get_run("r")
    assert (run.status, run.result) == ("COMPLETED", "paid ")
    assert (tmp_path / "ledger").read_text() == "paid "


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_worker_command_finishes_its_run_when_told_to_stop(db, script, tmp_path, number):
    script("time.sleep(1)")
    db.store.create_run("elsewhere", {})
    db.store.create_run("buy", {"po": "1"}, "r")
    command = [str(Path(sys.executable).parent / "blackbox"), "worker", "shop:bb"]
    worker = subprocess.Popen(command, cwd=tmp_path, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 20
        while not (tmp_path / "ledger").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        db.store.create_run("buy", {"po": "2"}, "later")
        worker.send_signal(number)
        _, log = worker.communicate(timeout=20)
    finally:
        worker.kill()
    assert worker.returncode == 0, log
    assert db.store.get_run("r").status == "COMPLETED"
    assert db.store.get_run("later").status == "PENDING"


@pytest.mark.parametrize(
    "target",
    ["shop", "missing:bb", "shop:nothing", "shop:buy", "nopkg.mod:bb", "shop.x:bb", ".x:bb"],
)
def test_worker_command_rejects_a_bad_target(script, tmp_path, target):
    script("pass")
    command = [str(Path(sys.executable).parent / "blackbox"), "worker", target]
    done = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert done.returncode == 2
    assert "Traceback" not in done.stderr


def test_worker_survives_a_store_outage(bb, db, monkeypatch):
    @bb.agent
    def agent(order):
        os.kill(os.getpid(), signal.SIGTERM)

    db.store.create_run("agent", {}, "r")
    claim, failures = bb._store.claim, iter([StoreUnavailable("down")])

    def flaky(*args, **kwargs):
        for failure in failures:
            raise failure
        return claim(*args, **kwargs)

    monkeypatch.setattr(bb._store, "claim", flaky)
    before = signal.getsignal(signal.SIGTERM)
    bb.work()
    assert db.store.get_run("r").status == "COMPLETED"
    assert signal.getsignal(signal.SIGTERM) == before


def test_work_once_runs_at_most_one(bb, db):
    with pytest.raises(ValueError, match="agent"):
        bb.work(once=True)

    @bb.agent
    def agent(order): ...

    for run_id in ("a", "b"):
        db.store.create_run("agent", {}, run_id)
    bb.work(once=True)
    assert sorted(run.status for run in db.store.list_runs()) == ["COMPLETED", "PENDING"]
    bb.work(once=True)
    bb.work(once=True)
    assert {run.status for run in db.store.list_runs()} == {"COMPLETED"}


def test_example_completes(dsn):
    example = Path(__file__).parent.parent / "examples/financial-agent/main.py"
    done = subprocess.run(
        [sys.executable, example],
        env=os.environ | {"BLACKBOX_DSN": dsn},
        capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert "COMPLETED" in done.stdout and "Payments made: 1" in done.stdout
