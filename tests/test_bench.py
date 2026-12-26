"""The benchmark itself: its plans, its scoring, its statistics and its file."""

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from dataclasses import asdict
from getpass import getuser
from pathlib import Path

import psycopg
import pytest
from blackbox_bench import report, runner
from blackbox_bench.scenarios import MODES, SCENARIOS, VARIANTS, Case, Cell, cells, false_timeouts, plan_for, score
from blackbox_demo.supervisor import Outcome, environment
from blackbox_demo.worker import STORE_UNAVAILABLE
from blackbox_faults.plan import FOREVER, Fault, FaultPlan

STAMP = {"commit": "c", "dirty": False, "environment": {"client_timeout": "0.5 s"}}


def outcome(claimed=True, human=False, nondeterministic=False, start=100.0, end=110.0):
    return Outcome(claimed, human, 0, start, end, nondeterministic, [0])


def ledger(payments=1, erp=1, emails=1):
    return {"payments": [{}] * payments, "erp": [{}] * erp, "emails": [{}] * emails}


def request(path, at, ms=10, status=200, **more):
    return {"path": path, "started_at": float(at), "duration_ms": ms, "status": status, "pid": 1} | more


# Plans


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_a_plan_depends_only_on_the_scenario_and_the_seed(scenario):
    for seed in range(100):
        case = plan_for(scenario, seed)
        assert case == plan_for(scenario, seed)
        for fault in case.plan.faults:
            assert fault.nth == 1
            assert fault.times == 1 or scenario in ("model_down", "partial_failure")
            # A lookup must never take the fault meant for the payment.
            assert fault.method == "POST" or fault.match != "payments"


def test_subcases_have_their_exact_share():
    def share(scenario):
        found = [plan_for(scenario, seed).subcase for seed in range(100)]
        return {subcase: found.count(subcase) for subcase in found}

    assert len(share("server_crash")) == 10 and set(share("server_crash").values()) == {10}
    assert share("api_timeout") == {"payments": 34, "erp": 33, "emails": 33}
    assert share("concurrency") == dict.fromkeys(
        ["rivals_together", "rivals_apart", "frozen_after_payment", "frozen_before_payment"], 25
    )
    assert set(share("partial_failure").values()) == {25}
    assert share("unknown_outcome") == {"lost_response": 80, "late_arrival": 20}
    # The quick mode meets every call that can crash.
    assert len({plan_for("server_crash", seed).plan.faults[0].match for seed in range(5)}) == 5


def test_the_matrix_is_complete_and_interleaved():
    matrix = list(cells(100))
    assert len(matrix) == len(set(matrix)) == 10_800
    blocks = [matrix[i : i + 4] for i in range(0, len(matrix), 4)]
    assert all(len({cell[:3] for cell in block}) == 1 for block in blocks)
    assert all({cell.variant for cell in block} == set(VARIANTS) for block in blocks)
    first = [block[0].variant for block in blocks]
    assert all(first.count(variant) > 540 for variant in VARIANTS)  # 675 on average


# Scoring


@pytest.mark.parametrize(
    "out, books, completed, duplicates, false_success",
    [
        (outcome(), ledger(), True, 0, False),
        (outcome(claimed=False), ledger(), False, 0, False),  # it does not know that it finished
        (outcome(), ledger(payments=2), False, 1, True),
        (outcome(), ledger(payments=3, emails=2), False, 3, True),
        (outcome(), ledger(emails=0), False, 0, True),
        (outcome(claimed=False), ledger(payments=2, erp=0, emails=0), False, 1, False),
        (outcome(claimed=False, human=True), ledger(1, 0, 0), False, 0, False),
    ],
)
def test_score(out, books, completed, duplicates, false_success):
    metrics = score([out], books)
    assert (metrics.completed, metrics.duplicates, metrics.false_success) == (completed, duplicates, false_success)
    assert metrics.needs_human == out.needs_human and not metrics.nondeterministic
    assert metrics.duration_ms == 10_000 and metrics.recovery_ms is None


def test_nondeterministic_is_not_a_request_for_help():
    metrics = score([outcome(claimed=False, nondeterministic=True)], ledger())
    assert metrics.nondeterministic and not metrics.needs_human and not metrics.completed


def test_giving_up_is_neither_success_nor_a_request_for_help():
    def gave_up(*outs, books=ledger()):
        return score(outs, books).gave_up

    lost = outcome(claimed=False)
    assert gave_up(lost) and gave_up(lost, books=ledger(0, 0, 0))
    assert gave_up(outcome(), lost)  # the strictest rule again
    assert not gave_up(outcome()) and not gave_up(outcome(), books=ledger(2))
    assert not gave_up(outcome(claimed=False, human=True))
    assert not gave_up(outcome(claimed=False, nondeterministic=True))


def test_two_runs_of_an_order_are_scored_by_the_strictest_rule():
    both = [outcome(), outcome(start=101, end=115)]
    assert score(both, ledger()).completed
    assert score(both, ledger()).duration_ms == 15_000
    one = [outcome(), outcome(claimed=False, human=True)]
    metrics = score(one, ledger())
    assert not metrics.completed and metrics.needs_human and not metrics.false_success
    assert score(one, ledger(payments=2)).false_success


def test_recovery_goes_from_the_fault_to_a_later_step_and_to_the_end():
    log = [
        request("/inventory/A", 100),
        request("/queryable/payments", 102, fault="kill_after", status=None),
        request("/inventory/A", 103),  # starting again is not progress
        request("/queryable/payments", 104),  # nor is the same step
        request("/erp/orders", 105, status=503),  # nor a failure
        request("/erp/orders", 106, ms=500),
        request("/emails", 107),
    ]
    metrics = score([outcome(end=108)], ledger(), log)
    assert (metrics.progress_ms, metrics.recovery_ms) == (4500, 6000)
    # Whoever did not complete did not recover.
    assert score([outcome(end=108)], ledger(payments=2), log).recovery_ms is None


def test_recovery_from_a_fault_on_the_last_step_or_on_the_model():
    last = [request("/emails", 102, fault="kill_after", status=None), request("/emails", 103)]
    metrics = score([outcome(end=104)], ledger(), last)
    assert metrics.progress_ms == metrics.recovery_ms == 2000
    model = [
        request("/models/primary/v1/chat/completions", 101, fault="error_503", status=503),
        request("/models/fallback/v1/chat/completions", 102),
        request("/inventory/A", 103),
        request("/models/primary/v1/chat/completions", 104, fault="error_503", status=503),
    ]
    assert score([outcome()], ledger(), model).progress_ms == 2010  # from the first of the faults


@pytest.mark.parametrize(
    "entry, expected",
    [
        (request("/quotes", 1), 0),
        (request("/quotes", 1, status=None), 1),
        (request("/quotes", 1, ms=500), 1),  # answered, but too late
        (request("/quotes", 1, status=None, fault="clear_context", signalled=True), 1),
        (request("/quotes", 1, status=None, ms=1000, fault="delay_response"), 0),
        (request("/quotes", 1, ms=2500, fault="stop_after", signalled=True), 0),
        (request("/quotes", 1, ms=2500, fault="freeze_before", signalled=True), 0),
    ],
)
def test_false_timeouts(entry, expected):
    assert false_timeouts([entry], 0.5) == expected


def test_a_request_that_a_signal_cut_short_is_not_a_false_timeout():
    killed = request("/emails", 1.1, fault="kill_before", status=None, signalled=True)
    assert false_timeouts([request("/quotes", 1, ms=200, status=None), killed], 0.5) == 0
    assert false_timeouts([request("/quotes", 1, ms=200, status=None, pid=2), killed], 0.5) == 1


# Statistics


@pytest.mark.parametrize(
    "k, n, low, high",
    [
        (0, 100, 0, 0.0370),
        (100, 100, 0.9630, 1),
        (50, 100, 0.4038, 0.5962),
        (10, 20, 0.2993, 0.7007),
        (0, 5, 0, 0.4345),
        (0, 0, 0, 1),
    ],
)
def test_wilson(k, n, low, high):
    assert report.wilson(k, n) == pytest.approx((low, high), abs=5e-5)


def test_percentiles():
    assert report._percentiles(range(101)) == {"n": 101, "p50": 50, "p95": 95}
    assert report._percentiles([None, 7]) == {"n": 1, "p50": 7, "p95": 7}
    assert report._percentiles([None]) is None


@pytest.mark.parametrize(
    "own, rivals, expected",
    [
        (100, (0, 50), "win"),
        (100, (0, 100), "tie"),  # only the best rival counts
        (0, (0, 100), "loss"),
        (90, (0, 95), "unclear"),
        (95, (0, 90), "unclear"),
    ],
)
def test_comparison_with_the_best_rival(own, rivals, expected):
    def cell(variant, k):
        rates = {metric: report._rate(k if metric == "completed" else 0, 100) for metric in report.RATES}
        return {"scenario": "s", "subcase": None, "mode": "m", "variant": variant, "n": 100} | rates

    group = [cell("direct", rivals[0]), cell("checkpoint", rivals[1]), cell("blackbox", own)]
    results = {c["metric"]: c["result"] for c in report.compare(group)}
    assert results.pop("completed") == expected
    assert set(results.values()) == {"tie"}


def test_ties_tell_all_succeeded_from_all_failed_and_failures_are_losses():
    summary = report.summarize(list(records(1)))
    for cell in summary["cells"]:
        if cell["scenario"] == "duplicate_delivery" and cell["mode"] == "opaque":
            cell["completed"] = report._rate(0, 1)
    text = report.render(summary, list(records(1)), "x")
    losses, rest = text.split("## 2. ")
    ties, rest = rest.split("## 3. ")
    wins = rest.split("## 4. ")[0]
    never = losses.split("### Cells where BLACKBOX never completed")[1].split("###")[0]
    assert "| duplicate_delivery | opaque |" in never and "| control |" not in never
    assert re.search(r"\| completed \| 0/1 \(.*\) \| duplicate_delivery opaque \|", ties)
    assert re.search(r"\| completed \| 1/1 \(.*\) \| control idempotent, ", ties)
    assert "recover" not in wins  # speed has no interval, so it cannot be a win


def test_fewer_duplicates_are_better():
    rates = {metric: report._rate(0, 100) for metric in report.RATES}
    base = {"scenario": "s", "subcase": None, "mode": "m", "n": 100} | rates
    group = [
        base | {"variant": "direct", "duplicates": report._rate(100, 100)},
        base | {"variant": "checkpoint", "duplicates": report._rate(60, 100)},
        base | {"variant": "blackbox", "duplicates": report._rate(10, 100)},
    ]
    found = next(c for c in report.compare(group) if c["metric"] == "duplicates")
    assert (found["result"], found["rival"]["variant"]) == ("win", "checkpoint")


# The report


def records(runs=100, **changes):
    for cell in cells(runs):
        yield cell._asdict() | STAMP | {
            "subcase": plan_for(cell.scenario, cell.seed).subcase,
            "outcomes": [asdict(outcome())],
            "metrics": asdict(score([outcome()], ledger())),
            "db_writes": 3 if cell.scenario == "control" else None,
            "ledger": ledger(),
            "log": [],
            "harness_error": None,
        } | changes  # fmt: skip


def test_only_a_complete_and_clean_matrix_is_publishable(tmp_path):
    full = list(records())
    summary = report.summarize(full)
    assert summary["publishable"] and summary["runs_per_cell"] == 100
    assert "NOT PUBLISHABLE" not in report.render(summary, full, "x")

    failed = [full[0] | {"harness_error": "the machine was slow | very", "metrics": None}, *full[1:]]
    for bad in (full[1:], failed, list(records(dirty=True))):
        summary = report.summarize(bad)
        assert not summary["publishable"] and summary["unpublishable_reasons"]
        text = report.render(summary, bad, "x")
        assert text.index("NOT PUBLISHABLE") < text.index("## 1. Where BLACKBOX loses")
    assert report.summarize(full)["unpublishable_reasons"] == []
    dirty = report.summarize(list(records(dirty=True)))
    assert dirty["unpublishable_reasons"] == ["the code had uncommitted changes"]
    # A harness error leaves the rates but not the report.
    summary = report.summarize(failed)
    assert summary["unpublishable_reasons"] == [
        "1 of 108 cells have fewer than 100 valid runs, the smallest 99",
        "1 of those cells lost runs to harness errors",
    ]
    # The rule for them: one more seed for every cell, and the error stays.
    more = [failed[0], *list(records(101))[1:]]
    summary = report.summarize(more)
    assert summary["publishable"] and summary["harness_errors"] == 1
    assert "the machine was slow / very" in report.render(summary, more, "x")
    summary = report.summarize(failed)
    assert summary["harness_errors"] == 1 and summary["total_runs"] == 10_800
    key = (failed[0]["scenario"], None, failed[0]["mode"], failed[0]["variant"])
    cell = next(c for c in summary["cells"] if (c["scenario"], c["subcase"], c["mode"], c["variant"]) == key)
    assert (cell["n"], cell["harness_errors"], cell["completed"]["k"]) == (99, 1, 99)
    assert "the machine was slow / very" in report.render(summary, failed, "x")


def test_the_report_refuses_data_that_does_not_add_up():
    good = list(records(1))
    for bad in (
        [],
        [*good, good[0]],
        [good[0] | {"commit": "other"}, *good[1:]],
        [good[0] | {"ledger": ledger(payments=2)}, *good[1:]],
    ):
        with pytest.raises(ValueError):
            report.summarize(bad)


def test_the_summary_has_what_the_dashboard_reads():
    docs = (Path(__file__).parents[1] / "docs/api.md").read_text()
    example = json.loads(re.search(r'\{"schema_version".*?\n```', docs, re.S)[0].removesuffix("```"))
    summary = report.summarize(list(records(1)))
    assert example.keys() <= summary.keys()
    assert example["cells"][0].keys() <= summary["cells"][0].keys()
    assert [variant["id"] for variant in summary["variants"]] == list(VARIANTS)
    assert all(cell["variant"] in VARIANTS and cell["mode"] in MODES for cell in summary["cells"])


# The file


def interrupted_copy(source, target):
    target.write(source.readline())
    raise KeyboardInterrupt


def test_a_quick_run_does_not_replace_a_published_report(tmp_path):
    def raw(name, runs):
        path = tmp_path / name
        path.write_text("".join(json.dumps(record) + "\n" for record in runs))
        return report.write(path)

    main = [tmp_path / "summary.json", tmp_path / "REPORT.md"]
    assert raw("quick.jsonl", records(1)) == main
    assert raw("full.jsonl", records()) == main  # better than the quick one
    published = [path.read_text() for path in main]
    other = raw("later.jsonl", records(1))
    assert other == [tmp_path / "later.summary.json", tmp_path / "later.REPORT.md"]
    assert [path.read_text() for path in main] == published
    assert not json.loads(other[0].read_text())["publishable"]


def test_resume_keeps_whole_lines_and_refuses_other_conditions(tmp_path, monkeypatch):
    out = tmp_path / "raw.jsonl"
    assert runner.resume(out, STAMP) == set()
    lines = [json.dumps(record) + "\n" for record in records(1)]
    out.write_text(lines[0] + lines[1] + lines[2][:40])  # killed while writing the third
    done = runner.resume(out, STAMP)
    assert done == set(list(cells(1))[:2]) and out.read_text() == lines[0] + lines[1]
    for key, value in (("commit", "other"), ("dirty", True), ("environment", {})):
        with pytest.raises(SystemExit, match=key):
            runner.resume(out, STAMP | {key: value})
    # A finished file can still grow, and losing it halfway through unpacking loses nothing.
    packed = runner.pack(out)
    assert not out.exists() and len(report.load(packed)) == 2
    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(runner.shutil, "copyfileobj", interrupted_copy)
        runner.resume(out, STAMP)
    assert not out.exists()
    assert runner.resume(out, STAMP) == done and out.read_text() == lines[0] + lines[1]


def test_a_fault_that_does_not_happen_is_a_harness_error(dsn, schema, monkeypatch):
    never = Case(FaultPlan(faults=[Fault(match="nowhere", action="error_503", times=FOREVER)]))
    monkeypatch.setattr(runner, "plan_for", lambda scenario, seed: never)
    with environment(dsn, schema) as env:
        record = runner.run_cell(env, Cell("model_down", 0, "opaque", "direct"))
    assert record["harness_error"] == "error_503 fired 0 times, not 1"
    assert record["metrics"] is None and record["ledger"]["payments"] and record["log"]


def run_control(dsn, schema, db=None):
    with environment(dsn, schema) as env:
        return runner.run_cell(env, Cell("control", 0, "opaque", "direct"), db)


def test_a_postgres_outage_is_a_harness_error(dsn, schema, monkeypatch):
    def away(*args):
        return Outcome(True, False, 0, 100, 110, False, [STORE_UNAVAILABLE, 0])

    monkeypatch.setattr(runner, "supervise", away)
    record = run_control(dsn, schema)
    assert "Postgres" in record["harness_error"] and record["metrics"] is None


def test_a_postgres_restart_is_a_harness_error_for_every_variant(dsn, schema):
    """The workers retry through a short one, and direct does not even notice."""
    with psycopg.connect(dsn, autocommit=True) as db, psycopg.connect(dsn, autocommit=True) as other:
        other.execute("SELECT pg_terminate_backend(%s)", [db.info.backend_pid])
        record = run_control(dsn, schema, db)
    assert "Postgres" in record["harness_error"]


def test_a_machine_that_slept_is_a_harness_error(dsn, schema, monkeypatch):
    readings = iter([1000.0, 1000.05, 1000.0, 1002.0])
    monkeypatch.setattr(runner, "_clock_offset", lambda: next(readings))
    assert run_control(dsn, schema)["harness_error"] is None
    assert "clock" in run_control(dsn, schema)["harness_error"]


def test_an_error_of_the_harness_is_kept_without_personal_data(dsn, schema, monkeypatch):
    def fail(*args):
        raise OSError(f"{Path.home()}/x {getuser()}@{socket.gethostname()} {dsn}")

    monkeypatch.setattr(runner, "supervise", fail)
    with environment(dsn, schema) as env:
        record = runner.run_cell(env, Cell("control", 0, "opaque", "direct"))
    assert record["harness_error"].startswith("OSError: ") and record["metrics"] is None
    assert_anonymous(json.dumps(record), dsn)


def assert_anonymous(text, dsn):
    for private in (str(Path.home()), getuser(), socket.gethostname(), dsn):
        assert private not in text


def processes():
    shown = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True).stdout
    return [tuple(map(int, line.split())) for line in shown.splitlines()]


def descendants(pid):
    found = [child for child, parent in processes() if parent == pid]
    return found + [below for child in found for below in descendants(child)]


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT])
def test_an_interrupted_benchmark_leaves_nothing_and_continues(dsn, tmp_path, signum):
    """Ends a real matrix halfway, and runs the rest of it once."""
    out = tmp_path / "raw.jsonl"
    command = [sys.executable, "-m", "blackbox_bench.runner", "--runs=1", "--parallel=4", f"--out={out}"]
    environ = os.environ | {"BLACKBOX_DSN": dsn}

    def schemas():
        with psycopg.connect(dsn) as conn:
            rows = conn.execute("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'bench%'")
            return {name for (name,) in rows}

    before = schemas()
    benchmark = subprocess.Popen(command, env=environ, stderr=subprocess.PIPE, text=True)
    try:
        give_up_at = time.monotonic() + 60
        while not out.exists() or out.read_text().count("\n") < 20:  # 12 of control, then the rest
            assert benchmark.poll() is None and time.monotonic() < give_up_at
            time.sleep(0.05)
        family, mine = descendants(benchmark.pid), schemas() - before
        assert family and mine
        benchmark.send_signal(signum)
        benchmark.send_signal(signum)  # an impatient second one must not cut the cleanup short
        assert "continues from here" in benchmark.communicate(timeout=15)[1]
        assert benchmark.returncode == 1
        time.sleep(0.5)
        assert not {pid for pid, _ in processes()} & set(family)
        assert not schemas() & mine
    finally:
        benchmark.kill()
        benchmark.wait()
    kept = out.read_text()
    if signum == signal.SIGINT:
        return  # the rest is the same
    subprocess.run(command, env=environ, check=True, timeout=180)
    runs = report.load(tmp_path / "raw.jsonl.gz")
    assert [json.loads(line) for line in kept.splitlines()] == runs[: kept.count("\n")]
    assert sorted(Cell(*(run[field] for field in Cell._fields)) for run in runs) == sorted(cells(1))
    for path in tmp_path.iterdir():
        assert_anonymous("\n".join(map(json.dumps, runs)) if path.suffix == ".gz" else path.read_text(), dsn)
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["total_runs"] == 108 and not summary["publishable"]


def test_the_documentation_says_what_the_code_does():
    page = " ".join((Path(__file__).parent.parent / "docs/benchmark.md").read_text().split())
    texts = [*report.DISCLOSURES, *report.DEFINITIONS.values(), *SCENARIOS.values(), report.ERROR_RULE]
    assert [text for text in texts if text not in page] == []


def test_the_readme_says_what_the_results_say():
    root = Path(__file__).parent.parent
    readme = (root / "README.md").read_text()
    summary = json.loads((root / "benchmarks/results/summary.json").read_text())
    found = {(c["scenario"], c["subcase"], c["mode"], c["variant"]): c for c in summary["cells"]}

    def rate(scenario, subcase, mode, metric, variant="blackbox"):
        cell = found[scenario, subcase, mode, variant]
        return f"{cell[metric]['k']}/{cell['n']}"

    rows = re.findall(r"^\| (queryable|opaque) \| (\w+) \| (.+) \|$", readme, re.M)
    assert len(rows) == 10
    for mode, scenario, shown in rows:
        expected = [rate(scenario, None, mode, "duplicates", variant) for variant in VARIANTS]
        assert shown.split(" | ") == [*expected, rate(scenario, None, mode, "needs_human")]

    duplicated = {key[:3] for key, cell in found.items() if key[3] != "direct" and cell["duplicates"]["k"]}
    assert {(s, m) for s, sub, m in duplicated if sub is None} <= {(s, m) for m, s, _ in rows}

    together = [rate("concurrency", "rivals_together", "queryable", "duplicates", v) for v in VARIANTS[:1:-1]]
    recovery = [
        found["server_crash", None, "queryable", v]["recovery_ms"]["p50"] / 1000 for v in VARIANTS[:1:-1]
    ]
    control = [found["control", None, "queryable", v] for v in VARIANTS]
    direct, _, lookup, own = (round(cell["duration_ms"]["p50"], -1) for cell in control)
    asked = rate("server_crash", "payments_kill_before", "opaque", "needs_human")
    [alone] = {rate("server_crash", "payments_kill_before", "opaque", "completed", v) for v in VARIANTS[:3]}
    [repeated] = {rate("duplicate_delivery", None, m, "duplicates") for m in ("queryable", "opaque")}
    text = " ".join(readme.split())
    for claim in (
        f"delivers the payment twice ({repeated}, with a queryable or an opaque provider)",
        f"later than declared ({rate('unknown_outcome', 'late_arrival', 'queryable', 'duplicates')})",
        f"takes effect ({rate('concurrency', 'frozen_before_payment', 'queryable', 'duplicates')})",
        f"start together ({together[0]} against {together[1]} with the lookup)",
        f"in about {recovery[1]:.1f} s, against {recovery[0]:.1f} s",
        f"asked a person in {asked} runs. The other three versions finished {alone} alone",
        f"about {own:.0f} ms, against {direct:.0f} ms with nothing and {lookup:.0f} ms with checkpoints",
        f"{control[3]['db_writes_p50']:g} database writes, against {control[2]['db_writes_p50']:g}",
        f"{summary['total_runs']:,} runs, at least"
        f" {min(c['n'] for c in summary['cells'] if c['subcase'] is None)} valid ones per cell."
        f" {summary['harness_errors']} had harness errors",
    ):
        assert claim in text
