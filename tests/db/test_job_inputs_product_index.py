"""``database/2026-12-09-job-inputs-product-index.sql`` brings a database's ``job_inputs`` indexes to ``schema.sql``.

Contract: on ``job_inputs`` as it stood before, with
``job_inputs_job_idx (job, kind)`` and without ``job_inputs_job_product_idx``,
the file leaves the table with exactly ``schema.sql``'s indexes, each with
its definition: the new index made and the old one dropped. Run by database-tests.yml
against database/schema.sql, the earlier state made from it inside the
test's transaction, which is rolled back.
"""

from __future__ import annotations

from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "database" / "2026-12-09-job-inputs-product-index.sql"


def _indexes(cur) -> dict[str, str]:
    cur.execute("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'"
                " AND tablename = 'job_inputs'")
    return dict(cur.fetchall())


def test_the_dated_file_takes_job_inputs_to_schema_sqls_indexes(conn):
    with conn.cursor() as cur:
        fresh = _indexes(cur)
        assert "job_inputs_job_product_idx" in fresh and "job_inputs_job_idx" not in fresh
        cur.execute("DROP INDEX job_inputs_job_product_idx")      # job_inputs as it stood before
        cur.execute("CREATE INDEX job_inputs_job_idx ON job_inputs (job, kind)")

        cur.execute(SCRIPT.read_text().replace("BEGIN;", "").replace("COMMIT;", ""))

        assert _indexes(cur) == fresh
