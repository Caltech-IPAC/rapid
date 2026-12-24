"""``l2files.gain_eff`` and ``read_noise_eff``: intake's effective gain and readout noise, through the publisher.

Contracts: a published row keeps the values it was written with; a row
written with none, alone in its file so the Parquet columns have no type,
loads as null; a file without the columns, as a stage before them wrote
it, loads as null; and the official view of a fresh schema shows both.
"""

from __future__ import annotations

import pytest

from rapidpipe.foundation import create_job, publish
from tests.db.foundation_helpers import new_run, write_attempt
from tests.db.test_pixel_area_map import l2_row

GAIN_EFF, READ_NOISE_EFF = 1.7036, 4.5877


@pytest.mark.parametrize("extra, stored", [
    ({"gain_eff": GAIN_EFF, "read_noise_eff": READ_NOISE_EFF}, (GAIN_EFF, READ_NOISE_EFF)),
    ({"gain_eff": None, "read_noise_eff": None}, (None, None)),
    ({}, (None, None)),
], ids=["derived", "none", "no columns"])
def test_a_published_l2files_row_keeps_its_effective_gain_or_null(connect, tmp_path, extra, stored):
    conn = connect()
    job = create_job(conn, new_run(conn), "intake", {})
    publish(conn, job, 1, write_attempt(tmp_path / "intake", {"l2files": [l2_row(1, **extra)]}))
    with conn.cursor() as cur:
        cur.execute("SELECT gain_eff, read_noise_eff FROM l2files WHERE job = %s", (job,))
        (row,) = cur.fetchall()
    conn.commit()
    if stored[0] is None:
        assert row == (None, None)
    else:                                   # real: single precision
        assert row == (pytest.approx(stored[0], rel=1e-6), pytest.approx(stored[1], rel=1e-6))


def test_the_official_view_shows_the_columns(connect):
    conn = connect()
    with conn.cursor() as cur:
        cur.execute("SELECT gain_eff, read_noise_eff FROM l2files_official LIMIT 0")
        assert [column.name for column in cur.description] == ["gain_eff", "read_noise_eff"]
    conn.commit()
