"""``rapidpipe vpo fill``: the database's ``catalogue_l2`` and ``fetches`` filled once from the two
Parquet tables the duties kept in their store until 2026-12-24.

For an environment whose store has ``tables/exposures.parquet`` and ``tables/fetch.parquet`` from
before the duties' records moved to the database (keep-current-trim): run once, with the
``supply`` and ``plan`` duties paused, after the tables are made and before the image that reads
them makes a pass. An environment that starts empty needs none of it: the duties fill both tables
themselves. Run again it changes nothing but what the Parquet tables say differently: a version
that is there takes the table's ``first_seen``, and a fetch row is replaced by the table's.

Every row is carried: each L2 version of the catalogue's table with its first sight, and each row
of the fetch record. So the next ``arrivals`` pass reads the same deliveries, first sights and kept
copies as the last one before the move, and writes nothing.
"""

from __future__ import annotations

import io
from typing import Any

from rapidpipe.vpo import catalogue, fetch
from rapidpipe.vpo.store import Store


def fill(store: Store, conn: Any) -> dict:
    """Write the store's two tables into the database on ``conn`` and commit; the rows read and written."""
    import pandas as pd

    did: dict[str, Any] = {}
    raw = store.get("tables/exposures.parquet")
    if raw is not None:
        E = pd.read_parquet(io.BytesIO(raw), columns=catalogue.L2 + ["l2"])
        L = E[E["l2"].astype(bool)]
        did["catalogue_l2"] = {"read": len(L), "written": catalogue.Versions(conn).add(L, replace=True)}
    raw = store.get("tables/fetch.parquet")
    if raw is not None:
        rows = pd.read_parquet(io.BytesIO(raw)).astype(object).where(lambda f: f.notna(), None).to_dict("records")
        fetch.Record(conn).write(rows)
        did["fetches"] = {"read": len(rows), "written": len(rows)}
    conn.commit()
    return did
