import os
import re
import subprocess
import sys
from pathlib import Path

EXAMPLES = Path(__file__).parent.parent / "examples"


def run(name, dsn):
    done = subprocess.run(
        [sys.executable, EXAMPLES / name / "main.py"],
        env=os.environ | {"BLACKBOX_DSN": dsn},
        capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_financial_agent(dsn):
    shown = run("financial-agent", dsn)
    assert "COMPLETED" in shown and "Payments made: 1" in shown


def test_multi_agent(dsn):
    shown = run("multi-agent", dsn)
    agents = re.findall(r"Process (\d+): COMPLETED, .*'id': '(\w+)'.*'paid_by': (\d+)", shown)
    assert len(agents) == 2, shown
    processes, payments, payers = map(set, zip(*agents))
    assert len(processes) == 2 and len(payments) == 1 and payers < processes
    assert "Payments made: 1" in shown


def test_langgraph_agent(dsn):
    shown = run("langgraph-agent", dsn)
    assert re.findall(r"Payments made: (\d)", shown) == ["2", "1"], shown
