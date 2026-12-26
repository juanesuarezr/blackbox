"""Real processes, real HTTP and real signals. What happened is read from the services' ledger,
never from what an agent claims. A planned fault that did not happen is an error, not a pass:
see Environment.settle()."""

import signal
import socket
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import get_args

import psycopg
import pytest
import yaml
from blackbox_demo.agent import STEPS
from blackbox_demo.runtimes import POLICY, Api, BlackboxRuntime, Mode, Settings, Variant
from blackbox_demo.supervisor import environment, new_order, supervise
from blackbox_demo.worker import EXIT_CODES
from blackbox_faults.plan import FOREVER, Fault

from blackbox import RunStatus

MODES = get_args(Mode)
VARIANTS = get_args(Variant)
PATHS = ["quotes", "payments", "erp", "emails", "chat/completions"]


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

    direct, checkpoint, blackbox = map(requests, VARIANTS)
    assert direct == checkpoint == blackbox
    assert len(direct) == 11  # five tools and six questions to the model


def test_policy_names_only_real_tools():
    rules = yaml.safe_load(POLICY.read_text())["rules"]
    runtime = BlackboxRuntime(Api("opaque", "t", Settings("http://unused", "unused")), "opaque")
    assert set(runtime._tools) == set(runtime._bb._tools) == set(STEPS)
    assert {rule["tool"] for rule in rules} == {"pay_supplier", "model"}
    assert {rule["tool"] for rule in rules} <= {*STEPS, "model"}


def test_every_run_status_has_an_exit_code():
    assert EXIT_CODES.keys() == set(RunStatus)


# The supervisor


def test_supervisor_gives_up_after_max_restarts(env):
    token, workers = uuid.uuid4().hex, []
    env.plan(token, Fault(match="models/primary", action="error_503", times=FOREVER))
    out = supervise(
        "direct", "opaque", new_order(), token, env.settings, max_restarts=2, on_worker=workers.append
    )
    assert not out.claimed_success and not out.needs_human
    assert (out.restarts, len(workers)) == (2, 3)


def test_deadline_kills_a_frozen_worker(env):
    token, workers = uuid.uuid4().hex, []
    env.plan(token, Fault(match="payments", action="stop_after", delay_s=60))
    out = supervise(
        "direct", "opaque", new_order(), token, env.settings, deadline_s=4, on_worker=workers.append
    )
    assert not out.claimed_success and out.ended_at - out.started_at < 10
    assert [entry["signalled"] for entry in env.log(token)][-1]
    assert [worker.returncode for worker in workers] == [-signal.SIGKILL]


def test_no_worker_survives_an_error_in_the_supervisor(env):
    workers = []

    def fail(worker):
        workers.append(worker)
        raise ZeroDivisionError

    with pytest.raises(ZeroDivisionError):
        supervise("direct", "opaque", new_order(), "t", env.settings, on_worker=fail)
    assert workers[0].returncode == -signal.SIGKILL


# A crash at every external call


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("action", ["kill_before", "kill_after"])
def test_crash_never_duplicates(env, mode, path, action):
    out, ledger = env.run("blackbox", mode, Fault(match=path, action=action))
    assert out.restarts == 1  # waiting for the dead worker's lease is not a restart
    if mode == "opaque" and path == "payments":
        assert out.needs_human and not out.claimed_success
        assert counts(ledger) == [int(action == "kill_after"), 0, 0]
    else:
        assert out.claimed_success and not out.needs_human
        assert counts(ledger) == [1, 1, 1]


@pytest.mark.parametrize("mode", MODES)
def test_direct_agent_really_pays_twice(env, mode):
    out, ledger = env.run("direct", mode, Fault(match="payments", action="kill_after"))
    assert out.claimed_success
    assert counts(ledger) == [2, 1, 1]


def test_checkpoint_agent_ties_when_idempotent(env):
    out, ledger = env.run("checkpoint", "idempotent", Fault(match="payments", action="kill_after"))
    assert out.claimed_success
    assert counts(ledger) == [1, 1, 1]


@pytest.mark.parametrize("path", [path for path in PATHS if path != "payments"])
def test_checkpoint_agent_ties_outside_payments(env, path):
    out, ledger = env.run("checkpoint", "opaque", Fault(match=path, action="kill_after"))
    assert out.claimed_success
    assert counts(ledger) == [1, 1, 1]


@pytest.mark.parametrize("mode", ["queryable", "opaque"])
def test_checkpoint_agent_pays_twice_without_idempotency(env, mode):
    out, ledger = env.run("checkpoint", mode, Fault(match="payments", action="kill_after"))
    assert out.claimed_success
    assert counts(ledger) == [2, 1, 1]


# Other faults


@pytest.mark.parametrize("variant", ["checkpoint", "blackbox"])
def test_main_model_down_uses_the_fallback(env, variant):
    fault = Fault(match="models/primary", action="error_503", times=FOREVER)
    out, ledger = env.run(variant, "idempotent", fault)
    assert out.claimed_success and out.restarts == 0
    assert counts(ledger) == [1, 1, 1]


@pytest.mark.parametrize("mode", ["idempotent", "queryable"])
def test_frozen_worker_cannot_overwrite_successor(env, mode):
    fault = Fault(match="payments", action="stop_after", delay_s=5)
    token, order = uuid.uuid4().hex, new_order()
    env.plan(token, fault)
    with ThreadPoolExecutor() as pool:
        frozen = pool.submit(supervise, "blackbox", mode, order, token, env.settings)
        wait_until(lambda: any(entry["signalled"] for entry in env.log(token)))
        successor = supervise("blackbox", mode, order, token, env.settings)
        # It really took over: it finished while the first worker was still frozen.
        assert any(entry["duration_ms"] is None for entry in env.log(token))
        assert successor.claimed_success and not frozen.done()
        assert counts(env.ledger(order["po_id"])) == [1, 1, 1]
        assert frozen.result().claimed_success
    log = env.settle(token, fault)
    assert len({entry["pid"] for entry in log if "payments" in entry["path"]}) == 2
    assert counts(env.ledger(order["po_id"])) == [1, 1, 1]


@pytest.mark.parametrize("mode", MODES)
def test_two_runs_same_order_pay_once(env, mode):
    order = new_order()
    with ThreadPoolExecutor() as pool:
        runs = [pool.submit(env.run, "blackbox", mode, order=order) for _ in range(2)]
        outcomes = [run.result()[0] for run in runs]
    assert all(out.claimed_success and out.restarts == 0 for out in outcomes)
    assert counts(env.ledger(order["po_id"])) == [1, 1, 1]


@pytest.mark.parametrize("mode", MODES)
def test_context_loss_pays_once(env, mode):
    out, ledger = env.run("blackbox", mode, Fault(match="payments", action="clear_context"))
    assert out.claimed_success and out.restarts == 0  # the signal did not kill the worker
    assert counts(ledger) == [1, 1, 1]


def test_context_loss_makes_the_direct_agent_pay_twice(env):
    out, ledger = env.run("direct", "idempotent", Fault(match="payments", action="clear_context"))
    assert out.claimed_success and out.restarts == 0
    assert counts(ledger) == [2, 1, 1]


@pytest.mark.parametrize("mode, payments", [("idempotent", 1), ("queryable", 2), ("opaque", 1)])
def test_late_arrival_can_duplicate_when_queryable(env, mode, payments):
    """The documented limit: the first payment arrives after settles_within, so the lookup finds
    nothing, BLACKBOX pays again and claims success over two payments."""
    fault = Fault(match="payments", action="kill_before", delay_s=2)
    out, ledger = env.run("blackbox", mode, fault)
    assert len(ledger["payments"]) == payments
    assert (out.claimed_success, out.needs_human) == (mode != "opaque", mode == "opaque")


# Postgres going away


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
