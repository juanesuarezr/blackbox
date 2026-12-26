"""What a tool can do, what an error proves, and how to resolve an unknown outcome."""

import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from .types import OpStatus, OpView


@dataclass(frozen=True)
class ToolSpec:
    """A tool and the capabilities of its provider.

    `fn` is called as fn(args, idempotency_key); the key is None for a read. `lookup` receives
    the same idempotency key and returns the result, or None if the provider has no such
    operation; it must raise if it cannot tell.

    A write must send one request, because its error is taken to describe the whole call. A
    failed GET or HEAD is never taken for the write, nor is a request that httpx redirected.
    But if the function sends two requests that write, and the second is refused or gets a 4xx,
    the call counts as failed although the first had its effect, and a retry repeats it. Make
    them two tools. The same happens if it raises such an error for any other reason.

    An idempotency key is reused until `key_retention` after the first send. Declare less than
    the provider keeps it: the margin must cover the longest delay with which a request can
    arrive, or a late resend finds the key forgotten and acts again.

    `settles_within` counts from just before the call, so it must also cover the time the call
    can take: after it, "not found" is trusted and the action is sent again.
    """

    name: str
    fn: Callable[[dict, str | None], Any]
    effect: Literal["read", "write"]
    key: Callable[[dict], str] | None = None
    idempotent: bool = False
    key_retention: float = 86400
    lookup: Callable[[str], Any | None] | None = None
    settles_within: float | None = None
    spend: Callable[[dict], Decimal] | None = None
    redact: frozenset[str] = frozenset()


QUERIES = ("GET", "HEAD")  # methods that are not the write itself


def classify_error(
    e: Exception, write: bool = True
) -> Literal["not_sent", "rejected", "throttled", "unknown"]:
    """What the error proves about the effect. Anything not recognized is unknown.

    It only sees the request that failed. If the function sent others before, by itself or in a
    custom httpx auth flow, only "unknown" says something about them. So in a write, a failed
    query is unknown: it may ask for the receipt of what an earlier request did.
    """
    # An httpx error can only exist if httpx is loaded, so the engine need not depend on it.
    httpx = sys.modules.get("httpx")
    if httpx is None:
        return "unknown"
    if isinstance(e, httpx.ConnectError):
        return "not_sent" if _is_first_request(e, httpx) else "unknown"
    # After a redirect, the status says nothing about the request that was redirected.
    if isinstance(e, httpx.HTTPStatusError) and not e.response.history:
        if write and e.request.method in QUERIES:
            return "unknown"
        status = e.response.status_code
        if status == 429:
            return "throttled"
        if 400 <= status < 500 and status not in (408, 409, 425):
            return "rejected"
    return "unknown"


def _is_first_request(e: Exception, httpx: Any) -> bool:
    """False if the request may come from a redirect: then an earlier one did reach a server.

    httpx turns a redirected POST into a GET, or (307, 308) copies it without loading its body.
    An original GET or streamed body looks the same, and counts as a redirect.
    """
    try:
        e.request.content
    except (RuntimeError, httpx.RequestNotRead):  # no request attached, or body not loaded
        return False
    return e.request.method not in QUERIES


def settled(spec: ToolSpec, op: OpView, looked_up_at: datetime | None) -> bool:
    """Whether a lookup made at that time and finding nothing proves that nothing happened."""
    return (
        looked_up_at is not None
        and spec.settles_within is not None
        and looked_up_at >= op.last_sent_at + timedelta(seconds=spec.settles_within)
    )


def decide(
    spec: ToolSpec,
    op: OpView,
    now: datetime,
    looked_up_at: datetime | None,
    max_attempts: int = 5,
) -> Literal["resend", "lookup", "wait", "escalate"]:
    """The next step for an operation whose outcome is unknown, or that a human cleared.

    `looked_up_at` is when the last lookup that found nothing began. "wait" means to look up
    again once `settles_within` has passed since the last send.
    """
    if op.status == OpStatus.CLEARED:
        return "resend"
    if op.attempts >= max_attempts:
        return "escalate"
    if spec.idempotent and now < op.first_sent_at + timedelta(seconds=spec.key_retention):
        return "resend"
    if spec.lookup is None:
        return "escalate"
    if looked_up_at is None:
        return "lookup"
    if spec.settles_within is None:
        return "escalate"
    return "resend" if settled(spec, op, looked_up_at) else "wait"
