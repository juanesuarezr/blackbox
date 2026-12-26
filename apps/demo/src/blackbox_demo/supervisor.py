"""Restarts workers until one finishes, and the environment they run in.

Rules, the same for every variant:

- A worker that dies or exits with FAILED is restarted at once, up to `max_restarts` times.
- TRY_LATER means that nothing failed but the work cannot go on yet: the lease of a dead worker
  has not expired, another run is doing the same payment, or Postgres is away. The supervisor
  starts another worker after RETRY_PAUSE, and this does not count as a restart.
- DONE and NEEDS_HUMAN end the supervision. So does `deadline_s`, which covers everything and
  kills the worker.
- The result is what the worker claims. The supervisor never looks at the ledger.
"""

import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, replace

import httpx
import uvicorn

from blackbox_faults.plan import Fault, FaultPlan
from blackbox_faults.proxy import create_proxy

from .runtimes import CheckpointRuntime, Mode, Settings, Variant
from .services import create_app
from .worker import CONFIG, DONE, NEEDS_HUMAN, TRY_LATER

RETRY_PAUSE = 0.2
SIGNALS = ("kill_before", "kill_after", "stop_after", "clear_context")


@dataclass(frozen=True)
class Outcome:
    """What the variant claims. Times are Unix times, as in the log of the proxy."""

    claimed_success: bool
    needs_human: bool
    restarts: int  # after a crash or a failure, not after TRY_LATER
    started_at: float
    ended_at: float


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
    while True:
        code = _run_worker(config, settings.proxy_url, give_up_at, on_worker)
        if code in (DONE, NEEDS_HUMAN):
            break
        if code == TRY_LATER:
            time.sleep(RETRY_PAUSE)
        elif restarts < max_restarts:
            restarts += 1
        else:
            break
        if time.monotonic() >= give_up_at:
            break
    return Outcome(code == DONE, code == NEEDS_HUMAN, restarts, started_at, time.time())


def _run_worker(config: dict, proxy_url: str, give_up_at: float, on_worker) -> int:
    worker = subprocess.Popen(
        [sys.executable, "-m", "blackbox_demo.worker"],
        stdin=subprocess.PIPE,
        bufsize=0,
        env=os.environ | {CONFIG: json.dumps(config), "NO_PROXY": "127.0.0.1"},
    )
    with worker:
        try:
            # Registered before it can send anything, or a fault could not signal it.
            _call("POST", f"{proxy_url}/_faults/{config['token']}/pid", json={"pid": worker.pid})
            on_worker(worker)
            with suppress(BrokenPipeError):  # already dead: its exit code tells
                worker.stdin.write(b"go\n")
            return worker.wait(max(0, give_up_at - time.monotonic()))
        except subprocess.TimeoutExpired:
            return -signal.SIGKILL
        finally:
            worker.kill()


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
        _call("PUT", f"{self.settings.proxy_url}/_faults/{token}", content=plan.model_dump_json())

    def log(self, token: str) -> list[dict]:
        return _call("GET", f"{self.settings.proxy_url}/_faults/{token}/log").json()

    def ledger(self, po_id: str) -> dict[str, list[dict]]:
        return _call("GET", f"{self.services_url}/ledger/{po_id}").json()

    def settle(self, token: str, *faults: Fault, timeout: float = 15) -> list[dict]:
        """Wait for late deliveries and freezes, which can outlive the run. Returns the log.

        Raises RuntimeError if one of these faults did not really happen.
        """
        give_up_at = time.monotonic() + timeout
        log = self.log(token)
        while any(entry["duration_ms"] is None for entry in log):
            if time.monotonic() >= give_up_at:
                raise RuntimeError(f"requests of {token} are still in progress: {log}")
            time.sleep(0.05)
            log = self.log(token)
        for fault in faults:
            if not any(
                entry["fault"] == fault.action and re.search(fault.match, entry["path"])
                for entry in log
            ):
                raise RuntimeError(f"{fault} never fired: {log}")
        if any(entry["fault"] in SIGNALS and not entry["signalled"] for entry in log):
            raise RuntimeError(f"a signal reached no worker: {log}")
        return log

    def run(
        self,
        variant: Variant,
        mode: Mode,
        *faults: Fault,
        order: dict | None = None,
        **settings: float,
    ) -> tuple[Outcome, dict[str, list[dict]]]:
        """One supervised run under these faults: what it claims, and the ledger of its order."""
        token = uuid.uuid4().hex
        order = order or new_order()
        self.plan(token, *faults)
        outcome = supervise(variant, mode, order, token, replace(self.settings, **settings))
        self.settle(token, *faults)
        return outcome, self.ledger(order["po_id"])


def new_order() -> dict:
    return {"po_id": f"PO-{uuid.uuid4().hex[:12]}", "sku": "WIDGET"}


@contextmanager
def environment(dsn: str, schema: str = "blackbox") -> Iterator[Environment]:
    """Services and proxy on free ports of this process, with an empty ledger."""
    with _serve(create_app()) as services_url, _serve(create_proxy(services_url)) as proxy_url:
        settings = Settings(proxy_url, dsn, schema)
        CheckpointRuntime.migrate(settings)
        yield Environment(services_url, settings)


@contextmanager
def _serve(app) -> Iterator[str]:
    with socket.create_server(("127.0.0.1", 0)) as sock:
        config = uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=1)
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, args=([sock],))
        thread.start()
        try:
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join()
