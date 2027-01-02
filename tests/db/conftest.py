"""Fixtures for the database-backed tests, against ``database/schema.sql``.

Separate from tests/unit/ so the plain unit-test job
(.github/workflows/unit-tests.yml) stays database-free: collection of this
directory does no I/O until a fixture is actually used.

``conn`` is one connection whose whole test runs inside one transaction
that is rolled back at teardown, for tests that never commit; ``connect``
is a factory of connections for tests of the foundation's operations,
which commit, and empties the bookkeeping tables before and after.

``only_a_local_database`` runs before every test here and in tests/cli, and
fails it, with nothing connected to, unless the ``PG*`` environment names a
database on this machine (``tests/support/localdb.py``): these tests empty
tables, and a shell's ``PG*`` can name a real database.

Failing, not skipping, there as where ``PGHOST`` is unset. A skip is
never a pass: a suite that silently skips every database test reports
green while proving nothing.

``a_database_for_each_worker`` is for a run on several workers (pytest-xdist's
``-n``, as database-tests.yml runs it): each worker's tests run in a copy of
the database that is the worker's own, since they empty tables.
"""

from __future__ import annotations

import os

import pytest

from tests.support.localdb import refusal


@pytest.fixture(scope="session", autouse=True)
def only_a_local_database():
    reason = refusal(os.environ)
    if reason:
        pytest.fail(reason, pytrace=False)


@pytest.fixture(scope="session", autouse=True)
def a_database_for_each_worker(only_a_local_database):
    """Under pytest-xdist, this worker's own copy of the database, made from the one ``PGDATABASE`` names.

    The worker's ``PGDATABASE`` is the copy's name from here on, so the tests, the code under test and
    the processes they start all reach the copy and no worker connects to the original, which a copy
    cannot be made of while anyone is connected to it. A copy left by an earlier run is replaced. Without
    workers (no ``-n``) there is one process and it uses the database as it is.
    """
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if not worker:
        return
    import psycopg2

    original = os.environ["PGDATABASE"]
    if original.endswith(f"_{worker}"):      # tests/cli's conftest names this fixture too, so a worker
        return                               # with tests of both comes here twice: the copy is made
    own = f"{original}_{worker}"
    admin = psycopg2.connect(host=os.environ["PGHOST"], port=os.environ.get("PGPORT", "5432"), dbname="postgres",
                             user=os.environ["PGUSER"], password=os.environ.get("PGPASSWORD", ""))
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{own}"')
            cur.execute(f'CREATE DATABASE "{own}" TEMPLATE "{original}"')
    finally:
        admin.close()
    os.environ["PGDATABASE"] = own


def _connect():
    import psycopg2

    return psycopg2.connect(
        host=os.environ["PGHOST"],
        port=os.environ.get("PGPORT", "5432"),
        dbname=os.environ["PGDATABASE"],
        user=os.environ["PGUSER"],
        password=os.environ.get("PGPASSWORD", ""),
    )


@pytest.fixture()
def conn():
    connection = _connect()
    connection.autocommit = False
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


_DIVIDED = ("sources", "xsources", "xsource_scores", "objects", "memberships", "xobjects", "xmemberships", "forced")


@pytest.fixture()
def connect():
    """A factory of connections to the foundation database (``schema.sql``).

    For tests of the foundation's operations, which commit: the fixture
    empties runs, jobs, job_inputs, official and, by cascade, every product
    table, and exposure_ids, and every dataset but schema.sql's ``flight``, before the test
    and again after it, so each test starts from no rows and leaves none for the
    rolled-back ``conn`` tests. The cascade does not reach the record of sends (``alert_sends``) or the duties'
    three records of supply (``catalogue_l2``, ``fetches``, ``injected_copies``) or its scores (``pair_scores``,
    ``opportunity_scores``): each is named. Nor does it reach the tables divided by sky, which declare no foreign
    key: of those, the pieces that hold any storage are emptied, and a piece with none has no rows. Every
    connection it hands out is closed at teardown.
    """
    opened = []

    def factory():
        connection = _connect()
        opened.append(connection)
        return connection

    def empty():
        connection = _connect()
        try:
            with connection, connection.cursor() as cur:
                cur.execute("TRUNCATE runs, jobs, job_inputs, official, exposure_ids, alert_sends, catalogue_l2, fetches,"
                            " injected_copies, pair_scores, opportunity_scores CASCADE")
                # Of the divided tables, only the pieces that hold any storage, which are the ones a
                # test wrote to: truncating all 512, nearly all of them empty, was 0.14 s of each
                # emptying's 0.15 s, twice a test (measured 2027-01-02).
                cur.execute("SELECT i.inhrelid::regclass::text FROM pg_inherits i"
                            " WHERE i.inhparent = ANY (%s::regclass[]) AND pg_relation_size(i.inhrelid) > 0",
                            (list(_DIVIDED),))
                written = [row[0] for row in cur.fetchall()]
                if written:
                    cur.execute("TRUNCATE " + ", ".join(written))
                cur.execute("DELETE FROM datasets WHERE name <> 'flight'")
        finally:
            connection.close()

    empty()
    try:
        yield factory
    finally:
        for connection in opened:
            connection.close()
        empty()
