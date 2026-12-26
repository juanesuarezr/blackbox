"""HTTP proxy that breaks requests on purpose, following a FaultPlan per run token.

Control API:
    PUT  /_faults/{token}      a FaultPlan; replaces the plan and restarts its counts
    POST /_faults/{token}/pid  {"pid": 123}; a worker this token may signal
    GET  /_faults/{token}/log  one entry per request, in arrival order

Clients send X-Run-Token, and X-Worker-Pid to say which registered worker is asking. Without a
registered pid a kill, stop or clear fault signals nobody; the rest of the fault still applies.

Without a `method`, a fault also hits and counts the status lookups on its path. Agent variants
make different numbers of lookups and retries, so give payment faults method="POST", and do not
compare variants with nth > 1 or times > 1 on payments.

In the log:
    status       what the client was sent; null if the connection was cut or it had already left
    signalled    whether a signal reached a live worker; false on a kill, stop or clear fault
                 means the planned fault did not happen (upstream down, worker gone, no valid pid)
    upstream_failed  whether the upstream broke a forwarded request, including the second copy of
                 duplicate_request: what the fault was meant to do may not have happened
    duration_ms  null while in progress, including a late delivery or a freeze

Run it with uvicorn in the process that starts the workers: only its descendants can be
registered. The control API has no authentication, so it refuses what a web page could send: a
Host that is not local, an Origin that is not its own, or a body that is not declared as JSON.
"""

import asyncio
import logging
import os
import re
import signal
import subprocess
import time
from collections import defaultdict
from contextlib import suppress
from pathlib import Path

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp

from .plan import Fault, FaultPlan

logger = logging.getLogger(__name__)

HOP_BY_HOP = {
    b"connection",
    b"keep-alive",
    b"proxy-authenticate",
    b"proxy-authorization",
    b"proxy-connection",
    b"te",
    b"trailer",
    b"transfer-encoding",
    b"upgrade",
}
OLLAMA_PREFIX = b"/models/primary/"


class Worker(BaseModel):
    pid: int = Field(gt=1, lt=2**31, strict=True)

    @field_validator("pid")
    @classmethod
    def _not_the_proxy(cls, pid: int) -> int:
        if pid == os.getpid():
            raise ValueError("the proxy cannot signal itself")
        return pid


class Run:
    def __init__(self):
        self.pids: set[int] = set()
        self.log: list[dict] = []
        self.set_plan(FaultPlan(faults=[]))

    def set_plan(self, plan: FaultPlan) -> None:
        self.plan = plan
        self.seen = [0] * len(plan.faults)

    def next_fault(self, method: str, path: str) -> Fault | None:
        fired = None
        for index, fault in enumerate(self.plan.faults):
            if fault.method in (None, method) and re.search(fault.match, path):
                self.seen[index] += 1
                if fired is None and fault.nth <= self.seen[index] < fault.nth + fault.times:
                    fired = fault
        return fired

    def signal(self, pid: int | None, signum: int) -> bool:
        """Signal a registered pid. False if no live process received it."""
        if pid not in self.pids:
            return False
        delivered = False
        with suppress(ProcessLookupError, PermissionError):
            if not _is_zombie(pid):
                os.kill(pid, signum)
                delivered = True
        if not delivered or signum == signal.SIGKILL:
            self.pids.discard(pid)  # dead: the OS may give this pid to an unrelated process
        return delivered


class _NotFromAWebPage:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        app = self.app
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            origin = headers.get("origin")
            media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
            if origin is not None and origin.partition("://")[2] != headers["host"]:
                app = JSONResponse({"detail": "requests from another origin are refused"}, 403)
            elif scope["method"] in ("PUT", "POST") and media_type != "application/json":
                app = JSONResponse({"detail": "the content type must be application/json"}, 415)
        await app(scope, receive, send)


def create_proxy(upstream: str, ollama: str | None = None) -> ASGIApp:
    # shortcut: plans and logs stay in memory until the proxy exits, fine for one benchmark.
    runs: defaultdict[str, Run] = defaultdict(Run)
    # No connection reuse: an idle connection closed by the upstream would be an unplanned fault.
    client = httpx.AsyncClient(
        trust_env=False, limits=httpx.Limits(max_connections=None, max_keepalive_connections=0)
    )

    async def put_plan(request: Request) -> Response:
        try:
            plan = FaultPlan.model_validate_json(await request.body())
        except ValidationError as error:
            return _invalid(error)
        runs[request.path_params["token"]].set_plan(plan)
        return Response(status_code=204)

    async def register_pid(request: Request) -> Response:
        try:
            worker = Worker.model_validate_json(await request.body())
        except ValidationError as error:
            return _invalid(error)
        if not await asyncio.to_thread(_is_descendant, worker.pid):
            return JSONResponse({"detail": "this proxy's process did not start that pid"}, 422)
        runs[request.path_params["token"]].pids.add(worker.pid)
        return Response(status_code=204)

    async def get_log(request: Request) -> Response:
        return JSONResponse(runs[request.path_params["token"]].log)

    control = Starlette(
        routes=[
            Route("/_faults/{token}", put_plan, methods=["PUT"]),
            Route("/_faults/{token}/pid", register_pid, methods=["POST"]),
            Route("/_faults/{token}/log", get_log, methods=["GET"]),
        ],
        middleware=[
            Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"]),
            Middleware(_NotFromAWebPage),
        ],
    )

    async def forward(scope, body: bytes) -> tuple[int, list, bytes]:
        base, path, extensions = upstream, scope["raw_path"], {}
        if ollama and path.startswith(OLLAMA_PREFIX):
            base, path = ollama, path[len(OLLAMA_PREFIX) - 1 :]
            extensions = {"timeout": {}}  # none: a real model is slow, and its client has a limit
        base = httpx.URL(base)
        target = base.raw_path.rstrip(b"/") + path
        if scope["query_string"]:
            target += b"?" + scope["query_string"]
        # A bare Request adds no client defaults, and "target" skips URL normalization.
        request = httpx.Request(
            scope["method"],
            base,
            headers=[h for h in _end_to_end(scope["headers"]) if h[0].lower() != b"host"],
            content=body,
            extensions=extensions | {"target": target},
        )
        response = await client.send(request, stream=True)
        try:
            # Raw bytes, because the content-encoding header is forwarded too.
            content = b"".join([chunk async for chunk in response.aiter_raw()])
        finally:
            await response.aclose()
        return response.status_code, _end_to_end(response.headers.raw), content

    async def handle(scope, receive, send) -> None:
        # uvicorn does not cancel this when the client disconnects, so a held request is still
        # delivered after its client timed out or died.
        headers = Headers(scope=scope)
        token = headers.get("x-run-token")
        run = runs[token] if token else Run()
        pid = next((p for p in run.pids if str(p) == headers.get("x-worker-pid")), None)
        started = time.monotonic()
        entry = {
            "method": scope["method"],
            "path": scope["path"],
            "started_at": time.time(),
            "duration_ms": None,
            "status": None,
            "fault": None,
            "pid": pid,
            "signalled": False,
            "upstream_failed": False,
        }
        run.log.append(entry)

        async def respond(status: int, response_headers: list, content: bytes) -> None:
            # uvicorn silently drops a response to a client that left; ASGI has no way to ask.
            if not send.__self__.transport.is_closing():
                entry["status"] = status
            await send(
                {"type": "http.response.start", "status": status, "headers": response_headers}
            )
            await send({"type": "http.response.body", "body": content})

        try:
            body = await _read_body(receive)
            if body is None:
                return
            fault = run.next_fault(scope["method"], scope["path"])
            action, delay_s = (fault.action, fault.delay_s) if fault else (None, 0)
            entry["fault"] = action

            if action == "drop_request":
                return await _cut(receive, send)
            if action == "error_503":
                return await respond(
                    503, [(b"content-type", b"application/json")], b'{"detail":"injected fault"}'
                )
            if action == "kill_before":
                entry["signalled"] = run.signal(pid, signal.SIGKILL)
                await _cut(receive, send)
                if not delay_s:
                    return
            if action == "freeze_before":
                entry["signalled"] = run.signal(pid, signal.SIGSTOP)
                try:
                    await asyncio.sleep(delay_s + run.plan.latency_ms / 1000)
                    return await respond(*await forward(scope, body))
                finally:
                    run.signal(pid, signal.SIGCONT)
            if action in ("kill_before", "delay_request"):
                await asyncio.sleep(delay_s)

            await asyncio.sleep(run.plan.latency_ms / 1000)
            response = await forward(scope, body)

            if action == "kill_before":
                return
            if action == "duplicate_request":
                try:
                    await forward(scope, body)
                except httpx.HTTPError as error:  # the first response is already in hand
                    entry["upstream_failed"] = True
                    logger.warning("%s: the duplicate failed: %r", scope["path"], error)
            elif action == "kill_after":
                entry["signalled"] = run.signal(pid, signal.SIGKILL)
                return await _cut(receive, send)
            elif action == "drop_response":
                return await _cut(receive, send)
            elif action == "delay_response":
                await asyncio.sleep(delay_s)
            elif action == "stop_after":
                entry["signalled"] = run.signal(pid, signal.SIGSTOP)
                try:
                    # Into the frozen worker's socket, where a real pause would leave it.
                    await respond(*response)
                    return await asyncio.sleep(delay_s)
                finally:
                    run.signal(pid, signal.SIGCONT)
            elif action == "clear_context":
                # Before the response, so the worker's handler runs before it can use the result.
                # SIGUSR1 kills a worker that has no handler for it.
                entry["signalled"] = run.signal(pid, signal.SIGUSR1)
            await respond(*response)
        except httpx.HTTPError as error:
            entry["upstream_failed"] = True
            # An upstream that breaks the connection looks like one: no invented 502.
            logger.warning("%s %s: upstream failed: %r", scope["method"], scope["path"], error)
            await _cut(receive, send)
        finally:
            entry["duration_ms"] = round((time.monotonic() - started) * 1000, 1)

    async def app(scope, receive, send) -> None:
        if scope["type"] != "http" or scope["path"].startswith("/_faults/"):
            await control(scope, receive, send)
        else:
            await handle(scope, receive, send)

    return app


def _is_zombie(pid: int) -> bool:
    """os.kill succeeds on a dead process its parent has not reaped yet, so ask first."""
    os.getpgid(pid)  # macOS raises ProcessLookupError here for a zombie; Linux does not
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] == "Z"
    except FileNotFoundError:  # no /proc on macOS
        return False


def _is_descendant(pid: int) -> bool:
    while pid > 0:  # in a container without an init, this process is 1
        if pid == os.getpid():
            return True
        try:
            if Path("/proc/self/stat").exists():  # Linux, where a slim image has no ps
                pid = int(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[1])
            else:
                shown = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True)
                pid = int(shown.stdout or 0)
        except (FileNotFoundError, ProcessLookupError):  # it ended
            return False
    return False


def _invalid(error: ValidationError) -> Response:
    return Response(error.json(), status_code=422, media_type="application/json")


def _end_to_end(headers: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    named = {
        name.strip().lower()
        for key, value in headers
        if key.lower() == b"connection"
        for name in value.split(b",")
    }
    return [(k, v) for k, v in headers if k.lower() not in HOP_BY_HOP | named]


async def _read_body(receive) -> bytes | None:
    """The whole body, or None if the client left before sending all of it."""
    body = b""
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        body += message.get("body", b"")
        if not message.get("more_body"):
            return body


async def _cut(receive, send) -> None:
    """Close the client connection without an HTTP response."""
    # ASGI cannot express this, so reach for uvicorn's transport behind `send`.
    send.__self__.transport.abort()
    # Returning before uvicorn notices would make it write a 500.
    while (await receive())["type"] != "http.disconnect":
        pass
