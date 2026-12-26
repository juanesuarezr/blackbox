"""Runs the matrix and appends one JSON line per run. See `blackbox-bench --help`.

Each slot is a process with its own services and proxy, so that a slow one cannot make the
requests of the others time out. A slot leads its own process group: Ctrl-C reaches only the
parent, and killing the group leaves no worker behind.
"""

import argparse
import gzip
import json
import multiprocessing
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import asdict
from getpass import getuser
from multiprocessing.connection import Connection, wait
from pathlib import Path

import psycopg
from psycopg import sql

from blackbox_demo.runtimes import Settings
from blackbox_demo.supervisor import Environment, Outcome, environment, new_order, supervise
from blackbox_demo.worker import STORE_UNAVAILABLE
from blackbox_engine.store import Store

from . import report
from .scenarios import Case, Cell, cells, false_timeouts, plan_for, score

DSN = os.environ.get("BLACKBOX_DSN", "postgresql://blackbox:blackbox@127.0.0.1:54329/blackbox")
STAMP = ("commit", "dirty", "environment")  # what every line of a file must share
CLOCK_DRIFT_S = 0.1  # NTP corrects a few ms in one run; more is a sleep or a changed clock


# One run


def run_cell(env: Environment, cell: Cell, db: psycopg.Connection | None = None) -> dict:
    """Run one cell and score it. `db` tells whether Postgres stayed up, and counts what control
    writes: only control runs alone, and the rows of other runs would be counted too."""
    case = plan_for(cell.scenario, cell.seed)
    order = new_order()
    tokens = [uuid.uuid4().hex for _ in range(2 if case.workers == "rival" else 1)]
    outcomes, log, ledger, metrics, writes, errors = [], [], None, None, None, []
    counted = db is not None and cell.scenario == "control"
    offset = _clock_offset()
    try:
        before = _written(db, env.settings.schema) if counted else 0
        for token in tokens:
            env.plan(token, *case.plan.faults, latency_ms=case.plan.latency_ms)
        outcomes = _supervise(env, case, cell, order, tokens)
        # Before the ledger, which a late request may still change.
        for token in tokens:
            try:
                env.settle(token, *case.plan.faults)
            except RuntimeError as error:
                errors.append(str(error).partition(": [")[0])  # without the log, stored below
        logs = [env.log(token) for token in tokens]
        log = [_compact(entry, run) for run, entries in enumerate(logs) for entry in entries]
        ledger = env.ledger(order["po_id"])
        errors += _not_as_planned(case, log, env.settings.client_timeout)
        if any(STORE_UNAVAILABLE in outcome.exit_codes for outcome in outcomes):
            errors.append("Postgres was unavailable to a worker")
        if db:
            db.execute("SELECT 1")  # fails if Postgres restarted, even if no worker noticed
        if abs(_clock_offset() - offset) > CLOCK_DRIFT_S:
            errors.append("the clock jumped or the machine slept")
        if counted:
            writes = _written(db, env.settings.schema) - before
        if not errors:
            metrics = asdict(score(outcomes, ledger, log))
    except psycopg.OperationalError as error:
        errors.append(f"Postgres was unavailable to the benchmark: {error}")
    except Exception as error:
        errors.append(f"{type(error).__name__}: {error}")
    return cell._asdict() | {
        "subcase": case.subcase,
        "plan": case.plan.model_dump() | {"workers": case.workers, "apart_s": case.apart_s},
        "outcomes": [asdict(outcome) for outcome in outcomes],
        "metrics": metrics,
        "db_writes": writes,
        "ledger": ledger,
        "log": log,
        "harness_error": _anonymous("; ".join(errors), env.settings.dsn) or None,
    }


def _supervise(
    env: Environment, case: Case, cell: Cell, order: dict, tokens: list[str]
) -> list[Outcome]:
    def run(token: str) -> Outcome:
        return supervise(cell.variant, cell.mode, order, token, env.settings)

    if case.workers == "single":
        return [run(tokens[0])]
    with ThreadPoolExecutor() as pool:
        first = pool.submit(run, tokens[0])
        if case.workers == "replacement":
            while not any(entry["signalled"] for entry in env.log(tokens[0])):
                if first.done():
                    raise RuntimeError("the worker was never frozen")
                time.sleep(0.02)
        time.sleep(case.apart_s)
        second = pool.submit(run, tokens[-1])
        return [first.result(), second.result()]


def _clock_offset() -> float:
    """Constant while the machine is awake: the monotonic clock stops when it sleeps."""
    return time.time() - time.monotonic()


def _compact(entry: dict, run: int) -> dict:
    always = {"run": run, "status": entry["status"]}
    return always | {key: value for key, value in entry.items() if value not in (None, False)}


def _not_as_planned(case: Case, log: list[dict], client_timeout: float) -> list[str]:
    errors = []
    if slow := false_timeouts(log, client_timeout):
        errors.append(f"{slow} requests timed out without a planned fault")
    if case.workers == "rival":
        times = [[entry["started_at"] for entry in log if entry["run"] == run] for run in (0, 1)]
        if not all(times) or max(map(min, times)) >= min(map(max, times)):
            errors.append("the two runs did not overlap")
    return errors


def _written(db: psycopg.Connection, schema: str) -> int:
    """Rows inserted, updated or deleted in the schema so far.

    A Postgres backend reports them as it ends, which can be after its client did. Workers carry
    the schema as application_name (see _slot), so wait until none of them is left.
    """
    query = "SELECT count(*) FROM pg_stat_activity WHERE application_name = %s AND pid <> pg_backend_pid()"
    give_up_at = time.monotonic() + 10
    while db.execute(query, [schema]).fetchone()[0]:
        if time.monotonic() > give_up_at:
            raise RuntimeError("the workers' database sessions did not end")
        time.sleep(0.01)
    query = "SELECT sum(n_tup_ins + n_tup_upd + n_tup_del) FROM pg_stat_user_tables WHERE schemaname = %s"
    return int(db.execute(query, [schema]).fetchone()[0])


def _anonymous(text: str, dsn: str) -> str:
    """The results are public. Only free text can carry these: the rest is made of our fields."""
    for private in (dsn, str(Path.home()), socket.gethostname(), socket.gethostname().split(".")[0], getuser()):
        text = text.replace(private, "[removed]")
    return text


# All of them


def _slot(pipe: Connection, dsn: str, schema: str, stderr: str) -> None:
    os.setsid()
    os.dup2(os.open(stderr, os.O_WRONLY | os.O_APPEND | os.O_CREAT), 2)
    os.environ["PGAPPNAME"] = schema
    with (
        environment(dsn, schema) as env,  # a SIGTERM ends it, and its workers
        suppress(EOFError),  # the parent died
    ):
        while True:
            with psycopg.connect(dsn, autocommit=True) as db:
                while not db.closed:  # by an outage, which run_cell() reported
                    pipe.send(run_cell(env, pipe.recv(), db))


def _run_all(
    todo: Sequence[Cell], parallel: int, dsn: str, schema: str, stderr: str, save: Callable[[dict], None]
) -> None:
    context = multiprocessing.get_context("spawn")
    slots = {}
    left = iter(todo)
    try:
        for _ in range(min(parallel, len(todo))):
            ours, theirs = context.Pipe()
            slots[ours] = context.Process(target=_slot, args=(theirs, dsn, schema, stderr))
            slots[ours].start()
            theirs.close()  # or the end of the slot would go unnoticed
            ours.send(next(left))
        busy = set(slots)
        while busy:
            for pipe in wait(busy):
                try:
                    save(pipe.recv())
                except EOFError:
                    raise RuntimeError(f"a slot died: see {stderr}") from None
                if cell := next(left, None):
                    pipe.send(cell)
                else:
                    busy.remove(pipe)
    finally:
        _on_signals(signal.SIG_IGN)  # nothing may cut this short
        for slot in slots.values():
            slot.terminate()
        for slot in slots.values():
            slot.join(5)
            with suppress(ProcessLookupError, PermissionError):  # macOS: only zombies are left
                os.killpg(slot.pid, signal.SIGKILL)
            slot.join()
    _on_signals(_stop)


def _stop(number, frame) -> None:
    _on_signals(signal.SIG_IGN)
    raise KeyboardInterrupt


def _on_signals(handler) -> None:
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, handler)


# The file


def version() -> dict:
    """The commit, and whether the code differs from it. Results are not code."""
    git = ["git", "--no-optional-locks", "status", "--porcelain=v2", "--branch", "--"]
    git += [":(top)", ":(top,exclude)benchmarks/results"]
    shown = subprocess.run(git, cwd=Path(__file__).parent, capture_output=True, text=True, check=True)
    lines = shown.stdout.splitlines()
    return {
        "commit": next(line.split()[2] for line in lines if line.startswith("# branch.oid")),
        "dirty": any(not line.startswith("#") for line in lines),
    }


def describe_environment(dsn: str, parallel: int) -> dict[str, str]:
    """Hardware, software and settings, without anything that names the machine or its owner."""
    if sys.platform == "darwin":
        query = ["sysctl", "-n", "machdep.cpu.brand_string"]
        cpu = subprocess.run(query, capture_output=True, text=True, check=True).stdout.strip()
    else:
        info = Path("/proc/cpuinfo").read_text().splitlines()
        cpu = next((x.partition(":")[2].strip() for x in info if x.startswith("model name")), "unknown")
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    with psycopg.connect(dsn) as conn:
        postgres = conn.execute("SELECT version()").fetchone()[0].partition(",")[0]
    return {
        "os": platform.platform(),
        "cpu": f"{cpu}, {os.cpu_count()} cores",
        "memory": f"{memory / 2**30:.0f} GiB",
        "python": platform.python_version(),
        "postgres": postgres,
        "parallel": f"{parallel} runs at a time, 1 in control",
        "client_timeout": f"{Settings.client_timeout} s",
        "settles_within": f"{Settings.settles_within} s",
        "lease_ttl": f"{Settings.lease_ttl} s",
    }


def resume(out: Path, stamp: dict) -> set[Cell]:
    """The cells that the file already has. Cuts off a line that was not written completely.

    A harness error counts as done: repeating it until it passes would hide it.
    """
    packed = report.packed(out)
    if packed.exists() and not out.exists():
        # In one step, or after an interruption half a file would pass for all of it.
        partial = out.with_name(out.name + ".tmp")
        with gzip.open(packed) as source, partial.open("wb") as target:
            shutil.copyfileobj(source, target)
        partial.replace(out)
    if not out.exists():
        return set()
    with out.open("rb+") as file:
        file.truncate(file.read().rfind(b"\n") + 1)
    done = set()
    for record in report.load(out):
        for key in STAMP:
            if record[key] != stamp[key]:
                sys.exit(f"{out} has runs with another {key}: {record[key]}, now {stamp[key]}. Use a new file.")
        done.add(Cell(*(record[field] for field in Cell._fields)))
    return done


def pack(out: Path) -> Path:
    """Compress a finished file: 10,800 runs are too much text for a git repository."""
    packed = report.packed(out)
    partial = packed.with_name(packed.name + ".tmp")
    with out.open("rb") as source, gzip.open(partial, "wb") as target:
        shutil.copyfileobj(source, target)
    partial.replace(packed)
    out.unlink()
    return packed


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="blackbox-bench",
        description="Run the benchmark. Postgres is the one of BLACKBOX_DSN, by default that of"
        " docker-compose.yml. If it is interrupted, the same command continues where it stopped.",
        epilog=f"Harness errors: {report.ERROR_RULE}",
    )
    parser.add_argument("--runs", type=int, default=100, help="per scenario, variant and provider")
    parser.add_argument("--parallel", type=int, default=8)
    parser.add_argument("--out", type=Path, required=True, help="a .jsonl, compressed to .jsonl.gz at the end")
    args = parser.parse_args()
    if args.runs < 1 or args.parallel < 1:
        parser.error("--runs and --parallel must be at least 1")
    _on_signals(_stop)
    try:
        run(args.runs, args.parallel, args.out)
    except KeyboardInterrupt:
        sys.exit("stopped: the same command continues from here")


def run(runs: int, parallel: int, out: Path, dsn: str = DSN) -> None:
    stamp = version() | {"environment": describe_environment(dsn, parallel)}
    out.parent.mkdir(parents=True, exist_ok=True)
    done = resume(out, stamp)
    todo = [cell for cell in cells(runs) if cell not in done]
    total, started, errors, saved = len(todo), time.monotonic(), 0, 0
    schema = f"bench_{uuid.uuid4().hex}"
    stderr = tempfile.mkstemp(prefix="blackbox-bench-", suffix=".log")[1]
    print(f"{total} runs to do, {len(done)} already done. What the workers print: {stderr}", flush=True)

    with out.open("a") as file:

        def save(record: dict) -> None:
            nonlocal errors, saved
            if version() != {key: stamp[key] for key in ("commit", "dirty")}:
                sys.exit("the code changed during the benchmark: start again with a new file")
            file.write(json.dumps(record | stamp, separators=(",", ":")) + "\n")
            file.flush()
            saved += 1
            if record["harness_error"]:
                errors += 1
                print(f"harness error in {[record[f] for f in Cell._fields]}: {record['harness_error']}")
            if saved % 50 == 0 or saved == total:
                minutes = (time.monotonic() - started) / 60
                print(f"{saved}/{total} in {minutes:.1f} min, {errors} harness errors", flush=True)

        try:
            # So that no variant pays for creating the tables. CheckpointRuntime has its own.
            store = Store(dsn, schema)
            store.migrate()
            store.close()
            for control in (True, False):
                part = [cell for cell in todo if (cell.scenario == "control") == control]
                _run_all(part, 1 if control else parallel, dsn, schema, stderr, save)
        finally:
            with psycopg.connect(dsn, autocommit=True) as conn:
                conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
    raw = pack(out)
    print(f"wrote {raw} and {', '.join(str(path) for path in report.write(raw))}")


if __name__ == "__main__":
    main()
