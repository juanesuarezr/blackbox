"""Every fault is checked from both ends: what the upstream recorded and what the client saw."""

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import namedtuple
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
import uvicorn
from blackbox_faults.plan import FOREVER, Fault, FaultPlan
from blackbox_faults.proxy import create_proxy
from pydantic import ValidationError

CLIENT = """
import os, signal, sys, httpx
url, token, pid, timeout = sys.argv[1:]
cleared = []
signal.signal(signal.SIGUSR1, lambda *_: cleared.append(True))
print("ready", flush=True)
for line in sys.stdin:
    headers = {"X-Run-Token": token, "X-Worker-Pid": pid or str(os.getpid())}
    try:
        r = httpx.post(url, content=b"x", headers=headers, timeout=float(timeout), trust_env=False)
        print(r.status_code, r.text, bool(cleared), flush=True)
    except httpx.TransportError as error:
        print(type(error).__name__, flush=True)
"""

Effect = namedtuple("Effect", "method target headers body at")
JSON = {"Content-Type": "application/json"}
CUT = {"RemoteProtocolError", "ReadError"}


@contextmanager
def upstream_server(name="upstream", delay_s=0):
    effects = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def handle_any(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            effects.append(
                Effect(self.command, self.path, self.headers.items(), body, time.monotonic())
            )
            reply = f"{name}-{len(effects)}".encode()
            time.sleep(delay_s)
            self.send_response(201)
            self.send_header("Content-Length", str(len(reply)))
            self.send_header("X-Upstream", name)
            self.send_header("Set-Cookie", "a=1")
            self.send_header("Set-Cookie", "b=2")
            self.send_header("Keep-Alive", "timeout=5")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(reply)

        do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = handle_any

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, args=(0.01,))
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", effects
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@contextmanager
def proxy_server(upstream, ollama=None):
    sock = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(create_proxy(upstream, ollama), log_level="error"))
    thread = threading.Thread(target=server.run, args=([sock],))
    thread.start()
    try:
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(15)
        assert not thread.is_alive()


class Env:
    def __init__(self, url, effects):
        self.url, self.effects, self.workers = url, effects, []
        self.http = httpx.Client(base_url=url, trust_env=False, timeout=10)

    def plan(self, *faults, token="run", **options):
        plan = FaultPlan(faults=list(faults), **options)
        response = self.http.put(f"/_faults/{token}", content=plan.model_dump_json(), headers=JSON)
        assert response.is_success, response.text

    def register(self, pid, token="run"):
        return self.http.post(f"/_faults/{token}/pid", json={"pid": pid})

    def log(self, token="run"):
        return self.http.get(f"/_faults/{token}/log").json()

    def worker(self, path="/pay", token="run", register=True, pid="", timeout=5):
        process = subprocess.Popen(
            [sys.executable, "-c", CLIENT, self.url + path, token, str(pid), str(timeout)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.workers.append(process)
        assert process.stdout.readline() == "ready\n"
        if register:
            assert self.register(process.pid, token).is_success
        return process

    def close(self):
        for process in self.workers:
            process.kill()  # a no-op for a process already reaped
            process.wait()
            process.stdin.close()
            process.stdout.close()
        self.http.close()


@pytest.fixture
def env():
    with upstream_server() as (upstream, effects), proxy_server(upstream) as url:
        env = Env(url, effects)
        try:
            yield env
        finally:
            env.close()


def go(process):
    process.stdin.write("go\n")
    process.stdin.flush()


def call(process):
    go(process)
    return process.stdout.readline().strip()


def wait_until(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition never became true"
        time.sleep(0.01)


def state(process):
    return subprocess.check_output(["ps", "-o", "stat=", "-p", str(process.pid)], text=True)[0]


def test_drop_request_never_reaches_upstream(env):
    env.plan(Fault(match="pay", action="drop_request"))
    assert call(env.worker()) in CUT
    assert env.effects == []


def test_drop_response_happens_upstream_but_client_sees_no_http(env):
    env.plan(Fault(match="pay", action="drop_response"))
    assert call(env.worker()) in CUT
    assert len(env.effects) == 1


def test_error_503_is_not_forwarded(env):
    env.plan(Fault(match="pay", action="error_503"))
    assert call(env.worker()).startswith("503 ")
    assert env.effects == []


def test_duplicate_request_returns_the_first_response(env):
    env.plan(Fault(match="pay", action="duplicate_request"))
    assert call(env.worker()) == "201 upstream-1 False"
    assert [e.body for e in env.effects] == [b"x", b"x"]


def test_delay_request_arrives_after_the_client_timed_out(env):
    env.plan(Fault(match="pay", action="delay_request", delay_s=1))
    assert call(env.worker(timeout=0.2)) == "ReadTimeout"
    assert env.effects == []
    wait_until(lambda: env.effects)
    wait_until(lambda: env.log()[0]["duration_ms"] is not None)
    assert env.log()[0]["duration_ms"] >= 1000
    assert env.log()[0]["status"] is None  # nobody was there to receive the 201


def test_delay_request_arrives_after_the_client_died(env):
    env.plan(Fault(match="pay", action="delay_request", delay_s=1))
    worker = env.worker()
    go(worker)
    wait_until(env.log)
    worker.kill()
    worker.wait()
    assert env.effects == []
    wait_until(lambda: env.effects)
    wait_until(lambda: env.log()[0]["duration_ms"] is not None)
    assert env.log()[0]["status"] is None


def test_delay_response_forwards_at_once(env):
    env.plan(Fault(match="pay", action="delay_response", delay_s=1))
    started = time.monotonic()
    assert call(env.worker()) == "201 upstream-1 False"
    assert time.monotonic() - env.effects[0].at >= 0.95
    assert env.effects[0].at - started < 0.9

    env.plan(Fault(match="pay", action="delay_response", delay_s=1))
    assert call(env.worker(timeout=0.2)) == "ReadTimeout"
    assert len(env.effects) == 2
    wait_until(lambda: env.log()[1]["duration_ms"] is not None)
    assert [e["status"] for e in env.log()] == [201, None]


@pytest.mark.parametrize(("action", "effects"), [("kill_before", 0), ("kill_after", 1)])
def test_kill(env, action, effects):
    env.plan(Fault(match="pay", action=action))
    worker = env.worker()
    assert call(worker) == ""  # died without printing anything
    assert worker.wait(5) == -signal.SIGKILL
    assert len(env.effects) == effects

    # The fault was consumed: a restarted worker under the same token gets through.
    assert call(env.worker()).startswith("201 ")
    assert [(e["fault"], e["status"], e["signalled"]) for e in env.log()] == [
        (action, None, True),
        (None, 201, False),
    ]


def test_kill_before_with_a_delay_delivers_after_death(env):
    env.plan(Fault(match="pay", action="kill_before", delay_s=1))
    worker = env.worker()
    go(worker)
    assert worker.wait(0.8) == -signal.SIGKILL
    assert env.effects == []
    assert call(env.worker()) == "201 upstream-1 False"  # the successor overtakes it
    wait_until(lambda: len(env.effects) == 2)


def test_stop_after_freezes_then_resumes(env):
    env.plan(Fault(match="pay", action="stop_after", delay_s=1))
    worker = env.worker()
    go(worker)
    wait_until(lambda: state(worker) == "T")
    assert len(env.effects) == 1
    assert worker.stdout.readline() == "201 upstream-1 False\n"
    assert time.monotonic() - env.effects[0].at >= 0.95


def test_a_freeze_longer_than_the_client_timeout_still_delivers(env):
    env.plan(Fault(match="pay", action="stop_after", delay_s=1.5))
    worker = env.worker(timeout=0.5)
    assert call(worker) == "201 upstream-1 False"
    assert time.monotonic() - env.effects[0].at >= 1.45
    wait_until(lambda: env.log()[0]["duration_ms"] is not None)
    assert (env.log()[0]["status"], env.log()[0]["signalled"]) == (201, True)


@pytest.mark.parametrize(
    "timeout, seen",
    [
        (5, "201 upstream-2 False\n"),
        # Linux looks at the socket before the timeout, and the answer is already there.
        (0.5, "ReadTimeout\n" if sys.platform == "darwin" else "201 upstream-2 False\n"),
    ],
)
def test_freeze_before_holds_the_effect_and_then_delivers_its_answer(env, timeout, seen):
    """A client timeout runs on during the freeze. On macOS the worker then wakes up to it."""
    env.plan(Fault(match="pay", action="freeze_before", delay_s=1.5))
    worker, sent_at = env.worker(timeout=timeout), time.monotonic()
    go(worker)
    wait_until(lambda: state(worker) == "T")
    assert env.effects == [] and env.log()[0]["signalled"]
    assert call(env.worker()) == "201 upstream-1 False"  # the successor overtakes it
    assert worker.stdout.readline() == seen
    assert env.effects[1].at - sent_at >= 1.45
    assert state(worker) != "T"
    wait_until(lambda: env.log()[0]["duration_ms"] is not None)
    assert (env.log()[0]["status"], env.log()[0]["fault"]) == (201, "freeze_before")


def test_freeze_before_wakes_the_worker_even_if_the_upstream_is_down():
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]
    with proxy_server(f"http://127.0.0.1:{port}") as url:
        env = Env(url, [])
        try:
            env.plan(Fault(match="pay", action="freeze_before", delay_s=0.3))
            worker = env.worker()
            assert call(worker) in CUT
            assert state(worker) != "T"
            assert env.log()[0]["upstream_failed"] and env.log()[0]["signalled"]
        finally:
            env.close()


def test_clear_context_signals_before_the_response(env):
    env.plan(Fault(match="pay", action="clear_context"))
    assert call(env.worker()) == "201 upstream-1 True"
    assert len(env.effects) == 1


def test_nth_and_times_select_a_window_per_fault(env):
    env.plan(
        Fault(match="^/pay$", nth=2, times=2, action="error_503"),
        Fault(match="pay", nth=5, action="drop_request"),
    )
    worker = env.worker()
    other = env.worker(path="/erp")
    seen = [call(worker).split()[0]]
    assert call(other).startswith("201 ")  # a different path does not advance the count
    seen += [call(worker).split()[0] for _ in range(3)]
    assert seen == ["201", "503", "503", "201"]
    assert call(worker) in CUT  # the second fault counted all five on its own

    env.plan(Fault(match="pay", nth=2, action="error_503"), token="other")
    assert call(env.worker(token="other")).startswith("201 ")  # counts are per token


def test_method_limits_a_fault_and_its_count(env):
    env.plan(Fault(match="pay", method="POST", nth=2, action="error_503"))
    worker = env.worker()
    assert call(worker).startswith("201 ")
    assert env.http.get("/pay", headers={"X-Run-Token": "run"}).status_code == 201
    assert call(worker).startswith("503 ")


def test_first_listed_fault_wins(env):
    env.plan(Fault(match="pay", action="error_503"), Fault(match="p", action="drop_request"))
    assert call(env.worker()).startswith("503 ")


def test_forever(env):
    env.plan(Fault(match="pay", action="error_503", times=FOREVER))
    for _ in range(2):
        worker = env.worker()
        assert [call(worker)[:3] for _ in range(3)] == ["503"] * 3
    assert env.effects == []


def test_only_the_registered_pid_that_asked_is_signalled(env):
    env.plan(Fault(match="pay", action="kill_after", nth=2, times=2))
    first, second = env.worker(), env.worker()
    assert call(first).startswith("201 ")
    assert call(second) == ""
    assert second.wait(5) == -signal.SIGKILL
    assert first.poll() is None

    stranger = env.worker(register=False)
    assert call(stranger) in CUT
    assert stranger.poll() is None and first.poll() is None
    assert [(e["pid"], e["signalled"]) for e in env.log()] == [
        (first.pid, False),
        (second.pid, True),
        (None, False),
    ]


def test_a_pid_registered_for_another_token_is_not_signalled(env):
    env.plan(Fault(match="pay", action="kill_before"))
    outsider = env.worker(token="other")
    assert call(env.worker(register=False, pid=outsider.pid)) in CUT
    assert outsider.poll() is None


@pytest.mark.parametrize("pid", [0, 1, -1, 2**40, True, "12", None, os.getpid()])
def test_unsafe_pids_are_rejected(env, pid):
    assert env.register(pid).status_code == 422


def test_only_processes_started_under_the_proxy_can_be_registered(env):
    script = "import subprocess; subprocess.run(['sleep', '30'])"
    child = subprocess.Popen([sys.executable, "-c", script], start_new_session=True)
    try:
        grandchild = []

        def find():
            found = subprocess.run(["pgrep", "-P", str(child.pid)], capture_output=True, text=True)
            grandchild[:] = found.stdout.split()
            return grandchild

        wait_until(find)
        assert env.register(int(grandchild[0])).status_code == 204
        assert env.register(os.getppid()).status_code == 422  # ours, but not started here
        child.kill()
        child.wait()
        assert env.register(child.pid).status_code == 422
    finally:
        os.killpg(child.pid, signal.SIGKILL)


@pytest.mark.parametrize(
    "headers, status",
    [
        ({"Host": "evil.example"}, 400),
        ({"Host": "evil.example:80", "Origin": "http://evil.example:80"}, 400),
        ({"Origin": "http://evil.example"}, 403),
        ({"Origin": "null"}, 403),
        ({"Origin": "http://127.0.0.1:1"}, 403),
        ({"Content-Type": "text/plain"}, 415),
        ({"Content-Type": ""}, 415),
        ({"Content-Type": "application/json; charset=utf-8"}, 204),
    ],
)
def test_the_control_api_refuses_what_a_web_page_can_send(env, headers, status):
    worker = env.worker(register=False)
    body = json.dumps({"pid": worker.pid})
    plan = FaultPlan(faults=[Fault(match="pay", action="kill_after")]).model_dump_json()
    assert env.http.post("/_faults/run/pid", content=body, headers=JSON | headers).status_code == status
    assert env.http.put("/_faults/run", content=plan, headers=JSON | headers).status_code == status
    own = {"Origin": env.url, "Host": env.url.removeprefix("http://")}
    assert env.http.get("/_faults/run/log", headers=own).status_code == 200
    if status != 204:
        assert call(worker).startswith("201 ")  # no plan, no pid


def test_the_log_is_not_readable_through_a_rebound_name(env):
    assert env.http.get("/_faults/run/log", headers={"Host": "evil.example"}).status_code == 400


def test_forwarded_requests_may_have_any_host_origin_and_type(env):
    headers = {"Host": "a.example", "Origin": "http://b.example", "Content-Type": "text/plain"}
    assert env.http.post("/pay", content=b"x", headers=headers).status_code == 201


@pytest.mark.parametrize("reaped", [True, False])
@pytest.mark.parametrize(
    "action", ["kill_before", "kill_after", "freeze_before", "stop_after", "clear_context"]
)
def test_a_pid_that_already_exited_does_not_break_the_proxy(env, action, reaped):
    gone = env.worker()
    gone.kill()
    if reaped:
        gone.wait()
    else:
        wait_until(lambda: state(gone) == "Z")
    delay_s = 0.1 if action in ("freeze_before", "stop_after") else 0
    env.plan(Fault(match="pay", action=action, delay_s=delay_s))
    worker = env.worker(register=False, pid=gone.pid)
    outcome = call(worker)
    assert outcome in CUT if "kill" in action else outcome == "201 upstream-1 False"
    assert call(worker).startswith("201 ")
    assert env.log()[0]["fault"] == action and not env.log()[0]["signalled"]


def test_forwards_faithfully_without_hop_by_hop_headers(env):
    body = bytes(range(256))
    request = httpx.Request(
        "PUT",
        env.url,
        headers=[
            ("X-Run-Token", "run"),
            ("Idempotency-Key", "po:1"),
            ("X-Multi", "a"),
            ("X-Multi", "b"),
            ("Connection", "keep-alive, X-Hop"),
            ("X-Hop", "1"),
            ("TE", "trailers"),
        ],
        content=body,
        extensions={"target": b"/a%2Fb/../c%20d?q=1&q=%5B2%5D&empty="},
    )
    response = env.http.send(request)
    assert (response.status_code, response.text) == (201, "upstream-1")
    assert response.headers["x-upstream"] == "upstream"
    assert response.headers.get_list("set-cookie") == ["a=1", "b=2"]
    assert "keep-alive" not in response.headers

    effect = env.effects[0]
    assert effect[:2] == ("PUT", "/a%2Fb/../c%20d?q=1&q=%5B2%5D&empty=")
    assert effect.body == body
    headers = [(name.lower(), value) for name, value in effect.headers]
    assert ("idempotency-key", "po:1") in headers
    assert [v for k, v in headers if k == "x-multi"] == ["a", "b"]
    names = {name for name, _ in headers}
    assert not names & {"x-hop", "te", "keep-alive", "accept-encoding", "user-agent"}
    assert env.http.head("/x").headers["content-length"] == "10"


def test_a_chunked_body_is_forwarded_whole(env):
    assert env.http.post("/pay", content=iter([b"ab", b"cd"])).status_code == 201
    assert env.effects[0].body == b"abcd"


def test_a_truncated_upload_is_never_forwarded(env):
    host, port = env.http.base_url.host, env.http.base_url.port
    with socket.create_connection((host, port)) as sock:
        sock.sendall(
            b"POST /pay HTTP/1.1\r\nHost: x\r\nX-Run-Token: run\r\n"
            b"Content-Length: 9\r\n\r\nabc"
        )
        wait_until(env.log)
    wait_until(lambda: env.log()[0]["duration_ms"] is not None)
    assert env.effects == [] and env.log()[0]["status"] is None


def test_requests_without_a_token_pass_through(env):
    env.plan(Fault(match=".", action="drop_request", times=FOREVER))
    assert env.http.get("/pay").status_code == 201


def test_latency_applies_to_every_forwarded_request(env):
    env.plan(latency_ms=300)
    worker = env.worker()
    for _ in range(2):
        started = time.monotonic()
        assert call(worker).startswith("201 ")
        assert time.monotonic() - started >= 0.3


def test_ollama_gets_only_its_prefix():
    with (
        upstream_server() as (upstream, effects),
        # Longer than httpx waits by default, as a real model on a CPU does.
        upstream_server("ollama", delay_s=5.5) as (ollama, model_effects),
        proxy_server(upstream, ollama) as url,
        httpx.Client(base_url=url, trust_env=False, timeout=15) as http,
    ):
        assert http.post("/models/primary/v1/chat/completions?a=1").text == "ollama-1"
        assert http.post("/models/fallback/v1/chat/completions").text == "upstream-1"
        assert http.post("/models/primaryish").text == "upstream-2"
        assert [e.target for e in model_effects] == ["/v1/chat/completions?a=1"]
    with (
        upstream_server() as (upstream, effects),
        proxy_server(upstream) as url,
        httpx.Client(base_url=url, trust_env=False) as http,
    ):
        http.post("/models/primary/v1/chat/completions")
        assert [e.target for e in effects] == ["/models/primary/v1/chat/completions"]


def test_held_requests_do_not_block_the_others(env):
    env.plan(Fault(match="pay", action="delay_request", delay_s=2, times=FOREVER))
    held = [env.worker() for _ in range(8)]
    free = env.worker(path="/erp")
    started = time.monotonic()
    for worker in held:
        go(worker)
    wait_until(lambda: len(env.log()) == 8)
    assert call(free).startswith("201 ")
    assert time.monotonic() - started < 1.5
    assert all(worker.stdout.readline().startswith("201 ") for worker in held)
    assert time.monotonic() - started < 4  # held together, not one after another


def test_log(env):
    env.plan(Fault(match="pay", action="drop_response"))
    worker = env.worker(path="/pay?x=1")
    before = time.time()
    call(worker)
    call(worker)
    dropped, served = env.log()
    assert before - 0.1 <= dropped["started_at"] <= served["started_at"] <= time.time()
    assert dropped.pop("duration_ms") > 0 and dropped.pop("started_at")
    assert dropped == {
        "method": "POST",
        "path": "/pay",
        "status": None,
        "fault": "drop_response",
        "pid": worker.pid,
        "signalled": False,
        "upstream_failed": False,
    }
    assert (served["status"], served["fault"]) == (201, None)
    assert env.log("unknown") == []


def test_an_unreachable_upstream_is_a_transport_error():
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]
    with proxy_server(f"http://127.0.0.1:{port}") as url:
        env = Env(url, [])
        try:
            env.plan(Fault(match="pay", action="kill_after"))
            worker = env.worker()
            assert call(worker) in CUT
            assert worker.poll() is None
            assert env.log()[0]["fault"] == "kill_after" and not env.log()[0]["signalled"]
            assert env.log()[0]["upstream_failed"]
        finally:
            env.close()


def test_a_duplicate_that_never_arrived_is_marked():
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]

        def serve_one_request():
            conn, _ = sock.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
            conn, _ = sock.accept()
            conn.close()

        thread = threading.Thread(target=serve_one_request)
        thread.start()
        with proxy_server(f"http://127.0.0.1:{port}") as url:
            env = Env(url, [])
            try:
                env.plan(Fault(match="pay", action="duplicate_request"))
                response = env.http.post("/pay", headers={"X-Run-Token": "run"})
                assert (response.status_code, response.text) == (200, "ok")
                assert env.log()[0]["upstream_failed"]
            finally:
                env.close()
                thread.join(5)


@pytest.mark.parametrize(
    "bad",
    [
        {"match": "("},
        {"nth": 0},
        {"times": 0},
        {"action": "explode"},
        {"action": "delay_request", "delay_s": -1},
        {"action": "delay_request", "delay_s": float("nan")},
        {"action": "delay_request", "delay_s": float("inf")},
        {"action": "drop_response", "delay_s": 1},
        {"action": "delay_request"},
        {"action": "delay_response"},
        {"action": "stop_after", "delay_s": 0},
        {"action": "freeze_before"},
        {"method": "post"},
        {"dealy_s": 1},
    ],
)
def test_invalid_faults_are_rejected(bad):
    with pytest.raises(ValidationError):
        Fault(**({"match": "pay", "action": "drop_request"} | bad))


def test_an_invalid_plan_is_a_422_and_keeps_the_old_one(env):
    env.plan(Fault(match="pay", action="error_503"))
    for content in (json.dumps({"faults": [{"match": "("}]}), "{", ""):
        assert env.http.put("/_faults/run", content=content, headers=JSON).status_code == 422
    assert call(env.worker()).startswith("503 ")
