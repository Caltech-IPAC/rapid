"""Stand-ins for the duties' two database records (``catalogue_l2`` and ``fetches``), for the unit
tests, which have no database. The catalogue's stand-in keeps its rows on the test's ``Store``
object, so the duties of one test read what another of them wrote, as they do in the database."""

from __future__ import annotations

import pandas as pd

from rapidpipe.vpo import catalogue, fetch


class Versions:
    """``rapidpipe.vpo.catalogue.Versions`` in memory: ``store.listed``, rows as the table holds them."""

    def __init__(self, store):
        self.store = store
        if not hasattr(store, "listed"):
            store.listed = []

    def empty(self):
        return not self.store.listed

    def read(self):
        return catalogue.as_frame(self.store.listed)

    def add(self, rows, replace=False):
        have = {v[:3] for v in self.store.listed}
        new = [v for v in catalogue.as_values(rows) if v[:3] not in have]
        self.store.listed += new
        return len(new)


def lists(store, rows):
    """The catalogue's record holds ``rows`` (the search's names), those with L2, and no others."""
    store.listed = catalogue.as_values(pd.DataFrame([r for r in rows if r.get("l2", True)]))


class Fetched:
    """``rapidpipe.vpo.fetch.Record`` in memory, counting writes."""

    def __init__(self):
        self.rows, self.writes = {}, 0

    def read(self):
        return dict(self.rows)

    def write(self, rows):
        self.writes += bool(rows)
        for row in rows:
            self.rows[fetch._key(row["fileSetName"], row["filedate"], row["productLevel"])] = row

    def frame(self):
        frame = pd.DataFrame(list(self.rows.values()), columns=fetch.RECORD)
        return frame.assign(filedate=pd.to_datetime(frame["filedate"], format="ISO8601"))

    def kept(self):
        """The versions kept, each with its copy's key, as the arrivals duty reads them."""
        frame = self.frame()
        return frame[(frame["state"] == "kept") & frame["key"].notna()][fetch.VERSION + ["key"]]
