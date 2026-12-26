"""The dashboard's API over any BLACKBOX database.

    uv run python -m blackbox_dashboard.app         any database, named by BLACKBOX_DSN
    uv run python -m blackbox_demo.controller       the same, plus the live demo

Then open http://127.0.0.1:8080. It serves apps/dashboard/web/dist if that was built, and only
the API otherwise. `--help` lists the options. docs/api.md shows an example of every response.

There is no authentication: whoever reaches the port can decide approvals. So it listens on
127.0.0.1, only answers to a local Host header, which stops DNS rebinding, and refuses a POST
sent by a page of another origin. `approved_by` is whatever name was typed, not an identity.
"""

import argparse
import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import is_dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

import uvicorn
from fastapi import APIRouter, FastAPI, Header, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware

from blackbox_engine.store import FINAL, Store
from blackbox_engine.timetravel import reconstruct
from blackbox_engine.types import ApprovalConflict, StoreUnavailable

ROOT = Path(__file__).parents[5]
WEB = ROOT / "apps/dashboard/web/dist"
BENCHMARK = ROOT / "benchmarks/results/summary.json"
DSN = "postgresql://blackbox:blackbox@127.0.0.1:54329/blackbox"

LOCAL_HOSTS = ["127.0.0.1", "localhost"]
POLL = 0.2
MAX_BODY = 1_000_000  # bytes
HEARTBEAT = 15  # seconds of silence in a stream

log = logging.getLogger("uvicorn.error")  # the one that uvicorn shows


class Decision(BaseModel):
    """For an approval of kind "unknown", `approved` means that the action did happen."""

    model_config = ConfigDict(extra="forbid")
    approved: StrictBool
    approved_by: str = Field(min_length=1, max_length=200, pattern=r"\S")
    note: str = Field("", max_length=10_000)
    result: Any = None


def _dump(value: Any) -> str:
    # Not FastAPI's encoder: it turns Decimal into float and fails on some stored strings.
    return json.dumps(value, default=_plain)


def _plain(value: Any) -> Any:
    if is_dataclass(value):
        return vars(value)
    return value.isoformat() if isinstance(value, datetime) else str(value)


class Json(JSONResponse):
    def render(self, content: Any) -> bytes:
        return _dump(content).encode()


async def _read_body(receive: Callable) -> Callable | None:
    """A `receive` that replays the whole body, or None if it is too large.

    It counts what arrives, as a chunked body does not announce its size.
    """
    messages, size = [], 0
    while not messages or messages[-1].get("more_body"):
        message = await receive()
        size += len(message.get("body", b""))
        if size > MAX_BODY:
            return None
        messages.append(message)

    async def replay() -> dict:
        return messages.pop(0) if messages else await receive()

    return replay


class _Guard:
    """Refuses large bodies, writes from other origins, and to be shown inside a frame."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        if scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            origin = headers.get("origin")
            media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
            refusal = None
            if origin is not None and origin.partition("://")[2] != headers["host"]:
                refusal = Json({"detail": "requests from another origin are refused"}, 403)
            elif media_type != "application/json":
                refusal = Json({"detail": "the content type must be application/json"}, 415)
            if refusal is not None:
                return await refusal(scope, receive, send)
            receive = await _read_body(receive)
            if receive is None:
                refusal = Json({"detail": f"the body is over {MAX_BODY} bytes"}, 413)
                return await refusal(scope, receive, send)

        async def send_unframed(message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Frame-Options"] = "DENY"
            await send(message)

        await self.app(scope, receive, send_unframed)


def create_app(
    dsn: str,
    schema: str = "blackbox",
    demo: APIRouter | None = None,
    web: Path = WEB,
    benchmark: Path = BENCHMARK,
) -> FastAPI:
    store = Store(dsn, schema)
    migrated = failing = False

    @asynccontextmanager
    async def lifespan(_):
        yield
        store.close()

    app = FastAPI(title="BLACKBOX", openapi_url=None, lifespan=lifespan)
    app.add_middleware(_Guard)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)  # runs first

    def use(method: Callable, *args) -> Any:
        """Call the store. StoreUnavailable is a BaseException, which FastAPI would not handle."""
        nonlocal migrated, failing
        try:
            if not migrated:
                store.migrate()  # on first use, so that the server can start before Postgres
                migrated = True
            result = method(*args)
            failing = False
            return result
        except StoreUnavailable as error:
            if not failing:  # once, as open streams try again all the time
                log.error("the database is unavailable: %s", error)
            failing = True
            migrated = False  # the schema may be what is missing
            raise HTTPException(503, "the database is unavailable") from None
        except KeyError:
            raise HTTPException(404, "not found") from None
        except ApprovalConflict:
            raise HTTPException(409, "this approval was already decided") from None
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @app.exception_handler(RequestValidationError)
    def invalid_request(_, error: RequestValidationError) -> Response:
        # The default handler echoes the input, and fails if that has a NaN.
        detail = [{key: e[key] for key in ("type", "loc", "msg")} for e in error.errors()]
        return Json({"detail": detail}, 422)

    @app.get("/api/runs")
    def list_runs(limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> Response:
        return Json(use(store.list_runs, limit))

    # A run id may contain slashes, so /state and /stream come first. shortcut: the detail of a
    # run whose id ends in /state or /stream is out of reach; use a query parameter if one appears.

    @app.get("/api/runs/{run_id:path}/state")
    def get_state(run_id: str, seq: Annotated[int | None, Query(ge=0)] = None) -> Response:
        use(store.get_run, run_id)
        return Json(reconstruct(use(store.events, run_id), seq))

    @app.get("/api/runs/{run_id:path}/stream")
    def stream(
        run_id: str,
        after: Annotated[int, Query(ge=0)] = 0,
        last_event_id: Annotated[int | None, Header(ge=0)] = None,
    ) -> Response:
        use(store.get_run, run_id)
        # A browser that reconnects repeats the original `after`, so its header wins.
        start = after if last_event_id is None else last_event_id
        return StreamingResponse(
            follow(run_id, start),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/api/runs/{run_id:path}")
    def get_run(run_id: str) -> Response:
        run = use(store.get_run, run_id)
        return Json(vars(run) | {"events": use(store.events, run_id)})

    async def follow(run_id: str, seq: int) -> AsyncIterator[str]:
        """Starlette cancels this when the client leaves."""
        spoke_at = time.monotonic()
        while True:
            try:
                # The status first: once it is final, the events read next are all there are.
                run = await run_in_threadpool(use, store.get_run, run_id)
                events = await run_in_threadpool(use, store.events, run_id, seq)
            except HTTPException:
                pass  # EventSource gives up after an HTTP error, so keep it until Postgres is back
            else:
                for event in events:
                    seq = event.seq
                    yield f"id: {seq}\ndata: {_dump(event)}\n\n"
                    spoke_at = time.monotonic()
                if run.status in FINAL:
                    yield f"event: end\ndata: {_dump({'status': run.status})}\n\n"
                    return
            if time.monotonic() - spoke_at >= HEARTBEAT:
                yield ": heartbeat\n\n"
                spoke_at = time.monotonic()
            await asyncio.sleep(POLL)

    @app.get("/api/approvals")
    def list_approvals(limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> Response:
        return Json(use(store.list_approvals, limit))

    @app.post("/api/approvals/{approval_id}", status_code=204)
    def decide(approval_id: str, body: Decision) -> None:
        use(
            store.decide_approval,
            approval_id,
            body.approved,
            body.approved_by.strip(),
            body.note,
            body.result,
        )

    @app.get("/api/benchmark")
    def get_benchmark() -> Response:
        try:
            return Response(benchmark.read_bytes(), media_type="application/json")
        except FileNotFoundError:
            raise HTTPException(404, "there are no benchmark results yet") from None

    if demo is not None:
        app.include_router(demo)
    if web.is_dir():
        app.mount("/", StaticFiles(directory=web, html=True))
    return app


def main(create_demo: Callable[[str, str], APIRouter] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="BLACKBOX dashboard. BLACKBOX_DSN names the database.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--host", default="127.0.0.1", help="there is no authentication")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--schema", default="blackbox")
    parser.add_argument("--benchmark", type=Path, default=BENCHMARK, help="summary.json to show")
    options = parser.parse_args()
    dsn = os.environ.get("BLACKBOX_DSN", DSN)
    demo = create_demo and create_demo(dsn, options.schema)
    app = create_app(dsn, options.schema, demo, benchmark=options.benchmark)
    # Without a limit, an open stream would hold the shutdown forever.
    uvicorn.run(app, host=options.host, port=options.port, timeout_graceful_shutdown=1)


if __name__ == "__main__":
    main()
