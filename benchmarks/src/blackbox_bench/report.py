"""Builds REPORT.md and summary.json from a raw file, and from nothing else.

    python -m blackbox_bench.report benchmarks/results/<name>.jsonl.gz
"""

import gzip
import json
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict
from datetime import UTC, datetime
from itertools import groupby
from pathlib import Path
from statistics import NormalDist, median, quantiles

from blackbox_demo.runtimes import MODEL
from blackbox_demo.supervisor import Outcome

from .scenarios import MODES, SCENARIOS, VARIANTS, Cell, score

OWN = "blackbox"
RUNS_TO_PUBLISH = 100
Z = NormalDist().inv_cdf(0.975)

NAMES = {
    "direct": ("Direct", "Nothing is saved, retried or looked up. Any error ends the process, which starts again from zero."),
    "checkpoint": (
        "Checkpoints",
        "Each result is saved in Postgres, errors get 5 attempts, and writes carry a stable idempotency key.",
    ),
    "checkpoint_lookup": (
        "Checkpoints + lookup",
        "The same, and it looks the payment up before every attempt to pay, if the provider can do that.",
    ),
    "blackbox": ("BLACKBOX", "The SDK of this repository, told what each payment provider can do."),
}
# Whether more is better, and the name in the report.
RATES = {
    "completed": (True, "completed"),
    "duplicates": (False, "duplicated"),
    "false_success": (False, "false success"),
    "needs_human": (False, "needed a person"),
    "nondeterministic": (False, "nondeterministic"),
    "gave_up": (False, "gave up"),
}
HARMS = ("duplicates", "false_success", "nondeterministic")

ERROR_RULE = (
    "a run with a harness error is never retried. If a cell is left with fewer than 100 valid runs, the"
    " same command with --runs 101 adds one more seed to every cell of every variant, and so on. The"
    " error stays in the file and in the report. This rule was set before the full run."
)

DISCLOSURES = [
    "The checkpoint variant never asks the provider whether a payment exists. Many real systems do.",
    "The checkpoint_lookup variant is a small addition to checkpoint, a lookup before each payment,"
    " and it ties with BLACKBOX in many cases.",
    "BLACKBOX is told what each payment provider can do (idempotency, lookups) and how long a payment"
    " can take to show up (settles_within). In a real system someone has to find that out and declare"
    " it, and a wrong declaration breaks its guarantees.",
    "Only the payment provider changes between modes. The ERP and the email are always idempotent, so"
    " a repeated call to them does no harm to the variants that send a key.",
    "The model is a script and not an LLM. This measures the infrastructure around an agent, not an agent.",
    "The authors of BLACKBOX chose settles_within (1 s) and the late arrival (2 s), so with a queryable"
    " provider a late payment always breaks the promise that BLACKBOX was given. With a settles_within"
    " above 2 s it would have waited longer and not paid twice; with a later arrival it would fail in the"
    " same way.",
    "The authors chose the split of unknown_outcome: 80% lost answers and 20% late arrivals. Its total"
    " depends on that split, so read the subcases.",
    "The authors chose freezes of 1.5 to 2.5 s so that they outlast the 1 s lease of BLACKBOX. A shorter"
    " one would end before the replacement could take over.",
    "A lease cannot call back a request that was already sent. When a worker freezes after it saved its"
    " intention and before the payment takes effect, and the provider is queryable but not idempotent,"
    " its replacement finds no payment and pays again. BLACKBOX then pays twice and claims success, as"
    " the subcase frozen_before_payment shows.",
    "BLACKBOX is slower to recover from a crash, because it first waits for the lease of the dead"
    " worker to expire: up to 1 s here, and 10 s with the default of the SDK.",
    "With an opaque provider BLACKBOX stops and asks a person whenever a payment is in doubt, even when"
    " nothing was charged. Nobody answers in this benchmark, so those runs never complete.",
    "BLACKBOX can claim success over two payments: with a queryable or opaque provider, when the network"
    " delivers a payment request twice; and with a queryable one, also when the request arrives late or"
    " its worker freezes before it takes effect.",
    "The direct variant sends no idempotency key, so even an idempotent provider, the ERP and the email"
    " cannot recognize its repeated requests. It also has no fallback model and no retries by design, so it cannot survive model_down.",
    "Everything ran on one machine, with simulated services and a proxy that injects the faults."
    " Real networks and providers fail in more ways.",
    "The faults are planned and the agent is scripted, so the runs of a cell are close to repetitions."
    " The intervals describe this harness, and not how often these faults happen in production.",
    "In concurrency the authors chose how far apart the two runs start (0 or 0.3 s) and how much slower"
    " each request is (100 ms). That decides the result of checkpoint_lookup when it can look payments up:"
    " together, both runs look before either pays; apart, the second one finds the payment. Read the"
    " subcases, because the total only reflects how many runs of each kind there are.",
    "The supervisor is the same for all: it restarts a failed worker at once, up to 5 times, and gives"
    " up after 30 s. A worker that exits to try later, because another one holds the run or the payment,"
    " is started again after 0.2 s and does not count as a restart. Only BLACKBOX does that.",
    "The report compares hundreds of rates and does not correct for it, so a single difference can be"
    " chance, above all in the small subcases.",
]

DEFINITIONS = {
    "completed": "the ledgers of the services show exactly one payment, one ERP order and one email,"
    " and the agent claimed success.",
    "duplicated": "at least one additional payment, ERP order or email. It counts runs, not effects.",
    "false success": "the agent claimed success, and the ledgers do not show exactly one of each.",
    "needed a person": "it stopped to ask a person. Nobody answers in the benchmark.",
    "nondeterministic": "BLACKBOX stopped because the replay did not match its journal. It is a failure"
    " of BLACKBOX, and not counted as a request for help.",
    "gave up": "it ended without claiming success, without asking a person and without being"
    " nondeterministic: it failed after all its restarts, or ran out of time. Together with the runs that"
    " needed a person or were nondeterministic, these are the ones that somebody has to finish by hand.",
    "progress": "from the moment the request with the first planned fault reached the proxy until the"
    " first successful answer of a later step (inventory, quotes, payment, ERP, email). Repeating"
    " earlier steps, or the same one, is not progress. After a fault on the email, the last step, it"
    " is the end of the run. It includes the time to notice the fault.",
    "recovery": "from that same moment to the end of the run, when its last process ended.",
    "duration": "from the start of the first worker to the end of the last one, over all valid runs.",
    "database writes": "rows inserted, updated or deleted, from the statistics of Postgres. Only"
    " measured in control, where nothing else runs.",
}


def packed(path: Path) -> Path:
    return path if path.suffix == ".gz" else path.with_name(path.name + ".gz")


def load(path: Path) -> list[dict]:
    with (gzip.open if path.suffix == ".gz" else open)(path, "rt") as file:
        return [json.loads(line) for line in file]


def wilson(k: int, n: int) -> tuple[float, float]:
    """95% interval of a proportion."""
    if n == 0:
        return 0.0, 1.0
    p, z2 = k / n, Z * Z
    center, margin = p + z2 / (2 * n), Z * (p * (1 - p) / n + z2 / (4 * n * n)) ** 0.5
    return max(0.0, (center - margin) / (1 + z2 / n)), min(1.0, (center + margin) / (1 + z2 / n))


def _rate(k: int, n: int) -> dict:
    low, high = wilson(k, n)
    return {"k": k, "low": round(low, 4), "high": round(high, 4)}


def _percentiles(values: Iterable[float | None]) -> dict | None:
    known = [value for value in values if value is not None]
    if not known:
        return None
    p95 = quantiles(known, n=20, method="inclusive")[-1] if len(known) > 1 else known[0]
    return {"n": len(known), "p50": round(median(known), 1), "p95": round(p95, 1)}


def _cell(scenario: str, subcase: str | None, mode: str, variant: str, records: list[dict]) -> dict:
    valid = [record["metrics"] for record in records if not record["harness_error"]]
    writes = [r["db_writes"] for r in records if not r["harness_error"] and r["db_writes"] is not None]
    return {
        "scenario": scenario,
        "subcase": subcase,
        "mode": mode,
        "variant": variant,
        "n": len(valid),
        "harness_errors": len(records) - len(valid),
        **{metric: _rate(sum(bool(m[metric]) for m in valid), len(valid)) for metric in RATES},
        "progress_ms": _percentiles(m["progress_ms"] for m in valid),
        "recovery_ms": _percentiles(m["recovery_ms"] for m in valid),
        "duration_ms": _percentiles(m["duration_ms"] for m in valid),
        "db_writes_p50": median(writes) if writes else None,
    }


def summarize(records: list[dict]) -> dict:
    keys = Counter(tuple(record[field] for field in Cell._fields) for record in records)
    if not records or max(keys.values()) > 1:
        raise ValueError("the raw file is empty or has a run twice")
    stamps = {json.dumps([r["commit"], r["dirty"], r["environment"]]) for r in records}
    if len(stamps) > 1:
        raise ValueError("the raw file mixes commits or environments")
    for record in records:
        if not record["harness_error"]:
            outcomes = [Outcome(**outcome) for outcome in record["outcomes"]]
            if asdict(score(outcomes, record["ledger"], record["log"])) != record["metrics"]:
                raise ValueError(f"the metrics do not follow from the ledger and the log: {record}")

    groups: dict[tuple, list[dict]] = {
        (scenario, None, mode, variant): []
        for scenario in SCENARIOS
        for mode in MODES
        for variant in VARIANTS
    }
    whole = len(groups)
    for record in sorted(records, key=lambda r: r["seed"]):
        place = [record["mode"], record["variant"]]
        groups[record["scenario"], None, *place].append(record)
        if record["subcase"]:
            groups.setdefault((record["scenario"], record["subcase"], *place), []).append(record)
    order = [*SCENARIOS], [*MODES], [*VARIANTS]
    keys = sorted(
        groups,
        key=lambda k: (order[0].index(k[0]), k[1] or "", order[1].index(k[2]), order[2].index(k[3])),
    )
    cells = [_cell(*key, groups[key]) for key in keys]
    small = [cell for cell in cells if cell["subcase"] is None and cell["n"] < RUNS_TO_PUBLISH]
    reasons = ["the code had uncommitted changes"] if records[0]["dirty"] else []
    if small:
        fewest = min(cell["n"] for cell in small)
        reasons.append(
            f"{len(small)} of {whole} cells have fewer than {RUNS_TO_PUBLISH} valid runs, the smallest {fewest}"
        )
    if failed := sum(cell["harness_errors"] > 0 for cell in small):
        reasons.append(f"{failed} of those cells lost runs to harness errors")
    ended_at = max((o["ended_at"] for r in records for o in r["outcomes"]), default=0)
    return {
        "schema_version": 1,
        # Of the last run and not of now, so that the same raw file always gives the same report.
        "generated_at": datetime.fromtimestamp(ended_at, UTC).isoformat(timespec="seconds"),
        "publishable": not reasons,
        "unpublishable_reasons": reasons,
        "runs_per_cell": min(c["n"] + c["harness_errors"] for c in cells if c["subcase"] is None),
        "total_runs": len(records),
        "harness_errors": sum(bool(record["harness_error"]) for record in records),
        "commit": records[0]["commit"],
        "dirty": records[0]["dirty"],
        "model": MODEL,
        "environment": records[0]["environment"],
        "disclosures": DISCLOSURES,
        "variants": [
            {"id": variant, "name": NAMES[variant][0], "description": NAMES[variant][1]} for variant in VARIANTS
        ],
        "cells": cells,
    }


def compare(cells: list[dict]) -> list[dict]:
    """Each rate of BLACKBOX against the best rival of its cell, by the rule of the dashboard."""
    found = []
    for _, group in groupby(cells, key=lambda c: (c["scenario"], c["subcase"], c["mode"])):
        group = list(group)
        own = next(cell for cell in group if cell["variant"] == OWN)
        rivals = [cell for cell in group if cell["variant"] != OWN and cell["n"]]
        if not own["n"] or not rivals:
            continue
        for metric, (more_is_better, _) in RATES.items():
            sign = 1 if more_is_better else -1

            def value(cell: dict) -> float:
                return sign * cell[metric]["k"] / cell["n"]

            rival = max(rivals, key=value)
            if value(own) == value(rival):
                result = "tie"
            elif own[metric]["low"] <= rival[metric]["high"] and rival[metric]["low"] <= own[metric]["high"]:
                result = "unclear"
            else:
                result = "win" if value(own) > value(rival) else "loss"
            found.append({"metric": metric, "own": own, "rival": rival, "result": result})
    return found


# Markdown

SPEED_WARNING = (
    "Only runs that completed have recovered, so a variant can be fast in the few it got right. These are"
    " medians without an interval, measured while other runs shared the machine: small differences mean"
    " nothing, and none of them is a win."
)


def _table(head: list[str], rows: list[list]) -> list[str]:
    if not rows:
        return ["None.", ""]
    lines = [head, ["---"] * len(head), *rows]
    return [f"| {' | '.join(str(value) for value in line)} |" for line in lines] + [""]


def _shown(cell: dict, metric: str) -> str:
    if not cell["n"]:
        return "no data"
    rate = cell[metric]
    return f"{rate['k']}/{cell['n']} ({100 * rate['low']:.0f} to {100 * rate['high']:.0f}%)"


def _times(value: dict | None) -> str:
    return f"{value['p50']:.0f} / {value['p95']:.0f}" if value else "n/a"


def _place(cell: dict) -> list[str]:
    return [cell["scenario"] + (f" / {cell['subcase']}" if cell["subcase"] else ""), cell["mode"]]


def _comparisons(found: list[dict]) -> list[str]:
    head = ["scenario", "provider", "rate", "BLACKBOX", "best rival", "its rate"]
    return _table(
        head,
        [
            [
                *_place(c["own"]),
                RATES[c["metric"]][1],
                _shown(c["own"], c["metric"]),
                c["rival"]["variant"],
                _shown(c["rival"], c["metric"]),
            ]
            for c in found
        ],
    )


def _ties(ties: Iterable[dict]) -> list[str]:
    """Grouped by the rate itself: all of them succeeding is not all of them failing."""
    groups: dict[tuple[str, str], list[str]] = {}
    for c in ties:
        place = groups.setdefault((RATES[c["metric"]][1], _shown(c["own"], c["metric"])), [])
        place.append(" ".join(_place(c["own"])))
    return _table(["rate", "of both", "where"], [[*key, ", ".join(places)] for key, places in groups.items()])


def _recoveries(cells: list[dict], slower: bool) -> list[str]:
    """Cells where the median recovery of BLACKBOX is above, or not above, that of the fastest rival."""
    rows = []
    for _, group in groupby(cells, key=lambda c: (c["scenario"], c["subcase"], c["mode"])):
        timed = {c["variant"]: c for c in group if c["recovery_ms"]}
        own = timed.pop(OWN, None)
        if own is None or not timed:
            continue
        rival = min(timed.values(), key=lambda c: c["recovery_ms"]["p50"])
        if (own["recovery_ms"]["p50"] > rival["recovery_ms"]["p50"]) == slower:
            values = [f"{_times(c['recovery_ms'])} ({c['recovery_ms']['n']} runs)" for c in (own, rival)]
            rows.append([*_place(own), values[0], rival["variant"], values[1]])
    return _table(["scenario", "provider", "BLACKBOX p50 / p95 ms", "fastest rival", "its p50 / p95 ms"], rows)


def _results(cells: list[dict]) -> list[str]:
    head = ["provider", "variant", "valid runs", "harness errors", *(name for _, name in RATES.values())]
    head += ["progress ms", "recovery ms", "duration ms"]
    lines = []
    for (scenario, subcase), group in groupby(cells, key=lambda c: (c["scenario"], c["subcase"])):
        rows = [
            [
                c["mode"],
                c["variant"],
                c["n"],
                c["harness_errors"],
                *(_shown(c, metric) for metric in RATES),
                *(_times(c[metric]) for metric in ("progress_ms", "recovery_ms", "duration_ms")),
            ]
            for c in group
        ]
        lines += [f"### {scenario}{f' / {subcase}' if subcase else ''}", ""]
        lines += [] if subcase else [SCENARIOS[scenario], ""]
        lines += _table(head, rows)
    return lines


def render(summary: dict, records: list[dict], raw: str) -> str:
    cells = summary["cells"]
    scenarios = [cell for cell in cells if cell["subcase"] is None]
    found = compare(cells)
    by_result = {r: [c for c in found if c["result"] == r] for r in ("loss", "unclear", "tie", "win")}
    lines = ["# BLACKBOX benchmark", ""]
    if not summary["publishable"]:
        lines += [f"> **NOT PUBLISHABLE**: {'; '.join(summary['unpublishable_reasons'])}.", ""]
    lines += [
        f"{summary['total_runs']} runs, {summary['harness_errors']} harness errors. Commit"
        f" `{summary['commit']}`. Generated from `{raw}` and nothing else.",
        "",
        "A rate is runs of valid runs, with its 95% Wilson interval. Two rates differ only if their"
        " intervals do not overlap. BLACKBOX is compared with the best rival of each row, which can be"
        " a different variant each time. Times are p50 / p95 in ms.",
        "",
        "## 1. Where BLACKBOX loses",
        "",
        "### Rates worse than the best rival",
        "",
        *_comparisons(by_result["loss"]),
        "### Cells where BLACKBOX never completed",
        "",
        "Even if no rival did either.",
        "",
        *_comparisons([c for c in found if c["metric"] == "completed" and not c["own"]["completed"]["k"]]),
        "### Harm that BLACKBOX did, whatever the rivals did",
        "",
        "Every cell where BLACKBOX duplicated an effect, claimed a false success or could not replay.",
        "",
        *_comparisons([c for c in found if c["metric"] in HARMS and c["own"][c["metric"]]["k"]]),
        "### Overhead without faults",
        "",
        *_table(
            ["provider", "variant", "duration p50 / p95 ms", "database writes, median"],
            [
                [
                    c["mode"],
                    c["variant"],
                    _times(c["duration_ms"]),
                    "n/a" if c["db_writes_p50"] is None else f"{c['db_writes_p50']:g}",
                ]
                for c in scenarios
                if c["scenario"] == "control"
            ],
        ),
        "### Slower to recover than the fastest rival",
        "",
        SPEED_WARNING,
        "",
        *_recoveries(cells, slower=True),
        "## 2. Ties, and differences that are not clear",
        "",
        "### No clear difference: the intervals overlap",
        "",
        *_comparisons(by_result["unclear"]),
        "### Same rate as the best rival",
        "",
        "Whole scenarios. Section 5 has the subcases.",
        "",
        *_ties(c for c in by_result["tie"] if not c["own"]["subcase"]),
        "### As fast to recover as the fastest rival, or faster",
        "",
        SPEED_WARNING,
        "",
        *_recoveries(cells, slower=False),
        "## 3. Where BLACKBOX wins",
        "",
        "### Rates better than the best rival",
        "",
        *_comparisons(by_result["win"]),
        "## 4. What you should know before you trust this",
        "",
        *(f"- {line}" for line in summary["disclosures"]),
        "",
        "## 5. All results",
        "",
        *_results(cells),
        "## 6. Definitions",
        "",
        *(f"- **{name}**: {text}" for name, text in DEFINITIONS.items()),
        "",
        "Progress and recovery are measured from the log of the proxy, in the same way for all variants,"
        " and only for runs that completed. Control and the rivals of concurrency have no fault to recover from.",
        "",
        "Concurrency has two supervised runs of one order, scored together as one run, with the strictest"
        " rule for every variant: it is completed only if both claim success over exactly one of each"
        " effect; it is a false success if either claims it over anything else; and it needed a person,"
        " was nondeterministic or gave up, if either did. It ends when the last of the two ends, so with a"
        " frozen worker the recovery includes the freeze.",
        "",
        "A harness error is a run in which the planned fault did not happen as planned, a request timed out"
        " without a planned fault because the machine was too slow, Postgres was unavailable, or the machine"
        " slept or its clock jumped. It is out of every rate, and listed here for every variant.",
        "",
        "## 7. Harness errors",
        "",
        f"The rule: {ERROR_RULE}",
        "",
        f"The slowest request without a planned fault took {_slowest(records):.0f} ms in the proxy. The"
        f" clients give up after {summary['environment']['client_timeout']}.",
        "",
        *_table(
            ["scenario", "provider", "variant", "seed", "error"],
            [
                [r["scenario"], r["mode"], r["variant"], r["seed"], r["harness_error"].replace("|", "/")]
                for r in records
                if r["harness_error"]
            ],
        ),
        "## 8. Variants and environment",
        "",
        *(f"- **{v['id']}**: {v['description']}" for v in summary["variants"]),
        "",
        *_table(["", ""], [[name, value] for name, value in summary["environment"].items()]),
    ]
    return "\n".join(lines)


def _slowest(records: list[dict]) -> float:
    return max((e["duration_ms"] for r in records for e in r["log"] if not e.get("fault")), default=0)


def write(raw: Path) -> list[Path]:
    """Next to the raw file, under its name if a published report is already there."""
    records = load(raw)
    summary = summarize(records)
    paths = [raw.parent / "summary.json", raw.parent / "REPORT.md"]
    if not summary["publishable"] and paths[0].exists() and json.loads(paths[0].read_text())["publishable"]:
        name = raw.name.removesuffix(".gz").removesuffix(".jsonl")
        paths = [path.with_name(f"{name}.{path.name}") for path in paths]
    paths[0].write_text(json.dumps(summary, indent=1) + "\n")
    paths[1].write_text(render(summary, records, raw.name))
    return paths


if __name__ == "__main__":
    print(*write(Path(sys.argv[1])), sep="\n")
