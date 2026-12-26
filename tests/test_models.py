import json
import threading
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import psycopg
import pytest
from pydantic import BaseModel

from blackbox import Blackbox, ModelProvider, ModelsExhausted, PolicyDenied
from blackbox_engine import executor as executor_module
from blackbox_engine.types import StoreUnavailable

MESSAGES = [{"role": "user", "content": "what next?"}]
SECRET = "sk-very-secret-key"
POLICY = """
rules:
  - {name: budget, tool: model, field: run.model_cost_usd, op: gt, value: 1, effect: deny}
"""


class Answer(BaseModel):
    tool: str


class Server:
    """A real HTTP server. Each request takes the next step of its provider's script."""

    def __init__(self):
        self.requests = []  # (provider, headers, body)
        self.scripts = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                name = self.path.split("/")[1]
                outer.requests.append((name, self.path, dict(self.headers), body))
                script = outer.scripts.get(name, [])
                step = script.pop(0) if script else '{"tool": "pay"}'
                status, raw = 200, None
                if step == "slow":
                    time.sleep(0.6)
                elif step == "cut":
                    self.connection.close()
                    return
                elif isinstance(step, int):
                    status = step
                elif isinstance(step, bytes):
                    raw = step
                usage = {"prompt_tokens": 1000, "completion_tokens": 500}
                message = {"choices": [{"message": {"content": step}}], "usage": usage}
                payload = json.dumps(message).encode() if raw is None else raw
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    if step == "drip":
                        for byte in payload:
                            self.wfile.write(bytes([byte]))
                            time.sleep(0.05)
                    else:
                        self.wfile.write(payload)
                except OSError:
                    pass  # the client gave up

            def log_message(self, *args): ...

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._http.server_port}"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def provider(self, name, *script, **options):
        self.scripts[name] = list(script)
        prices = {"usd_per_1m_input": Decimal("2"), "usd_per_1m_output": Decimal("8")}
        return ModelProvider(name, f"{self.url}/{name}/v1", f"{name}-1", **prices | options)

    def names(self):
        return [name for name, *_ in self.requests]

    def close(self):
        self._http.shutdown()
        self._http.server_close()


@pytest.fixture
def server():
    server = Server()
    yield server
    server.close()


@pytest.fixture
def bb(dsn, schema, tmp_path, monkeypatch):
    monkeypatch.setattr(executor_module, "SAVE_BACKOFF", (0.01,))
    (tmp_path / "policy.yaml").write_text(POLICY)
    bb = Blackbox(dsn, tmp_path / "policy.yaml", lease_ttl=30, schema=schema)
    yield bb
    bb._store.close()


@pytest.fixture
def run(bb, dsn, schema):
    """Run a body as an agent, twice: its process dies at the end of the first pass."""

    def run(body):
        seen = []

        @bb.agent
        def agent(order):
            seen.append(body())
            if len(seen) == 1:
                raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            bb.start(agent, {}, "r")
        before = events(bb)
        with psycopg.connect(dsn, options=f"-c search_path={schema}") as conn:
            conn.execute("UPDATE runs SET lease_expires_at = now()")
        assert bb.resume("r").status == "COMPLETED"
        assert events(bb) == before  # the replay journals nothing
        assert seen[0] == seen[1]
        return seen[0]

    return run


def events(bb):
    return [(e.type, e.data) for e in bb._store.events("r") if e.position is not None]


def of(bb, type):
    return [data for t, data in events(bb) if t == type]


def ask(bb, *providers, validate=Answer.model_validate):
    return bb.model(list(providers), MESSAGES, validate)


def test_answer_is_journaled_and_replayed_without_http(bb, run, server):
    answer = run(lambda: ask(bb, server.provider("a", api_key=SECRET)))
    assert answer == Answer(tool="pay")
    [(_, path, headers, body)] = server.requests
    assert path == "/a/v1/chat/completions"
    assert headers["Authorization"] == f"Bearer {SECRET}"
    assert body == {
        "model": "a-1",
        "messages": MESSAGES,
        "response_format": {"type": "json_object"},
        "temperature": 0,
    }
    [data] = of(bb, "model_committed")
    facts = ("provider", "model", "input_tokens", "output_tokens", "cost_usd", "response")
    assert [data[f] for f in facts] == ["a", "a-1", 1000, 500, "0.006", {"tool": "pay"}]
    assert data["latency_ms"] >= 0


@pytest.mark.parametrize(
    "step,reason",
    [("slow", "ReadTimeout"), (503, "HTTP 503"), (401, "HTTP 401"), (302, "HTTP 302"),
     ("cut", "RemoteProtocolError")],
)
def test_failed_request_falls_back(bb, run, server, step, reason):
    first = server.provider("a", step, timeout=0.2)
    assert run(lambda: ask(bb, first, server.provider("b"))) == Answer(tool="pay")
    assert server.names() == ["a", "b"]
    [fallback] = of(bb, "model_fallback")
    assert (fallback["provider"], fallback["cost_usd"]) == ("a", "0")
    assert reason in fallback["reason"]
    assert of(bb, "model_committed")[0]["provider"] == "b"


def test_answer_that_drips_past_the_timeout_falls_back(bb, run, server):
    first = server.provider("a", "drip", timeout=0.4)
    assert run(lambda: ask(bb, first, server.provider("b"))) == Answer(tool="pay")
    [fallback] = of(bb, "model_fallback")
    assert fallback["reason"] == "timeout"
    assert 400 <= fallback["latency_ms"] < 600


def test_api_key_that_cannot_be_a_header_falls_back(bb, run, server):
    first = server.provider("a", api_key="sk-sécret-key")
    assert run(lambda: ask(bb, first, server.provider("b"))) == Answer(tool="pay")
    assert server.names() == ["b"]


def test_provider_that_is_down_falls_back(bb, run, server):
    down = ModelProvider("down", "http://127.0.0.1:1/v1", "m")
    assert run(lambda: ask(bb, down, server.provider("b"))) == Answer(tool="pay")
    [fallback] = of(bb, "model_fallback")
    assert (fallback["provider"], fallback["reason"]) == ("down", "ConnectError")


@pytest.mark.parametrize(
    "bad", ["not json", '["a list"]', '{"other": 1}', '{"tool": "pay", "x": 1e999}', None,
            b"<html>", b"[]", b'{"choices": []}']
)
def test_two_invalid_answers_fall_back(bb, run, server, bad):
    first = server.provider("a", bad, bad)
    assert run(lambda: ask(bb, first, server.provider("b"))) == Answer(tool="pay")
    assert server.names() == ["a", "a", "b"]
    fallbacks = of(bb, "model_fallback")
    cost = "0" if isinstance(bad, bytes) else "0.006"
    assert [(f["provider"], f["cost_usd"]) for f in fallbacks] == [("a", cost)] * 2
    assert all("invalid answer" in f["reason"] for f in fallbacks)


def test_one_invalid_answer_asks_the_same_provider_again(bb, run, server):
    first = server.provider("a", "not json")
    run(lambda: ask(bb, first, server.provider("b")))
    assert server.names() == ["a", "a"]


def test_all_providers_fail(bb, run, server):
    providers = [server.provider("a", 500), server.provider("b", "bad", "bad")]

    def body():
        with pytest.raises(ModelsExhausted) as error:
            ask(bb, *providers)
        return str(error.value)

    message = run(body)
    assert "a: HTTP 500" in message and "b: invalid answer" in message
    assert server.names() == ["a", "b", "b"]


def test_cost_limit_denies_the_next_call(bb, run, server):
    # 1000 input tokens cost 0.6 USD; the invalid answer counts too.
    first = server.provider("a", "bad", usd_per_1m_input=Decimal(600), usd_per_1m_output=0)

    def body():
        ask(bb, first)
        with pytest.raises(PolicyDenied, match="budget") as error:
            ask(bb, first)
        return str(error.value)

    run(body)
    assert len(server.requests) == 2


def test_cost_limit_is_checked_again_after_a_crash(bb, server, dsn, schema):
    first = server.provider("a", "bad", "bad", usd_per_1m_input=Decimal(600), usd_per_1m_output=0)

    def dies(answer):
        if "tool" in answer:
            raise KeyboardInterrupt  # the process dies before the fallback's answer is saved
        raise ValueError

    @bb.agent
    def agent(order):
        ask(bb, first, server.provider("b"), validate=dies)

    with pytest.raises(KeyboardInterrupt):
        bb.start(agent, {}, "r")
    assert server.names() == ["a", "a", "b"]
    with psycopg.connect(dsn, options=f"-c search_path={schema}") as conn:
        conn.execute("UPDATE runs SET lease_expires_at = now()")
    assert bb.resume("r").status == "FAILED"
    assert "budget" in bb._store.get_run("r").error
    assert len(server.requests) == 3


def test_validator_cannot_change_the_stored_answer(bb, run, server):
    first = server.provider("a")
    assert run(lambda: ask(bb, first, validate=lambda answer: answer.pop("tool"))) == "pay"
    assert of(bb, "model_committed")[0]["response"] == {"tool": "pay"}


def test_answer_that_cannot_be_stored_is_not_returned(bb, server, monkeypatch):
    append, seen = bb._store.append, []

    def down(lease, type, *args, **kwargs):
        if type == "model_committed":
            raise StoreUnavailable("down")
        return append(lease, type, *args, **kwargs)

    monkeypatch.setattr(bb._store, "append", down)

    @bb.agent
    def agent(order):
        seen.append(ask(bb, server.provider("a")))

    with pytest.raises(StoreUnavailable):
        bb.start(agent, {})
    assert seen == []


ESCAPED = "".join(f"\\u{ord(c):04x}" for c in SECRET)


@pytest.mark.parametrize("key", [SECRET, SECRET + "\n", SECRET + " "])
@pytest.mark.parametrize("echoed", [SECRET, ESCAPED])
def test_api_key_never_reaches_the_database_or_an_error(
    bb, run, server, dsn, schema, key, echoed
):
    echo = f'{{"other": "your key is {echoed}"}}'
    assert SECRET in json.loads(echo)["other"]
    providers = [
        server.provider("a", 401, api_key=key),
        server.provider("b", echo, echo, api_key=key),
    ]

    def body():
        with pytest.raises(ModelsExhausted) as error:
            ask(bb, *providers)
        return str(error.value)

    assert SECRET not in run(body)
    assert SECRET not in repr(providers)
    with psycopg.connect(dsn, options=f"-c search_path={schema}") as conn:
        for table in ("runs", "events", "operations", "approvals"):
            assert SECRET not in str(conn.execute(f"SELECT * FROM {table}").fetchall())


def test_api_key_echoed_in_a_valid_answer_is_redacted(bb, run, server):
    first = server.provider("a", f'{{"tool": "{ESCAPED}"}}', api_key=SECRET)
    assert run(lambda: ask(bb, first)) == Answer(tool="[REDACTED]")


def test_provider_headers_are_sent_with_the_api_key(bb, run, server):
    provider = server.provider("a", api_key=SECRET, headers={"X-Run-Token": "t"})
    run(lambda: bb.model([provider], MESSAGES, dict))
    sent = server.requests[0][2]
    assert (sent["X-Run-Token"], sent["Authorization"]) == ("t", f"Bearer {SECRET}")


def test_changed_messages_are_nondeterministic_but_changed_providers_are_not(
    bb, server, dsn, schema
):
    calls = iter([("a", "one"), ("b", "one"), ("b", "two")])

    @bb.agent
    def agent(order):
        name, content = next(calls)
        message = {"role": "user", "content": content}
        assert bb.model([server.provider(name)], [message], dict) == {"tool": "pay"}
        raise KeyboardInterrupt

    def attempt():
        with psycopg.connect(dsn, options=f"-c search_path={schema}") as conn:
            conn.execute("UPDATE runs SET lease_expires_at = now()")
        return bb.resume("r")

    with pytest.raises(KeyboardInterrupt):
        bb.start(agent, {}, "r")
    with pytest.raises(KeyboardInterrupt):
        attempt()
    assert attempt().status == "NONDETERMINISTIC"
    assert server.names() == ["a"]


def test_misuse(bb, server):
    with pytest.raises(RuntimeError, match="outside a run"):
        ask(bb, server.provider("a"))

    @bb.agent
    def agent(order):
        with pytest.raises(ValueError, match="provider"):
            ask(bb)

    assert bb.start(agent, {}).status == "COMPLETED"
    assert server.requests == []
