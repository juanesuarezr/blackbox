# Architecture

BLACKBOX runs inside the agent's process. Its only service is Postgres. What this protects, and what not,
is in [guarantees.md](guarantees.md).

```
 agent process                                   other processes
┌──────────────────────────────┐
│ agent code                   │                 dashboard ── reads the journal,
│   └ SDK ─ engine ─ policies  │                 │            saves human decisions
└──────┬────────────────┬──────┘                 │
       │ journal        │ HTTP                   │
       ▼                ▼                        │
   Postgres ◀───────────┼────────────────────────┘
                 fault proxy (demo and benchmark only)
                        ▼
                    providers
```

## Journal

Four tables, in [schema.sql](../packages/execution-engine/src/blackbox_engine/schema.sql):

- `events`: what happened in each run, in order. Rows are only added.
- `runs`: the status, input, result and lease of each run.
- `operations`: the current state of each external write, unique by tool and business key.
- `approvals`: questions to people, and their answers.

An event and the state it changes are one transaction, with `synchronous_commit` on. A write goes like this:

1. Apply the [policy](#policies).
2. Commit `STARTED`. This needs a lease that has not expired. If Postgres fails, stop here.
3. Call the provider with the idempotency key `tool:business_key:gN`.
4. Commit the outcome. If Postgres is away, insist for about 10 s. After that, the write is in doubt and
   whoever continues the run resolves it.

`N` grows only after a definite failure, so that a new attempt is not answered with the old rejection.

## Leases and fencing

- A worker claims a run for `lease_ttl` (10 s by default) and gets the next epoch number. A thread renews
  the lease every third of that time.
- When a process dies, its lease expires and another worker claims the run with a higher epoch.
- Every write to the journal checks the epoch in its transaction. An old worker gets `LeaseLost`.
- Times are compared with the clock of Postgres, never with that of a worker.
- A session that stays idle inside a transaction for 1 s is closed, so a frozen worker holds no locks.

The provider knows nothing about epochs. That is why a frozen worker can still do harm.

## Replay

A recovered run executes the agent function again from the start. Each wrapped call has a position. If the
journal has its outcome, the call returns or raises it, and nothing is sent. Real execution continues at the
first call without one.

If a call differs from the journal in name, arguments or key, the run ends as `NONDETERMINISTIC`. It also
does if the agent finishes before it reaches the last journaled call. Arguments that `redact` hides are
compared by a salted hash.

## States of a write

```
              ┌─▶ COMMITTED
 STARTED ─────┼─▶ FAILED        it provably did nothing
              └─▶ UNKNOWN ─┬─▶ COMMITTED     found, or confirmed by a person
                           ├─▶ STARTED       safe to send again
                           └─▶ NEEDS_HUMAN ─┬─▶ COMMITTED   "it did happen"
                                            └─▶ CLEARED     "it did not": sent again
```

What an error proves decides the state:

| Error | Meaning |
|---|---|
| httpx `ConnectError`, which does not include a connection timeout | Not sent: try again, up to 5 sends |
| 429 | Refused for now: try again, up to 5 sends |
| Other 4xx, except 408, 409 and 425 | Rejected: `FAILED` |
| Anything else: timeout, 5xx, lost connection, another exception | `UNKNOWN` |

After a redirect, or in a query made inside the write, the first three are `UNKNOWN` too. So is an error of a
resend while an earlier send is still in doubt. The table in the
[README](../README.md#how-it-works) shows how `UNKNOWN` is resolved;
[`decide()`](../packages/execution-engine/src/blackbox_engine/recovery.py) is that table in code.

If two runs want the same key, one creates the operation. The other waits up to 2 s for its result. Then it
sleeps as `WAITING_OPERATION`, and a worker tries it again.

The statuses of a run and all event types are in [api.md](api.md#runs).

## Model calls

`bb.model()` asks an ordered list of OpenAI-compatible providers for a JSON object. It moves to the next one
after a failed request, or after two answers that your `validate` rejects. The answer is saved before the agent
acts on it, so a replay never asks again, even if the providers have changed. Each answer records its
provider, tokens, latency and cost. A provider that does not report usage counts as costing 0.

## Policies

A YAML file with rules, applied before a call is sent. [The one of the demo](../apps/demo/src/blackbox_demo/policy.yaml)
shows all the fields.

- `effect` is `deny` or `require_approval`. A deny wins, and without a matching rule the call is allowed.
- `op` is `gt`, `lte` or `not_in`, over an argument (`args.amount_usd`), the spend of the run
  (`run.spend_usd`, from the tool's `spend=`) or its model cost (`run.model_cost_usd`).
- A missing or invalid value is denied, not ignored.
- Each decision is saved with the hash of the file, and a replay reuses it. The exception is a model
  call interrupted during its fallback: it has already spent money, so its policy is checked again.

It is a guard for mistakes of the agent. It is not a security boundary, because it runs in the agent's process.

## Time travel

The dashboard rebuilds the state of a run after any event, from the events alone. It only reads. It never
repeats a call.

## Fault proxy

In the demo and the benchmark, every request of an agent goes through
[a proxy](../packages/fault-injection/src/blackbox_faults/proxy.py) that follows a fault plan. The faults are
real for the agent: `SIGKILL`, `SIGSTOP`, a cut connection, a held or late request, a second delivery, a 503.
It can act before the request reaches the service or after it took effect. It logs what it did, and a planned
fault that did not happen is reported as an error. It only signals processes started by its own process.

The library does not need it.
