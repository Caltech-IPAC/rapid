"""CI-only: opens a real connection through rapidpipe.db.connection.

The ``conn`` fixture in conftest.py is not reused here because this test
exercises connect() itself, not a pre-opened connection.
"""

from __future__ import annotations

from rapidpipe.db.connection import connect


def test_connect_opens_a_real_connection_and_runs_select_1():
    with connect(application_name="rapidpipe-test-connection-live") as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            (value,) = cur.fetchone()
    assert value == 1
