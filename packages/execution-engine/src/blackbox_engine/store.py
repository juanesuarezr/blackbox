"""Durable journal: runs, events, operations and approvals in Postgres."""

import json
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import fields
from datetime import datetime
from importlib.resources import files
from typing import Any, Literal

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Json

from .types import (
    ApprovalConflict,
    ApprovalView,
    Event,
    Lease,
    LeaseLost,
    OpChange,
    OpConflict,
    OpStatus,
    OpView,
    RunConflict,
    RunStatus,
    RunView,
    StoreUnavailable,
)

FINAL = (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.NONDETERMINISTIC)

# From the current status of an operation to those append() may set. NEEDS_HUMAN is only
# entered by request_approval() and left by decide_approval(). COMMITTED is final.
# UNKNOWN never becomes FAILED without a new send: doubt is not a rejection.
TRANSITIONS = {
    OpStatus.STARTED: {OpStatus.STARTED, OpStatus.UNKNOWN, OpStatus.COMMITTED, OpStatus.FAILED},
    OpStatus.UNKNOWN: {OpStatus.STARTED, OpStatus.UNKNOWN, OpStatus.COMMITTED},
    OpStatus.CLEARED: {OpStatus.STARTED},
    OpStatus.FAILED: {OpStatus.STARTED},
    OpStatus.NEEDS_HUMAN: set(),
    OpStatus.COMMITTED: set(),
}


def _json(value: Any) -> Json:
    return Json(value, dumps=lambda v: json.dumps(v, allow_nan=False))


def _columns(view: type) -> str:
    return ", ".join(field.name for field in fields(view))


def _run(row: dict) -> RunView:
    return RunView(**row | {"status": RunStatus(row["status"])})


def _op(row: dict) -> OpView:
    return OpView(**row | {"status": OpStatus(row["status"])})


class Store:
    """The journal, over one connection guarded by a lock.

    Threads may share a Store, but a call waits for the one in progress. A heartbeat thread
    must use its own Store, so that a slow write never delays the lease renewal.

    Every write is one synchronously committed transaction. Data that Postgres or JSON cannot
    represent raises TypeError or ValueError and writes nothing.

    StoreUnavailable means that Postgres failed in any way, so the outcome of a write is in
    doubt. The next call reconnects. Retrying a write whose first try was in fact committed:
    - append of COMMITTED or FAILED raises OpConflict, with your own operation in that state.
    - append of STARTED, UNKNOWN or no operation succeeds and journals the event twice. STARTED
      also counts one more attempt.
    - finish and request_approval raise LeaseLost, as they also do after a real takeover.
    - decide_approval raises ApprovalConflict.
    """

    def __init__(self, dsn: str, schema: str = "blackbox"):
        self._dsn = dsn
        self._schema = schema
        self._lock = threading.Lock()
        self._conn: psycopg.Connection | None = None

    def close(self) -> None:
        with self._lock:
            self._disconnect()

    def _disconnect(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _connection(self) -> psycopg.Connection:
        if self._conn is not None:
            try:
                self._conn.execute("SELECT 1")  # nothing is in doubt yet, so replacing it is safe
                return self._conn
            except psycopg.Error:
                self._disconnect()
        conn = psycopg.connect(self._dsn, autocommit=True, row_factory=dict_row, connect_timeout=5)
        try:
            conn.execute("SET synchronous_commit = on")
            # Frees the row locks of a worker frozen or cut off inside a transaction.
            conn.execute("SET idle_in_transaction_session_timeout = '1s'")
            conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(self._schema)))
        except BaseException:
            conn.close()
            raise
        self._conn = conn
        return conn

    @contextmanager
    def _tx(self) -> Iterator[psycopg.Connection]:
        with self._lock:
            try:
                conn = self._connection()
                with conn.transaction():
                    yield conn
            except psycopg.DataError as error:
                raise ValueError(str(error)) from error
            except psycopg.Error as error:
                # All of them, or an agent's `except Exception` could swallow a lost write. The
                # connection may lead to a server that is now read-only, so do not keep it.
                self._disconnect()
                raise StoreUnavailable(str(error)) from error

    def migrate(self) -> None:
        with self._tx() as conn:
            # CREATE ... IF NOT EXISTS is not safe against itself running concurrently.
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [self._schema])
            conn.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(self._schema))
            )
            conn.execute(files(__package__).joinpath("schema.sql").read_bytes())

    def now(self) -> datetime:
        """The time in Postgres, the only clock comparable with stored times."""
        with self._tx() as conn:
            return conn.execute("SELECT clock_timestamp() AS now").fetchone()["now"]

    # Runs

    def create_run(
        self, agent: str, input: dict, run_id: str | None = None, labels: dict | None = None
    ) -> str:
        """Create a run, or return the existing one if agent and input are the same.

        Labels are not compared. Pass a run_id to make retries safe.
        """
        if run_id is None:
            run_id = uuid.uuid4().hex
        with self._tx() as conn:
            created = conn.execute(
                "INSERT INTO runs (run_id, agent, input, labels) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT DO NOTHING RETURNING next_seq",
                [run_id, agent, _json(input), _json(labels or {})],
            ).fetchone()
            if created:
                self._journal(conn, run_id, "run_created", {"agent": agent})
                return run_id
            stored = conn.execute(
                "SELECT agent, input FROM runs WHERE run_id = %s", [run_id]
            ).fetchone()
            # Compare as JSON text: in Python, {"a": 1} equals {"a": True}.
            given = json.dumps(json.loads(json.dumps(input)), sort_keys=True)
            if stored["agent"] != agent or json.dumps(stored["input"], sort_keys=True) != given:
                raise RunConflict(f"run {run_id!r} already exists with another agent or input")
            return run_id

    def get_run(self, run_id: str) -> RunView:
        """Raises KeyError if the run does not exist."""
        with self._tx() as conn:
            row = conn.execute(
                f"SELECT {_columns(RunView)} FROM runs WHERE run_id = %s", [run_id]
            ).fetchone()
        if row is None:
            raise KeyError(run_id)
        return _run(row)

    def list_runs(self, limit: int = 100) -> list[RunView]:
        """Newest first."""
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_columns(RunView)} FROM runs ORDER BY created_at DESC LIMIT %s", [limit]
            ).fetchall()
        return [_run(row) for row in rows]

    # Leases

    def claim(
        self,
        owner: str,
        ttl: float,
        run_id: str | None = None,
        agents: list[str] | None = None,
    ) -> Lease | None:
        """Take a run that is pending, abandoned or due to wake. None if there is none.

        `run_id` and `agents` limit which runs are considered.
        A run locked by another transaction at this instant is skipped, so None may be transient.
        """
        with self._tx() as conn:
            row = conn.execute(
                """
                WITH candidate AS (
                    SELECT run_id FROM runs
                    WHERE (status = 'PENDING'
                           OR status = 'RUNNING' AND lease_expires_at <= clock_timestamp()
                           OR status = 'WAITING_OPERATION' AND wake_at <= clock_timestamp())
                      AND (%(run_id)s::text IS NULL OR run_id = %(run_id)s)
                      AND (%(agents)s::text[] IS NULL OR agent = ANY(%(agents)s))
                    ORDER BY updated_at LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE runs SET status = 'RUNNING', lease_owner = %(owner)s,
                    lease_epoch = lease_epoch + 1, wake_at = NULL,
                    lease_expires_at = clock_timestamp() + make_interval(secs => %(ttl)s)
                FROM candidate WHERE runs.run_id = candidate.run_id
                RETURNING runs.run_id, lease_epoch
                """,
                {"run_id": run_id, "agents": agents, "owner": owner, "ttl": ttl},
            ).fetchone()
            if row is None:
                return None
            lease = Lease(row["run_id"], owner, row["lease_epoch"])
            self._journal(conn, lease.run_id, "run_claimed", {"owner": owner, "epoch": lease.epoch})
            return lease

    def heartbeat(self, lease: Lease, ttl: float) -> None:
        """Extend the lease. One that expired but was not taken over is still renewable."""
        with self._tx() as conn:
            self._fence(conn, lease)
            conn.execute(
                "UPDATE runs SET lease_expires_at = clock_timestamp() + make_interval(secs => %s)"
                " WHERE run_id = %s",
                [ttl, lease.run_id],
            )

    def _fence(self, conn: psycopg.Connection, lease: Lease, require_live: bool = False) -> None:
        """Lock the run for this transaction, or raise LeaseLost if the lease is not current."""
        row = conn.execute(
            "SELECT lease_epoch = %s AND status = 'RUNNING' AS held FROM runs"
            " WHERE run_id = %s FOR NO KEY UPDATE",
            [lease.epoch, lease.run_id],
        ).fetchone()
        if row is None or not row["held"]:
            raise LeaseLost(f"run {lease.run_id}: epoch {lease.epoch} no longer holds the lease")
        if require_live:
            self._check_live(conn, lease)

    def _check_live(self, conn: psycopg.Connection, lease: Lease) -> None:
        # A separate statement, so the clock is read after any wait for a lock.
        row = conn.execute(
            "SELECT lease_expires_at > clock_timestamp() AS live FROM runs WHERE run_id = %s",
            [lease.run_id],
        ).fetchone()
        if not row["live"]:
            raise LeaseLost(f"run {lease.run_id}: the lease of epoch {lease.epoch} expired")

    # Journal

    def _journal(
        self, conn: psycopg.Connection, run_id: str, type: str, data: dict, position: int | None = None
    ) -> int:
        seq = conn.execute(
            "UPDATE runs SET next_seq = next_seq + 1, updated_at = clock_timestamp()"
            " WHERE run_id = %s RETURNING next_seq - 1 AS seq",
            [run_id],
        ).fetchone()["seq"]
        conn.execute(
            "INSERT INTO events (run_id, seq, type, position, data) VALUES (%s, %s, %s, %s, %s)",
            [run_id, seq, type, position, _json(data)],
        )
        return seq

    def append(
        self,
        lease: Lease,
        type: str,
        data: dict,
        position: int | None = None,
        op: OpChange | None = None,
        require_live: bool = False,
    ) -> int:
        """Write an event and, in the same transaction, its operation change. Returns the seq.

        Setting STARTED records an intent to send: it creates the operation, or counts one more
        attempt. After FAILED it starts a new generation, for any run.

        Raises OpConflict, writing nothing, if the operation does not allow the change: another
        active run owns it (including losing the race to create it), its arguments differ, or
        its status forbids it. An unresolved operation of a finished run may be taken over, but
        only as UNKNOWN or COMMITTED: a new owner must face the doubt before it sends.

        Read get_op() after a STARTED append to learn the generation: from then on no other run
        can change it.
        """
        with self._tx() as conn:
            self._fence(conn, lease, require_live)
            if op is not None:
                if position is None:
                    raise ValueError("an operation change needs a position")
                self._change_op(conn, lease.run_id, position, op)
                if require_live:
                    self._check_live(conn, lease)  # it may have expired waiting for a rival
            return self._journal(conn, lease.run_id, type, data, position)

    def _change_op(
        self, conn: psycopg.Connection, run_id: str, position: int, change: OpChange
    ) -> None:
        sending = change.status == OpStatus.STARTED
        if sending:
            # Waits for a rival's uncommitted insert, then either inserts or does nothing.
            created = conn.execute(
                "INSERT INTO operations (tool, business_key, run_id, position, args_hash, status)"
                " VALUES (%s, %s, %s, %s, %s, 'STARTED') ON CONFLICT DO NOTHING RETURNING tool",
                [change.tool, change.business_key, run_id, position, change.args_hash],
            ).fetchone()
            if created:
                # The column defaults were computed before the wait.
                conn.execute(
                    "UPDATE operations SET first_sent_at = clock_timestamp(),"
                    " last_sent_at = clock_timestamp()"
                    " WHERE tool = %s AND business_key = %s",
                    [change.tool, change.business_key],
                )
                return
        row = conn.execute(
            f"SELECT {_columns(OpView)} FROM operations"
            " WHERE tool = %s AND business_key = %s FOR UPDATE",
            [change.tool, change.business_key],
        ).fetchone()
        if row is None:
            raise ValueError(f"{change.tool} {change.business_key!r} was never started")
        current = _op(row)
        retrying = current.status == OpStatus.FAILED
        if (
            change.status not in TRANSITIONS[current.status]
            or not retrying
            and (
                change.args_hash != current.args_hash
                or current.run_id != run_id
                and current.status != OpStatus.CLEARED
                and (
                    change.status in (OpStatus.STARTED, OpStatus.FAILED)
                    or not self._is_final(conn, current.run_id)
                )
            )
        ):
            raise OpConflict(current)
        conn.execute(
            """
            UPDATE operations SET run_id = %(run_id)s, position = %(position)s,
                args_hash = %(args_hash)s, status = %(status)s, result = %(result)s,
                generation = generation + %(retrying)s::int,
                attempts = CASE WHEN %(retrying)s THEN 1 ELSE attempts + %(sending)s::int END,
                first_sent_at = CASE WHEN %(retrying)s THEN clock_timestamp() ELSE first_sent_at END,
                last_sent_at = CASE WHEN %(sending)s THEN clock_timestamp() ELSE last_sent_at END
            WHERE tool = %(tool)s AND business_key = %(business_key)s
            """,
            {
                "run_id": run_id,
                "position": position,
                "args_hash": change.args_hash,
                "status": change.status,
                "result": _json(change.result),
                "retrying": retrying,
                "sending": sending,
                "tool": change.tool,
                "business_key": change.business_key,
            },
        )

    def _is_final(self, conn: psycopg.Connection, run_id: str) -> bool:
        row = conn.execute("SELECT status FROM runs WHERE run_id = %s", [run_id]).fetchone()
        return row["status"] in FINAL

    def finish(
        self,
        lease: Lease,
        status: RunStatus,
        result: Any = None,
        error: str | None = None,
        wake_after: float | None = None,
    ) -> None:
        """Release the lease and end the run, or let it sleep as WAITING_OPERATION.

        wake_after is required for WAITING_OPERATION and invalid otherwise. To wait for a human
        use request_approval(): without an approval to decide, the run could never resume.
        """
        if status not in (*FINAL, RunStatus.WAITING_OPERATION):
            raise ValueError(f"finish cannot set {status}; request_approval() waits for a human")
        if (status == RunStatus.WAITING_OPERATION) != (wake_after is not None):
            raise ValueError("wake_after is required for WAITING_OPERATION, and only for it")
        with self._tx() as conn:
            self._fence(conn, lease)
            conn.execute(
                "UPDATE runs SET status = %s, result = %s, error = %s, lease_expires_at = NULL,"
                " wake_at = clock_timestamp() + make_interval(secs => %s) WHERE run_id = %s",
                [status, _json(result), _json(error), wake_after, lease.run_id],
            )
            self._journal(
                conn,
                lease.run_id,
                "run_finished",
                {"status": status, "result": result, "error": error, "wake_after": wake_after},
            )

    def events(self, run_id: str, after: int = 0) -> list[Event]:
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_columns(Event)} FROM events WHERE run_id = %s AND seq > %s ORDER BY seq",
                [run_id, after],
            ).fetchall()
        return [Event(**row) for row in rows]

    def get_op(self, tool: str, business_key: str) -> OpView | None:
        with self._tx() as conn:
            row = conn.execute(
                f"SELECT {_columns(OpView)} FROM operations WHERE tool = %s AND business_key = %s",
                [tool, business_key],
            ).fetchone()
        return _op(row) if row else None

    # Approvals

    def request_approval(
        self,
        lease: Lease,
        position: int,
        tool: str,
        args: dict,
        reason: str,
        kind: Literal["policy", "unknown"],
    ) -> str:
        """Ask a human and pause the run, atomically. The lease is released: do not call finish().

        "policy" sets WAITING_APPROVAL. "unknown" sets NEEDS_HUMAN, on the run and on its own
        unresolved operation at this position. If the run owns none there (its key belongs to
        another run or call), the decision only reaches the run, through get_decision().
        """
        if kind not in ("policy", "unknown"):
            raise ValueError(f"unknown approval kind {kind!r}")
        status = RunStatus.WAITING_APPROVAL if kind == "policy" else RunStatus.NEEDS_HUMAN
        approval_id = uuid.uuid4().hex
        with self._tx() as conn:
            self._fence(conn, lease)
            op = None
            if kind == "unknown":
                op = conn.execute(
                    "UPDATE operations SET status = 'NEEDS_HUMAN'"
                    " WHERE run_id = %s AND position = %s AND tool = %s"
                    " AND status IN ('STARTED', 'UNKNOWN') RETURNING business_key",
                    [lease.run_id, position, tool],
                ).fetchone()
            business_key = op["business_key"] if op else None
            conn.execute(
                "INSERT INTO approvals (id, run_id, position, kind, tool, business_key, args, reason)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                [approval_id, lease.run_id, position, kind, tool, business_key, _json(args), _json(reason)],
            )
            conn.execute(
                "UPDATE runs SET status = %s, lease_expires_at = NULL WHERE run_id = %s",
                [status, lease.run_id],
            )
            self._journal(
                conn,
                lease.run_id,
                "approval_requested",
                {
                    "approval_id": approval_id,
                    "kind": kind,
                    "tool": tool,
                    "business_key": business_key,
                    "args": args,
                    "reason": reason,
                    "status": status,
                },
                position,
            )
        return approval_id

    def decide_approval(
        self, id: str, approved: bool, by: str, note: str = "", result: Any = None
    ) -> None:
        """Record the only decision, resolve the operation and make the run claimable again.

        For "unknown", approved means it did happen, and needs its result; not approved means it
        did not happen. Raises KeyError if the id does not exist, ApprovalConflict if decided.
        """
        with self._tx() as conn:
            approval = conn.execute(
                f"SELECT {_columns(ApprovalView)} FROM approvals WHERE id = %s FOR UPDATE", [id]
            ).fetchone()
            if approval is None:
                raise KeyError(id)
            if approval["approved"] is not None:
                raise ApprovalConflict(f"approval {id} was already decided")
            if (approval["kind"] == "unknown" and approved) != (result is not None):
                raise ValueError("a result is required to confirm that it happened, and only then")
            conn.execute(
                "UPDATE approvals SET approved = %s, decided_by = %s, note = %s, result = %s,"
                " decided_at = clock_timestamp() WHERE id = %s",
                [approved, _json(by), _json(note), _json(result), id],
            )
            conn.execute(
                "UPDATE runs SET status = 'PENDING' WHERE run_id = %s", [approval["run_id"]]
            )
            if approval["business_key"] is not None:
                conn.execute(
                    "UPDATE operations SET status = %s, result = %s"
                    " WHERE tool = %s AND business_key = %s",
                    [
                        OpStatus.COMMITTED if approved else OpStatus.CLEARED,
                        _json(result),
                        approval["tool"],
                        approval["business_key"],
                    ],
                )
                # Wakes every sleeping run: a spurious wake only makes it look again. Best effort:
                # a run locked right now, or whose finish() is not committed yet, is missed and
                # sleeps until its own wake_after. Waiting for the lock could deadlock.
                conn.execute(
                    "UPDATE runs SET wake_at = clock_timestamp() WHERE run_id IN"
                    " (SELECT run_id FROM runs WHERE status = 'WAITING_OPERATION'"
                    " FOR NO KEY UPDATE SKIP LOCKED)"
                )
            self._journal(
                conn,
                approval["run_id"],
                "approval_decided",
                {
                    "approval_id": id,
                    "kind": approval["kind"],
                    "tool": approval["tool"],
                    "business_key": approval["business_key"],
                    "approved": approved,
                    "by": by,
                    "note": note,
                    "result": result,
                },
                approval["position"],
            )

    def get_decision(
        self, run_id: str, position: int, kind: Literal["policy", "unknown"]
    ) -> ApprovalView | None:
        """The latest decision of this kind for a call, or None if there is none yet."""
        with self._tx() as conn:
            row = conn.execute(
                f"SELECT {_columns(ApprovalView)} FROM approvals WHERE run_id = %s"
                " AND position = %s AND kind = %s AND approved IS NOT NULL"
                " ORDER BY decided_at DESC LIMIT 1",
                [run_id, position, kind],
            ).fetchone()
        return ApprovalView(**row) if row else None

    def list_approvals(self, limit: int = 100) -> list[ApprovalView]:
        """Pending first, then newest first."""
        with self._tx() as conn:
            rows = conn.execute(
                f"SELECT {_columns(ApprovalView)} FROM approvals"
                " ORDER BY approved IS NOT NULL, created_at DESC LIMIT %s",
                [limit],
            ).fetchall()
        return [ApprovalView(**row) for row in rows]
