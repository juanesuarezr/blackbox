import os
import uuid

import psycopg
import pytest
from psycopg import sql


@pytest.fixture(scope="session")
def dsn():
    return os.environ.get(
        "BLACKBOX_TEST_DSN", "postgresql://blackbox:blackbox@127.0.0.1:54329/blackbox"
    )


@pytest.fixture
def schema(dsn):
    name = f"test_{uuid.uuid4().hex}"
    # Connecting before the test makes an unreachable Postgres an error, never a skip.
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as conn:
        yield name
        conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(name)))
