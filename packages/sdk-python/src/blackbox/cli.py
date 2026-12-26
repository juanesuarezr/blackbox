"""The `blackbox` command."""

import argparse
import importlib
import logging
import os
import sys

from .client import Blackbox


def main() -> None:
    parser = argparse.ArgumentParser(prog="blackbox")
    commands = parser.add_subparsers(dest="command", required=True)
    worker = commands.add_parser("worker", help="run pending and abandoned runs until stopped")
    worker.add_argument("target", metavar="module:bb", help="where the Blackbox instance is")
    target = parser.parse_args().target

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    module, _, name = target.partition(":")
    if not module or not name or module.startswith("."):
        worker.error(f"expected module:bb, got {target!r}")
    sys.path.insert(0, os.getcwd())  # a console script does not have it, unlike `python -m`
    try:
        bb = getattr(importlib.import_module(module), name, None)
    except ModuleNotFoundError as error:
        if not f"{module}.".startswith(f"{error.name}."):
            raise  # a missing import inside the module
        worker.error(f"there is no module {module!r}")
    if not isinstance(bb, Blackbox):
        worker.error(f"{target} is not a Blackbox")
    bb.work()
