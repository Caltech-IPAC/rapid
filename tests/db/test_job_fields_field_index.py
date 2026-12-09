"""``database/2026-12-09-job-fields-field-index.sql`` brings a database without the reconcile read by founding job to ``schema.sql``.

Contract (rapid_docs foundation.md, "Two epochs in flight"): on a database
that has ``job_fields`` with its primary key alone and no ``objects_unseen``,
the file adds the index on ``(parent, field, job)`` and the three functions
the publisher's reconcile read calls, as ``schema.sql`` has them, and changes
nothing else. Run by foundation.yml against database/schema.sql, the earlier
state made from it inside the test's transaction, which is rolled back.
"""

from __future__ import annotations

from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "database" / "2026-12-09-job-fields-field-index.sql"
FUNCTIONS = ("objects_unseen(integer[], text, bigint, bigint[])",
             "xobjects_unseen(integer[], text, bigint, bigint[])",
             "field_unseen_rows(anyelement, integer[], text, bigint, bigint[])")


def _state(cur) -> dict:
    cur.execute("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'job_fields' ORDER BY 1")
    indexes = cur.fetchall()
    cur.execute("SELECT p.oid::regprocedure::text, pg_get_functiondef(p.oid) FROM pg_proc p"
                " WHERE p.proname IN ('objects_unseen', 'xobjects_unseen', 'field_unseen_rows') ORDER BY 1")
    return {"indexes": indexes, "functions": cur.fetchall()}


def test_the_dated_file_adds_the_index_and_the_reconcile_reads_functions_as_schema_sql_has_them(conn):
    with conn.cursor() as cur:
        fresh = _state(cur)
        assert len(fresh["indexes"]) == 2 and len(fresh["functions"]) == 3
        for function in FUNCTIONS:
            cur.execute(f"DROP FUNCTION {function}")
        cur.execute("DROP INDEX job_fields_field_idx")
        assert _state(cur) == {"indexes": fresh["indexes"][1:], "functions": []}

        cur.execute(SCRIPT.read_text().replace("BEGIN;", "").replace("COMMIT;", ""))

        assert _state(cur) == fresh
