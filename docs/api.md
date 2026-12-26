# Dashboard API

    docker compose up                              # http://127.0.0.1:8080, all in containers

    docker compose up -d --wait postgres
    uv run python -m blackbox_demo.controller      # http://127.0.0.1:8080, with the live demo
    uv run python -m blackbox_dashboard.app        # any database (BLACKBOX_DSN), without /api/demo

The examples are real responses. `…` marks what was cut. The web build is served from
`apps/dashboard/web/dist` if it exists when the server starts.

## Conventions

- Dates are ISO 8601 with offset. `started_at` and `ended_at` in the demo's `log` and `outcome`
  are Unix seconds. Money and cost are strings (`"10000"`), so that no decimal is lost.
- An error is `{"detail": "text"}`. A validation error (422) is
  `{"detail": [{"type": "greater_than_equal", "loc": ["query", "limit"], "msg": "Input should be …"}]}`.
- 503 `{"detail": "the database is unavailable"}`: try again later. After a 503 to a decision,
  read the approval again, because it may have been saved.
- A POST needs `Content-Type: application/json` (else 415) and, if it has an `Origin`, one equal
  to its `Host` (else 403). Its body can have up to 1,000,000 bytes (else 413).
- The `Host` must be `localhost` or `127.0.0.1` (else 400, as text).
  A development proxy must therefore keep the browser's `Host` (Vite: `changeOrigin: false`).

## Runs

`GET /api/runs?limit=100`: newest first.

```json
[{"run_id": "812831719ff040acadcb2ad6fee9ca12", "agent": "purchase",
  "input": {"po_id": "PO-cfdcc1712101-blackbox", "sku": "WIDGET"}, "labels": {},
  "status": "RUNNING", "result": null, "error": null,
  "lease_owner": "host.local:90455", "lease_epoch": 3,
  "lease_expires_at": "2026-12-26T00:29:45.457175+00:00", "wake_at": null,
  "created_at": "2026-12-26T00:29:31.985835+00:00", "updated_at": "2026-12-26T00:29:44.121102+00:00"}]
```

`status`: `PENDING`, `RUNNING`, `WAITING_APPROVAL`, `WAITING_OPERATION`, `NEEDS_HUMAN`, and the
final ones `COMPLETED`, `FAILED`, `NONDETERMINISTIC`.

`GET /api/runs/{run_id}`: the same object plus `events`. 404 if there is no such run. An id may
contain `/`, but use `encodeURIComponent` anyway, for `?` and `#`. The detail of a run whose id
ends in `/state` or `/stream` cannot be opened, as it reads as one of the routes below.

```json
{"run_id": "8128…", "status": "RUNNING", "…": "…", "events": [
  {"run_id": "8128…", "seq": 17, "type": "call_started", "position": 8,
   "data": {"previous_error": null, "tool": "pay_supplier", "effect": "write",
            "business_key": "po:PO-cfdcc1712101-blackbox", "args_hash": "3268…", "spend_usd": "10000"},
   "at": "2026-12-26T00:29:35.125743+00:00"}]}
```

Event types: `run_created`, `run_claimed`, `run_finished`, `policy_decided`, `call_started`,
`call_unknown`, `call_committed`, `call_failed`, `call_denied`, `call_conflict`,
`model_fallback`, `model_committed`, `approval_requested`, `approval_decided`.

`GET /api/runs/{run_id}/state?seq=20`: the state after that event, or now without `seq`. It is
rebuilt from the events and changes nothing. `seq=0` is before the first event.

```json
{"seq": 20, "status": "NEEDS_HUMAN", "epoch": 2, "model_cost_usd": "0", "spend_usd": "10000",
 "result": null, "error": null,
 "waiting_for": {"kind": "unknown", "position": 8, "tool": "pay_supplier",
   "key": "po:PO-cfdcc1712101-blackbox", "approval_id": "54431924b21c4d3ba03b0a0544f1d0a5",
   "reason": "cannot tell whether it happened: an earlier attempt was interrupted"},
 "calls": ["…"]}
```

`waiting_for.kind` is `policy` or `unknown` (a human), or `operation` (another run; there the
other fields can be null). `calls` is in order of position. A payment that a human confirmed, and
a model call that fell back:

```json
[{"position": 8, "tool": "pay_supplier", "effect": "write", "key": "po:PO-cfdcc1712101-blackbox",
  "args": {"amount_usd": 10000, "po_id": "PO-cfdcc1712101-blackbox", "supplier_id": "acme"},
  "status": "COMMITTED", "started_at": "2026-12-26T00:29:35.120642+00:00",
  "ended_at": "2026-12-26T00:29:43.029569+00:00", "attempts": 1,
  "error": "an earlier attempt was interrupted",
  "result": {"id": "92def77e55ac40c780405acb705dd10f", "amount_usd": 10000.0, "…": "…"},
  "source": "human",
  "policy": {"decision": "allow", "rule": null, "reason": "no rule matched", "policy_hash": "a074…"},
  "provider": null, "model": null, "input_tokens": null, "output_tokens": null, "cost_usd": "0"},
 {"position": 1, "tool": "model", "effect": "read", "key": null, "args": {"messages": ["…"]},
  "status": "COMMITTED", "started_at": "2026-12-26T00:30:06.451939+00:00",
  "ended_at": "2026-12-26T00:30:07.098823+00:00", "attempts": 2, "error": "HTTP 503",
  "result": {"tool": "check_inventory", "args": {"sku": "WIDGET"}}, "source": "call",
  "policy": {"decision": "allow", "…": "…"}, "provider": "fallback",
  "model": "scripted-deterministic", "input_tokens": 163, "output_tokens": 14, "cost_usd": "0"}]
```

- Call `status`: `PENDING`, `WAITING_APPROVAL`, `STARTED`, `UNKNOWN`, `NEEDS_HUMAN`, `CLEARED` (a
  human said that it did not happen), `CONFLICT`, `COMMITTED`, `FAILED`, `DENIED`.
- `source`: `call`, `lookup`, `operation` (another call had done it) or `human`.
- `error` is the last one and stays after a recovery: `status` tells whether the call failed.
- `ended_at` is null while a call is in progress. `attempts` is null for reads.
  When a run resends what another run had sent and a human cleared, it says 1 until the outcome.
- `tool: "model"` is a model call. `context_lost` is a local step of the demo agent, of 0 ms.

`GET /api/runs/{run_id}/stream?after=0`: Server-Sent Events with `seq > after`, as they happen.
`Last-Event-ID` wins over `after`. After the last event of a finished run it sends `end` and
closes. **Call `source.close()` on `end`**, or EventSource reconnects forever. Comments
(`: heartbeat`) arrive after 15 s of silence. It stays open while a run is paused, or Postgres away.

```
id: 39
data: {"run_id": "8128…", "seq": 39, "type": "run_finished", "position": null, "data": {"status": "COMPLETED", "result": {"po_id": "PO-cfdcc1712101-blackbox", "payment_id": "92de…"}, "error": null, "wake_after": null}, "at": "2026-12-26T00:29:46.608013+00:00"}

event: end
data: {"status": "COMPLETED"}
```

## Approvals

`GET /api/approvals?limit=100`: pending first (`approved: null`), then newest first.

```json
[{"id": "54431924b21c4d3ba03b0a0544f1d0a5", "run_id": "812831719ff040acadcb2ad6fee9ca12",
  "position": 8, "kind": "unknown", "tool": "pay_supplier",
  "business_key": "po:PO-cfdcc1712101-blackbox",
  "args": {"amount_usd": 10000, "po_id": "PO-cfdcc1712101-blackbox", "supplier_id": "acme"},
  "reason": "cannot tell whether it happened: an earlier attempt was interrupted",
  "created_at": "2026-12-26T00:29:37.637674+00:00",
  "approved": null, "decided_by": null, "decided_at": null, "note": null, "result": null}]
```

`POST /api/approvals/{id}`: answers 204 without a body.

```json
{"approved": true, "approved_by": "Ana", "note": "seen in the bank",
 "result": {"id": "92def77e55ac40c780405acb705dd10f", "amount_usd": 10000.0, "…": "…"}}
```

- `kind: "policy"`: `approved` allows the call. Send no `result`.
- `kind: "unknown"`: `approved: true` means "it did happen" and needs its `result`, which the
  agent receives as the tool's answer. In the demo, send the payment row of the ledger:
  the agent needs its `id`. `approved: false` means "it did not happen", and **sends it again**, except
  that a key conflict makes the call fail, and a policy that denies the resend still applies.
- `approved_by` is required free text. Nobody verifies it, and the interface must say so.
- 409 `{"detail": "this approval was already decided"}`. 404 if it does not exist. 422
  `{"detail": "a result is required to confirm that it happened, and only then"}`.

## Demo

`POST /api/demo/start` with `{"mode": "opaque", "fault": "kill"}`. `mode`: `idempotent`,
`queryable`, `opaque`. `fault`: `kill`, `drop_response`, `model_down` or `null`. 409
`{"detail": "a demo is already running"}` while one runs; one that waits for a human does not count.

```json
{"token": "9200637c118b48e584b6f11f3dc3b337", "mode": "opaque", "fault": "kill",
 "model": "scripted-deterministic", "injected_latency_ms": 600,
 "settings": {"client_timeout": 2.0, "settles_within": 4.0, "lease_ttl": 2.0},
 "agents": {
  "direct": {"order": {"po_id": "PO-cfdcc1712101-direct", "sku": "WIDGET"},
             "run_id": null, "status": "running", "outcome": null},
  "blackbox": {"order": {"po_id": "PO-cfdcc1712101-blackbox", "sku": "WIDGET"},
               "run_id": "812831719ff040acadcb2ad6fee9ca12", "status": "running", "outcome": null}}}
```

The latency is injected and must be shown as such. Settings are in seconds.

`GET /api/demo`: `{"model": "qwen2.5:3b"}`, the main model, chosen when the server starts. It is
`BLACKBOX_MODEL` if the Ollama at `BLACKBOX_OLLAMA` has it, and the scripted one otherwise. With
Ollama, `settings` also has its `model_timeout`. The fallback is always the scripted model, and only
BLACKBOX has one. The journal tells which model gave each answer.

`GET /api/demo/{token}`: the same, and for each agent its `log` and `ledger`.

```json
{"token": "9200…", "…": "…", "agents": {"direct": {
  "order": {"po_id": "PO-cfdcc1712101-direct", "sku": "WIDGET"}, "run_id": null, "status": "completed",
  "outcome": {"claimed_success": true, "needs_human": false, "restarts": 1,
              "started_at": 1798244971.695174, "ended_at": 1798244982.713145,
              "nondeterministic": false, "exit_codes": [-9, 0]},
  "log": [
   {"method": "POST", "path": "/opaque/payments", "started_at": 1798244975.048149,
    "duration_ms": 604.1, "status": null, "fault": "kill_after", "pid": 90341, "signalled": true},
   {"method": "POST", "path": "/models/primary/v1/chat/completions", "started_at": 1798244975.9019232,
    "duration_ms": 605.5, "status": 200, "fault": null, "pid": 90378, "signalled": false}],
  "ledger": {
   "payments": [
    {"id": "90c408a075f14452aaad0e6f4531e104", "po_id": "PO-cfdcc1712101-direct", "supplier_id": "acme",
     "amount_usd": 10000.0, "reference": null, "created_at": "2026-12-26T00:29:35.651269+00:00"},
    {"id": "9cd2193b085741e987af4ddd24bf0f6c", "…": "…"}],
   "erp": ["…"], "emails": ["…"]}}, "blackbox": {"…": "…"}}}
```

- Agent `status`: `running`, `needs_human`, `completed`, `failed`. `outcome` is what the agent
  claims, null while it runs. The `ledger` is the truth. If a worker dies too late to tell that
  its run waits for a human, `status` and `needs_human` still say so, from the journal.
- `exit_codes` has one per worker, in order: 0 done, 1 failed, 10 needs a human, 11
  nondeterministic, 75 try later (not a restart), and negative for a signal (-9 is SIGKILL).
  `nondeterministic` means that the replay did not match the journal: a defect, shown as `failed`.
- `log`: `duration_ms` is null while a request is in progress. `status` is null if the client got
  no answer. `fault` is the injected one. A new `pid` means that the worker was restarted.
- After a decision, the controller continues the BLACKBOX run by itself: `needs_human` becomes
  `running` in about 0.3 s, or when the demo that is running ends, and then `completed`.
- Demos live in memory. After a restart of the server they are 404, and a run that was still
  waiting for a human can be decided but not continued.

`POST /api/demo/kill` with `{}`: SIGKILL to the live workers, which the supervisor then restarts.
The list is empty if none is alive.

```json
{"killed": ["direct", "blackbox"]}
```

## Benchmark

`GET /api/benchmark`: `benchmarks/results/summary.json` as it is (`--benchmark` changes the path),
or 404 `{"detail": "there are no benchmark results yet"}`.

The dashboard reads this schema. The numbers of this example are invented, to show the format:

```json
{"schema_version": 1, "generated_at": "2026-01-01T00:00:00+00:00",
 "publishable": true, "unpublishable_reasons": [], "runs_per_cell": 100, "total_runs": 10800, "harness_errors": 0,
 "commit": "0000000000000000000000000000000000000000", "model": "scripted-deterministic",
 "environment": {"os": "…", "cpu": "…", "python": "…", "postgres": "…"},
 "disclosures": ["ERP and email are idempotent with every kind of provider."],
 "variants": [{"id": "direct", "name": "Direct", "description": "Nothing is saved or retried."},
              {"id": "blackbox", "name": "BLACKBOX", "description": "The SDK of this repository."}],
 "cells": [
  {"scenario": "unknown_outcome", "subcase": "late_arrival", "mode": "queryable",
   "variant": "blackbox", "n": 20, "harness_errors": 0,
   "completed": {"k": 10, "low": 0.299, "high": 0.701},
   "duplicates": {"k": 10, "low": 0.299, "high": 0.701},
   "false_success": {"k": 10, "low": 0.299, "high": 0.701},
   "needs_human": {"k": 0, "low": 0.0, "high": 0.161},
   "nondeterministic": {"k": 0, "low": 0.0, "high": 0.161},
   "gave_up": {"k": 0, "low": 0.0, "high": 0.161},
   "recovery_ms": {"n": 20, "p50": 1500.0, "p95": 2500.0},
   "duration_ms": {"p50": 3000.0, "p95": 4000.0},
   "db_writes_p50": 40}]}
```

- `variants`: all of them, in the order to show, whatever their number. `blackbox` is the id that
  the others are compared with. Every `variant` of a cell is one of these ids.
- `disclosures`: plain sentences, shown next to the results. The page adds the `model` itself.
- `cells`: one per scenario, subcase, mode and variant. `subcase: null` is the whole scenario, with
  its subcases included; it is always there, and the subcases are more cells. `scenario` and
  `subcase` are shown with spaces for underscores. `control` is the scenario without faults.
- `n` is the valid runs, and the denominator of every rate. Harness errors are not in `n`: they are
  counted in the cell and, for all runs, at the top. With `n: 0` the rates are ignored.
- Each rate is `k` runs of `n`, and its 95% Wilson interval from 0 to 1. A run can count in several:
  - `completed`: exactly one payment, one ERP order and one email, and the agent claimed success.
  - `duplicates`: at least one additional effect in the ledgers. It counts runs, not effects.
  - `false_success`: the agent claimed success, and the ledgers do not show a completed run.
  - `needs_human`: it stopped to ask a person. It does not include `nondeterministic`.
  - `nondeterministic`: a BLACKBOX run that ended as `NONDETERMINISTIC`, which is a failure.
  - `gave_up`: it ended without claiming success, and is in neither of the previous two.
- `recovery_ms`: from the fault to the end, over the `n` runs that recovered. Null if there are none.
  `duration_ms`: the whole run. Null without valid runs. `db_writes_p50`: null if not measured.
- `publishable: false` marks results that prove nothing yet. `unpublishable_reasons` says why, in
  phrases without a final period: uncommitted changes, too few valid runs, harness errors. The page
  shows them.

The page compares each rate of BLACKBOX with the best rival of the same cell. It is worse or better
only if the intervals do not overlap; otherwise there is no clear difference, and only the same rate
is a tie. Every rate worse than the best rival is still listed as a loss, and so are all duplicates, false
successes and nondeterministic runs of BLACKBOX and the cells it never completed, whatever the rivals did. The `duration_ms` and
`db_writes_p50` of `control` are compared too, as overhead. Cells that cannot be compared are named.
