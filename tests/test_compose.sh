#!/usr/bin/env bash
# The committed repository, cloned and started with one command: the kill demo with each kind of
# provider, checked in the ledger. Needs docker, git, curl and python3. Takes a few minutes.
#
#     tests/test_compose.sh
#
# It uses its own project and free ports, and removes what it created. The build cache stays.
set -euo pipefail

repo=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
export COMPOSE_PROJECT_NAME="blackbox-test-$$"
export BLACKBOX_PORT=0 BLACKBOX_POSTGRES_PORT=0 # Docker chooses free ones
export BLACKBOX_OLLAMA=                         # the scripted model: the same answers every time

cleanup() {
  code=$?
  trap - EXIT
  trap '' INT TERM # a second Ctrl-C must not cut this short
  cd "$work/repo" 2>/dev/null && {
    [ $code = 0 ] || docker compose logs --tail 50 || true
    docker compose down --volumes --rmi local --remove-orphans --timeout 5 || code=1
  }
  rm -rf "$work"
  exit $code
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

git clone --quiet "$repo" "$work/repo"
cd "$work/repo"
echo "== $(git log -1 --format='%h %s')"
started=$SECONDS
docker compose up --detach --build --wait
echo "== up in $((SECONDS - started)) s"

port=$(docker compose port app 8080)
port=${port##*:}
for host in 127.0.0.1 localhost; do
  curl --silent --show-error --fail --noproxy '*' "http://$host:$port/" | grep '<div id="root">' >/dev/null
done
echo "== the interface is served on 127.0.0.1 and localhost"

python3 -I - "http://127.0.0.1:$port" <<'PYTHON'
import json
import sys
import time
import urllib.request

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(path, body=None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(sys.argv[1] + path, data, {"Content-Type": "application/json"})
    with opener.open(request, timeout=30) as response:
        return json.loads(response.read() or "null")


def wait(token, *statuses):
    give_up_at = time.monotonic() + 90
    while True:
        agents = call(f"/api/demo/{token}")["agents"]
        if agents["blackbox"]["status"] in statuses and agents["direct"]["status"] != "running":
            return agents
        assert time.monotonic() < give_up_at, agents
        time.sleep(0.5)


def check(what, found, expected):
    print(f"{what}: {found}", flush=True)
    assert found == expected, f"{what}: expected {expected}"


def counts(agent):
    return {kind: len(rows) for kind, rows in agent["ledger"].items()}


ONE_OF_EACH = {"payments": 1, "erp": 1, "emails": 1}

check("main model", call("/api/demo"), {"model": "scripted-deterministic"})
for mode in ("idempotent", "queryable", "opaque"):
    print(f"== {mode}, kill")
    token = call("/api/demo/start", {"mode": mode, "fault": "kill"})["token"]
    agents = wait(token, "completed", "needs_human", "failed")
    for name, agent in agents.items():
        killed = [entry for entry in agent["log"] if entry["fault"] == "kill_after"]
        check(f"{name} was killed", [entry["signalled"] for entry in killed], [True])
    check("direct, payments", len(agents["direct"]["ledger"]["payments"]), 2)
    blackbox = agents["blackbox"]
    if mode == "opaque":
        check("BLACKBOX", blackbox["status"], "needs_human")
        check("BLACKBOX, ledger", counts(blackbox), {"payments": 1, "erp": 0, "emails": 0})
        [approval] = [a for a in call("/api/approvals") if a["run_id"] == blackbox["run_id"]]
        [payment] = blackbox["ledger"]["payments"]
        decision = {"approved": True, "approved_by": "test_compose.sh", "result": payment}
        call(f"/api/approvals/{approval['id']}", decision)
        print("a person confirms the payment")
        blackbox = wait(token, "completed", "failed")["blackbox"]
    check("BLACKBOX", blackbox["status"], "completed")
    check("BLACKBOX, ledger", counts(blackbox), ONE_OF_EACH)
PYTHON
echo "== passed"
