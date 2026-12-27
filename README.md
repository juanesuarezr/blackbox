# BLACKBOX

[Español](README.es.md)

**Your agent paid a supplier $10,000 and died before the confirmation arrived. Should it pay again?**

If it does, you may pay twice. If it does not, the supplier may never be paid. The restarted agent
cannot know from its own memory, because the crash happened before it could write the answer down.

BLACKBOX is a Python library for that moment. It saves what the agent is about to do before it does
it. After a crash it finds out what happened, in the way your provider allows, and only then goes on.
If it cannot find out, it stops and asks a person.

**In plain words**, it is a notebook. The agent writes "I am about to pay" before it pays, and "paid" after.
If it finds the first note without the second, it does not guess. What it does next depends on who it paid:

- **Idempotent** provider: it recognizes a repeated request, so BLACKBOX safely sends it again.
- **Queryable** provider: it can say whether a payment exists, so BLACKBOX asks before it sends again.
- **Opaque** provider: it can do neither, so BLACKBOX stops and asks a person.

> **Status: an early core, not production-ready.** Version 0.1.0. It has no authentication, no
> `async` support and no SDK for other languages.

## See it

**In the browser, nothing to install:** [recorded real runs and the benchmark](https://blackbox-recovery.vercel.app). To run it live:

You need Git and Docker, running:

    git clone https://github.com/juanesuarezr/blackbox.git
    cd blackbox
    docker compose up

Open <http://127.0.0.1:8080> and press **Start**. The first build takes a few minutes.

Two copies of the same agent restock a warehouse: check the inventory, compare quotes, pay $10,000,
update the ERP, send an email. One uses BLACKBOX and the other saves nothing. Both processes get a
real `SIGKILL` after the payment is recorded and before its answer arrives, and both are restarted.
The big numbers come from the provider's ledger, not from what the agents say.

![Two timelines of the same purchase. Without BLACKBOX, the process is killed during the payment, starts over and pays again: 2 payments, $20,000. With BLACKBOX, the new process asks the provider, finds the payment and continues: 1 payment, $10,000.](docs/screenshots/live-queryable-kill.png)

Then choose the **Opaque** provider. BLACKBOX stops and waits for your answer, because nobody else
can tell whether the payment happened. The services are simulated. The model is a local one if Ollama
has it, and otherwise a script; the page says which.

## Add it to an agent

    pip install blackbox-recovery

It is [on PyPI](https://pypi.org/project/blackbox-recovery/) and is imported as `blackbox`. It needs Python 3.12 and a
Postgres. For a local one:

    docker run -d -p 127.0.0.1:54329:5432 -e POSTGRES_USER=blackbox -e POSTGRES_PASSWORD=blackbox postgres:17

To run something now, use the examples in a clone, set up as in [Development](#development): [one agent](examples/financial-agent/main.py) and
[two that compete for one order](examples/multi-agent/main.py).

The code below shows the shape. `bank.example` is not a real bank: put your provider there.

```python
import httpx
from blackbox import Blackbox

bb = Blackbox("postgresql://blackbox:blackbox@127.0.0.1:54329/blackbox")

def find_payment(key):
    r = httpx.get("https://bank.example/payments", params={"reference": key})
    return None if r.status_code == 404 else r.raise_for_status().json()

@bb.tool(effect="write", key=lambda a: f"po:{a['po_id']}", lookup=find_payment, settles_within="30s")
def pay_supplier(po_id: str, amount_usd: int, *, idempotency_key: str) -> dict:
    body = {"po_id": po_id, "amount_usd": amount_usd, "reference": idempotency_key}
    return httpx.post("https://bank.example/payments", json=body).raise_for_status().json()

@bb.agent
def purchase_agent(order: dict) -> dict:
    return pay_supplier(order["po_id"], order["amount_usd"])

bb.start(purchase_agent, {"po_id": "PO-1", "amount_usd": 10_000}, run_id="PO-1")
```

- `key` names the business action. The same key is one payment, in any run and by any agent.
- `lookup`, `settles_within`, `idempotent` and `key_retention` declare what the provider can do.
  **BLACKBOX believes you**: a wrong declaration breaks the guarantees.
- After a crash, a running `blackbox worker module:bb` continues the run. Or call `start` again with the same
  `run_id` once the dead worker's lease has expired, 10 s by default. Before that it only returns `RUNNING`.
- The agent runs again from the top, so its code must be deterministic. Read data with
  `@bb.tool(effect="read")`, call models with `bb.model()`, and get the time or random values with
  `bb.step()`.

A YAML [policy](docs/architecture.md#policies) can also deny a call or ask a person first.

### With LangGraph

    pip install "blackbox-recovery[langgraph]"

```python
from blackbox.langgraph import protect

agent = create_agent(model, protect(bb, [pay_supplier]), checkpointer=checkpointer)
```

A resumed LangGraph runs the interrupted step again, and pays again. With `protect` it does not, and it stops with
LangGraph's own `interrupt()` when only a person can tell. [An example with a real kill](examples/langgraph-agent/main.py)
pays twice without it and one time with it. [How it works, and its limits](docs/langgraph.md).

## How it works

```
 agent code ── BLACKBOX ──1. save the intention──▶ Postgres
                  │  ▲                               ▲
           2. call│  │answer                         │
                  ▼  │                               │
                provider        3. save the outcome ─┘

 A crash between 1 and 3 leaves an intention without an outcome: UNKNOWN.
```

Finished calls return their saved result. An unknown one is resolved by the first row that applies:

| The provider | What BLACKBOX does |
|---|---|
| Deduplicates by key, and the key is still valid | Sends again with the **same** key |
| Can be asked, and has the action | Takes that result and sends nothing |
| Can be asked, and does not have it | Sends only if it is still missing once `settles_within` has passed |
| Can be asked, but you gave no `settles_within` | Asks a person, if the action does not appear |
| Neither | Asks a person |

After 5 sends without a known outcome it asks a person in every case. Reads are simply repeated.

A person answers in the dashboard: `uv run python -m blackbox_dashboard.app`. A worker, or another `start`,
then continues the run.
More in [architecture](docs/architecture.md).

## What it guarantees

- **No write is sent before its intention is saved** in Postgres. If Postgres is down, no
  write is sent.
- **Idempotent provider:** one effect per key, if the provider keeps its contract and the key has not
  expired.
- **Queryable provider:** no duplicates, if every request shows up within `settles_within` and no frozen
  worker sends late.
- **Opaque provider:** BLACKBOX never resends when in doubt. It stops.

## What it does NOT guarantee

- **Exactly-once effects.** No client library can promise that alone. It depends on the provider.
- **No duplicates without idempotency.** The network can deliver a request twice. A request can arrive
  later than you declared. A worker can freeze between saving its intention and sending, and wake up
  after another one has paid. In all three, BLACKBOX can pay twice and report success.
- **Protection from wrong answers.** If a person says "it did not happen" and it did, it happens again.
- **That every run finishes.** With an opaque provider, stopping is the intended result.
- **Correct decisions.** It checks the form of the model's answers and your rules, not the truth.
- **A sandbox.** Code that calls the provider outside a wrapped tool is not protected.

[Guarantees](docs/guarantees.md) lists each precondition and every way we know to get a duplicate.

## Benchmark

It compares four versions of the same agent: with nothing, with checkpoints, with checkpoints and a
lookup before paying, and with BLACKBOX. They meet 9 scenarios and 3 kinds of payment provider, at
least 100 times each. The results are counted in the ledgers of simulated services.

Runs in which something was paid, ordered or emailed **twice or more**. Fewer is better.

| Provider | Scenario | Direct | Checkpoints | Checkpoints + lookup | BLACKBOX | BLACKBOX asked a person |
|---|---|---|---|---|---|---|
| queryable | server_crash | 50/103 | 10/103 | 0/103 | 0/103 | 0/103 |
| queryable | api_timeout | 103/103 | 35/103 | 0/103 | 0/103 | 0/103 |
| queryable | concurrency | 102/102 | 103/103 | 48/101 | 21/101 | 0/101 |
| queryable | unknown_outcome | 103/103 | 103/103 | 20/103 | 20/103 | 0/103 |
| queryable | duplicate_delivery | 103/103 | 103/103 | 103/103 | 103/103 | 0/103 |
| opaque | server_crash | 50/103 | 10/103 | 10/102 | 0/103 | 21/103 |
| opaque | api_timeout | 103/103 | 34/102 | 35/103 | 0/103 | 35/103 |
| opaque | concurrency | 103/103 | 103/103 | 103/103 | 0/102 | 49/102 |
| opaque | unknown_outcome | 103/103 | 103/103 | 103/103 | 0/103 | 103/103 |
| opaque | duplicate_delivery | 103/103 | 103/103 | 103/103 | 103/103 | 0/103 |

With an **idempotent** provider, BLACKBOX and both checkpoint versions had no duplicates in any scenario.
In the scenarios not shown, only the direct version duplicated. Do not add up the rows: we chose the
faults and their mix, so they say nothing about how often you would pay twice.

- **BLACKBOX pays twice too, and reports success.** Always when the network delivers the payment twice
  (103/103, with a queryable or an opaque provider). With a queryable provider, also when the payment
  arrives later than declared (20/20) or the worker freezes before it takes effect (21/23).
- **A lookup before paying often does as well.** Checkpoints + lookup ties with BLACKBOX in many cells, and
  recovers from a crash in about 0.6 s, against 1.6 s.
- **BLACKBOX is clearly better in two places.** One is concurrency without idempotency. With a queryable
  provider, that comes only from two runs that start together (0/26 against 25/26 with the lookup). The
  other is not paying twice when an opaque provider leaves an outcome in doubt. The price is the last
  column: a person has to finish those runs.

11,124 runs, at least 100 valid ones per cell. 28 had harness errors; they are listed and not counted. The [full report](benchmarks/results/REPORT.md) starts with where BLACKBOX loses.

[How it is measured, what we chose and how to audit it](docs/benchmark.md).

## Where BLACKBOX loses

- **Idempotent providers.** Stable keys and saved results did as well in every scenario, with less overhead.
  If all your writes are idempotent, you may not need this.
- **Unattended opaque providers.** It stops when in doubt, even if nothing was charged. When the
  worker died before the payment got through, it asked a person in 11/11 runs. The other three
  versions finished 11/11 alone.
- **Late or repeated requests without idempotency.** It can pay twice.
- **Recovery time.** It first waits for the dead worker's lease to expire: up to 1 s in the benchmark, and
  10 s by default.
- **Overhead.** Without faults, a purchase took about 470 ms, against 320 ms with nothing and 360 ms with
  checkpoints. It made 80 database writes, against 17.

## Compared with Temporal, DBOS and Restate

They are mature, general engines for durable workflows. BLACKBOX is a small library for one problem.
**If you need workflows, timers, queues or scale, use one of them.** Checked in December 2026.

| | Runs as | An interrupted external call | Waiting for a person |
|---|---|---|---|
| Temporal | [Your workers and a Temporal Service](https://docs.temporal.io/evaluate/understanding-temporal), self-hosted or managed | [Retried; make it idempotent](https://docs.temporal.io/activity-definition), with a key made from the run and activity ids | [Approval pattern](https://docs.temporal.io/design-patterns/approval) |
| DBOS | [A library and Postgres](https://docs.dbos.dev/architecture) | [Steps are tried at least once](https://docs.dbos.dev/python/tutorials/workflow-tutorial) and [should be idempotent](https://docs.dbos.dev/architecture) | [Durable `recv`](https://docs.dbos.dev/ai/hitl) |
| Restate | [Your services behind a Restate Server](https://docs.restate.dev/foundations/key-concepts) | [Retried; it offers stable ids for idempotency keys](https://docs.restate.dev/develop/ts/durable-steps) | [Awakeables](https://docs.restate.dev/ai/patterns/human-in-the-loop) |
| BLACKBOX | A library and Postgres | Resolved by what the provider can do | Built in, when in doubt or by policy |

All three recover an interrupted run, and all three handle an idempotent provider well. The difference
is narrow. Their pages above leave the case without idempotency to your code: you can write a lookup,
a wait and an escalation inside an activity or a step. In BLACKBOX you declare what the provider can do
and that logic is the library's. The repository also has the fault injector and the benchmark that
test it.

**Closer relatives.** The idea is not new, and these may suit you better:

- [once](https://frogscooper.dev/once/concepts/) is the closest: a Python library where a `verify`
  function decides whether an interrupted tool call is taken as done or runs again. It also supports
  [`async`, SQLite and any stdio MCP server](https://github.com/frogscooper/once). Its documentation warns
  that a check may not see a slow call yet; `settles_within` is our answer to that.
- [AWS durable execution](https://docs.aws.amazon.com/durable-execution/sdk-reference/error-handling/errors/)
  can refuse to repeat an interrupted step, and tells you to check the external system yourself.
- [LangGraph](https://docs.langchain.com/oss/python/langgraph/fault-tolerance) gives the same advice:
  treat a missing record as unknown and ask the provider. Your nodes have to do it, or
  [`protect`](docs/langgraph.md) does it for their tools.
- [Pydantic AI](https://pydantic.dev/docs/ai/capabilities/durable_execution/overview/) runs its agents on
  Temporal, DBOS, Restate and others. [Temporal](https://docs.temporal.io/ai) and
  [Restate](https://docs.restate.dev/ai) integrate with several agent frameworks. BLACKBOX only has
  one for LangGraph.
- [agent-ledger](https://github.com/rune0-dev/agent-ledger) adds a ledger and approvals to tool calls.
- Research: [a fault-injection study of agent tool calls](https://arxiv.org/abs/2611.23353) and
  [recovery planned from declared provider capabilities](https://arxiv.org/abs/2610.41453).

## When not to use it

- In production today.
- When every external write is idempotent and you already save results.
- When you cannot say what the provider guarantees, and nobody can answer when it stops.
- When the agent is `async`, calls tools in parallel or is not written in Python.
- When you need undo steps, such as a refund if the ERP fails. BLACKBOX does not compensate.
- When untrusted people can reach the dashboard. Whoever opens it can approve payments.

## Repository

| Path | What it is |
|---|---|
| [`packages/sdk-python`](packages/sdk-python/src/blackbox) | The public API: agents, tools, model calls, worker |
| [`packages/execution-engine`](packages/execution-engine/src/blackbox_engine) | Journal, leases, recovery, time travel |
| [`packages/policy-engine`](packages/policy-engine/src/blackbox_policy) | YAML rules: allow, deny or ask |
| [`packages/fault-injection`](packages/fault-injection/src/blackbox_faults) | The proxy that breaks requests and kills processes |
| [`apps/demo`](apps/demo/src/blackbox_demo), [`apps/dashboard`](apps/dashboard) | Simulated services, agents and web interface |
| [`benchmarks`](benchmarks/src/blackbox_bench) | Scenarios, runner and report |
| [`docs`](docs) | [Guarantees](docs/guarantees.md), [LangGraph](docs/langgraph.md), [architecture](docs/architecture.md), [benchmark](docs/benchmark.md), [dashboard API](docs/api.md) |

## Development

Needs [uv](https://docs.astral.sh/uv/), Docker, and Node.js with pnpm for the web interface.

    docker compose up -d --wait postgres
    uv run pytest
    uv run python examples/financial-agent/main.py

    cd apps/dashboard/web && pnpm install && pnpm test && pnpm build

`node record.mjs` there records the demo again, and `pnpm build:recorded` builds the static site from it.

`tests/test_compose.sh` clones the last commit, starts it with one command and checks the demo.

## Licence

[Apache-2.0](LICENSE)
