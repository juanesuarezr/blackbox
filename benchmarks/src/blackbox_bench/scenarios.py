"""What goes wrong in each run, and how a run is scored.

A plan depends only on the scenario and the seed, so every variant and every kind of provider
meets the same faults. Seeds go through the subcases in turn instead of drawing them at random:
each one gets its exact share of the runs.
"""

import random
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Literal, NamedTuple, get_args

from blackbox_demo.runtimes import Mode, Variant
from blackbox_demo.supervisor import Outcome
from blackbox_faults.plan import FOREVER, Fault, FaultPlan

VARIANTS = get_args(Variant)
MODES = get_args(Mode)
STEPS = ("inventory", "quotes", "payments", "erp", "emails")  # in the order of the agent

# What each scenario does, as the report prints it.
SCENARIOS = {
    "control": "No faults. One run at a time, to measure the overhead.",
    "server_crash": "The worker is killed (SIGKILL) at one of its five calls to a business API,"
    " before the request gets through or after it took effect.",
    "api_timeout": "The payment, the ERP order or the email takes effect, but its answer is held"
    " for 1 s and the client gives up after 0.5 s.",
    "duplicate_delivery": "The network delivers the payment request twice.",
    "context_loss": "The agent forgets its history right after the payment.",
    "concurrency": "Two runs of the same order, started at the same instant"
    " (rivals_together) or 0.3 s apart (rivals_apart). Or one run whose worker freezes for 1.5, 2 or"
    " 2.5 s while it pays, and a second supervisor starts a replacement for it: the payment takes"
    " effect before the freeze (frozen_after_payment), or was sent but only takes effect when the"
    " freeze ends, and the worker wakes up to a timeout on macOS or to the answer on Linux"
    " (frozen_before_payment). A quarter of the runs each. Each request takes 100 ms more, as a"
    " remote API would.",
    "model_down": "The main model answers 503 to everything.",
    "partial_failure": "The ERP answers 503 to its first 1, 2, 3 or 4 requests, after the payment.",
    "unknown_outcome": "Four fifths of the runs (lost_response): the payment takes effect and the"
    " connection is cut before the answer. One fifth (late_arrival): the payment request reaches"
    " the provider 2 s late, long after the client gave up.",
}
# On these the client is never answered in time, by design.
CUT = ("drop_request", "drop_response", "delay_request", "delay_response", "kill_before", "kill_after")


class Cell(NamedTuple):
    """The key of a run."""

    scenario: str
    seed: int
    mode: str
    variant: str


@dataclass(frozen=True)
class Case:
    plan: FaultPlan
    subcase: str | None = None
    # rival: a second run of the same order. replacement: a second supervisor of the same run.
    workers: Literal["single", "rival", "replacement"] = "single"
    apart_s: float = 0  # how long after the first run its rival starts


def plan_for(scenario: str, seed: int) -> Case:
    # Always POST on payments: a lookup must not absorb the fault in the variants that do one.
    def on_payment(action: str, **options) -> Fault:
        return Fault(match="payments", method="POST", action=action, **options)

    def case(fault: Fault, subcase: str | None = None) -> Case:
        return Case(FaultPlan(faults=[fault]), subcase)

    match scenario:
        case "control":
            return Case(FaultPlan(faults=[]))
        case "server_crash":
            # Ten seeds cover the ten pairs, and any five of them in a row the five calls.
            path = STEPS[seed % 5]
            action = ("kill_before", "kill_after")[(seed % 5 + seed // 5) % 2]
            method = "POST" if path == "payments" else None
            return case(Fault(match=path, method=method, action=action), f"{path}_{action}")
        case "api_timeout":
            path = ("payments", "erp", "emails")[seed % 3]
            return case(Fault(match=path, method="POST", action="delay_response", delay_s=1), path)
        case "duplicate_delivery":
            return case(on_payment("duplicate_request"))
        case "context_loss":
            return case(on_payment("clear_context"))
        case "concurrency":
            if seed % 4 == 0:
                return Case(FaultPlan(faults=[], latency_ms=100), "rivals_together", "rival")
            if seed % 4 == 1:
                # Longer than a lookup and a payment together, so that the second can find it.
                return Case(FaultPlan(faults=[], latency_ms=100), "rivals_apart", "rival", 0.3)
            # Some wake up while the replacement is working, and others after it finished.
            action, subcase = (
                ("stop_after", "frozen_after_payment"),
                ("freeze_before", "frozen_before_payment"),
            )[seed % 4 - 2]
            freeze = on_payment(action, delay_s=(1.5, 2, 2.5)[seed // 4 % 3])
            return Case(FaultPlan(faults=[freeze], latency_ms=100), subcase, "replacement")
        case "model_down":
            return case(Fault(match="models/primary", action="error_503", times=FOREVER))
        case "partial_failure":
            times = seed % 4 + 1
            return case(Fault(match="erp", action="error_503", times=times), f"errors_{times}")
        case "unknown_outcome":
            if seed % 5 != 4:
                return case(on_payment("drop_response"), "lost_response")
            # The worker stays alive, as in the other subcase: the only change is when the
            # payment arrives. With a kill, BLACKBOX would first wait for the dead worker's
            # lease, which gives the late payment time to show up and flatters it.
            return case(on_payment("delay_request", delay_s=2), "late_arrival")
    raise ValueError(f"unknown scenario {scenario!r}")


def cells(runs: int) -> Iterator[Cell]:
    """Every run. The variants of one case go together and in random order, and so do the cases
    of one seed, so that a machine that slows down does it to all of them."""
    for seed in range(runs):
        shuffle = random.Random(seed).shuffle
        cases = [(scenario, mode) for scenario in SCENARIOS for mode in MODES]
        shuffle(cases)
        for scenario, mode in cases:
            variants = list(VARIANTS)
            shuffle(variants)
            for variant in variants:
                yield Cell(scenario, seed, mode, variant)


@dataclass(frozen=True)
class Metrics:
    """The report explains each one: see DEFINITIONS there."""

    completed: bool
    duplicates: int  # additional effects, not runs
    false_success: bool
    needs_human: bool
    nondeterministic: bool
    gave_up: bool
    progress_ms: float | None
    recovery_ms: float | None
    duration_ms: float


def score(
    outcomes: Sequence[Outcome], ledger: dict[str, list], log: Sequence[dict] = ()
) -> Metrics:
    """Score one case from what its supervised runs claim, the ledger of its order and the log
    of the proxy. With two runs, every rule is the strictest one, for every variant."""
    effects = [len(ledger[kind]) for kind in ("payments", "erp", "emails")]
    right = effects == [1, 1, 1]
    completed = right and all(out.claimed_success for out in outcomes)
    ended_at = max(out.ended_at for out in outcomes)
    progress_ms = recovery_ms = None
    hit = min((e for e in log if e.get("fault")), key=lambda e: e["started_at"], default=None)
    if completed and hit:
        later = [
            entry["started_at"] + entry["duration_ms"] / 1000
            for entry in log
            if entry["started_at"] > hit["started_at"]
            and entry["status"] == 200
            and _step(entry) > _step(hit)
        ]
        # After the last step, the only progress left is to finish.
        progress_ms = _ms(min(later, default=ended_at) - hit["started_at"])
        recovery_ms = _ms(ended_at - hit["started_at"])
    return Metrics(
        completed=completed,
        duplicates=sum(max(0, n - 1) for n in effects),
        false_success=not right and any(out.claimed_success for out in outcomes),
        needs_human=any(out.needs_human for out in outcomes),
        nondeterministic=any(out.nondeterministic for out in outcomes),
        gave_up=any(
            not (out.claimed_success or out.needs_human or out.nondeterministic) for out in outcomes
        ),
        progress_ms=progress_ms,
        recovery_ms=recovery_ms,
        duration_ms=_ms(ended_at - min(out.started_at for out in outcomes)),
    )


def _step(entry: dict) -> int:
    """-1 for the model, whose only fault here starts at the first question, before any step."""
    return next((i for i, step in enumerate(STEPS) if f"/{step}" in entry["path"]), -1)


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


def false_timeouts(log: Sequence[dict], client_timeout: float) -> int:
    """How many requests the client gave up on without a fault that explains it: the machine was
    too slow, and the variant paid for a fault that nobody planned."""

    def interval(entry: dict) -> tuple[float, float]:
        return entry["started_at"], entry["started_at"] + entry["duration_ms"] / 1000

    signals = [e for e in log if e.get("signalled") and e["fault"] != "clear_context"]

    def cut_short(entry: dict) -> bool:
        start, end = interval(entry)
        return any(
            signal["pid"] == entry["pid"] and start <= interval(signal)[1] and interval(signal)[0] <= end
            for signal in signals
            if signal is not entry
        )

    return sum(
        entry.get("fault") not in CUT
        # stop_after holds its entry open on purpose, after answering.
        and (
            entry["status"] is None
            or entry.get("fault") is None and entry["duration_ms"] >= client_timeout * 1000
        )
        and not cut_short(entry)
        for entry in log
    )
