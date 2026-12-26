from datetime import UTC, datetime, timedelta

import httpx
import pytest

from blackbox_engine.recovery import ToolSpec, classify_error, decide
from blackbox_engine.types import OpStatus, OpView

SENT = datetime(2026, 1, 1, tzinfo=UTC)
IDEMPOTENT = {"idempotent": True, "key_retention": 60}
LOOKUP = {"lookup": lambda key: None}
QUERYABLE = LOOKUP | {"settles_within": 5}


def at(seconds):
    return SENT + timedelta(seconds=seconds)


def op(status="UNKNOWN", attempts=1, last_sent=0):
    return OpView(
        "pay", "po:1", "r", 0, "h", OpStatus(status), None, 1, attempts, SENT, at(last_sent)
    )


@pytest.mark.parametrize(
    "capabilities,operation,now,looked_up_at,expected",
    [
        (IDEMPOTENT, op(), 59, None, "resend"),
        (IDEMPOTENT | QUERYABLE, op(), 59, None, "resend"),
        (IDEMPOTENT | QUERYABLE, op(), 60, None, "lookup"),
        (IDEMPOTENT, op(), 60, None, "escalate"),
        # Retention counts from the first send, which is when the provider stored the key.
        (IDEMPOTENT, op(last_sent=50, attempts=2), 61, None, "escalate"),
        (QUERYABLE, op(), 100, None, "lookup"),
        (QUERYABLE, op(), 100, 4.9, "wait"),
        (QUERYABLE, op(), 100, 5, "resend"),
        # A lookup made before the last send proves nothing about it.
        (QUERYABLE, op(last_sent=10, attempts=2), 100, 9, "wait"),
        (LOOKUP, op(), 0, None, "lookup"),
        (LOOKUP, op(), 1000, 999, "escalate"),
        ({}, op(), 0, None, "escalate"),
        ({}, op("CLEARED"), 0, None, "resend"),
        ({}, op("CLEARED", attempts=5), 0, None, "resend"),
        (IDEMPOTENT, op(attempts=4), 1, None, "resend"),
        (IDEMPOTENT, op(attempts=5), 1, None, "escalate"),
        (QUERYABLE, op(attempts=5), 100, 99, "escalate"),
    ],
)
def test_decide(capabilities, operation, now, looked_up_at, expected):
    spec = ToolSpec("pay", None, "write", **capabilities)
    looked_up_at = None if looked_up_at is None else at(looked_up_at)
    assert decide(spec, operation, at(now), looked_up_at) == expected


def http_error(status, history=(), method="POST"):
    request = httpx.Request(method, "http://provider/payments")
    response = httpx.Response(status, request=request, history=list(history))
    return httpx.HTTPStatusError("error", request=request, response=response)


@pytest.mark.parametrize(
    "error,expected",
    [
        (httpx.ConnectError("refused", request=httpx.Request("POST", "http://p")), "not_sent"),
        # Without its request, or for a GET, it could be the second request of a redirect.
        (httpx.ConnectError("refused"), "unknown"),
        (httpx.ConnectError("refused", request=httpx.Request("GET", "http://p")), "unknown"),
        *((http_error(status), "rejected") for status in (400, 401, 404, 422)),
        (http_error(429), "throttled"),
        *((http_error(status), "unknown") for status in (302, 408, 409, 425, 500, 503)),
        (http_error(404, history=[httpx.Response(303)]), "unknown"),
        (httpx.ConnectTimeout("timeout"), "unknown"),
        (httpx.ReadTimeout("timeout"), "unknown"),
        (httpx.RemoteProtocolError("disconnected"), "unknown"),
        (ValueError("bug"), "unknown"),
    ],
)
def test_classify_error(error, expected):
    assert classify_error(error) == expected


@pytest.mark.parametrize("method", ["GET", "HEAD"])
@pytest.mark.parametrize("status,in_a_read", [(404, "rejected"), (429, "throttled")])
def test_failed_query_proves_nothing_about_a_write(method, status, in_a_read):
    error = http_error(status, method=method)
    assert classify_error(error) == "unknown"
    assert classify_error(error, write=False) == in_a_read
