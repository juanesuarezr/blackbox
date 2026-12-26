"""The API over real HTTP, and the demo with real processes."""

import json
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import httpx
import psycopg
import pytest
from blackbox_dashboard import app as app_module
from blackbox_dashboard.app import create_app
from blackbox_demo import controller as controller_module
from blackbox_demo.controller import create_router, find_ollama
from blackbox_demo.runtimes import MODEL
from blackbox_demo.services import ChatRequest, next_action
from blackbox_demo.supervisor import _serve
from fastapi import FastAPI, HTTPException
from test_crash_matrix import counts, own_postgres, wait_until  # noqa: F401

from blackbox_engine.store import Store
from blackbox_engine.types import RunStatus

HAPPENED = {"approved": True, "approved_by": "Ana", "result": {"id": "p1"}}


@contextmanager
def serve(*args, **options):
    with _serve(create_app(*args, **options)) as url, httpx.Client(base_url=url, timeout=20) as api:
        yield api


@pytest.fixture
def api(dsn, schema, tmp_path):
    with serve(dsn, schema, web=tmp_path / "web", benchmark=tmp_path / "summary.json") as api:
        yield api


@pytest.fixture
def store(dsn, schema):
    store = Store(dsn, schema)
    store.migrate()
    yield store
    store.close()


def begin(store, run_id="r"):
    store.create_run("agent", {"po": 1}, run_id)
    return store.claim("worker", 30, run_id)


def ask(store, kind="unknown", run_id="r"):
    return store.request_approval(begin(store, run_id), 0, "pay", {"po": 1}, "in doubt", kind)


def read_stream(api, path, headers=None):
    """The seqs of a stream that ends by itself, and its last event."""
    text = api.get(path, headers=headers).text
    ids = [int(line[4:]) for line in text.splitlines() if line.startswith("id: ")]
    return ids, text.strip().split("\n\n")[-1]


# Runs


def test_runs_and_time_travel_are_read_only(api, store):
    lease = begin(store)
    store.finish(lease, RunStatus.COMPLETED, {"text": "\ud800"})  # not valid UTF-8
    before = store.get_run("r"), store.events("r")
    assert [run["run_id"] for run in api.get("/api/runs").json()] == ["r"]
    run = api.get("/api/runs/r").json()
    assert run["input"] == {"po": 1} and [e["seq"] for e in run["events"]] == [1, 2, 3]
    states = [api.get("/api/runs/r/state", params={"seq": seq}).json() for seq in range(4)]
    assert [s["status"] for s in states] == ["PENDING", "PENDING", "RUNNING", "COMPLETED"]
    assert api.get("/api/runs/r/state").json() == states[-1]
    assert states[-1]["spend_usd"] == "0"
    assert (store.get_run("r"), store.events("r")) == before


def test_unknown_and_invalid_requests(api):
    for path in ("runs/x", "runs/x/state", "runs/x/stream", "benchmark", "nothing"):
        response = api.get(f"/api/{path}")
        assert response.status_code == 404 and response.json()["detail"], path
    for path in ("runs?limit=0", "runs/x/state?seq=-1", "runs/x/stream?after=a", "runs/%00"):
        assert api.get(f"/api/{path}").status_code == 422, path
    assert api.get("/api/runs/x/stream", headers={"Last-Event-ID": "a"}).status_code == 422
    assert api.get("/openapi.json").status_code == 404


def test_benchmark_and_web_are_served_if_present(api, dsn, schema, tmp_path):
    (tmp_path / "summary.json").write_text('{"runs": 1}')
    assert api.get("/api/benchmark").json() == {"runs": 1}
    (tmp_path / "web").mkdir()
    (tmp_path / "web/index.html").write_text("<h1>hi</h1>")
    with serve(dsn, schema, web=tmp_path / "web") as api:
        page = api.get("/")
        assert page.text == "<h1>hi</h1>" and page.headers["x-frame-options"] == "DENY"
        assert api.get("/api/runs").json() == []


def test_a_run_id_may_contain_slashes(api, store):
    store.finish(begin(store, "team/a b?/1"), RunStatus.COMPLETED)
    path = "/api/runs/team/a%20b%3F/1"
    for path in (path, path.replace("/1", "%2F1")):
        assert api.get(path).json()["run_id"] == "team/a b?/1"
        assert api.get(f"{path}/state?seq=2").json()["status"] == "RUNNING"
        assert read_stream(api, f"{path}/stream?after=1")[0] == [2, 3]


def test_a_dropped_schema_is_created_again(api, dsn, schema):
    assert api.get("/api/runs").json() == []
    with psycopg.connect(dsn) as conn:
        conn.execute(f"DROP SCHEMA {schema} CASCADE")
    assert api.get("/api/runs").status_code == 503
    assert api.get("/api/runs").json() == []


# Security


@pytest.mark.parametrize("chunked", [False, True])
def test_large_bodies_are_refused(api, store, chunked):
    def body(size):
        text = json.dumps(HAPPENED | {"result": "x" * size}).encode()
        return iter([text[:100], text[100:]]) if chunked else text

    path, headers = f"/api/approvals/{ask(store)}", {"Content-Type": "application/json"}
    for size in (1_000_000, 8_000_000):
        response = api.post(path, content=body(size), headers=headers)
        assert response.status_code == 413 and response.json()["detail"]
    assert store.list_approvals()[0].approved is None
    assert api.post(path, content=body(990_000), headers=headers).status_code == 204


def test_requests_from_elsewhere_are_refused(api, store):
    path, host = f"/api/approvals/{ask(store)}", api.base_url.netloc.decode()
    for origin in ("http://evil.example", "null", "", "http://[", "http://127.0.0.1:1"):
        response = api.post(path, json=HAPPENED, headers={"Origin": origin})
        assert response.status_code == 403, origin
    for rebound in ("evil.example", f"evil.example:{api.base_url.port}", "127.0.0.1.evil.example"):
        headers = {"Host": rebound, "Origin": f"http://{rebound}"}
        assert api.post(path, json=HAPPENED, headers=headers).status_code == 400
        assert api.get("/api/runs", headers=headers).status_code == 400
    for content_type in ("text/plain", "application/x-www-form-urlencoded", ""):
        headers = {"Content-Type": content_type}
        response = api.post(path, content=json.dumps(HAPPENED), headers=headers)
        assert response.status_code == 415
    assert store.list_approvals()[0].approved is None
    headers = {"Origin": f"http://{host}", "Content-Type": "application/json; charset=utf-8"}
    assert api.post(path, json=HAPPENED, headers=headers).status_code == 204


# Approvals


def test_an_approval_is_decided_once(api, store):
    path = f"/api/approvals/{ask(store)}"
    answers = []
    threads = [
        threading.Thread(target=lambda: answers.append(api.post(path, json=HAPPENED).status_code))
        for _ in range(5)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(answers) == [204, 409, 409, 409, 409]
    approval = api.get("/api/approvals").json()[0]
    assert (approval["approved"], approval["decided_by"]) == (True, "Ana")
    assert approval["result"] == {"id": "p1"}


@pytest.mark.parametrize(
    "change",
    [
        {"result": None},  # it happened, but without its result
        {"approved": False},  # it did not happen, and yet has a result
        {"approved": "yes"},
        {"approved_by": " "},
        {"approved_by": None},
        {"extra": 1},
        {"result": float("nan")},
        {"note": float("nan")},
    ],
)
def test_invalid_decisions_change_nothing(api, store, change):
    path = f"/api/approvals/{ask(store)}"
    body = json.dumps(HAPPENED | change)
    response = api.post(path, content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 422 and response.json()["detail"]
    assert store.list_approvals()[0].approved is None


def test_unknown_approval_is_404(api):
    assert api.post("/api/approvals/x", json=HAPPENED).status_code == 404


# Stream


def test_stream_resumes_without_gaps_or_duplicates(api, store):
    lease = begin(store)
    received, connected = [], threading.Event()

    def listen():
        with api.stream("GET", "/api/runs/r/stream") as response:
            for line in response.iter_lines():
                connected.set()
                if line.startswith("id: "):
                    received.append(int(line[4:]))

    listener = threading.Thread(target=listen)
    listener.start()
    connected.wait(5)
    for n in range(20):
        store.append(lease, "note", {"n": n, "text": "line\n\nbreak"})
        time.sleep(0.03)
    store.finish(lease, RunStatus.COMPLETED)
    listener.join(5)  # it ends by itself
    assert not listener.is_alive() and received == list(range(1, 24))

    ids, last = read_stream(api, "/api/runs/r/stream?after=20")
    assert ids == [21, 22, 23]
    assert last == 'event: end\ndata: {"status": "COMPLETED"}'
    assert read_stream(api, "/api/runs/r/stream?after=2", {"Last-Event-ID": "22"})[0] == [23]
    assert read_stream(api, "/api/runs/r/stream?after=23")[0] == []


def test_stream_heartbeats_and_stops_with_its_client(api, store, monkeypatch):
    monkeypatch.setattr(app_module, "HEARTBEAT", 0.1)
    begin(store)
    polls, events = [], Store.events
    monkeypatch.setattr(Store, "events", lambda *args: polls.append(1) or events(*args))
    with api.stream("GET", "/api/runs/r/stream") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = response.iter_lines()
        assert next(line for line in lines if line.startswith(":")) == ": heartbeat"
        assert api.get("/api/runs").status_code == 200  # the event loop is free
    time.sleep(0.5)
    stopped_at = len(polls)
    time.sleep(0.7)
    assert stopped_at and len(polls) == stopped_at


# Postgres going away


def test_postgres_down_is_503_until_it_is_back(own_postgres):  # noqa: F811
    own_postgres.kill()
    router = create_router(own_postgres.dsn)
    with serve(own_postgres.dsn, demo=router) as api:  # it starts without Postgres
        for response in (
            api.get("/api/runs"),
            api.post("/api/approvals/x", json=HAPPENED),
            api.post("/api/demo/start", json={"mode": "opaque"}),
        ):
            assert response.status_code == 503
            assert response.json() == {"detail": "the database is unavailable"}
        own_postgres.start()
        assert api.get("/api/runs").json() == []

        store = Store(own_postgres.dsn)
        lease = begin(store)
        with api.stream("GET", "/api/runs/r/stream") as response:
            ids = (int(line[4:]) for line in response.iter_lines() if line.startswith("id: "))
            assert [next(ids), next(ids)] == [1, 2]
            own_postgres.kill()
            wait_until(lambda: api.get("/api/runs").status_code == 503)
            time.sleep(0.5)
            own_postgres.start()
            store.finish(lease, RunStatus.COMPLETED)
            assert list(ids) == [3]  # the same stream goes on
        store.close()


# The demo


@pytest.fixture
def demo(dsn, schema, tmp_path, monkeypatch):
    """The API with the demo. Remembers the pid of every worker, to see that none is left."""
    pids, supervise = [], controller_module.supervise

    def spy(*args, on_worker, **options):
        def register(worker):
            pids.append(worker.pid)
            on_worker(worker)

        return supervise(*args, on_worker=register, **options)

    monkeypatch.setattr(controller_module, "supervise", spy)
    with serve(dsn, schema, demo=create_router(dsn, schema), web=tmp_path) as api:

        def start(mode, fault=None):
            response = api.post("/api/demo/start", json={"mode": mode, "fault": fault})
            assert response.status_code == 200, response.text
            return response.json()["token"]

        def show(token):
            return api.get(f"/api/demo/{token}").json()["agents"]

        def ended(token):
            agents = show(token)
            return "running" not in [a["status"] for a in agents.values()] and agents

        yield SimpleNamespace(api=api, start=start, show=show, ended=ended, pids=pids)
    assert pids and not any(map(alive, pids))


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@pytest.mark.parametrize("fault", ["kill", "drop_response"])
def test_demo_waits_for_a_human_and_finishes(demo, fault):
    token = demo.start("opaque", fault)
    agents = wait_until(lambda: demo.ended(token), 60)
    direct, blackbox = agents["direct"], agents["blackbox"]
    assert direct["status"] == "completed" and counts(direct["ledger"]) == [2, 1, 1]
    assert blackbox["status"] == "needs_human" and blackbox["outcome"]["needs_human"]
    assert counts(blackbox["ledger"]) == [1, 0, 0]
    assert any(entry["fault"] for entry in blackbox["log"])
    assert direct["run_id"] is None and direct["order"]["sku"] == blackbox["order"]["sku"]

    approval = demo.api.get("/api/approvals").json()[0]
    assert approval["run_id"] == blackbox["run_id"]
    payment = blackbox["ledger"]["payments"][0]
    decision = {"approved": True, "approved_by": "Ana", "result": payment}
    assert demo.api.post(f"/api/approvals/{approval['id']}", json=decision).status_code == 204
    final = wait_until(lambda: demo.show(token)["blackbox"]["outcome"] != blackbox["outcome"]
                       and demo.ended(token), 30)["blackbox"]  # fmt: skip
    assert final["status"] == "completed" and final["outcome"]["claimed_success"]
    assert final["outcome"]["started_at"] == blackbox["outcome"]["started_at"]
    assert final["outcome"]["exit_codes"] == [*blackbox["outcome"]["exit_codes"], 0]
    assert counts(final["ledger"]) == [1, 1, 1]
    assert final["ledger"]["payments"] == [payment]

    run = demo.api.get(f"/api/runs/{final['run_id']}").json()
    assert run["status"] == "COMPLETED" and run["result"]["payment_id"] == payment["id"]
    state = demo.api.get(f"/api/runs/{final['run_id']}/state").json()
    paid = next(call for call in state["calls"] if call["tool"] == "pay_supplier")
    assert (paid["source"], paid["result"], state["spend_usd"]) == ("human", payment, "10000")


def test_a_new_demo_can_start_while_another_waits_for_a_human(demo):
    first = demo.start("opaque", "kill")
    paused = wait_until(lambda: demo.ended(first), 60)["blackbox"]
    second = demo.start("idempotent")
    assert demo.api.post("/api/demo/start", json={"mode": "opaque"}).status_code == 409
    approval = demo.api.get("/api/approvals").json()[0]
    decision = HAPPENED | {"result": paused["ledger"]["payments"][0]}
    demo.api.post(f"/api/approvals/{approval['id']}", json=decision)
    time.sleep(1)
    assert demo.show(first)["blackbox"]["status"] == "needs_human"  # it waits for its turn
    agents = wait_until(lambda: demo.ended(second), 60)
    assert [counts(a["ledger"]) for a in agents.values()] == [[1, 1, 1]] * 2
    wait_until(lambda: demo.show(first)["blackbox"]["status"] == "completed", 30)
    assert counts(demo.show(first)["blackbox"]["ledger"]) == [1, 1, 1]


@pytest.mark.parametrize("mode", ["idempotent", "queryable"])
def test_demo_kill_by_hand(demo, mode):
    assert demo.api.post("/api/demo/kill", json={}).json() == {"killed": []}
    bystander = os.getpid()
    token = demo.start(mode)

    def paying():
        agents = demo.show(token).values()
        return all(any("payments" in e["path"] for e in a["log"]) for a in agents)

    wait_until(paying)
    assert demo.api.post("/api/demo/kill", json={}).json() == {"killed": ["direct", "blackbox"]}
    assert alive(bystander)
    agents = wait_until(lambda: demo.ended(token), 60)
    assert all(a["status"] == "completed" and a["outcome"]["restarts"] == 1 for a in agents.values())
    assert counts(agents["blackbox"]["ledger"]) == [1, 1, 1]
    assert len(agents["direct"]["ledger"]["payments"]) == 2  # the proxy delivered the first one
    assert demo.api.post("/api/demo/kill", json={}).json() == {"killed": []}


def test_a_worker_killed_after_asking_a_human_can_still_go_on(demo, monkeypatch):
    """Its last restart or the deadline is spent, so all the supervisor knows is that it died."""
    supervise = controller_module.supervise

    def killed_too_late(*args, **options):
        return replace(supervise(*args, **options), needs_human=False)

    monkeypatch.setattr(controller_module, "supervise", killed_too_late)
    token = demo.start("opaque", "kill")
    paused = wait_until(lambda: demo.ended(token), 60)["blackbox"]
    assert paused["status"] == "needs_human" and paused["outcome"]["needs_human"]
    approval = demo.api.get("/api/approvals").json()[0]
    decision = HAPPENED | {"result": paused["ledger"]["payments"][0]}
    assert demo.api.post(f"/api/approvals/{approval['id']}", json=decision).status_code == 204
    wait_until(lambda: demo.show(token)["blackbox"]["status"] == "completed", 30)
    assert counts(demo.show(token)["blackbox"]["ledger"]) == [1, 1, 1]


def test_a_paused_run_whose_database_is_wiped_does_not_start_over(demo, dsn, schema):
    token = demo.start("opaque", "kill")
    paused = wait_until(lambda: demo.ended(token), 60)["blackbox"]
    workers = len(demo.pids)
    with psycopg.connect(dsn) as conn:
        conn.execute(f"DROP SCHEMA {schema} CASCADE")
    wait_until(lambda: demo.api.get("/api/runs").status_code == 200)  # the API creates it again
    wait_until(lambda: demo.show(token)["blackbox"]["status"] == "failed")
    assert demo.show(token)["blackbox"]["ledger"] == paused["ledger"]
    assert len(demo.pids) == workers


def test_a_run_cut_by_the_deadline_goes_on(demo, monkeypatch):
    monkeypatch.setattr(controller_module, "DEADLINE", 5)  # an order takes about 7
    agents = wait_until(lambda t=demo.start("idempotent"): demo.ended(t), 60)
    assert agents["direct"]["status"] == "failed"
    assert agents["blackbox"]["status"] == "completed"
    assert agents["blackbox"]["outcome"]["restarts"] >= 1
    assert counts(agents["blackbox"]["ledger"]) == [1, 1, 1]


@pytest.mark.parametrize("status, supervised", [
    (RunStatus.RUNNING, 1 + controller_module.EXTRA_ROUNDS),
    (RunStatus.FAILED, 1),
    (RunStatus.NONDETERMINISTIC, 1),
    (None, 1),
])  # fmt: skip
def test_a_hopeless_run_ends_as_failed(dsn, schema, store, monkeypatch, status, supervised):
    calls = []

    def supervise(variant, mode, order, token, *args, **options):
        calls.append(variant)
        if variant == "blackbox" and status and calls.count("blackbox") == 1:
            lease = begin(store, token)
            if status != RunStatus.RUNNING:
                store.finish(lease, status)
        return controller_module.Outcome(
            claimed_success=False,
            needs_human=False,
            restarts=5,
            started_at=1.0,
            ended_at=2.0,
            nondeterministic=status == RunStatus.NONDETERMINISTIC,
            exit_codes=[1],
        )

    monkeypatch.setattr(controller_module, "supervise", supervise)
    with serve(dsn, schema, demo=create_router(dsn, schema)) as api:
        token = api.post("/api/demo/start", json={"mode": "opaque"}).json()["token"]

        def blackbox():
            return api.get(f"/api/demo/{token}").json()["agents"]["blackbox"]

        wait_until(lambda: blackbox()["status"] == "failed")
        assert calls.count("blackbox") == supervised
        outcome = blackbox()["outcome"]
        assert outcome["restarts"] == 6 * supervised - 1
        assert outcome["exit_codes"] == [1] * supervised
        assert outcome["nondeterministic"] == (status == RunStatus.NONDETERMINISTIC)


def test_demo_model_down(demo):
    agents = wait_until(lambda t=demo.start("queryable", "model_down"): demo.ended(t), 60)
    assert agents["direct"]["status"] == "failed" and counts(agents["direct"]["ledger"]) == [0] * 3
    assert agents["blackbox"]["status"] == "completed"
    assert counts(agents["blackbox"]["ledger"]) == [1, 1, 1]


def test_demo_with_a_real_model(dsn, schema, monkeypatch):
    """It is slow, pays an expensive supplier, and then fails, so the script takes over."""
    ollama, asked = FastAPI(), []

    @ollama.get("/api/tags")
    def tags():
        return {"models": [{"name": "real:3b"}]}

    @ollama.post("/v1/chat/completions")
    def chat(body: dict):
        asked.append(body["model"])
        action = next_action(ChatRequest.model_validate(body).messages)
        if len(asked) == 1:
            time.sleep(controller_module.SETTINGS["client_timeout"] + 0.5)
        if action["tool"] == "pay_supplier":
            action["args"] |= {"supplier_id": "globex", "amount_usd": 11200}
        if action["tool"] == "update_erp" and action["args"]["po_id"].endswith("-blackbox"):
            raise HTTPException(500)
        return {"choices": [{"message": {"content": json.dumps(action)}}]}

    with _serve(ollama) as url:
        monkeypatch.setenv("BLACKBOX_OLLAMA", url)
        monkeypatch.setenv("BLACKBOX_MODEL", "real:7b")
        assert find_ollama() == (None, MODEL)
        monkeypatch.setenv("BLACKBOX_MODEL", "real:3b")
        assert find_ollama() == (url, "real:3b")
        with serve(dsn, schema, demo=create_router(dsn, schema, *find_ollama())) as api:
            assert api.get("/api/demo").json() == {"model": "real:3b"}
            token = api.post("/api/demo/start", json={"mode": "queryable"}).json()["token"]
            wait_until(lambda: "running" not in [
                a["status"] for a in api.get(f"/api/demo/{token}").json()["agents"].values()
            ], 60)  # fmt: skip
            demo = api.get(f"/api/demo/{token}").json()
            run = api.get(f"/api/runs/{demo['agents']['blackbox']['run_id']}").json()
    assert demo["model"] == "real:3b" and set(asked) == {"real:3b"}
    for agent in demo["agents"].values():
        assert agent["status"] == "completed" and counts(agent["ledger"]) == [1, 1, 1]
        assert agent["ledger"]["erp"][0]["supplier_id"] == "globex"
    answers = [e["data"]["model"] for e in run["events"] if e["type"] == "model_committed"]
    assert answers == ["real:3b"] * 3 + [MODEL] + ["real:3b"] * 2
    # The server is gone.
    assert find_ollama() == (None, MODEL)


def test_demo_refuses_invalid_requests(demo):
    for body in ({}, {"mode": "x"}, {"mode": "opaque", "fault": "x"}, {"mode": "opaque", "y": 1}):
        assert demo.api.post("/api/demo/start", json=body).status_code == 422
    assert demo.api.get("/api/demo/x").status_code == 404
    headers = {"Origin": "http://evil.example"}
    for path in ("start", "kill"):
        response = demo.api.post(f"/api/demo/{path}", json={"mode": "opaque"}, headers=headers)
        assert response.status_code == 403
    # Two at the same time: one starts. Leaving now must also kill its workers.
    answers = []
    body = {"mode": "opaque"}
    threads = [
        threading.Thread(
            target=lambda: answers.append(demo.api.post("/api/demo/start", json=body).status_code)
        )
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(answers) == [200, 409, 409, 409]
    wait_until(lambda: len(demo.pids) == 2)
