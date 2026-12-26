"""Turns ordinary functions into agents and tools whose runs survive a crash."""

import functools
import inspect
import json
import logging
import math
import os
import re
import signal
import socket
import sys
import threading
import time
import traceback
import typing
import warnings
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import TypeAdapter
from pydantic_core import to_jsonable_python

from blackbox_engine.executor import Executor
from blackbox_engine.recovery import ToolSpec
from blackbox_engine.store import Store
from blackbox_engine.types import Halt, Lease, RunStatus, StoreUnavailable
from blackbox_policy import Policy

from .models import SPEC, ModelProvider, complete

T = TypeVar("T")

POLL = 0.5  # seconds between two looks for work
UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}

log = logging.getLogger("blackbox")


class InvalidResult(Exception):
    """The call succeeded and is recorded, but its result does not fit the return annotation."""


@dataclass(frozen=True)
class RunResult:
    """Where a run stands. `result` is what the agent returned, as JSON, once COMPLETED."""

    run_id: str
    status: RunStatus
    result: Any


class _Execution:
    """One pass of the agent through its run. Hands out positions in the order of the calls."""

    def __init__(self, executor: Executor):
        self._executor = executor
        self._busy = False
        self._handling = sys.exception()  # by whoever started the run: not our business
        self.position = 0
        self.stopped: BaseException | None = None

    def call(self, perform: Callable[[Executor, int], T]) -> T:
        if self.stopped is not None:
            raise self.stopped  # the agent swallowed it
        # Cleaning up after an interruption: a replay would not make this call here.
        error = sys.exception()
        while error is not None and error is not self._handling:
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                self.stopped = error
                raise error
            error = error.__context__
        if self._busy:
            # A replay would not repeat it, and every later position would shift.
            raise RuntimeError("a wrapped call cannot be made inside another one or in parallel")
        position = self.position
        self.position += 1
        self._busy = True
        try:
            return perform(self._executor, position)
        except Exception:
            raise
        except BaseException as stop:
            self.stopped = stop
            raise
        finally:
            self._busy = False


_current: ContextVar[_Execution | None] = ContextVar("blackbox_execution", default=None)


def _execution(name: str) -> _Execution:
    execution = _current.get()
    if execution is None:
        raise RuntimeError(f"{name} was called outside a run; use Blackbox.start(agent, input)")
    return execution


class Blackbox:
    """Runs agents whose external actions are journaled in Postgres.

    After a crash the agent function runs again from the start, and every wrapped call that has
    an outcome returns it from the journal instead of happening again. So the code outside
    wrapped calls must be deterministic: given the same input and the same results, it must
    make the same calls in the same order. Read data through a read tool, call models with
    model(), and get the time, random values and the like through step(). Anything else ends
    the run as NONDETERMINISTIC when a replay does not match.

    Wrapped calls are synchronous and one at a time. When a run has to stop, they raise a Halt,
    a BaseException. An agent that swallows it gets it again from every later call. A call made
    while handling a KeyboardInterrupt or SystemExit, as in a `finally`, raises that instead.

    Runs cannot be nested: an agent calls another agent as a plain function.

    `lease_ttl` is how long a dead worker's run stays unavailable to others. The tables are
    created on first use.
    """

    def __init__(
        self,
        dsn: str,
        policy: str | Path | None = None,
        lease_ttl: float = 10,
        schema: str = "blackbox",
    ):
        if not lease_ttl > 0:
            raise ValueError("lease_ttl must be positive")
        self._dsn = dsn
        self._schema = schema
        self._ttl = lease_ttl
        self._policy = None if policy is None else Policy.from_yaml(policy)
        self._owner = f"{socket.gethostname()}:{os.getpid()}"
        self._store = Store(dsn, schema)
        self._migrated = False
        self._agents: dict[str, Callable] = {}
        self._tools: dict[str, Callable] = {}

    # Declaring

    def agent(self, fn: Callable[[dict], Any]) -> Callable[[dict], Any]:
        """Register a function that takes the input of a run. Its name identifies it in the
        journal, so a renamed agent cannot resume its old runs. Returns it unchanged."""
        _register(self._agents, fn)
        return fn

    def tool(
        self,
        *,
        effect: Literal["read", "write"],
        key: Callable[[dict], str] | None = None,
        idempotent: bool = False,
        key_retention: float | str = "24h",
        lookup: Callable[[str], Any | None] | None = None,
        settles_within: float | str | None = None,
        spend: Callable[[dict], Decimal] | None = None,
        redact: Iterable[str] = (),
    ) -> Callable[[Callable[..., T]], Callable[..., T]]:
        """Make a function a journaled external call. ToolSpec explains the capabilities.

        `key` gets the arguments, defaults included, and names the business action: the same
        key never happens twice, in any run. If the function has an `idempotency_key` parameter,
        it receives the key to send to the provider, or None in a read. `lookup` gets that same
        key. Durations are seconds, or text such as "500ms", "5s", "10m" or "24h".

        Arguments must be JSON. A result is stored as JSON and, if the function has a return
        annotation, rebuilt from it with Pydantic, the first time as in a replay. `redact` hides
        those arguments in the journal, but not in the input or the result of the run.

        An exception of the function never reaches the agent as such. A read is retried, and a
        write is recovered as its capabilities allow; if it definitely failed, the agent gets
        ToolFailed with the original error as text, the first time as in a replay.

        The original function stays available as `__wrapped__`.
        """
        if effect not in ("read", "write"):
            raise ValueError(f"effect must be 'read' or 'write', not {effect!r}")
        if isinstance(redact, str):
            raise TypeError("redact must be a collection of names, not a string")
        options = {
            "effect": effect,
            "key": key,
            "idempotent": idempotent,
            "key_retention": _seconds(key_retention),
            "lookup": lookup and (lambda provider_key: _jsonable(lookup(provider_key))),
            "settles_within": None if settles_within is None else _seconds(settles_within),
            "spend": spend,
            "redact": frozenset(redact),
        }

        def decorate(fn: Callable[..., T]) -> Callable[..., T]:
            name = fn.__name__
            signature = inspect.signature(fn)
            named = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
            if any(p.kind not in named for p in signature.parameters.values()):
                raise TypeError(f"{name}: every parameter of a tool must have a name")
            takes_key = "idempotency_key" in signature.parameters
            signature = signature.replace(
                parameters=[p for n, p in signature.parameters.items() if n != "idempotency_key"]
            )
            hints = typing.get_type_hints(fn, include_extras=True)
            returns = TypeAdapter(hints["return"]) if "return" in hints else None
            if name == SPEC.name:
                raise ValueError("'model' is the name of model calls in policies and the journal")
            _register(self._tools, fn)
            if effect == "write" and key is None:
                warnings.warn(
                    f"{name} writes without a key: a crash will not repeat it, but another run"
                    " or an agent that asks twice will",
                    stacklevel=2,
                )

            def send(args: dict, idempotency_key: str | None) -> Any:
                if takes_key:
                    args = args | {"idempotency_key": idempotency_key}
                return _jsonable(fn(**args))

            spec = ToolSpec(name, send, **options)

            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                def perform(executor: Executor, position: int) -> Any:
                    bound = signature.bind(*args, **kwargs)
                    bound.apply_defaults()
                    return executor.call(spec, bound.arguments, position)

                result = _execution(name).call(perform)
                if returns is None:
                    return result
                try:
                    return returns.validate_json(json.dumps(result))
                except Exception as error:
                    raise InvalidResult(
                        f"{name} succeeded and is recorded, but returned something else than"
                        f" its annotation: {error}"
                    ) from error

            wrapper.blackbox_spec = spec
            return wrapper

        return decorate

    # Inside a run

    def step(self, name: str, fn: Callable[[], T]) -> T:
        """Record the value of a local, nondeterministic source, such as the time or a random one.

        The value must be JSON. It runs once: an error is recorded too, and raises ToolFailed
        now and in a replay. A crash before the value is stored runs it again, so an external
        action belongs in a tool.
        """
        spec = ToolSpec(name, lambda args, key: fn(), "read")

        def perform(executor: Executor, position: int) -> T:
            call = executor.open(spec, {}, position)
            if not call.recorded:
                try:
                    value = fn()
                except Exception as error:
                    executor.record(call, "call_failed", error=call.describe(error))
                else:
                    value = json.loads(json.dumps(value, allow_nan=False))
                    executor.record(call, "call_committed", result=value, source="call")
            return executor.call(spec, {}, position)  # only reads what is recorded

        return _execution(f"step {name!r}").call(perform)

    def model(
        self,
        providers: list[ModelProvider],
        messages: list[dict],
        validate: Callable[[dict], T],
    ) -> T:
        """Ask for a JSON object and return what `validate` makes of it.

        Tries the providers in order, moving on after a failed request or two invalid answers:
        those that are not a JSON object, or that make `validate` raise. ModelsExhausted means
        that all of them failed. The answer is stored before it is returned, and a replay only
        runs `validate` on it again, so `validate` must be deterministic.

        A provider that does not report `usage` is recorded as costing 0, so a policy limit on
        the model cost cannot act on it.
        """
        return _execution("model").call(
            lambda executor, position: complete(executor, position, providers, messages, validate)
        )

    # Runs

    def start(
        self, agent: Callable, input: dict, run_id: str | None = None, labels: dict | None = None
    ) -> RunResult:
        """Run the agent and return where the run stands when it stops.

        With the run_id of an existing run it returns that run, resuming it first if nobody is
        working on it, so repeating a start is safe. Raises RunConflict if that run has another
        agent or input. A run that is PENDING, RUNNING or WAITING_OPERATION on return goes on
        in another worker, or when someone resumes it.

        Raises StoreUnavailable, a BaseException, if Postgres fails. The run may exist: only a
        start with your own run_id can be repeated.
        """
        name = getattr(agent, "__name__", None)
        if self._agents.get(name) is not agent:
            raise ValueError(f"{name} is not an agent of this Blackbox")
        run_id = self._ready().create_run(name, input, run_id, labels)
        return self.resume(run_id) or self._outcome(run_id)

    def resume(self, run_id: str) -> RunResult | None:
        """Continue a run. None if it is finished, paused or held by another worker.

        Raises KeyError if it does not exist.
        """
        name = self._ready().get_run(run_id).agent
        if name not in self._agents:
            raise ValueError(f"run {run_id!r} belongs to agent {name!r}, which is not registered")
        lease = self._store.claim(self._owner, self._ttl, run_id)
        return self._execute(lease) if lease else None

    def work(self, once: bool = False) -> None:
        """Run whatever the registered agents have pending or abandoned, one run at a time.

        In the main thread, SIGTERM or SIGINT let the current run finish and then return; a
        second one acts as usual. With `once`, return after at most one run.

        An agent that raises SystemExit fails its run, as any worker would exit in turn. If it
        interrupted a write it does stop this worker, and the next one resolves the doubt.
        """
        if not self._agents:
            raise ValueError("no agent is registered")
        stopping = False

        def stop(number, frame):
            nonlocal stopping
            stopping = True
            signal.signal(number, previous[number])

        previous = {}
        if threading.current_thread() is threading.main_thread():
            previous = {n: signal.getsignal(n) for n in (signal.SIGTERM, signal.SIGINT)}
        try:
            for number in previous:
                signal.signal(number, stop)
            while not stopping:
                lease = None
                try:
                    lease = self._ready().claim(self._owner, self._ttl, agents=list(self._agents))
                    if lease is not None:
                        log.info("run %s: %s", lease.run_id, self._execute(lease, lambda: not stopping).status)
                except StoreUnavailable as error:
                    if once:
                        raise
                    lease = None
                    log.warning("store unavailable, trying again: %s", error)
                if once:
                    return
                if lease is None:
                    time.sleep(POLL)
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)

    def _ready(self) -> Store:
        if _current.get() is not None:
            # The outcome of the inner run would not be in the journal of the outer one.
            raise RuntimeError("runs cannot be nested: call the other agent as a plain function")
        if not self._migrated:
            self._store.migrate()
            self._migrated = True
        return self._store

    def _outcome(self, run_id: str) -> RunResult:
        run = self._store.get_run(run_id)
        return RunResult(run_id, run.status, run.result)

    def _execute(self, lease: Lease, exit_fails: Callable[[], bool] = lambda: False) -> RunResult:
        """`exit_fails` tells whether a SystemExit is the agent's own, and so fails the run."""
        done = threading.Event()
        heartbeats = threading.Thread(
            target=self._keep_alive,
            args=(lease, done),
            name=f"blackbox-heartbeat-{lease.run_id}",
            daemon=True,
        )
        heartbeats.start()
        try:
            self._run(lease, exit_fails)
        except StoreUnavailable:
            raise
        except Halt as halt:
            log.info("run %s stopped: %s", lease.run_id, halt)
        finally:
            done.set()
            heartbeats.join(self._ttl)  # it may be stuck connecting; it is harmless by now
        return self._outcome(lease.run_id)

    def _keep_alive(self, lease: Lease, done: threading.Event) -> None:
        store = Store(self._dsn, self._schema)
        try:
            while not done.wait(self._ttl / 3):
                try:
                    store.heartbeat(lease, self._ttl)
                except StoreUnavailable:
                    pass  # it may be back before the lease expires
        except Halt:
            pass  # the lease is lost, or the run just ended: the store fences the main thread
        finally:
            store.close()

    def _run(self, lease: Lease, exit_fails: Callable[[], bool]) -> None:
        store = self._store
        run = store.get_run(lease.run_id)
        execution = _Execution(Executor(store, self._policy, lease))
        result = failure = None
        token = _current.set(execution)
        try:
            result = to_jsonable_python(self._agents[run.agent](run.input), round_trip=True)
            json.dumps(result, allow_nan=False)
        except (Exception, SystemExit) as raised:
            failure = raised
        finally:
            _current.reset(token)
        stopped = execution.stopped
        if stopped is None and isinstance(failure, SystemExit):
            stopped = failure
        if stopped is not None and not (isinstance(stopped, SystemExit) and exit_fails()):
            raise stopped
        events = store.events(lease.run_id)
        if stopped is not None:
            if events[-1].type in ("call_started", "call_unknown"):
                raise stopped  # a finished run would hide that this write is in doubt
            failure = stopped
        status, error = RunStatus.COMPLETED, None
        if failure is not None:
            status, result = RunStatus.FAILED, None
            error = "".join(traceback.format_exception_only(failure)).strip()
        journaled = [e.position for e in events if e.position is not None]
        if max(journaled, default=-1) >= execution.position:
            ending = f"raised {error}" if error else "returned"
            status, result = RunStatus.NONDETERMINISTIC, None
            error = (
                f"position {execution.position}: the agent {ending},"
                f" but the journal has calls up to position {max(journaled)}"
            )
        store.finish(lease, status, result, error)


def _register(registry: dict[str, Callable], fn: Callable) -> None:
    name = fn.__name__
    lazy = (inspect.iscoroutinefunction, inspect.isgeneratorfunction, inspect.isasyncgenfunction)
    if any(is_lazy(fn) for is_lazy in lazy):  # calling it would do nothing yet
        raise TypeError(f"{name}: agents and tools must be plain synchronous functions")
    known = registry.setdefault(name, fn)
    # The same definition may run again, as in a notebook or a function that declares tools.
    if (known.__module__, known.__qualname__) != (fn.__module__, fn.__qualname__):
        raise ValueError(f"{name!r} is already registered for another function")
    registry[name] = fn


def _jsonable(result: Any) -> Any:
    try:
        return to_jsonable_python(result, round_trip=True)
    except Exception:
        return result  # the call did happen: let the executor record it as not serializable


def _seconds(duration: float | str) -> float:
    if isinstance(duration, str):
        match = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)", duration)
        if match is None:
            raise ValueError(f"invalid duration {duration!r}: use seconds or text such as '5s'")
        return float(match[1]) * UNITS[match[2]]
    if not (math.isfinite(duration) and duration >= 0):
        raise ValueError(f"invalid duration {duration!r}")
    return duration
