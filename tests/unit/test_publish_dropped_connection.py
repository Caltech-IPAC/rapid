"""A connection dropped mid-publish exits 75, so Batch repeats the job.

Run 313's packet job 315887: the COPY raised ``OperationalError: SSL
SYSCALL error: EOF detected``, the publisher's rollback then raised
``InterfaceError: connection already closed``, and that second error, not
the first, decided the exit: 70, no retry. The contract: the publisher
raises the statement's own error whatever its rollback does.
"""

from __future__ import annotations

import importlib

import psycopg2
import pytest

from rapidpipe.cli.main import exit_code

publisher = importlib.import_module("rapidpipe.foundation.publish")


def _dropped_connection():
    """A job already past its manifest read whose locked read loses the server."""

    class Cursor:
        row = None

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, statement, params=()):
            if "FOR UPDATE" in statement:
                raise psycopg2.OperationalError("SSL SYSCALL error: EOF detected")
            self.row = ("published",)

        def fetchone(self):
            return self.row

    class Connection:
        closed = False

        def cursor(self):
            return Cursor()

        def commit(self):
            pass

        def rollback(self):
            if self.closed:
                raise psycopg2.InterfaceError("connection already closed")

    conn = Connection()
    first = Cursor.execute

    def execute(self, statement, params=()):
        try:
            first(self, statement, params)
        except psycopg2.OperationalError:
            conn.closed = True
            raise

    Cursor.execute = execute
    return conn


def test_a_dropped_connection_keeps_its_own_error_and_exits_75():
    with pytest.raises(psycopg2.OperationalError) as raised:
        publisher.publish(_dropped_connection(), 1, 1, "s3://bucket/run/1/")
    assert exit_code(raised.value) == 75
