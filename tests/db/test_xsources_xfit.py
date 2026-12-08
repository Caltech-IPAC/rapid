"""``database/2026-12-07-xsources-xfit.sql`` brings a database's ``xsources`` and its children to ``schema.sql``.

Contract (decision-xsources-xfit): on ``xsources`` as it stood before, with
``awinworld`` and ``bwinworld`` and without ``xfit`` and ``yfit``, and a child
made from it by ``create_catalog_child`` (LIKE the parent, then INHERIT, so
its columns are its own), the file drops the two columns from the parent and
every child, adds the two to both, and recreates ``xsources_official``, so the
parent, the child and the view have ``schema.sql``'s columns in its order, and
a child made afterwards matches. Run by foundation.yml against
database/schema.sql, the earlier state made from it inside the test's
transaction, which is rolled back.
"""

from __future__ import annotations

from pathlib import Path

DATABASE = Path(__file__).resolve().parents[2] / "database"
SCRIPT = DATABASE / "2026-12-07-xsources-xfit.sql"


def _columns(cur, table: str) -> list[tuple[str, str, bool]]:
    cur.execute("SELECT attname, format_type(atttypid, atttypmod), attnotnull FROM pg_attribute"
                " WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped ORDER BY attnum", (table,))
    return cur.fetchall()


def _child(cur, mjdobs: float) -> str:
    cur.execute("SELECT create_catalog_child('xsources', %s, 3)", (mjdobs,))
    return cur.fetchone()[0]


def test_the_dated_file_takes_xsources_and_its_children_to_schema_sql(conn):
    with conn.cursor() as cur:
        fresh = {t: _columns(cur, t) for t in ("xsources", "xsources_official")}
        child = _child(cur, 61000.5)
        fresh["child"] = _columns(cur, child)
        cur.execute(f"DROP TABLE {child}")
        # xsources and its view as they stood before the file, with a child made then.
        cur.execute("DROP VIEW xsources_official")
        cur.execute("ALTER TABLE xsources DROP COLUMN xfit, DROP COLUMN yfit,"
                    " ADD COLUMN awinworld real NOT NULL, ADD COLUMN bwinworld real NOT NULL")
        cur.execute("CREATE VIEW xsources_official AS SELECT t.*, o.id AS binding, j.run FROM xsources t"
                    " JOIN official o ON o.closed_at IS NULL AND o.product = 'sources' AND o.job = t.job"
                    " JOIN jobs j ON j.id = t.job")
        old = _child(cur, 61000.5)
        assert ("awinworld", "real", True) in _columns(cur, old)

        cur.execute(SCRIPT.read_text().replace("BEGIN;", "").replace("COMMIT;", ""))

        assert _columns(cur, "xsources") == fresh["xsources"]
        assert _columns(cur, "xsources_official") == fresh["xsources_official"]
        assert _columns(cur, old) == fresh["child"]
        assert _columns(cur, _child(cur, 61001.5)) == fresh["child"]     # a child made afterwards
        names = [name for name, _, _ in fresh["child"]]
        assert {"xfit", "yfit"} <= set(names) and not {"awinworld", "bwinworld"} & set(names)
