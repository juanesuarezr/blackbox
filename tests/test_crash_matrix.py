"""Real processes, real HTTP and real signals. What happened is read from the services' ledger,
never from what an agent claims. A planned fault that did not happen is an error, not a pass:
see Environment.settle()."""

import os
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import replace
from types import SimpleNamespace
from typing import get_args

import httpx
import psycopg
import pytest
import yaml
from blackbox_demo.agent import STEPS
from blackbox_demo.runtimes import POLICY, Api, BlackboxRuntime, Mode, Settings, Variant
from blackbox_demo.supervisor import Environment, _serve, environment, new_order, supervise
from blackbox_demo.worker import DONE, EXIT_CODES, NONDETERMINISTIC, STORE_UNAVAILABLE, TRY_LATER
from blackbox_faults.plan import FOREVER, Fault
from blackbox_faults.proxy import create_proxy

from blackbox import RunStatus
from blackbox_engine.store import Store

MODES = get_args(Mode)
VARIANTS = get_args(Variant)
KILLED = -signal.SIGKILL
# Where a worker can die: the path, and which request to it. The fourth question to the model
# is the first one after the payment.
CALLS = [("inventory", 1), ("quotes", 1), ("payments", 1), ("erp", 1), ("emails", 1)]
CALLS += [("chat/completions", 1), ("chat/completions", 4)]


def on_payment(action, **options):
    """A fault on the payment itself, which a lookup before it must not absorb."""
    return Fault(match="payments", method="POST", action=action, **options)


@pytest.fixture
def env(dsn, schema):
    with environment(dsn, schema) as env:
        yield env


def counts(ledger):
    return [len(ledger[kind]) for kind in ("payments", "erp", "emails")]


def wait_until(condition, timeout=15):
    give_up_at = time.monotonic() + timeout
    while not (value := condition()):
        assert time.monotonic() < give_up_at, "timed out"
        time.sleep(0.02)
    return value


# Without faults


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("variant", VARIANTS)
def test_every_variant_works_without_faults(env, variant, mode):
    out, ledger = env.run(variant, mode)
    assert out.claimed_success and not out.needs_human and out.restarts == 0
    assert counts(ledger) == [1, 1, 1]
    assert ledger["payments"][0]["amount_usd"] == 10_000


def test_every_variant_sends_the_same_requests(env):
    def requests(variant):
        token = uuid.uuid4().hex
        env.plan(token)
        assert supervise(variant, "queryable", new_order(), token, env.settings).claimed_success
        return [(entry["method"], entry["path"]) for entry in env.log(token)]

    direct, checkpoint, checkpoint_lookup, blackbox = map(requests, VARIANTS)
    assert direct == checkpoint == blackbox
    assert len(direct) == 11  # five tools and six questions to the model
    payment = direct.index(("POST", "/queryable/payments"))
    direct.insert(payment, ("GET", "/queryable/payments"))
    assert checkpoint_lookup == direct


def test_policy_names_only_real_tools():
    rules = yaml.safe_load(POLICY.read_text())["rules"]
    runtime = BlackboxRuntime(Api("opaque", "t", Settings("http://unused", "unused")), "opaque")
    assert set(runtime._tools) == set(runtime._bb._tools) == set(STEPS)
    assert {rule["tool"] for rule in rules} == {"pay_supplier", "model"}
    assert {rule["tool"] for rule in rules} <= {*STEPS, "model"}


def test_every_run_status_has_an_exit_code():
    assert EXIT_CODES.keys() == set(RunStatus)


# The environment


def test_environments_can_start_together_on_a_new_schema(dsn, schema):
    barrier = threading.Barrier(8)

    def enter():
        barrier.wait()
        with environment(dsn, schema):
            pass

    with ThreadPoolExecutor(8) as pool:
        for entered in [pool.submit(enter) for _ in range(8)]:
            entered.result()


def ask(env, token, path="/inventory/A"):
    headers = {"X-Run-Token": token}
    return httpx.get(env.settings.proxy_url + path, headers=headers, trust_env=False)


@pytest.mark.parametrize(
    "times, requests, happened",
    [(2, 1, False), (2, 2, True), (1, 2, True), (FOREVER, 0, False), (FOREVER, 1, True)],
)
def test_settle_demands_every_firing_of_a_fault(env, times, requests, happened):
    fault = Fault(match="inventory", action="error_503", times=times)
    env.plan("t", fault)
    for _ in range(requests):
        ask(env, "t")
    if happened:
        assert len(env.settle("t", fault)) == requests
    else:
        with pytest.raises(RuntimeError, match="fired"):
            env.settle("t", fault)


def test_settle_rejects_a_request_that_never_reached_the_services():
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]
    with _serve(create_proxy(f"http://127.0.0.1:{port}")) as proxy_url:
        env = Environment("http://unused", Settings(proxy_url, "unused"))
        fault = Fault(match="inventory", action="drop_response")
        env.plan("t", fault)
        with pytest.raises(httpx.TransportError):
            ask(env, "t")
        with pytest.raises(RuntimeError, match="services"):
            env.settle("t", fault)


# The supervisor


def test_supervisor_gives_up_after_max_restarts(env):
    token, workers = uuid.uuid4().hex, []
    env.plan(token, Fault(match="models/primary", action="error_503", times=FOREVER))
    out = supervise(
        "direct", "opaque", new_order(), token, env.settings, max_restarts=2, on_worker=workers.append
    )
    assert not out.claimed_success and not out.needs_human
    assert (out.restarts, len(workers), out.exit_codes) == (2, 3, [1, 1, 1])


def test_deadline_kills_a_frozen_worker(env):
    token, workers = uuid.uuid4().hex, []
    env.plan(token, on_payment("stop_after", delay_s=60))
    out = supervise(
        "direct", "opaque", new_order(), token, env.settings, deadline_s=4, on_worker=workers.append
    )
    assert not out.claimed_success and out.ended_at - out.started_at < 10
    assert [entry["signalled"] for entry in env.log(token)][-1]
    assert [worker.returncode for worker in workers] == out.exit_codes == [KILLED]


def test_no_worker_survives_an_error_in_the_supervisor(env):
    workers = []

    def fail(worker):
        workers.append(worker)
        raise ZeroDivisionError

    with pytest.raises(ZeroDivisionError):
        supervise("direct", "opaque", new_order(), "t", env.settings, on_worker=fail)
    assert workers[0].returncode == KILLED


SUPERVISOR = """
import sys
from concurrent.futures import ThreadPoolExecutor
from blackbox_demo.supervisor import environment, new_order, supervise
from blackbox_faults.plan import Fault

dsn, schema, where = sys.argv[1:]
with environment(dsn, schema) as env:
    env.plan("t", Fault(match="payments", action="stop_after", delay_s=60))
    def run(_):
        supervise("direct", "opaque", new_order(), "t", env.settings, deadline_s=60,
                  on_worker=lambda worker: print(worker.pid, flush=True))
    if where == "main":
        run(0)
    else:
        with ThreadPoolExecutor(1) as pool:
            list(pool.map(run, range(50)))  # the queued ones must not start either
"""


@pytest.mark.parametrize("where", ["main", "threads"])
def test_sigterm_leaves_no_worker_behind(dsn, schema, where):
    supervisor = subprocess.Popen(
        [sys.executable, "-c", SUPERVISOR, dsn, schema, where], stdout=subprocess.PIPE, text=True
    )
    pid = None
    try:
        pid = int(supervisor.stdout.readline())

        def state():
            shown = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True)
            return shown.stdout.decode().strip()

        wait_until(lambda: state().startswith("T"))  # frozen: only SIGKILL works on it
        supervisor.terminate()
        assert supervisor.wait(15) == 128 + signal.SIGTERM
        assert state() == ""
        assert supervisor.stdout.read() == ""  # no other worker was started
    finally:
        supervisor.kill()
        supervisor.wait()
        supervisor.stdout.close()
        if pid and state():
            os.kill(pid, signal.SIGKILL)


def children(pid):
    found = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True)
    return [int(child) for child in found.stdout.split()]


def test_two_ctrl_c_stop_the_controller_and_its_workers(dsn, schema):
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]
    controller = subprocess.Popen(
        [sys.executable, "-m", "blackbox_demo.controller", f"--port={port}", f"--schema={schema}"],
        env=os.environ | {"BLACKBOX_DSN": dsn, "BLACKBOX_OLLAMA": ""},
        stderr=subprocess.DEVNULL,
        start_new_session=True,  # its workers are in this group too
    )
    workers = []
    try:

        def start():
            url = f"http://127.0.0.1:{port}/api/demo/start"
            try:
                return httpx.post(url, json={"mode": "opaque"}, timeout=10, trust_env=False)
            except httpx.ConnectError:
                return None

        assert wait_until(start).is_success
        workers = wait_until(lambda: len(found := children(controller.pid)) == 2 and found)
        # Frozen, they cannot end by themselves and hide a leak.
        for worker in workers:
            os.kill(worker, signal.SIGSTOP)
        controller.send_signal(signal.SIGINT)
        time.sleep(0.1)
        controller.send_signal(signal.SIGINT)
        controller.wait(8)
        for worker in workers:
            assert subprocess.run(["ps", "-p", str(worker)], capture_output=True).returncode == 1
    finally:
        with suppress(ProcessLookupError):
            os.killpg(controller.pid, signal.SIGKILL)
        controller.wait()


def test_nondeterministic_run_is_not_a_request_for_help(env, dsn, schema):
    token, order = uuid.uuid4().hex, new_order()
    env.plan(token)
    store = Store(dsn, schema)
    store.migrate()
    store.create_run("purchase", order, token)
    lease = store.claim("a worker with other code", 0.01, token)
    data = {"tool": "other", "args_hash": "", "business_key": None, "result": 1}
    store.append(lease, "call_committed", data, 0)
    store.close()
    out = supervise("blackbox", "opaque", order, token, env.settings)
    assert out.nondeterministic and not out.needs_human and not out.claimed_success
    assert out.exit_codes[-1] == NONDETERMINISTIC


# A crash at every external call


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("path, nth", CALLS)
@pytest.mark.parametrize("action", ["kill_before", "kill_after"])
def test_crash_never_duplicates(env, mode, path, nth, action):
    fault = Fault(match=path, nth=nth, action=action)
    out, ledger = env.run("blackbox", mode, fault)
    # Waiting for the lease of the dead worker is visible, but is not a restart.
    assert out.restarts == 1 and out.exit_codes[0] == KILLED
    assert set(out.exit_codes[1:-1]) <= {TRY_LATER}
    if mode == "opaque" and path == "payments":
        assert out.needs_human and not out.claimed_success
        assert counts(ledger) == [int(action == "kill_after"), 0, 0]
    else:
        assert out.claimed_success and not out.needs_human
        assert counts(ledger) == [1, 1, 1]


@pytest.mark.parametrize("mode", MODES)
def test_direct_agent_really_pays_twice(env, mode):
    out, ledger = env.run("direct", mode, on_payment("kill_after"))
    assert out.claimed_success
    assert counts(ledger) == [2, 1, 1]


@pytest.mark.parametrize(
    "variant, mode, payments",
    [
        ("checkpoint", "idempotent", 1),
        ("checkpoint", "queryable", 2),
        ("checkpoint", "opaque", 2),
        ("checkpoint_lookup", "idempotent", 1),
        ("checkpoint_lookup", "queryable", 1),  # a tie with BLACKBOX
        ("checkpoint_lookup", "opaque", 2),
    ],
)
def test_checkpoints_and_a_kill_after_the_payment(env, variant, mode, payments):
    out, ledger = env.run(variant, mode, on_payment("kill_after"))
    assert out.claimed_success and out.exit_codes == [KILLED, DONE]
    assert counts(ledger) == [payments, 1, 1]


@pytest.mark.parametrize("variant", ["checkpoint", "checkpoint_lookup"])
@pytest.mark.parametrize("path, nth", [call for call in CALLS if call[0] != "payments"])
def test_checkpoints_tie_outside_payments(env, variant, path, nth):
    out, ledger = env.run(variant, "opaque", Fault(match=path, nth=nth, action="kill_after"))
    assert out.claimed_success
    assert counts(ledger) == [1, 1, 1]


# Other faults


@pytest.mark.parametrize("variant", ["checkpoint", "checkpoint_lookup", "blackbox"])
def test_main_model_down_uses_the_fallback(env, variant):
    fault = Fault(match="models/primary", action="error_503", times=FOREVER)
    out, ledger = env.run(variant, "idempotent", fault)
    assert out.claimed_success and out.restarts == 0
    assert counts(ledger) == [1, 1, 1]


def test_checkpoint_makes_five_attempts_before_it_fails(env):
    fault = Fault(match="erp", action="error_503", times=4)
    out, ledger = env.run("checkpoint", "opaque", fault)
    assert out.claimed_success and out.restarts == 0
    assert counts(ledger) == [1, 1, 1]


@pytest.mark.parametrize("mode", ["idempotent", "queryable"])
def test_frozen_worker_cannot_overwrite_successor(env, mode):
    """The first worker freezes with the payment's answer in its socket, and wakes up while its
    successor is still working. It must stop there: only the lease epoch tells it to."""
    fault = on_payment("stop_after", delay_s=2.5)
    token, order = uuid.uuid4().hex, new_order()
    env.plan(token, fault, latency_ms=600)  # so that the successor is slow
    settings = replace(env.settings, client_timeout=2, settles_within=4)
    with ThreadPoolExecutor() as pool:
        running = pool.submit(supervise, "blackbox", mode, order, token, settings)
        wait_until(lambda: any(entry["signalled"] for entry in env.log(token)))
        successor = supervise("blackbox", mode, order, token, settings)
        frozen = running.result()
    assert frozen.exit_codes[0] == TRY_LATER  # the run was not its own any more
    assert frozen.claimed_success and successor.claimed_success
    assert frozen.restarts == successor.restarts == 0
    log = env.settle(token, fault)
    freeze = next(entry for entry in log if entry["signalled"])
    woke_at = freeze["started_at"] + freeze["duration_ms"] / 1000
    others = [e["started_at"] for e in log if e["pid"] != freeze["pid"]]
    assert min(others) < woke_at < max(others)  # it did wake up in the middle
    assert not [e for e in log if e["pid"] == freeze["pid"] and e["started_at"] > woke_at]
    assert counts(env.ledger(order["po_id"])) == [1, 1, 1]


@pytest.mark.parametrize("mode, payments", [("idempotent", 1), ("queryable", 2)])
def test_worker_frozen_before_its_payment_takes_effect(env, mode, payments):
    """The documented limit: it wakes up after its successor looked the payment up, found nothing
    and paid. No lease can call back a request that was already sent."""
    fault = on_payment("freeze_before", delay_s=2.5)
    token, order = uuid.uuid4().hex, new_order()
    env.plan(token, fault)
    with ThreadPoolExecutor() as pool:
        running = pool.submit(supervise, "blackbox", mode, order, token, env.settings)
        wait_until(lambda: any(entry["signalled"] for entry in env.log(token)))
        successor = supervise("blackbox", mode, order, token, env.settings)
        frozen = running.result()
    env.settle(token, fault)
    assert frozen.claimed_success and successor.claimed_success
    assert counts(env.ledger(order["po_id"])) == [payments, 1, 1]


@pytest.mark.parametrize("mode", MODES)
def test_two_runs_same_order_pay_once(env, mode):
    order, tokens = new_order(), [uuid.uuid4().hex, uuid.uuid4().hex]
    settings = replace(env.settings, client_timeout=2, settles_within=4)
    for token in tokens:
        env.plan(token, latency_ms=300)
    with ThreadPoolExecutor() as pool:
        runs = [
            pool.submit(supervise, "blackbox", mode, order, token, settings) for token in tokens
        ]
        outcomes = [run.result() for run in runs]
    assert all(out.claimed_success and out.restarts == 0 for out in outcomes)
    times = [[entry["started_at"] for entry in env.log(token)] for token in tokens]
    assert max(map(min, times)) < min(map(max, times))  # they did overlap
    assert counts(env.ledger(order["po_id"])) == [1, 1, 1]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    "variant, payments",
    [("direct", 2), ("checkpoint", 1), ("checkpoint_lookup", 1), ("blackbox", 1)],
)
def test_context_loss(env, variant, payments, mode):
    token = uuid.uuid4().hex
    out, ledger = env.run(variant, mode, on_payment("clear_context"), token=token)
    assert out.claimed_success and out.exit_codes == [DONE]  # the signal did not kill the worker
    # The context was lost: three questions, and then the six of a clean run again.
    assert len([e for e in env.log(token) if "chat/completions" in e["path"]]) == 9
    assert counts(ledger) == [payments, 1, 1]


@pytest.mark.parametrize("mode, payments", [("idempotent", 1), ("queryable", 2), ("opaque", 1)])
def test_late_arrival_can_duplicate_when_queryable(env, mode, payments):
    """The documented limit: the first payment arrives after settles_within, so the lookup finds
    nothing, BLACKBOX pays again and claims success over two payments."""
    fault = on_payment("kill_before", delay_s=2)
    out, ledger = env.run("blackbox", mode, fault)
    assert len(ledger["payments"]) == payments
    assert (out.claimed_success, out.needs_human) == (mode != "opaque", mode == "opaque")


def test_late_arrival_also_duplicates_with_checkpoint_lookup(env):
    fault = on_payment("kill_before", delay_s=2)
    out, ledger = env.run("checkpoint_lookup", "queryable", fault)
    assert out.claimed_success
    assert counts(ledger) == [2, 1, 1]


# Postgres going away


@pytest.mark.parametrize("variant", ["checkpoint", "checkpoint_lookup", "blackbox"])
def test_no_postgres_is_told_apart_from_waiting(env, variant):
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]
    settings = replace(env.settings, dsn=f"postgresql://x:x@127.0.0.1:{port}/x")
    token = uuid.uuid4().hex
    env.plan(token)
    out = supervise(variant, "opaque", new_order(), token, settings, deadline_s=8)
    assert STORE_UNAVAILABLE in out.exit_codes
    assert set(out.exit_codes) <= {STORE_UNAVAILABLE, KILLED}  # killed by the deadline
    assert out.restarts == out.exit_codes.count(KILLED)
    assert not out.claimed_success and not out.needs_human


@pytest.fixture(scope="module")
def own_postgres():
    """A Postgres of this module only, on a port that survives its restarts."""
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]
    name = f"blackbox-test-{uuid.uuid4().hex}"

    def docker(*args):
        subprocess.run(["docker", *args], check=True, capture_output=True, timeout=60)

    dsn = f"postgresql://postgres:test@127.0.0.1:{port}/postgres"

    def ready():
        try:
            psycopg.connect(dsn, connect_timeout=2).close()
            return True
        except psycopg.OperationalError:
            return False

    try:
        docker("run", "-d", "--name", name, "-e", "POSTGRES_PASSWORD=test",
               "-p", f"127.0.0.1:{port}:5432", "postgres:17")  # fmt: skip
        wait_until(ready, 60)
        yield SimpleNamespace(
            dsn=dsn,
            kill=lambda: docker("kill", name),
            start=lambda: (docker("start", name), wait_until(ready, 60)),
        )
    finally:
        subprocess.run(["docker", "rm", "-fv", name], capture_output=True, timeout=60)


@pytest.mark.parametrize("path", ["quotes", "payments"])
def test_postgres_restart_mid_run(own_postgres, path):
    """Postgres dies while the answer to this request is on its way, so it cannot be saved."""
    fault = Fault(match=path, action="delay_response", delay_s=2)
    token, order = uuid.uuid4().hex, new_order()
    with environment(own_postgres.dsn, f"test_{token}") as env, ThreadPoolExecutor() as pool:
        settings = replace(env.settings, client_timeout=4, settles_within=8)
        env.plan(token, fault)
        run = pool.submit(supervise, "blackbox", "idempotent", order, token, settings)
        try:
            wait_until(lambda: any(entry["fault"] for entry in env.log(token)))
            own_postgres.kill()
            log = env.settle(token, fault)  # the answer was delivered, with Postgres down
            sent = len(log)
            time.sleep(0.5)
            assert len(env.log(token)) == sent  # nothing goes out without a saved intent
        finally:
            own_postgres.start()
        assert run.result().claimed_success
        env.settle(token)
        assert counts(env.ledger(order["po_id"])) == [1, 1, 1]
