# Benchmark

The question: when something fails, how often does each version of an agent finish with exactly one payment,
one ERP order and one email? The results are in the [README](../README.md#benchmark) and in the generated
report. This page is about how they are made.

## Method

9 scenarios x 4 variants x 3 kinds of payment provider x 100 seeds = 10,800 planned runs.

- Every variant runs the same agent code, with the same faults, supervisor, timeouts and simulated services.
- Each run has real processes. The faults come from [a proxy](architecture.md#fault-proxy).
- The faults depend only on the scenario and the seed. The seeds go through the subcases in turn.
- The order of the variants and cases is shuffled within each seed. `control` runs one at a time, first.
- A run is judged by the ledgers of the services, and by whether the agent claimed success.
- Rates have 95% Wilson intervals. Two rates differ only if their intervals do not overlap. BLACKBOX is
  compared with the best rival of each row, which can be a different one each time.

The payment provider is `idempotent` (it deduplicates by key, and can also be asked), `queryable` (it can be
asked, but does not deduplicate) or `opaque` (neither).

### Variants

- **direct**: Nothing is saved, retried or looked up. Any error ends the process, which starts again from
  zero.
- **checkpoint**: Each result is saved in Postgres, errors get 5 attempts, and writes carry a stable
  idempotency key.
- **checkpoint_lookup**: The same, and it looks the payment up before every attempt to pay, if the provider
  can do that.
- **blackbox**: The SDK of this repository, told what each payment provider can do.

### Scenarios

- **control**: No faults. One run at a time, to measure the overhead.
- **server_crash**: The worker is killed (SIGKILL) at one of its five calls to a business API, before the
  request gets through or after it took effect.
- **api_timeout**: The payment, the ERP order or the email takes effect, but its answer is held for 1 s and
  the client gives up after 0.5 s.
- **duplicate_delivery**: The network delivers the payment request twice.
- **context_loss**: The agent forgets its history right after the payment.
- **concurrency**: Two runs of the same order, started at the same instant (rivals_together) or 0.3 s apart
  (rivals_apart). Or one run whose worker freezes for 1.5, 2 or 2.5 s while it pays, and a second supervisor
  starts a replacement for it: the payment takes effect before the freeze (frozen_after_payment), or was
  sent but only takes effect when the freeze ends, and the worker wakes up to a timeout on macOS or to the
  answer on Linux (frozen_before_payment). A quarter of the runs each. Each request takes 100 ms more, as a
  remote API would.
- **model_down**: The main model answers 503 to everything.
- **partial_failure**: The ERP answers 503 to its first 1, 2, 3 or 4 requests, after the payment.
- **unknown_outcome**: Four fifths of the runs (lost_response): the payment takes effect and the connection
  is cut before the answer. One fifth (late_arrival): the payment request reaches the provider 2 s late,
  long after the client gave up.

## Definitions

- **completed**: the ledgers of the services show exactly one payment, one ERP order and one email, and the
  agent claimed success.
- **duplicated**: at least one additional payment, ERP order or email. It counts runs, not effects.
- **false success**: the agent claimed success, and the ledgers do not show exactly one of each.
- **needed a person**: it stopped to ask a person. Nobody answers in the benchmark.
- **nondeterministic**: BLACKBOX stopped because the replay did not match its journal. It is a failure of
  BLACKBOX, and not counted as a request for help.
- **gave up**: it ended without claiming success, without asking a person and without being
  nondeterministic: it failed after all its restarts, or ran out of time. Together with the runs that needed
  a person or were nondeterministic, these are the ones that somebody has to finish by hand.
- **progress**: from the moment the request with the first planned fault reached the proxy until the first
  successful answer of a later step (inventory, quotes, payment, ERP, email). Repeating earlier steps, or
  the same one, is not progress. After a fault on the email, the last step, it is the end of the run. It
  includes the time to notice the fault.
- **recovery**: from that same moment to the end of the run, when its last process ended.
- **duration**: from the start of the first worker to the end of the last one, over all valid runs.
- **database writes**: rows inserted, updated or deleted, from the statistics of Postgres. Only measured in
  control, where nothing else runs.

Progress and recovery only exist for runs with a fault that completed. In `concurrency`, two supervised runs of
one order are scored as one, with the strictest rule for every variant.

## Harness errors

A run is a harness error if its planned fault did not happen as planned, a request timed out without one,
Postgres was unavailable, or the machine slept. It is out of every rate, and listed in the report.

The rule: a run with a harness error is never retried. If a cell is left with fewer than 100 valid runs, the
same command with --runs 101 adds one more seed to every cell of every variant, and so on. The error stays
in the file and in the report. This rule was set before the full run.

## The published run

- It measured commit `42c7103`, on an Apple M5 with 10 cores and 16 GB, with 8 runs at a time.
- **That commit is `0d1db43` in this repository.** The authorship of the history was changed after the run, which
  changes every hash and no file. The results keep the hash they were measured with. Both commits have the tree
  `ac3918b`: check it with `git rev-parse 0d1db43^{tree}`.
- The 10,800 runs took 44.5 minutes. 28 had harness errors, which left some cells with fewer than 100 valid runs.
  So the rule above added 3 seeds to every cell, in about 1.3 minutes more: 11,124 runs.
- **The machine was not idle.** Other applications were open and the swap was nearly full. That can explain the
  requests that timed out without a planned fault. It also makes the times less reliable than the counts.

## Disclosures

The report prints these next to the results.

- The checkpoint variant never asks the provider whether a payment exists. Many real systems do.
- The checkpoint_lookup variant is a small addition to checkpoint, a lookup before each payment, and it ties
  with BLACKBOX in many cases.
- BLACKBOX is told what each payment provider can do (idempotency, lookups) and how long a payment can take
  to show up (settles_within). In a real system someone has to find that out and declare it, and a wrong
  declaration breaks its guarantees.
- Only the payment provider changes between modes. The ERP and the email are always idempotent, so a
  repeated call to them does no harm to the variants that send a key.
- The model is a script and not an LLM. This measures the infrastructure around an agent, not an agent.
- The authors of BLACKBOX chose settles_within (1 s) and the late arrival (2 s), so with a queryable
  provider a late payment always breaks the promise that BLACKBOX was given. With a settles_within above 2 s
  it would have waited longer and not paid twice; with a later arrival it would fail in the same way.
- The authors chose the split of unknown_outcome: 80% lost answers and 20% late arrivals. Its total depends
  on that split, so read the subcases.
- The authors chose freezes of 1.5 to 2.5 s so that they outlast the 1 s lease of BLACKBOX. A shorter one
  would end before the replacement could take over.
- A lease cannot call back a request that was already sent. When a worker freezes after it saved its
  intention and before the payment takes effect, and the provider is queryable but not idempotent, its
  replacement finds no payment and pays again. BLACKBOX then pays twice and claims success, as the subcase
  frozen_before_payment shows.
- BLACKBOX is slower to recover from a crash, because it first waits for the lease of the dead worker to
  expire: up to 1 s here, and 10 s with the default of the SDK.
- With an opaque provider BLACKBOX stops and asks a person whenever a payment is in doubt, even when nothing
  was charged. Nobody answers in this benchmark, so those runs never complete.
- BLACKBOX can claim success over two payments: with a queryable or opaque provider, when the network
  delivers a payment request twice; and with a queryable one, also when the request arrives late or its
  worker freezes before it takes effect.
- The direct variant sends no idempotency key, so even an idempotent provider, the ERP and the email cannot
  recognize its repeated requests. It also has no fallback model and no retries by design, so it cannot
  survive model_down.
- Everything ran on one machine, with simulated services and a proxy that injects the faults. Real networks
  and providers fail in more ways.
- The faults are planned and the agent is scripted, so the runs of a cell are close to repetitions. The
  intervals describe this harness, and not how often these faults happen in production.
- In concurrency the authors chose how far apart the two runs start (0 or 0.3 s) and how much slower each
  request is (100 ms). That decides the result of checkpoint_lookup when it can look payments up: together,
  both runs look before either pays; apart, the second one finds the payment. Read the subcases, because the
  total only reflects how many runs of each kind there are.
- The supervisor is the same for all: it restarts a failed worker at once, up to 5 times, and gives up after
  30 s. A worker that exits to try later, because another one holds the run or the payment, is started again
  after 0.2 s and does not count as a restart. Only BLACKBOX does that.
- The report compares hundreds of rates and does not correct for it, so a single difference can be chance,
  above all in the small subcases.

## Reproduce

Commit your changes first: results of modified code are marked as not publishable. Use a machine that does
nothing else and does not sleep.

    docker compose up -d --wait postgres
    uv run blackbox-bench --runs 100 --out benchmarks/results/mine.jsonl

It takes about 45 minutes on the machine above. If it is interrupted, the same command continues. For a quick look use
`--runs 5`. Anything below 100 valid runs per cell is marked as not publishable.

## Audit

Every line of the raw file has the seed, the fault plan, the log of the proxy, the ledger, what the agent claimed,
the commit and the environment. This builds `REPORT.md` and `summary.json` again, from that file only:

    uv run python -m blackbox_bench.report benchmarks/results/<name>.jsonl.gz

It scores every run again from its ledger and log, and refuses a file whose metrics do not match. The report
starts with where BLACKBOX loses.

- [scenarios.py](../benchmarks/src/blackbox_bench/scenarios.py): the faults and the scoring.
- [runtimes.py](../apps/demo/src/blackbox_demo/runtimes.py): the four variants. Check that the rivals are fair.
- [report.py](../benchmarks/src/blackbox_bench/report.py): the intervals and comparisons.

## Limits

It does not measure Temporal, DBOS, Restate or any other product, real providers, a real LLM, a distributed
deployment, or Postgres failing. It says how these variants behave under these faults, and not how often such
faults happen to you.
