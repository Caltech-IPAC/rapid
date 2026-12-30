"""``database/2026-12-06-diffimmeta-infobitssci.sql`` brings a database at the 2026-12-04 ``diffimmeta`` to ``schema.sql``.

Contract (decision-infobitssci-gate): on ``diffimmeta`` as
``2026-12-04-diffimmeta.sql`` made it, the file renames ``registration_offset``
``registration_px`` keeping its values, adds the four nullable science-image
columns, null on a row written before it, and recreates
``diffimmeta_official`` with the table's columns, as ``schema.sql`` has them
less the later 2026-12-08 file's (:data:`LATER`).
Run by database-tests.yml against database/schema.sql, the 2026-12-04 state made
from it inside the test's transaction, which is rolled back.
"""

from __future__ import annotations

from pathlib import Path

DATABASE = Path(__file__).resolve().parents[2] / "database"
SCRIPT = DATABASE / "2026-12-06-diffimmeta-infobitssci.sql"
NEW = ("sciimage_gmedian", "sciimage_gdatascale", "sciimage_percentpixsat", "sciimage_fwhm")
#: The columns 2026-12-08-diffimmeta-refpsf.sql adds after this file.
LATER = ("refpsf_stars", "refpsf_sigma_px", "ref_sigma_px", "sci_psf_sigma_px", "ref_sci_sigma_ratio",
         "psf_centroid_offset_x_px", "psf_centroid_offset_y_px", "psf_centroid_offset_radial_px",
         "sci_star_sigma_px", "ref_sci_added_variance_px2")


def _columns(cur, table: str) -> list[str]:
    cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s ORDER BY ordinal_position",
                (table,))
    return [name for (name,) in cur.fetchall() if name not in LATER]


def test_the_dated_file_takes_the_2026_12_04_diffimmeta_to_schema_sql(conn):
    with conn.cursor() as cur:
        fresh = {t: _columns(cur, t) for t in ("diffimmeta", "diffimmeta_official")}
        # The table and view as 2026-12-04-diffimmeta.sql left them, with one row.
        cur.execute("DROP VIEW diffimmeta_official")
        cur.execute("ALTER TABLE diffimmeta RENAME COLUMN registration_px TO registration_offset")
        cur.execute("ALTER TABLE diffimmeta " + ", ".join(f"DROP COLUMN {c}" for c in NEW + LATER))
        cur.execute("CREATE VIEW diffimmeta_official AS SELECT t.*, o.id AS binding, j.run FROM diffimmeta t"
                    " JOIN official o ON o.closed_at IS NULL AND o.product = 'diffimages' AND o.job = t.job"
                    " JOIN jobs j ON j.id = t.job")
        assert "registration_offset" in _columns(cur, "diffimmeta_official")
        cur.execute("INSERT INTO datasets (name, description) VALUES ('D', 'd') ON CONFLICT DO NOTHING")
        cur.execute("INSERT INTO runs (who, why, revision, settings, survey, dataset)"
                    " VALUES ('t', 't', 'r', '{}', 'S', 'D') RETURNING id")
        run = cur.fetchone()[0]
        cur.execute("INSERT INTO jobs (run, stage, scope) VALUES (%s, 'difference', '{}') RETURNING id", (run,))
        job = cur.fetchone()[0]
        corners = ", ".join(f"{a}{n}" for n in range(5) for a in ("ra", "dec"))
        cur.execute(f"INSERT INTO diffimages (job, dataset, expid, sca, fid, field, {corners}, infobitssci,"
                    f" infobitsref, filename) VALUES (%s, 'D', 1, 1, 1, 1, {', '.join(['0'] * 10)}, 0, 0, 'f')"
                    " RETURNING pid", (job,))
        pid = cur.fetchone()[0]
        cur.execute("INSERT INTO diffimmeta (pid, job, nsexcatsources, scalefacref, dxrmsfin, dyrmsfin, dxmedianfin,"
                    " dymedianfin, field, hp6, hp9, fid, sca, registration_offset)"
                    " VALUES (%s, %s, 10, 1, 0, 0, 0, 0, 1, 1, 1, 1, 1, 0.125)", (pid, job))

        cur.execute(SCRIPT.read_text().replace("BEGIN;", "").replace("COMMIT;", ""))

        assert {t: _columns(cur, t) for t in fresh} == fresh
        cur.execute("SELECT registration_px, " + ", ".join(NEW) + " FROM diffimmeta WHERE pid = %s", (pid,))
        assert cur.fetchone() == (0.125, None, None, None, None)
