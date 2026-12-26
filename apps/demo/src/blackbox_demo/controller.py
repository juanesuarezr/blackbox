"""The live demo: the same order, provider and fault for an agent without and with BLACKBOX.

    docker compose up -d --wait postgres
    uv run python -m blackbox_demo.controller

It serves the dashboard of blackbox_dashboard with these routes added. See docs/api.md.

One demo runs at a time. A run that pauses for a human stops counting as running. Once somebody
decides, by whatever means, the controller itself starts a worker to continue it, when no other
demo is running. Demos and ledgers live in memory: they do not survive this process.

If the Ollama at BLACKBOX_OLLAMA has BLACKBOX_MODEL when this starts, that is the main model and
the scripted one the fallback. Otherwise, or with BLACKBOX_OLLAMA empty, both are the scripted one.
"""

import asyncio
import logging
import os
import subprocess
import threading
import uuid
from contextlib import ExitStack, asynccontextmanager
from dataclasses import asdict, dataclass, field, replace
from typing import Literal, get_args

import httpx
import psycopg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from blackbox import RunStatus, StoreUnavailable
from blackbox_dashboard.app import Json, main
from blackbox_engine.store import Store
from blackbox_faults.plan import FOREVER, Fault

from .runtimes import MODEL, Mode
from .supervisor import Environment, Outcome, environment, new_order, supervise

LATENCY_MS = 600  # injected before every request, to make it visible
# A request must fit in client_timeout with that latency, and settles_within is twice that, as
# Settings asks. A payment held by the proxy when its worker is killed arrives well before.
SETTINGS = {"client_timeout": 2.0, "settles_within": 4.0, "lease_ttl": 2.0}
DEADLINE = 90  # seconds; every kill by hand adds a whole run of the direct agent
# Without a GPU, a 3B model took 22 s to answer on a fast laptop, and Ollama can make the two agents
# take turns.
OLLAMA_SETTINGS = {"model_timeout": 120.0}
OLLAMA_DEADLINE = 900
EXTRA_ROUNDS = 3  # supervisions of a run that can go on, without a human in between
POLL = 0.3

FAULTS = {
    "kill": Fault(match="payments", action="kill_after"),
    "drop_response": Fault(match="payments", action="drop_response"),
    "model_down": Fault(match="models/primary", action="error_503", times=FOREVER),
}
Contender = Literal["direct", "blackbox"]
PAUSED = (RunStatus.NEEDS_HUMAN, RunStatus.WAITING_APPROVAL)
ENDED = (None, RunStatus.FAILED, RunStatus.NONDETERMINISTIC)  # None: there is no such run

log = logging.getLogger(__name__)


class StartDemo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Mode
    fault: Literal["kill", "drop_response", "model_down"] | None = None


@dataclass
class Lane:
    """One agent of a demo. `token` is its token at the proxy, and its run id in BLACKBOX."""

    variant: Contender
    order: dict
    token: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: Literal["running", "needs_human", "completed", "failed"] = "running"
    outcome: Outcome | None = None
    worker: subprocess.Popen | None = None
    thread: threading.Thread | None = None


@dataclass(frozen=True)
class Demo:
    mode: Mode
    fault: str | None
    lanes: list[Lane]


class _Closing(Exception):
    """Raised at a supervisor to make it kill its worker and leave."""


class Controller:
    def __init__(self, dsn: str, schema: str, ollama: str | None, model: str):
        self._dsn, self._schema, self._ollama, self.model = dsn, schema, ollama, model
        self._settings = SETTINGS | (OLLAMA_SETTINGS if ollama else {})
        self._store = Store(dsn, schema)
        self._lock = threading.Lock()  # over everything below, and every Lane
        self._closing = threading.Event()
        self._resources = ExitStack()
        self._env: Environment | None = None
        # shortcut: kept until exit, as the proxy keeps its logs; fine for a demo.
        self._demos: dict[str, Demo] = {}

    def start(self, mode: Mode, fault: str | None) -> dict:
        """Raises StoreUnavailable, having started nothing, if Postgres is away."""
        with self._lock:
            if self._closing.is_set() or self._running():
                raise HTTPException(409, "a demo is already running")
            self._store.migrate()  # also tells whether Postgres is there before starting anything
            if self._env is None:
                self._env = self._resources.enter_context(
                    environment(self._dsn, self._schema, self._ollama)
                )
            order = new_order()
            # The ledger only knows purchase orders, so each agent needs its own number.
            lanes = [
                Lane(variant, order | {"po_id": f"{order['po_id']}-{variant}"})
                for variant in get_args(Contender)
            ]
            for lane in lanes:
                faults = [FAULTS[fault]] if fault else []
                self._env.plan(lane.token, *faults, latency_ms=LATENCY_MS)
            token, demo = uuid.uuid4().hex, Demo(mode, fault, lanes)
            self._demos[token] = demo
            for lane in lanes:
                lane.thread = threading.Thread(target=self._drive, args=(demo, lane), daemon=True)
                lane.thread.start()
        return {"token": token, **self._describe(demo)}

    def kill(self) -> list[Contender]:
        """SIGKILL the live workers. Popen never signals a pid that was already reaped."""
        killed = []
        with self._lock:
            for lane in self._lanes():
                if lane.worker is not None and lane.worker.poll() is None:
                    lane.worker.kill()
                    killed.append(lane.variant)
        return killed

    def show(self, token: str) -> dict:
        """Raises KeyError if there is no such demo."""
        with self._lock:
            demo = self._demos[token]
            shown = self._describe(demo)
        for lane in demo.lanes:
            shown["agents"][lane.variant] |= {
                "log": self._env.log(lane.token),
                "ledger": self._env.ledger(lane.order["po_id"]),
            }
        return {"token": token, **shown}

    def close(self) -> None:
        """Kill every worker, wait for the supervisors, and only then stop what they use."""
        with self._lock:
            self._closing.set()
        self.kill()
        for lane in self._lanes():
            lane.thread.join()
        self._resources.close()
        self._store.close()

    def _lanes(self) -> list[Lane]:
        return [lane for demo in self._demos.values() for lane in demo.lanes]

    def _running(self) -> bool:
        return any(lane.status == "running" for lane in self._lanes())

    def _describe(self, demo: Demo) -> dict:
        return {
            "mode": demo.mode,
            "fault": demo.fault,
            "model": self.model,
            "injected_latency_ms": LATENCY_MS,
            "settings": self._settings,
            "agents": {
                lane.variant: {
                    "order": lane.order,
                    "run_id": lane.token if lane.variant == "blackbox" else None,
                    "status": lane.status,
                    "outcome": lane.outcome and asdict(lane.outcome),
                }
                for lane in demo.lanes
            },
        }

    def _drive(self, demo: Demo, lane: Lane) -> None:
        """Supervise a lane, again after each human decision, until it ends."""
        settings = replace(self._env.settings, model=self.model, **self._settings)
        previous = None
        rounds = 0
        try:
            while True:
                outcome = supervise(
                    lane.variant,
                    demo.mode,
                    lane.order,
                    lane.token,
                    settings,
                    deadline_s=OLLAMA_DEADLINE if self._ollama else DEADLINE,
                    on_worker=lambda worker: self._register(lane, worker),
                )
                # Its last worker may have died after changing the run, so the journal decides.
                run = None
                if lane.variant == "blackbox" and not outcome.claimed_success:
                    run = self._run_status(lane)
                    if run in PAUSED:
                        outcome = replace(outcome, needs_human=True)
                if previous is not None:
                    outcome = _join(previous, outcome)
                previous = outcome
                if run in PAUSED:
                    with self._lock:
                        lane.status, lane.outcome = "needs_human", outcome
                    if self._wait_for_decision(lane):
                        rounds = 0
                        continue
                elif run not in ENDED and rounds < EXTRA_ROUNDS:
                    rounds += 1
                    continue
                with self._lock:
                    lane.status = "completed" if outcome.claimed_success else "failed"
                    lane.outcome = outcome
                return
        except _Closing:
            pass
        except Exception:
            log.exception("the supervisor of %s failed", lane.token)
        finally:
            with self._lock:
                if lane.status == "running":
                    lane.status = "failed"

    def _register(self, lane: Lane, worker: subprocess.Popen) -> None:
        with self._lock:
            if self._closing.is_set():
                raise _Closing
            lane.worker = worker

    def _run_status(self, lane: Lane) -> RunStatus | None:
        """None if the run was never created, or this is closing. Waits for Postgres."""
        while True:
            try:
                return self._store.get_run(lane.token).status
            except KeyError:
                return None
            except StoreUnavailable:
                if self._closing.wait(POLL):
                    return None

    def _wait_for_decision(self, lane: Lane) -> bool:
        """True once the run can go on, with the lane running again. False if it never will.

        shortcut: each undecided demo keeps this thread polling, fine for one person's demo.
        """
        while not self._closing.wait(POLL):
            status = self._run_status(lane)
            if status is None:  # its database was wiped: a new run would pay again
                return False
            if status not in PAUSED:
                with self._lock:
                    if not self._running():
                        lane.status, lane.outcome = "running", None
                        return True
        return False


def _join(first: Outcome, then: Outcome) -> Outcome:
    """One outcome of two supervisions. Going on after a human decided is not a restart."""
    restarts = first.restarts + then.restarts + (not first.needs_human)
    return replace(
        then,
        restarts=restarts,
        started_at=first.started_at,
        exit_codes=first.exit_codes + then.exit_codes,
    )


def find_ollama() -> tuple[str | None, str]:
    """The URL of an Ollama that has the configured model, and that model. Or None and the script."""
    url = os.environ.get("BLACKBOX_OLLAMA", "http://127.0.0.1:11434")
    model = os.environ.get("BLACKBOX_MODEL", "qwen2.5:3b")
    if url:
        try:
            response = httpx.get(f"{url.rstrip('/')}/api/tags", timeout=3, trust_env=False)
            names = [found["name"] for found in response.raise_for_status().json()["models"]]
            if model in names:
                print(f"Main model: {model}, at {url}", flush=True)
                return url, model
            reason = f"{url} does not have {model}"
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError) as error:
            reason = f"no Ollama at {url}: {error}"
    else:
        reason = "BLACKBOX_OLLAMA is empty"
    print(f"Main model: {MODEL}, a script ({reason})", flush=True)
    return None, MODEL


def create_router(
    dsn: str, schema: str = "blackbox", ollama: str | None = None, model: str = MODEL
) -> APIRouter:
    controller = Controller(dsn, schema, ollama, model)

    @asynccontextmanager
    async def lifespan(_):
        yield
        await asyncio.to_thread(controller.close)

    router = APIRouter(prefix="/api/demo", lifespan=lifespan)

    @router.get("")
    def describe() -> Json:
        return Json({"model": controller.model})

    @router.post("/start")
    def start(body: StartDemo) -> Json:
        try:
            return Json(controller.start(body.mode, body.fault))
        except (StoreUnavailable, psycopg.OperationalError):
            raise HTTPException(503, "the database is unavailable") from None

    @router.post("/kill")
    def kill() -> Json:
        return Json({"killed": controller.kill()})

    @router.get("/{token}")
    def show(token: str) -> Json:
        try:
            return Json(controller.show(token))
        except KeyError:
            raise HTTPException(404, "not found") from None

    return router


if __name__ == "__main__":
    main(lambda dsn, schema: create_router(dsn, schema, *find_ollama()))
