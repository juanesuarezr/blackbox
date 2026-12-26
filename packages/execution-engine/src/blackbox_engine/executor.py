"""Runs one external call: intent first, then the call, then its outcome."""

import copy
import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote, quote_plus

from blackbox_policy import Action, Policy

from .recovery import ToolSpec, classify_error, decide, settled
from .store import Store
from .types import (
    Halt,
    Lease,
    OpChange,
    OpConflict,
    OpStatus,
    OpView,
    RunPaused,
    RunStatus,
    StoreUnavailable,
)

BACKOFF = (0.2, 0.4, 0.8, 1.6)
SAVE_BACKOFF = (*BACKOFF, 3.2, 3.2)  # an unsaved outcome may cost a human's time, so insist
WAIT_FOR_OTHER_RUN = 2.0
REDACTED = "[REDACTED]"
NOT_SERIALIZABLE = "__blackbox_repr__"  # {this: repr} stands for a result JSON cannot hold


class ToolFailed(Exception):
    """The call definitely had no effect, or a read gave up."""


class PolicyDenied(ToolFailed):
    """The policy, or the human it asked, did not allow the call. Nothing was sent."""


class ResultNotSerializable(Exception):
    """The call succeeded and is recorded as such, but its result is not JSON."""


class Nondeterministic(Halt):
    """The agent asked for something else than the journal has here. The run was ended."""


@dataclass(frozen=True)
class Call:
    """One call at one position. `recorded` maps each event type journaled there to its data."""

    spec: ToolSpec
    position: int
    args: dict
    safe_args: dict  # without the redacted fields: the only form that may be stored
    key: str | None
    args_hash: str
    spend: Decimal
    recorded: dict[str, dict]
    secrets: frozenset[str] = field(repr=False)

    def scrub(self, value: Any) -> Any:
        """Replace redacted values echoed in a JSON value.

        Those under 8 characters, such as a CVV, are only replaced when they are the whole
        string: inside another they would match by chance and corrupt an unrelated result.
        """
        return _scrub(value, self.secrets, 8)

    def describe(self, error: Exception) -> str:
        text = f"{type(error).__name__}: {_text(str, error)}"
        return _scrub(text, self.secrets, 3)


class Executor:
    """Executes the calls of one run under one lease.

    Not thread-safe. Someone else must keep the lease alive with heartbeats. When a Halt
    leaves call(), stop the run: for RunPaused and Nondeterministic its status is already set;
    for LeaseLost and StoreUnavailable leave it alone, and whoever claims it next recovers.
    """

    def __init__(self, store: Store, policy: Policy | None, lease: Lease, max_attempts: int = 5):
        self._store = store
        self._policy = policy
        self._lease = lease
        self._max_attempts = max_attempts
        self._positions: dict[int, dict[str, dict]] = {}
        self._spend: dict[tuple[str, str], Decimal] = {}
        self._model_cost = Decimal(0)
        # Only the lease holder adds events, except for decisions made while the run is paused.
        for event in store.events(lease.run_id):
            self._remember(event.type, event.position, event.data)

    def call(self, spec: ToolSpec, args: dict, position: int) -> Any:
        """Return the result of the call, sending it only if the journal does not have it.

        Raises ToolFailed, PolicyDenied or ResultNotSerializable, the same again on replay.
        Arguments that are not JSON raise TypeError or ValueError, and nothing is recorded.
        """
        call = self.open(spec, args, position)
        if not _done(call):
            if spec.effect == "read":
                self._read(call)
            else:
                self._write(call)
        return _outcome(call)

    # Building blocks, also for model calls

    def open(self, spec: ToolSpec, args: dict, position: int) -> Call:
        """Identify a call and find what the journal has at its position.

        If that is another call, ends the run as NONDETERMINISTIC and raises Nondeterministic.
        """
        args = copy.deepcopy(args)
        canonical = json.dumps(args, sort_keys=True, allow_nan=False)
        plain = json.loads(canonical)
        masked = _mask(plain, spec.redact)
        key = None
        if spec.effect != "read":
            key = f"{self._lease.run_id}:{position}"
            if spec.key is not None:
                key = spec.key(copy.deepcopy(args))
                if not isinstance(key, str) or not key:
                    raise ValueError(f"{spec.name}: the key must be a non-empty string")
                if spec.redact and _text(spec.key, copy.deepcopy(masked)) != key:
                    raise ValueError(f"{spec.name}: the key must not depend on a redacted field")
        if masked == plain:
            args_hash = hashlib.sha256(canonical.encode()).hexdigest()
        else:
            # Slow and salted, as it covers a secret. shortcut: this only delays guessing, and
            # a CVV still falls in minutes; use an HMAC key if the database is not trusted.
            salt = f"{spec.name}:{key}".encode()
            args_hash = hashlib.scrypt(canonical.encode(), salt=salt, n=2**14, r=8, p=1).hex()
        secrets = _secrets(plain, spec.redact)
        call = Call(
            spec=spec,
            position=position,
            args=args,
            safe_args=_scrub(masked, secrets, 8),
            key=key,
            args_hash=args_hash,
            spend=_spend(spec, args) if key is not None else Decimal(0),
            recorded=self._positions.setdefault(position, {}),
            secrets=secrets,
        )
        identity = (spec.name, args_hash, key)
        for data in call.recorded.values():
            if "args_hash" not in data:
                continue
            journaled = (data["tool"], data["args_hash"], data["business_key"])
            if journaled != identity:
                error = (
                    f"position {position}: the journal has {journaled[0]} {journaled[2]!r},"
                    f" the agent called {spec.name} {key!r}"
                    + (" with other arguments" if journaled[1] != args_hash else "")
                )
                self._store.finish(self._lease, RunStatus.NONDETERMINISTIC, error=error)
                raise Nondeterministic(error)
        return call

    def authorize(self, call: Call) -> None:
        """Apply the policy once per call. Raises PolicyDenied, or RunPaused to ask a human."""
        denial = self._denial(call)
        if denial is not None:
            self.record(call, "call_denied", reason=denial)
            _outcome(call)

    def record(self, call: Call, type: str, op: OpChange | None = None, **data: Any) -> None:
        """Journal an event of this call. A `cost_usd` in it counts as model cost of the run.

        A STARTED intent gets one try and a live lease. Anything else is retried through a
        short outage, which can journal an event without an operation twice.
        """
        data |= {
            "tool": call.spec.name,
            "effect": call.spec.effect,
            "business_key": call.key,
            "args_hash": call.args_hash,
        }
        if not call.recorded:
            data["args"] = call.safe_args
        if op is not None:
            data["spend_usd"] = "0" if op.status == OpStatus.FAILED else str(call.spend)
        starting = op is not None and op.status == OpStatus.STARTED
        delays = iter(() if starting else SAVE_BACKOFF)
        in_doubt = False
        while True:
            try:
                self._store.append(self._lease, type, data, call.position, op, starting)
                break
            except StoreUnavailable:
                delay = next(delays, None)
                if delay is None:
                    raise
                in_doubt = True
                time.sleep(delay)
            except OpConflict as conflict:
                ours = self._owns(call, conflict.op)
                # The try in doubt was committed. Only our FAILED lets another run take the
                # operation from us, so if one has it by now, that was committed too.
                if in_doubt and (
                    conflict.op.status == op.status if ours else op.status == OpStatus.FAILED
                ):
                    break
                raise
        self._remember(type, call.position, data)

    def _remember(self, type: str, position: int | None, data: dict) -> None:
        if position is not None:
            self._positions.setdefault(position, {})[type] = data
        # The last amount of each key wins: a resend is not new spend, and a failure is zero.
        if data.get("spend_usd") is not None:
            self._spend[data["tool"], data["business_key"]] = Decimal(data["spend_usd"])
        if data.get("cost_usd") is not None:
            self._model_cost += Decimal(str(data["cost_usd"]))

    def _denial(self, call: Call) -> str | None:
        """Why the call may not be sent, or None if it may."""
        if self._policy is None:
            return None
        # A model call interrupted during its fallback has already spent money: decide again.
        if "policy_decided" not in call.recorded or "model_fallback" in call.recorded:
            others = (v for k, v in self._spend.items() if k != (call.spec.name, call.key))
            decision = self._policy.evaluate(
                Action(
                    tool=call.spec.name,
                    args=call.args,
                    run_spend_usd=sum(others, call.spend),
                    model_cost_usd=self._model_cost,
                )
            )
            self.record(
                call,
                "policy_decided",
                decision=decision.effect,
                rule=decision.rule,
                reason=call.scrub(decision.reason),
                policy_hash=decision.policy_hash,
            )
        decided = call.recorded["policy_decided"]
        if decided["decision"] == "allow":
            return None
        if decided["decision"] == "deny":
            return f"{decided['rule']}: {decided['reason']}"
        answer = self._store.get_decision(self._lease.run_id, call.position, "policy")
        if answer is None:
            self._ask(call, f"{decided['rule']}: {decided['reason']}", "policy")
        return None if answer.approved else f"not approved by {answer.decided_by}: {answer.note}"

    def _ask(self, call: Call, reason: str, kind: str) -> None:
        self._store.request_approval(
            self._lease, call.position, call.spec.name, call.safe_args, reason, kind
        )
        raise RunPaused(f"{call.spec.name} {call.key!r} waits for a human: {reason}")

    # Reads

    def _read(self, call: Call) -> None:
        self.authorize(call)
        for attempt in range(1, self._max_attempts + 1):
            try:
                result = call.spec.fn(copy.deepcopy(call.args), None)
            except Exception as error:
                rejected = classify_error(error, write=False) == "rejected"
                if rejected or attempt == self._max_attempts:
                    self.record(call, "call_failed", error=call.describe(error))
                    return
                time.sleep(_backoff(attempt))
            else:
                self._commit(call, result, "call")
                return

    # Writes

    def _write(self, call: Call) -> None:
        spec, store = call.spec, self._store
        if "approval_requested" in call.recorded:
            answer = store.get_decision(self._lease.run_id, call.position, "unknown")
            # Without a key it answers _conflict(); with one, it already changed the operation.
            if answer is not None and answer.business_key is None:
                if answer.approved:
                    self._commit(call, answer.result, "human")
                else:
                    error = f"key {call.key!r} is taken by a call with other arguments"
                    self.record(call, "call_failed", error=error)
                return

        give_up_at = time.monotonic() + WAIT_FOR_OTHER_RUN
        looked_up_at = None  # start of the last lookup that found nothing
        failed_lookups = 0
        delay = 0.0  # to respect before the next resend
        doubt = "an earlier attempt was interrupted"
        while not _done(call):
            op = store.get_op(spec.name, call.key)
            if op is None or op.status == OpStatus.FAILED:
                self._send(call, op, in_doubt=False)
                delay = BACKOFF[0]
                continue
            if op.args_hash != call.args_hash:
                self._conflict(call, op)
            if op.status == OpStatus.COMMITTED:
                self._commit(call, op.result, "operation")
                continue
            if op.status == OpStatus.NEEDS_HUMAN or (
                op.status != OpStatus.CLEARED
                and not (op.status == OpStatus.UNKNOWN and self._owns(call, op))
                and not self._take(call, op, doubt)
            ):
                if time.monotonic() >= give_up_at:
                    store.finish(self._lease, RunStatus.WAITING_OPERATION, wake_after=1)
                    raise RunPaused(f"{spec.name} {call.key!r} is in progress in run {op.run_id}")
                time.sleep(0.1)
                continue
            if op.status == OpStatus.STARTED:
                continue  # taken: read it again as UNKNOWN and ours

            doubt = call.recorded.get("call_unknown", {}).get("error", doubt)
            now = store.now()
            step = decide(spec, op, now, looked_up_at, self._max_attempts)
            if step == "escalate":
                self._ask(call, f"cannot tell whether it happened: {doubt}", "unknown")
            elif step == "resend":
                if delay:
                    time.sleep(delay)
                    delay = 0.0
                    continue  # the key may have expired meanwhile
                in_doubt = op.status == OpStatus.UNKNOWN and not settled(spec, op, looked_up_at)
                looked_up_at = None
                self._send(call, op, in_doubt)
                delay = _backoff(op.attempts + 1)
            else:
                if step == "wait":
                    settles_at = op.last_sent_at + timedelta(seconds=spec.settles_within)
                    time.sleep(max(0.0, (settles_at - now).total_seconds()))
                began_at = store.now()
                try:
                    found = spec.lookup(_provider_key(op))
                except Exception as error:
                    failed_lookups += 1
                    if failed_lookups >= self._max_attempts:
                        reason = f"{doubt}; the lookup failed: {call.describe(error)}"
                        self._ask(call, f"cannot tell whether it happened: {reason}", "unknown")
                    time.sleep(_backoff(failed_lookups))
                    continue
                if found is not None:
                    self._commit(call, found, "lookup", op)
                looked_up_at = began_at

    def _send(self, call: Call, op: OpView | None, in_doubt: bool) -> None:
        """Send it, again while the error proves that nothing happened, and record the outcome.

        Returns without an outcome if the operation has to be looked at again. `in_doubt` means
        that an earlier attempt may have had an effect, which no error of this one disproves.
        """
        denial = self._denial(call)
        if denial is not None:
            if op is not None and op.status == OpStatus.UNKNOWN:
                # Reporting a denial would tell the agent that the payment was not made.
                self._ask(call, f"unknown outcome, and resending is denied: {denial}", "unknown")
            self.record(call, "call_denied", reason=denial)
            return
        previous_error = None
        while True:
            try:
                self.record(
                    call,
                    "call_started",
                    self._change(call, OpStatus.STARTED),
                    previous_error=previous_error,
                )
            except OpConflict:
                return  # another run was faster, and may even have left it unresolved
            sent = self._store.get_op(call.spec.name, call.key)
            try:
                result = call.spec.fn(copy.deepcopy(call.args), _provider_key(sent))
            except Exception as error:
                outcome, previous_error = classify_error(error), call.describe(error)
            else:
                self._commit(call, result, "call", sent)
                return
            facts = {
                "error": previous_error,
                "outcome": outcome,
                "generation": sent.generation,
                "attempts": sent.attempts,
            }
            if in_doubt or outcome == "unknown":
                self.record(call, "call_unknown", self._change(call, OpStatus.UNKNOWN), **facts)
                return
            if outcome == "rejected" or sent.attempts >= self._max_attempts:
                self.record(call, "call_failed", self._change(call, OpStatus.FAILED), **facts)
                return
            time.sleep(_backoff(sent.attempts))

    def _take(self, call: Call, op: OpView, doubt: str) -> bool:
        """Make an interrupted operation UNKNOWN and ours. False if an active run owns it."""
        try:
            self.record(
                call,
                "call_unknown",
                self._change(call, OpStatus.UNKNOWN),
                error=doubt,
                outcome="interrupted",
                generation=op.generation,
                attempts=op.attempts,
                taken_from=op.run_id,
            )
        except OpConflict:
            return False
        return True

    def _conflict(self, call: Call, op: OpView) -> None:
        if "call_conflict" not in call.recorded:
            self.record(call, "call_conflict", other_run=op.run_id, other_status=op.status)
        reason = (
            f"key {call.key!r} was already used with other arguments by run {op.run_id}"
            f" ({op.status}). Confirm with a result to use it here; otherwise this call fails"
        )
        self._ask(call, reason, "unknown")

    def _commit(self, call: Call, result: Any, source: str, op: OpView | None = None) -> None:
        """Journal a success. With `op` it is new: our own operation becomes COMMITTED."""
        try:
            stored = call.scrub(json.loads(json.dumps(result, allow_nan=False)))
        except Exception:  # it did happen: whatever is wrong with the result, record that
            stored = call.scrub({NOT_SERIALIZABLE: _text(repr, result)})
        change = None
        facts = {}
        if op is not None:
            change = self._change(call, OpStatus.COMMITTED, stored)
            facts = {"generation": op.generation, "attempts": op.attempts}
        self.record(call, "call_committed", change, result=stored, source=source, **facts)

    def _change(self, call: Call, status: OpStatus, result: Any = None) -> OpChange:
        return OpChange(call.spec.name, call.key, call.args_hash, status, result)

    def _owns(self, call: Call, op: OpView) -> bool:
        return (op.run_id, op.position) == (self._lease.run_id, call.position)


def _done(call: Call) -> bool:
    return not call.recorded.keys().isdisjoint({"call_committed", "call_failed", "call_denied"})


def _outcome(call: Call) -> Any:
    """Return or raise what the journal says, so that the first time and a replay are equal."""
    if "call_denied" in call.recorded:
        raise PolicyDenied(call.recorded["call_denied"]["reason"])
    if "call_failed" in call.recorded:
        raise ToolFailed(call.recorded["call_failed"]["error"])
    result = call.recorded["call_committed"]["result"]
    if isinstance(result, dict) and result.keys() == {NOT_SERIALIZABLE}:
        raise ResultNotSerializable(result[NOT_SERIALIZABLE])
    return json.loads(json.dumps(result))  # a copy; deepcopy fails on less nesting than scrub


def _provider_key(op: OpView) -> str:
    return f"{op.tool}:{op.business_key}:g{op.generation}"


def _backoff(attempt: int) -> float:
    return BACKOFF[min(attempt, len(BACKOFF)) - 1]


def _text(render: Callable[[Any], str], value: Any) -> str:
    try:
        return render(value)
    except Exception:
        return f"<{type(value).__name__}>"


def _spend(spec: ToolSpec, args: dict) -> Decimal:
    """The amount, or NaN if it is not a valid one, which any limit on the spend denies."""
    if spec.spend is None:
        return Decimal(0)
    try:
        amount = Decimal(str(spec.spend(copy.deepcopy(args))))
        return amount if amount.is_finite() and amount >= 0 else Decimal("NaN")
    except Exception:
        return Decimal("NaN")


def _mask(value: Any, names: frozenset[str]) -> Any:
    if isinstance(value, dict):
        return {k: REDACTED if k in names else _mask(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask(item, names) for item in value]
    return value


def _scrub(value: Any, secrets: frozenset[str], shortest: int) -> Any:
    if isinstance(value, dict):
        pairs = (_scrub(list(pair), secrets, shortest) for pair in value.items())
        return {key: item for key, item in pairs}
    if isinstance(value, list):
        return [_scrub(item, secrets, shortest) for item in value]
    # Longest first, so that no secret leaves the rest of a longer one behind.
    long = sorted((s for s in secrets if len(s) >= shortest), key=len, reverse=True)
    if isinstance(value, str):
        if value in secrets:
            return REDACTED
        return re.sub("|".join(map(re.escape, long)), REDACTED, value) if long else value
    return REDACTED if str(value) in long else value


def _secrets(value: Any, names: frozenset[str], inside: bool = False) -> frozenset[str]:
    """Every scalar under a redacted name, also as it looks in a URL, a form, JSON or a repr."""
    if isinstance(value, dict):
        parts = [_secrets(v, names, inside or k in names) for k, v in value.items()]
        return frozenset().union(*parts)
    if isinstance(value, list):
        return frozenset().union(*(_secrets(item, names, inside) for item in value))
    if not inside or value is None or isinstance(value, bool) or value == "":
        return frozenset()
    text = str(value)
    return frozenset(
        {
            text,
            quote(text, safe="", errors="replace"),
            quote_plus(text, errors="replace"),
            json.dumps(text)[1:-1],
            json.dumps(text, ensure_ascii=False)[1:-1],  # what httpx sends
            repr(text)[1:-1],
        }
    )
