"""The live demo: the same order, provider and fault for an agent without and with BLACKBOX.

    docker compose up -d --wait
    uv run python -m blackbox_demo.controller

It serves the dashboard of blackbox_dashboard with these routes added. See docs/api.md.

One demo runs at a time. A run that pauses for a human stops counting as running. Once somebody
decides, by whatever means, the controller itself starts a worker to continue it, when no other
demo is running. Demos and ledgers live in memory: they do not survive this process.
"""

import asyncio
import logging
import subprocess
import threading
import uuid
from contextlib import ExitStack, asynccontextmanager
from dataclasses import asdict, dataclass, field, replace
from typing import Literal, get_args

import psycopg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from blackbox import RunStatus, StoreUnavailable
from blackbox_dashboard.app import Json, main
from blackbox_engine.store import FINAL, Store
from blackbox_faults.plan import FOREVER, Fault

from .runtimes import Mode
from .supervisor import Environment, Outcome, environment, new_order, supervise

LATENCY_MS = 600  # injected before every request, to make it visible
# A request must fit in client_timeout with that latency, and settles_within is twice that, as
# Settings asks. A payment held by the proxy when its worker is killed arrives well before.
SETTINGS = {"client_timeout": 2.0, "settles_within": 4.0, "lease_ttl": 2.0}
DEADLINE = 90  # seconds; every kill by hand adds a whole run of the direct agent
POLL = 0.3

FAULTS = {
    "kill": Fault(match="payments", action="kill_after"),
    "drop_response": Fault(match="payments", action="drop_response"),
    "model_down": Fault(match="models/primary", action="error_503", times=FOREVER),
}
Contender = Literal["direct", "blackbox"]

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
    def __init__(self, dsn: str, schema: str):
        self._dsn, self._schema = dsn, schema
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
                self._env = self._resources.enter_context(environment(self._dsn, self._schema))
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
            "injected_latency_ms": LATENCY_MS,
            "settings": SETTINGS,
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
        settings = replace(self._env.settings, **SETTINGS)
        previous = None
        try:
            while True:
                outcome = supervise(
                    lane.variant,
                    demo.mode,
                    lane.order,
                    lane.token,
                    settings,
                    deadline_s=DEADLINE,
                    on_worker=lambda worker: self._register(lane, worker),
                )
                if previous is not None:
                    restarts = previous.restarts + outcome.restarts
                    outcome = replace(outcome, restarts=restarts, started_at=previous.started_at)
                previous = outcome
                with self._lock:
                    lane.outcome = outcome
                    if not outcome.needs_human:
                        lane.status = "completed" if outcome.claimed_success else "failed"
                        return
                    lane.status = "needs_human"
                if not self._wait_for_decision(lane):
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

    def _wait_for_decision(self, lane: Lane) -> bool:
        """Whether the run can go on, in which case the lane is running again.

        shortcut: each undecided demo keeps this thread polling, fine for one person's demo.
        """
        while not self._closing.wait(POLL):
            try:
                status = self._store.get_run(lane.token).status
            except StoreUnavailable:
                continue
            if status in FINAL:  # NONDETERMINISTIC also asks for a human, but is the end
                return False
            if status == RunStatus.PENDING:
                with self._lock:
                    if not self._running():
                        lane.status, lane.outcome = "running", None
                        return True
        return False


def create_router(dsn: str, schema: str = "blackbox") -> APIRouter:
    controller = Controller(dsn, schema)

    @asynccontextmanager
    async def lifespan(_):
        yield
        await asyncio.to_thread(controller.close)

    router = APIRouter(prefix="/api/demo", lifespan=lifespan)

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
    main(create_router)
