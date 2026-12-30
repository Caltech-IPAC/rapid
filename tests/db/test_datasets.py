"""``datasets``: a run names a registered dataset, so a misspelt name records nothing.

Contracts (rapid_docs decisions, datasets-table, Russ Laher 2026-11-24):
``schema.sql`` registers ``flight``; ``create_dataset`` registers a name once
and refuses it a second time, changing nothing; ``list_datasets`` prints them
by name; ``create_run`` under a name not registered raises ``NotFound``,
naming the registered datasets, and records no run, and the table's foreign
key refuses such a run however it is written. Run by database-tests.yml against
database/schema.sql. (``database/2026-11-24-datasets.sql``, which brought
SMDC's database to this shape, was tested here until it was applied there on
2026-11-30; a dated file is applied once.)
"""

from __future__ import annotations

import psycopg2
import psycopg2.errors
import pytest

from rapidpipe.foundation import NotFound, Refused, create_dataset, create_run, list_datasets


def test_schema_registers_flight_and_a_dataset_is_registered_once(connect):
    conn = connect()
    assert [d["name"] for d in list_datasets(conn)] == ["flight"]
    assert create_dataset(conn, "flight-trial-1", "a trial on flight data") == "flight-trial-1"
    with pytest.raises(Refused, match="'flight-trial-1' is already registered"):
        create_dataset(conn, "flight-trial-1", "a second description")
    rows = list_datasets(conn)
    assert [(d["name"], d["description"]) for d in rows] == [
        ("flight", "Flight, every program; the first, program 1049"),
        ("flight-trial-1", "a trial on flight data")]
    assert set(rows[0]) == {"name", "description", "created"}


def test_a_run_under_a_name_not_registered_is_refused_naming_the_registered_and_records_nothing(connect):
    conn = connect()
    create_dataset(conn, "r00342-local", "HLWAS r00342 on a laptop")
    with pytest.raises(NotFound, match=r"dataset 'r00342-locl' is not registered .*"
                                       r"the registered datasets: flight, r00342-local"):
        create_run(conn, "tester", "a typo", "abc123", {}, "HLWAS", "r00342-locl")
    run = create_run(conn, "tester", "the name", "abc123", {}, "HLWAS", "r00342-local")
    with conn.cursor() as cur:
        cur.execute("SELECT id, dataset FROM runs")
        assert cur.fetchall() == [(run, "r00342-local")]
    conn.commit()


def test_the_foreign_key_refuses_a_run_however_it_is_written(conn):
    with pytest.raises(psycopg2.errors.ForeignKeyViolation):
        with conn.cursor() as cur:
            cur.execute("INSERT INTO runs (who, why, revision, settings, survey, dataset)"
                        " VALUES ('t', 't', 'r', '{}', 'S', 'not-registered')")
