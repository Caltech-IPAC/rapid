"""The catalogue duty: the L2 the SOC has delivered, a row for every version seen. No image data.

It asks MAST's Roman search, with no login, for one row for each exposure and detector
(``dataset_category`` detector), and stores the pages it returned, unparsed. This module is the
pipeline's only caller of that search. It runs where the deployment runs duties (the admin host),
never in a Batch job, and only when the duty's pass is made: importing it contacts nothing. What the
SOC's program-information site says is another duty's, :mod:`rapidpipe.vpo.schedule`, so a slow or
failing site never delays the check for new L2.

A pass records the versions with L2 it has not seen in the database, table ``catalogue_l2``, which is
what the other duties work from, and adds every new version to a table in the store, which no duty
reads. Layout under the store::

    mast/<poll>/<part>/page_<offset>.json.gz   raw search pages of one poll
    poll/<poll>.json                           what the poll asked and got, and when each page answered
    tables/exposures.parquet                   one row for each version seen of an exposure and detector

``<poll>`` is the UTC time the poll began. Pages and poll records are never overwritten.

The record the duties read (keep-current-trim, 2026-12-24) is ``catalogue_l2`` in the pipeline
database (the one :func:`rapidpipe.db.connection.connect` reaches): one row for each version seen
that has L2, keyed by file set, ``filedate`` and levels, with :data:`L2`'s columns, those a fetch
selection or an arrivals rule reads. A pass inserts the poll's L2 rows that are not there and changes
no row. Each is stamped ``first_seen``, its first sight: when the search answered with the page that
listed it, not when the pass began (until 2026-12-29 it was that, up to 13 minutes before the file's
own date). Into an empty table a pass puts a baseline: every row of the search is asked for, not the
window's alone, and none is stamped, since when RAPID first saw it is not known. So a database started
afresh is filled by the next pass. Each row carries the two values by which the SOC's reprocessings
differ, ``calibration_software_version`` and ``crds_context``, as the search gave them; a row recorded
before the table had the two has neither.

``exposures.parquet`` is for people and for tools outside the pipeline (the planning repository's
plots read it). It holds the whole search row of every version, with or without L2. A pass adds each
search row not already in it by file set, ``filedate`` and levels, stamped as above (not at all for
the first pass's rows, a baseline), and writes the table only when it has one to add. ``current``
marks the newest version of each file set; ``l2_hours`` is the L2 file's date less the end of the
exposure, which is when the archive made the file and not when MAST first showed it: ``first_seen`` is.

If the search fails or ends early the pass fails and no poll is recorded.

A pass asks for the exposures begun in the last :data:`WINDOW_DAYS` days, since L2 has followed its
exposure by up to 43 hours. It asks for them in one search, page by page: 20,000 rows in 57 to 85 s, where a
search for each detector, four at once, took 154 and 311 s (2026-12-29). A window misses the SOC's reprocessing of older exposures, so once a day,
in the first pass at or after :data:`FULL_AT`, a pass is full: it asks for every row, a search for each
detector, 16 minutes on 2026-12-29 during which no other pass is made, and records and
stamps those it had not seen, as any pass does. ``rapidpipe vpo run catalogue --full`` makes one by
hand, which after that time counts as the day's. A poll's record names the last full poll up to it
(``full``), so a full pass that fails is made again by the next pass.

Until 2026-12-29 this duty read the site too. A poll's record still carries ``programs`` and
``site``, which the image before this one reads from it: the programs known so far, and no page.
"""

from __future__ import annotations

import datetime
import gzip
import http.client
import io
import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from rapidpipe.vpo.store import Store

SEARCH = "https://mast.stsci.edu/search/roman/api/v0.1/search"
AGENT = {"User-Agent": "rapid-vpo-catalogue"}
DETECTORS = [f"WFI{n:02d}" for n in range(1, 19)]
PAGE = 5000
ANSWERED = "%Y-%m-%dT%H:%M:%S"     # a first sight, to the second, as the poll's record writes it
THREADS = 4
WINDOW_DAYS = 4
#: HH:MM UTC, the duty's second due time: the first pass at or after it each day asks for every row.
FULL_AT = "09:20"
#: The search columns asked for; the search adds ArchiveFileID and s_region itself.
COLUMNS = [
    "fileSetName", "dataset_category", "productLevel", "product_type", "detector", "access",
    "filedate", "exposure_type", "engineering_quality", "guide_mode", "exposure_start_time",
    "exposure_end_time", "visit_start_time", "program", "execution_plan", "pass", "segment",
    "observation", "visit", "exposure", "optical_element", "program_category",
    "program_subcategory", "visit_type", "origin", "calibration_software_version", "crds_context",
    "target_ra", "target_dec", "ra", "dec", "pa_aperture", "exposure_data_problem",
    "exposure_truncated", "visit_id", "observation_id", "ma_table_name", "exposure_time",
    "wfi_parallel",
]
VERSION = ["fileSetName", "filedate", "productLevel"]
#: The columns of ``catalogue_l2``, under the search's names: the version, its first sight, and what
#: a fetch selection or an arrivals rule may read.
L2 = VERSION + ["first_seen", "program", "pass", "optical_element", "detector", "exposure_type", "exposure_start_time",
                "calibration_software_version", "crds_context"]
_TABLE = ", ".join(["file_set", "filedate", "product_level"] + L2[3:])


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


class Unserved(RuntimeError):
    """A source did not serve a request."""


def fetch(url: str, data: bytes | None = None, timeout: int = 280, tries: int = 6) -> tuple[int, bytes]:
    """GET or POST ``url``; (status, body). A 404 is returned, anything else is tried ``tries`` times
    and then raises :class:`Unserved`."""
    headers = dict(AGENT, **({"Content-Type": "application/json"} if data else {}))
    error = ""
    for attempt in range(tries):
        time.sleep(5 * attempt)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return 404, b""
            error = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
            error = repr(e)
    raise Unserved(f"gave up on {url}: {error}")


def mast_part(store: Store, poll: str, part: str, conditions: list[dict]) -> dict:
    """Page through one search, writing each raw page: the rows read, the programs they name, and when
    the search answered with each page (``answered``, by the page's key)."""
    offset, total, programs, answered = 0, None, set(), {}
    while total is None or offset < total:
        body = {"conditions": conditions, "limit": PAGE, "offset": offset, "select_cols": COLUMNS, "sort_by": ["fileSetName"]}
        _, raw = fetch(SEARCH, json.dumps(body).encode())
        at = _now()
        reply = json.loads(raw)
        rows = reply.get("results") or []
        total = reply.get("totalResults") or 0
        if not rows:
            break
        key = f"mast/{poll}/{part}/page_{offset:08d}.json.gz"
        store.put_new(key, gzip.compress(raw))
        answered[key] = at.strftime(ANSWERED)
        programs |= {r["program"] for r in rows if r.get("program") is not None}
        offset += len(rows)
    return {"part": part, "conditions": conditions, "rows": offset, "total": total, "programs": sorted(programs),
            "answered": answered}


def newest_poll(store: Store) -> dict | None:
    keys = store.keys("poll/")
    return json.loads(store.get(keys[-1])) if keys else None


class Versions:
    """The table ``catalogue_l2`` on one connection: the L2 versions the catalogue has seen. The
    caller commits."""

    def __init__(self, conn: Any):
        self.conn = conn

    def empty(self) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("SELECT NOT EXISTS (SELECT 1 FROM catalogue_l2)")
            none = cur.fetchone()[0]
        self.conn.commit()                 # no transaction is left open across the poll
        return none

    def read(self) -> Any:
        """Every row, as a frame of :data:`L2`'s columns and ``l2``, true on each."""
        with self.conn.cursor() as cur:
            cur.execute(f"SELECT {_TABLE} FROM catalogue_l2")
            return as_frame(cur.fetchall())

    def add(self, rows: Any) -> int:
        """Insert the versions of ``rows`` (:data:`L2`'s columns) that are not there; how many."""
        from psycopg2.extras import execute_values

        values = as_values(rows)
        if not values:
            return 0
        with self.conn.cursor() as cur:
            return len(execute_values(
                cur, f"INSERT INTO catalogue_l2 ({_TABLE}) VALUES %s ON CONFLICT (file_set, filedate, product_level)"
                     " DO NOTHING RETURNING 1", values, page_size=5000, fetch=True))


def as_frame(rows: list) -> Any:
    """Rows of :data:`L2`'s columns as the frame the duties read: times as times, ``l2`` true."""
    import pandas as pd

    E = pd.DataFrame(rows, columns=L2)
    for column in ("filedate", "first_seen", "exposure_start_time"):
        E[column] = pd.to_datetime(E[column]).astype("datetime64[us]")
    for column in ("program", "pass"):
        E[column] = pd.to_numeric(E[column], errors="coerce").astype("Int64")
    return E.assign(l2=True)


def as_values(rows: Any) -> list[tuple]:
    """A frame's versions as the database takes them: each once, no NaT, NaN or numpy scalar."""
    import pandas as pd

    def cell(v: Any) -> Any:
        if v is None or (not isinstance(v, str) and pd.isna(v)):
            return None
        if isinstance(v, pd.Timestamp):
            return v.to_pydatetime()
        return v.item() if hasattr(v, "item") else v
    frame = as_frame(rows.reindex(columns=L2).to_numpy().tolist()).drop_duplicates(VERSION)
    frame["productLevel"] = frame["productLevel"].astype(str)
    return [tuple(cell(v) for v in row) for row in frame[L2].itertuples(index=False, name=None)]


def full_due(last: dict | None, now: datetime.datetime) -> bool:
    """Whether no full poll has begun since :data:`FULL_AT` last came round; ``last`` is the newest poll."""
    hour, minute = map(int, FULL_AT.split(":"))
    slot = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    slot -= datetime.timedelta(days=slot > now)
    return ((last or {}).get("full") or "") < slot.strftime("%Y%m%dT%H%M%SZ")


def plan(store: Store, now: datetime.datetime, whole: bool = False) -> list[dict]:
    """The search's extra conditions in the next pass: none when it asks for every row, which it does
    with ``whole``, in a store with no poll, and when the day's full pass is due."""
    last = newest_poll(store)
    if whole or last is None or full_due(last, now):
        return []
    return [{"exposure_start_time": ">=" + (now - datetime.timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")}]


def poll(store: Store, now: datetime.datetime, whole: bool = False) -> dict:
    """Ask for and store what :func:`plan` names; the poll's record, which is also stored."""
    last, asked = newest_poll(store) or {}, plan(store, now, whole)
    name = now.strftime("%Y%m%dT%H%M%SZ")
    base = [{"dataset_category": "detector"}] + asked
    searches = [("window", base)] if asked else [(d.lower(), base + [{"detector": d}]) for d in DETECTORS]
    with ThreadPoolExecutor(THREADS) as pool:
        parts = list(pool.map(lambda s: mast_part(store, name, *s), searches))
    short = [p["part"] for p in parts if p["rows"] != p["total"]]
    if short:
        raise RuntimeError(f"the search ended early for {' '.join(short)}; nothing recorded for poll {name}")
    known = last.get("programs", [])
    record = {"poll": name, "began": now.isoformat(timespec="seconds"), "ended": _now().isoformat(timespec="seconds"),
              "full": last.get("full") if asked else name,
              "programs": known + sorted({p for part in parts for p in part["programs"]} - set(known)), "site": [],
              "mast": parts}
    store.put_new(f"poll/{name}.json", json.dumps(record, indent=1).encode())
    return record


def _versions(frame: Any) -> list[tuple]:
    """Each row's version, its date as a time: as text a column is formatted alike, with fractions of
    a second or without, so the same date could read differently in two tables (seen 2026-12-24)."""
    import pandas as pd

    return [(name, None if pd.isna(date) else date, level) for name, date, level
            in zip(frame["fileSetName"], frame["filedate"], frame["productLevel"].astype(str))]


def tables(store: Store, record: dict, versions: Any, baseline: bool) -> dict:
    """Record the poll's L2 versions in ``versions`` (unstamped with ``baseline``) and add its new
    versions to the store's table; the counts, with the new versions found."""
    import pandas as pd

    rows = [{**r, "first_seen": answered} for part in record["mast"] for key, answered in part["answered"].items()
            for r in json.loads(gzip.decompress(store.get(key)))["results"]]
    new = pd.DataFrame(rows, columns=None if rows else [*COLUMNS, "first_seen"])
    new = new.drop(columns=["search_key", "includedLevels"], errors="ignore")
    for column in ("filedate", "exposure_start_time", "exposure_end_time", "visit_start_time"):
        new[column] = pd.to_datetime(new[column].str.slice(0, 26), format="ISO8601")
    new["first_seen"] = pd.to_datetime(new["first_seen"], format=ANSWERED)
    new = new.loc[~pd.Series(_versions(new), index=new.index, dtype=object).duplicated()]     # a row that arrives between two pages moves one onto both
    listed = new[new["productLevel"].fillna("").str.contains("2")]
    new_l2 = versions.add(listed.assign(first_seen=pd.NaT) if baseline else listed)
    had = store.get("tables/exposures.parquet")
    if had is None:
        E, added = new.assign(first_seen=pd.NaT), 0
    else:
        old = pd.read_parquet(io.BytesIO(had))
        old = old[[c for c in old.columns if c in new.columns]]
        seen = set(_versions(old))
        new = new.loc[[v not in seen for v in _versions(new)]]
        E, added = pd.concat([old, new], ignore_index=True) if len(new) else old, len(new)
    E = E.sort_values(["fileSetName", "filedate"]).reset_index(drop=True)
    E["current"] = ~E.duplicated("fileSetName", keep="last")
    E["l2"] = E["productLevel"].fillna("").str.contains("2")
    if had is None or added:
        E["l2_hours"] = ((E["filedate"] - E["exposure_end_time"]).dt.total_seconds() / 3600).where(E["l2"])
        E["segment_id"] = E["program"].astype(str) + "." + E["execution_plan"].astype(str) + "." + E["pass"].astype(str) + "." + E["segment"].astype(str)
        buffer = io.BytesIO()
        E.to_parquet(buffer, index=False)
        store.put("tables/exposures.parquet", buffer.getvalue())
    newest = E["exposure_start_time"].max()
    return {"file_sets": int(E["current"].sum()), "with_l2": int((E["l2"] & E["current"]).sum()),
            "new_versions": added, "new_l2": new_l2, "newest_exposure": None if pd.isna(newest) else newest.isoformat(timespec="seconds")}


def work(store: Store, dry: bool, full: bool = False) -> dict:
    """One pass of the duty (the VPO's ``work``), on the pipeline database."""
    from rapidpipe.db.connection import connect

    with connect(application_name="rapidpipe-vpo-catalogue") as conn:
        did = run(store, Versions(conn), dry, full)
        conn.commit()
        return did


def run(store: Store, versions: Any, dry: bool, full: bool = False) -> dict:
    """One pass against ``versions`` (a :class:`Versions`, or a test's stand-in): poll, record the L2
    versions, then add to the store's table. ``full`` asks for every row, due or not. ``dry`` says
    what would be asked and fetches nothing."""
    now, baseline = _now(), versions.empty()
    if dry:
        return {"search": plan(store, now, baseline or full) or "every row"}
    record = poll(store, now, baseline or full)
    return {**tables(store, record, versions, baseline), "full": record["full"] == record["poll"],
            "search_rows": sum(p["rows"] for p in record["mast"]), "failing": {}}
