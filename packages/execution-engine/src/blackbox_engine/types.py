"""Values shared by the store, the executor and the SDK."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal


class RunStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    WAITING_OPERATION = "WAITING_OPERATION"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    NONDETERMINISTIC = "NONDETERMINISTIC"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class OpStatus(StrEnum):
    STARTED = "STARTED"
    UNKNOWN = "UNKNOWN"
    COMMITTED = "COMMITTED"
    FAILED = "FAILED"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    CLEARED = "CLEARED"  # a human confirmed that it did not happen


class Halt(BaseException):
    """Stops the run. A BaseException so an agent's `except Exception` cannot swallow it."""


class LeaseLost(Halt):
    """This worker no longer owns the run. Nothing was written."""


class RunPaused(Halt):
    """The run waits for a human or for another run."""


class StoreUnavailable(Halt):
    """Postgres failed. The write may or may not have been committed."""


class RunConflict(Exception):
    """The run id already exists with another agent or input."""


class ApprovalConflict(Exception):
    """The approval was already decided."""


@dataclass(frozen=True)
class Lease:
    run_id: str
    owner: str
    epoch: int


@dataclass(frozen=True)
class Event:
    run_id: str
    seq: int
    type: str
    position: int | None
    data: dict
    at: datetime


@dataclass(frozen=True)
class RunView:
    run_id: str
    agent: str
    input: dict
    labels: dict
    status: RunStatus
    result: Any
    error: str | None
    lease_owner: str | None
    lease_epoch: int
    lease_expires_at: datetime | None
    wake_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class OpView:
    tool: str
    business_key: str
    run_id: str
    position: int
    args_hash: str
    status: OpStatus
    result: Any
    generation: int
    attempts: int
    first_sent_at: datetime
    last_sent_at: datetime


@dataclass(frozen=True)
class OpChange:
    """New state of an operation. The store sets its owner, generation, attempts and times."""

    tool: str
    business_key: str
    args_hash: str
    status: OpStatus
    result: Any = None


@dataclass(frozen=True)
class ApprovalView:
    id: str
    run_id: str
    position: int
    kind: Literal["policy", "unknown"]
    tool: str
    business_key: str | None
    args: dict
    reason: str
    created_at: datetime
    approved: bool | None  # None while pending
    decided_by: str | None
    decided_at: datetime | None
    note: str | None
    result: Any


class OpConflict(Exception):
    """The operation does not allow this change. Nothing was written; `op` is its current state."""

    def __init__(self, op: OpView):
        super().__init__(f"{op.tool} {op.business_key!r} is {op.status}, owned by run {op.run_id}")
        self.op = op
