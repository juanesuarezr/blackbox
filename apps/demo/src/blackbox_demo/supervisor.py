"""Restarts workers until one finishes, and the environment they run in.

Rules, the same for every variant:

- A worker that dies or exits with FAILED is restarted at once, up to `max_restarts` times.
- TRY_LATER means that nothing failed but the work cannot go on yet: the lease of a dead worker
  has not expired, or another run is doing the same payment. STORE_UNAVAILABLE means that Postgres
  is away, and is treated the same. The supervisor
  starts another worker after RETRY_PAUSE, and this does not count as a restart.
- DONE, NEEDS_HUMAN and NONDETERMINISTIC end the supervision. So does `deadline_s`, which covers
  everything and kills the worker.
- The result is what the worker claims. The supervisor never looks at the ledger.
"""

import atexit
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, replace

import httpx
import uvicorn

from blackbox_faults.plan import FOREVER, Fault, FaultPlan
from blackbox_faults.proxy import create_proxy

from .runtimes import CheckpointRuntime, Mode, Settings, Variant
from .services import create_app
from .worker import CONFIG, DONE, NEEDS_HUMAN, NONDETERMINISTIC, STORE_UNAVAILABLE, TRY_LATER

RETRY_PAUSE = 0.2
SIGNALS = ("kill_before", "kill_after", "freeze_before", "stop_after", "clear_context")

_terminated = threading.Event()  # for good: this process is ending
_starting = threading.Lock()  # over _live, and between the last look at _terminated and a start
_live: set[subprocess.Popen] = set()


@atexit.register
def _kill_workers() -> None:
    """A supervise() in a daemon thread never gets to its own cleanup when the process ends."""
    _terminated.set()
    with _starting:
        for worker in _live:
            worker.kill()


@dataclass(frozen=True)
class Outcome:
    """What the variant claims. Times are Unix times, as in the log of the proxy."""

    claimed_success: bool
    needs_human: bool
    restarts: int  # after a crash or a failure, not after TRY_LATER or STORE_UNAVAILABLE
    started_at: float
    ended_at: float
    nondeterministic: bool  # BLACKBOX stopped because the replay did not match its journal
    exit_codes: list[int]  # of every worker, TRY_LATER included; negative is a signal


def supervise(
    variant: Variant,
    mode: Mode,
    order: dict,
    token: str,
    settings: Settings,
    max_restarts: int = 5,
    deadline_s: float = 30,
    on_worker: Callable[[subprocess.Popen], None] = lambda worker: None,
) -> Outcome:
    """Run an order to its end. `on_worker` gets each new process, for whoever wants to kill it."""
    config = {
        "variant": variant,
        "mode": mode,
        "order": order,
        "token": token,
        "settings": asdict(settings),
    }
    started_at = time.time()
    give_up_at = time.monotonic() + deadline_s
    restarts = 0
    exit_codes = []
    while True:
        code = _run_worker(config, settings.proxy_url, give_up_at, on_worker)
        exit_codes.append(code)
        if code in (DONE, NEEDS_HUMAN, NONDETERMINISTIC):
            break
        if code in (TRY_LATER, STORE_UNAVAILABLE):
            time.sleep(RETRY_PAUSE)
        elif restarts < max_restarts:
            restarts += 1
        else:
            break
        if time.monotonic() >= give_up_at:
            break
    return Outcome(
        claimed_success=code == DONE,
        needs_human=code == NEEDS_HUMAN,
        restarts=restarts,
        started_at=started_at,
        ended_at=time.time(),
        nondeterministic=code == NONDETERMINISTIC,
        exit_codes=exit_codes,
    )


def _run_worker(config: dict, proxy_url: str, give_up_at: float, on_worker) -> int:
    with _starting:
        if _terminated.is_set():
            raise SystemExit(128 + signal.SIGTERM)
        worker = subprocess.Popen(
            [sys.executable, "-m", "blackbox_demo.worker"],
            stdin=subprocess.PIPE,
            bufsize=0,
            env=os.environ | {CONFIG: json.dumps(config), "NO_PROXY": "127.0.0.1"},
        )
        _live.add(worker)
    with worker:
        try:
            # Registered before it can send anything, or a fault could not signal it.
            _call("POST", f"{proxy_url}/_faults/{config['token']}/pid", json={"pid": worker.pid})
            on_worker(worker)
            with suppress(BrokenPipeError):  # already dead: its exit code tells
                worker.stdin.write(b"go\n")
            while worker.poll() is None and time.monotonic() < give_up_at:
                if _terminated.wait(0.01):
                    raise SystemExit(128 + signal.SIGTERM)
        finally:
            worker.kill()  # does nothing to one that already ended
            with _starting:
                _live.discard(worker)
    return worker.returncode


def _call(method: str, url: str, **options) -> httpx.Response:
    response = httpx.request(method, url, timeout=10, trust_env=False, **options)
    response.raise_for_status()
    return response


class Environment:
    """Services and proxy running. `settings` tells workers where they are."""

    def __init__(self, services_url: str, settings: Settings):
        self.services_url = services_url
        self.settings = settings

    def plan(self, token: str, *faults: Fault, latency_ms: int = 0) -> None:
        plan = FaultPlan(faults=list(faults), latency_ms=latency_ms)
        _call("PUT", f"{self.settings.proxy_url}/_faults/{token}", json=plan.model_dump())

    def log(self, token: str) -> list[dict]:
        return _call("GET", f"{self.settings.proxy_url}/_faults/{token}/log").json()

    def ledger(self, po_id: str) -> dict[str, list[dict]]:
        return _call("GET", f"{self.services_url}/ledger/{po_id}").json()

    def settle(self, token: str, *faults: Fault, timeout: float = 15) -> list[dict]:
        """Wait for late deliveries and freezes, which can outlive the run. Returns the log.

        `faults` is the whole plan. Raises RuntimeError if any of it did not really happen: each
        fault must have fired all its `times`, or at least once if it is FOREVER.
        """
        give_up_at = time.monotonic() + timeout
        log = self.log(token)
        while any(entry["duration_ms"] is None for entry in log):
            if time.monotonic() >= give_up_at:
                raise RuntimeError(f"requests of {token} are still in progress: {log}")
            time.sleep(0.05)
            log = self.log(token)
        # Totals per action are enough, because no fault can fire more than its own times.
        fired = Counter(entry["fault"] for entry in log if entry["fault"])
        planned, endless = Counter(), Counter()
        for fault in faults:
            planned[fault.action] += 1 if fault.times == FOREVER else fault.times
            endless[fault.action] += fault.times == FOREVER
        for action, times in planned.items():
            if fired[action] < times or fired[action] > times and not endless[action]:
                raise RuntimeError(f"{action} fired {fired[action]} times, not {times}: {log}")
        if any(entry["upstream_failed"] for entry in log):
            raise RuntimeError(f"a request did not get through to the services: {log}")
        if any(entry["fault"] in SIGNALS and not entry["signalled"] for entry in log):
            raise RuntimeError(f"a signal reached no worker: {log}")
        return log

    def run(
        self,
        variant: Variant,
        mode: Mode,
        *faults: Fault,
        order: dict | None = None,
        token: str | None = None,
        **settings: float,
    ) -> tuple[Outcome, dict[str, list[dict]]]:
        """One supervised run under these faults: what it claims, and the ledger of its order.

        Pass your own `token`, a new one, to read its log() afterwards.
        """
        token = token or uuid.uuid4().hex
        order = order or new_order()
        self.plan(token, *faults)
        outcome = supervise(variant, mode, order, token, replace(self.settings, **settings))
        self.settle(token, *faults)
        return outcome, self.ledger(order["po_id"])


def new_order() -> dict:
    return {"po_id": f"PO-{uuid.uuid4().hex[:12]}", "sku": "WIDGET"}


@contextmanager
def environment(
    dsn: str, schema: str = "blackbox", ollama: str | None = None
) -> Iterator[Environment]:
    """Services and proxy on free ports of this process, with an empty ledger.

    With `ollama`, the URL of one, it is the primary model provider instead of the scripted model.

    In the main thread it also turns a SIGTERM into SystemExit, unless the program handles that
    signal itself, so that no supervise() in this process leaves a worker behind.
    """
    with (
        _sigterm_as_exit(),
        _serve(create_app()) as services_url,
        _serve(create_proxy(services_url, ollama)) as proxy_url,
    ):
        settings = Settings(proxy_url, dsn, schema)
        CheckpointRuntime.migrate(settings)
        yield Environment(services_url, settings)


@contextmanager
def _sigterm_as_exit() -> Iterator[None]:
    # Here, and not in supervise(), which mostly runs in threads: Python only lets the main one
    # set a handler, and only raises there. The event is what reaches the others.
    in_main = threading.current_thread() is threading.main_thread()
    if not in_main or signal.getsignal(signal.SIGTERM) is not signal.SIG_DFL:
        yield
        return

    def terminate(signum, frame):
        signal.signal(signum, signal.SIG_IGN)  # a second one must not cut the cleanup short
        _terminated.set()
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)


@contextmanager
def _serve(app) -> Iterator[str]:
    with socket.create_server(("127.0.0.1", 0)) as sock:
        config = uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=1)
        server = uvicorn.Server(config)
        # A daemon, or a second Ctrl-C, which skips the finally below, would hang the exit.
        thread = threading.Thread(target=server.run, args=([sock],), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join()
