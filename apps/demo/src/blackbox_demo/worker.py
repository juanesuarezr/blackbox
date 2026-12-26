"""One process of one variant. The supervisor starts it and reads its exit code."""

import json
import os
import signal
import sys

import psycopg

from blackbox import RunStatus, StoreUnavailable

from .agent import context_lost, purchase_agent
from .runtimes import Api, BlackboxRuntime, CheckpointRuntime, DirectRuntime, Settings

CONFIG = "BLACKBOX_DEMO_WORKER"  # environment variable; the DSN in it must not show up in `ps`

DONE = 0
FAILED = 1  # also what Python returns for an unhandled exception
NEEDS_HUMAN = 10
NONDETERMINISTIC = 11  # the replay did not match the journal: a defect, and final
STORE_UNAVAILABLE = 69  # Postgres is away, for any variant that uses it
TRY_LATER = 75  # nothing failed here: another worker holds the run

EXIT_CODES = {
    RunStatus.COMPLETED: DONE,
    RunStatus.FAILED: FAILED,
    RunStatus.WAITING_APPROVAL: NEEDS_HUMAN,
    RunStatus.NEEDS_HUMAN: NEEDS_HUMAN,
    RunStatus.NONDETERMINISTIC: NONDETERMINISTIC,
    RunStatus.PENDING: TRY_LATER,
    RunStatus.RUNNING: TRY_LATER,
    RunStatus.WAITING_OPERATION: TRY_LATER,
}


def work(variant: str, mode: str, order: dict, token: str, settings: Settings) -> int:
    api = Api(mode, token, settings)
    try:
        if variant == "blackbox":
            return EXIT_CODES[BlackboxRuntime(api, mode).start(order, token).status]
        if variant == "direct":
            runtime = DirectRuntime(api)
        else:
            can_look_up = variant == "checkpoint_lookup" and mode != "opaque"
            runtime = CheckpointRuntime(api, token, can_look_up)
        purchase_agent(order, runtime)
        return DONE
    except (StoreUnavailable, psycopg.OperationalError) as error:
        print(f"{variant} {token}: Postgres is unavailable: {error}", file=sys.stderr)
        return STORE_UNAVAILABLE
    except Exception as error:
        print(f"{variant} {token}: {type(error).__name__}: {error}", file=sys.stderr)
        return FAILED


if __name__ == "__main__":
    signal.signal(signal.SIGUSR1, lambda *_: context_lost.set())
    config = json.loads(os.environ[CONFIG])
    if sys.stdin.readline() != "go\n":
        sys.exit("the supervisor left before starting this worker")
    sys.exit(work(**config | {"settings": Settings(**config["settings"])}))
