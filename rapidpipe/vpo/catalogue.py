"""The catalogue duty: what the SOC says exists, with every version seen kept. No image data.

It reads two public sources with no login and stores what they returned, unparsed:

- the SOC's program-information site, for each program: the program page, the segment table (HTML,
  which alone carries every segment's status, and XML) and the program's APT file;
- MAST's Roman search, one row for each exposure and detector (``dataset_category`` detector).

This module is the pipeline's only caller of ``www.stsci.edu/roman-program-info`` and of
``mast.stsci.edu``'s search. It runs where the deployment runs duties (the admin host), never in
a Batch job, and only when the duty's pass is made: importing it contacts nothing.

Then it records the versions with L2 it has not seen in the database, table ``catalogue_l2``,
which is what the other duties work from, and rebuilds three tables in the store, which no duty
reads. Layout under the store::

    site/program/<program>/<sha>.html      a program page
    site/segments/<program>/<sha>.html     its segment table, .xml beside it
    apt/<program>/<sha>.apt                its APT file (plain XML)
    mast/<poll>/<part>/page_<offset>.json.gz   raw search pages of one poll
    poll/<poll>.json                       what the poll fetched: every key, its hash, whether new
    tables/programs.parquet                one row a program
    tables/segments.parquet                one row a segment of the site's tables
    tables/exposures.parquet               one row for each version seen of an exposure and detector

``<sha>`` is the first 16 hex digits of the content's SHA-256 (of a site page without the time the
site stamps on it), so a page or APT file is written once for each distinct content. ``<poll>`` is
the UTC time the poll began. Pages, APT files and poll records are never overwritten; the three
tables are replaced by each pass.

The record the duties read (keep-current-trim, 2026-12-24) is ``catalogue_l2`` in the pipeline
database (the one :func:`rapidpipe.db.connection.connect` reaches): one row for each version seen
that has L2, keyed by file set, ``filedate`` and levels, with :data:`L2`'s columns, those a fetch
selection or an arrivals rule reads. A pass inserts the poll's L2 rows that are not there, stamped
``first_seen`` with the poll, and changes no row. Into an empty table it puts a baseline: every row
of the search is asked for, not the window's alone, and none is stamped, since when RAPID first saw
it is not known. So a database started afresh is filled by the next pass. Each row carries the two
values by which the SOC's reprocessings differ, ``calibration_software_version`` and
``crds_context``, as the search gave them; a row recorded before the table had the two has neither.

The three tables in the store are for people and for tools outside the pipeline
(``exposures.parquet`` is what the planning repository's plots read); ``exposures.parquet`` holds
the whole search row of every version, with or without L2, and a pass adds to the one it wrote
last. No duty or command reads any of them, but ``rapidpipe vpo fill``, which fills the database
once from the tables a store already has.

A page the site does not serve does not stop the pass. Each page is asked for once a pass, the next
pass being the retry, and no page is asked for once :data:`SITE_LIMIT` seconds have gone, so with
the whole site down the search is still asked in full. The poll's record lists the pages that
``failed`` and those ``unasked``, apart, and in the place of each stands the last poll's entry for
it, if there was one, with ``carried``: the poll that last fetched it. The programs and segments
tables give that poll for every row (``poll``). The search is what the other duties work from: if
it fails or ends early the pass fails and no poll is recorded.

A pass polls the programs the last poll listed (and any program MAST's rows name that it did not),
and MAST's rows for exposures begun in the last :data:`WINDOW_DAYS` days, since L2 has followed
its exposure by up to 43 hours. A window misses the SOC's reprocessing of older exposures, so once a
day, in the first pass at or after :data:`FULL_AT`, a pass is full: it asks for every row, and
records and stamps those it had not seen, as any pass does. ``rapidpipe vpo run catalogue --full``
makes one by hand, which after that time counts as the day's. A poll's record names the last full poll up to it
(``full``), so a full pass that fails is made again by the next pass. ``dev``'s of 2026-12-20 read
499,086 rows, 64 MiB of pages, inside a pass of 26 minutes. The first pass against an empty store looks for every program id
in :data:`FIRST_RANGE` and reads every row. A poll lists every program it was to ask for but those
the site said it does not have, the ones it did not finish asking for first, so the next pass
begins with them. In the store, the exposures table keeps the rows it had and adds
each search row not already in it by file set, ``filedate`` and levels, stamped ``first_seen``
with the poll that found it (empty for the first pass's rows, a baseline). ``current`` marks the
newest version of each file set; ``l2_hours`` is the L2 file's date less the end of the exposure,
which is when the archive made the file and not when MAST first showed it: ``first_seen`` is.
"""

from __future__ import annotations

import datetime
import gzip
import hashlib
import html
import http.client
import io
import json
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from rapidpipe.vpo.store import Store

SITE = "https://www.stsci.edu/roman-program-info"
SEARCH = "https://mast.stsci.edu/search/roman/api/v0.1/search"
AGENT = {"User-Agent": "rapid-vpo-catalogue"}
DETECTORS = [f"WFI{n:02d}" for n in range(1, 19)]
PAGE = 5000
THREADS = 4
#: Seconds a pass may go on asking the site for pages: six times what a pass takes with the site
#: well (100 s, 2026-12-22), a sixth of the duty's hour.
SITE_LIMIT = 600
#: Seconds one site page may take to answer. A program's four pages fit in the limit at this, so the
#: programs a pass begins with are always finished and none is left out for good.
SITE_TIMEOUT = 120
#: How many failed pages a pass's line names; the poll's record has them all.
NAMED = 20
WINDOW_DAYS = 4
#: HH:MM UTC, the duty's second due time: the first pass at or after it each day asks for every row.
FULL_AT = "09:20"
FIRST_RANGE = range(1000, 2101)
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
ABSENT = b"isn&#x27;t available via this interface"
#: The time the site made the page, the one thing that differs between two fetches of unchanged
#: content (seen 2026-12-20); left out of the hash, kept in the stored bytes.
REPORT_TIME = re.compile(rb"<h5>[^<]* 20\d\d</h5>|<reportTime>[^<]*</reportTime>")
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


def _keep(store: Store, kind: str, program: int, suffix: str, body: bytes) -> dict:
    sha = hashlib.sha256(REPORT_TIME.sub(b"", body)).hexdigest()[:16]
    key = f"{kind}/{program}/{sha}.{suffix}"
    return {"kind": kind, "program": program, "key": key, "bytes": len(body), "new": store.put_new(key, body)}


def site_program(store: Store, program: int, until: float) -> dict | None:
    """One program's page, segment table (HTML and XML) and APT file, each asked for once and none
    after ``until`` (monotonic seconds): what was ``kept``, ``failed`` and ``unasked``. None when the
    site has no such program."""
    got: dict[str, Any] = {"program": program, "kept": [], "failed": [], "unasked": []}
    for kind, suffix, path in (("site/program", "html", f"program/?program={program}"),
                               ("site/segments", "html", f"segments/?program={program}"),
                               ("site/segments", "xml", f"segments/?program={program}&download="),
                               ("apt", "apt", f"download/roman/apt/{program}/")):
        page = {"kind": kind, "program": program, "suffix": suffix}
        if time.monotonic() >= until:
            got["unasked"].append(page)
            continue
        try:
            status, body = fetch(f"{SITE}/{path}", timeout=SITE_TIMEOUT, tries=1)
        except Unserved as e:
            got["failed"].append({**page, "error": str(e).rpartition(": ")[2]})
            continue
        if status == 200 and body and ABSENT not in body:
            got["kept"].append(_keep(store, kind, program, suffix, body))
        elif kind == "site/program":
            return None
    return got


def _carried(last: dict | None, pages: list[dict]) -> list[dict]:
    """The last poll's entries for ``pages``, which this one did not get, marked with the poll that did."""
    had = {(k["kind"], k["program"], k["key"].rpartition(".")[2]): k for k in (last or {"site": []})["site"]}
    entries = [had.get((p["kind"], p["program"], p["suffix"])) for p in pages]
    return [{**k, "new": False, "carried": k.get("carried") or last["poll"]} for k in entries if k]


def mast_part(store: Store, poll: str, part: str, conditions: list[dict]) -> dict:
    """Page through one search, writing each raw page; the rows read and the programs they name."""
    offset, total, programs = 0, None, set()
    while total is None or offset < total:
        body = {"conditions": conditions, "limit": PAGE, "offset": offset, "select_cols": COLUMNS, "sort_by": ["fileSetName"]}
        _, raw = fetch(SEARCH, json.dumps(body).encode())
        reply = json.loads(raw)
        rows = reply.get("results") or []
        total = reply.get("totalResults") or 0
        if not rows:
            break
        store.put_new(f"mast/{poll}/{part}/page_{offset:08d}.json.gz", gzip.compress(raw))
        programs |= {r["program"] for r in rows if r.get("program") is not None}
        offset += len(rows)
    return {"part": part, "conditions": conditions, "rows": offset, "total": total, "programs": sorted(programs)}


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

    def add(self, rows: Any, replace: bool = False) -> int:
        """Insert the versions of ``rows`` (:data:`L2`'s columns) that are not there; how many. With
        ``replace``, a version that is there takes ``rows``' ``first_seen`` (the one-time fill)."""
        from psycopg2.extras import execute_values

        values = as_values(rows)
        if not values:
            return 0
        clash = "UPDATE SET first_seen = EXCLUDED.first_seen" if replace else "NOTHING"
        with self.conn.cursor() as cur:
            return len(execute_values(
                cur, f"INSERT INTO catalogue_l2 ({_TABLE}) VALUES %s ON CONFLICT (file_set, filedate, product_level)"
                     f" DO {clash} RETURNING 1", values, page_size=5000, fetch=True))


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


def plan(store: Store, now: datetime.datetime, whole: bool = False) -> dict:
    """What the next pass would ask for: the programs, and the search's extra conditions, none when it
    asks for every row: with ``whole``, in a store with no poll, and when the day's full pass is due."""
    last = newest_poll(store)
    if last is None:
        return {"first": True, "programs": list(FIRST_RANGE), "conditions": []}
    since = (now - datetime.timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    seen = {p for part in last["mast"] for p in part.get("programs", [])}
    return {"first": False, "programs": last["programs"] + sorted(seen - set(last["programs"])),
            "conditions": [] if whole or full_due(last, now) else [{"exposure_start_time": ">=" + since}]}


def poll(store: Store, now: datetime.datetime, whole: bool = False) -> dict:
    """Fetch and store what :func:`plan` names; the poll's record, which is also stored."""
    last, asked = newest_poll(store), plan(store, now, whole)
    name = now.strftime("%Y%m%dT%H%M%SZ")
    with ThreadPoolExecutor(THREADS) as pool:
        until = time.monotonic() + SITE_LIMIT
        got = [g for g in pool.map(lambda n: site_program(store, n, until), asked["programs"]) if g]
        base = [{"dataset_category": "detector"}] + asked["conditions"]
        parts = list(pool.map(lambda d: mast_part(store, name, d.lower(), base + [{"detector": d}]), DETECTORS))
    short = [p["part"] for p in parts if p["rows"] != p["total"]]
    if short:
        raise RuntimeError(f"the search ended early for {' '.join(short)}; nothing recorded for poll {name}")
    failed, unasked = ([page for g in got for page in g[why]] for why in ("failed", "unasked"))
    got.sort(key=lambda g: not g["unasked"])  # stable: those not finished keep their order, before the rest
    record = {"poll": name, "began": now.isoformat(timespec="seconds"),
              "ended": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
              "full": (last or {}).get("full") if asked["conditions"] else name,
              "programs": [g["program"] for g in got], "failed": failed, "unasked": unasked,
              "site": [k for g in got for k in g["kept"]] + _carried(last, failed + unasked), "mast": parts}
    store.put_new(f"poll/{name}.json", json.dumps(record, indent=1).encode())
    return record


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def _utc(stamp: str, form: str) -> str | None:
    try:
        return datetime.datetime.strptime(stamp.strip(), form).isoformat()
    except ValueError:
        return None


def site_tables(store: Store, record: dict) -> tuple[Any, Any]:
    """The programs and segments of one poll, parsed from the stored pages."""
    import pandas as pd

    programs, segments = [], []
    for entry in record["site"]:
        if not entry["key"].endswith(".html"):
            continue
        page = (store.get(entry["key"]) or b"").decode(errors="replace")
        program, asked = entry["program"], entry.get("carried") or record["poll"]
        if entry["kind"] == "site/program":
            head = re.search(r"<h1>(.*?)</h1>", page, re.S)
            title = re.search(r"<b>\s*Title\s*:?\s*</b>:?(.*?)(?:<br>|</p>|<b>)", page, re.S)
            status = re.search(r"Program Status:</b>(.*?)</p>", page, re.S)
            programs.append({"program": program, "soc_type": _text(head.group(1)).split()[0] if head else None,
                             "title": _text(title.group(1)) if title else None,
                             "status": _text(status.group(1)) if status else None, "apt": "/download/roman/apt/" in page, "poll": asked})
            continue
        for table, body in re.findall(r'<table[^>]*id="(visits\d)"[^>]*>(.*?)</table>', page, re.S):
            for row in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
                cells = [_text(c.replace("<br>", " | ")).strip(" |") for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
                if len(cells) < 8:
                    continue
                seg = {"program": program, "segment_id": cells[0], "plan": cells[1], "pass": cells[2], "segment": cells[3],
                       "status": cells[4], "targets": cells[5], "templates": cells[6], "hours": cells[7], "table": table,
                       "start": None, "end": None, "window_start": None, "window_end": None, "poll": asked}
                if table == "visits1":
                    seg["start"] = _utc(cells[8], "%b %d, %Y %H:%M:%S") if len(cells) > 8 else None
                    seg["end"] = _utc(cells[9], "%b %d, %Y %H:%M:%S") if len(cells) > 9 else None
                elif table == "visits2" and len(cells) > 8:
                    days = re.findall(r"[A-Z][a-z]{2} \d+, \d{4}", cells[8])
                    if days:
                        seg["window_start"], seg["window_end"] = _utc(days[0], "%b %d, %Y"), _utc(days[-1], "%b %d, %Y")
                segments.append(seg)
    P = pd.DataFrame(programs, columns=["program", "soc_type", "title", "status", "apt", "poll"]).sort_values("program")
    S = pd.DataFrame(segments, columns=["program", "segment_id", "plan", "pass", "segment", "status", "targets", "templates",
                                        "hours", "table", "start", "end", "window_start", "window_end", "poll"])
    for column in ("plan", "pass", "segment", "hours"):
        S[column] = pd.to_numeric(S[column], errors="coerce")
    for column in ("start", "end", "window_start", "window_end"):
        S[column] = pd.to_datetime(S[column])
    return P, S


def _versions(frame: Any) -> list[tuple]:
    """Each row's version, its date as a time: as text a column is formatted alike, with fractions of
    a second or without, so the same date could read differently in two tables (seen 2026-12-24)."""
    import pandas as pd

    return [(name, None if pd.isna(date) else date, level) for name, date, level
            in zip(frame["fileSetName"], frame["filedate"], frame["productLevel"].astype(str))]


def tables(store: Store, record: dict, versions: Any, baseline: bool) -> dict:
    """Record the poll's L2 versions in ``versions`` (unstamped with ``baseline``) and rebuild the
    store's three tables from ``record``'s poll; the counts, with the new versions found."""
    import pandas as pd

    P, S = site_tables(store, record)
    name = record["poll"]
    rows = [r for key in store.keys(f"mast/{name}/") for r in json.loads(gzip.decompress(store.get(key)))["results"]]
    new = pd.DataFrame(rows, columns=None if rows else COLUMNS).drop(columns=["search_key", "includedLevels"], errors="ignore")
    for column in ("filedate", "exposure_start_time", "exposure_end_time", "visit_start_time"):
        new[column] = pd.to_datetime(new[column].str.slice(0, 26), format="ISO8601")
    seen = pd.NaT if baseline else pd.Timestamp(datetime.datetime.strptime(name, "%Y%m%dT%H%M%SZ"))
    new_l2 = versions.add(new[new["productLevel"].fillna("").str.contains("2")].assign(first_seen=seen))
    had = store.get("tables/exposures.parquet")
    if had is None:
        E, added = new.assign(first_seen=pd.NaT), 0
    else:
        old = pd.read_parquet(io.BytesIO(had))
        old = old[[c for c in old.columns if c in new.columns or c == "first_seen"]]
        seen = set(_versions(old))
        new = new[[v not in seen for v in _versions(new)]].copy()
        new["first_seen"] = pd.Timestamp(datetime.datetime.strptime(name, "%Y%m%dT%H%M%SZ"))
        E, added = pd.concat([old, new], ignore_index=True), len(new)
    E = E.sort_values(["fileSetName", "filedate"]).reset_index(drop=True)
    E["current"] = ~E.duplicated("fileSetName", keep="last")
    E["l2"] = E["productLevel"].fillna("").str.contains("2")
    E["l2_hours"] = ((E["filedate"] - E["exposure_end_time"]).dt.total_seconds() / 3600).where(E["l2"])
    E["segment_id"] = E["program"].astype(str) + "." + E["execution_plan"].astype(str) + "." + E["pass"].astype(str) + "." + E["segment"].astype(str)
    for table, frame in (("programs", P), ("segments", S), ("exposures", E)):
        buffer = io.BytesIO()
        frame.to_parquet(buffer, index=False)
        store.put(f"tables/{table}.parquet", buffer.getvalue())
    newest = E["exposure_start_time"].max()
    return {"programs": len(P), "segments": len(S), "file_sets": int(E["current"].sum()), "with_l2": int((E["l2"] & E["current"]).sum()),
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
    versions, then rebuild the store's tables. ``full`` asks for every row, due or not. ``dry`` says
    what would be asked and fetches nothing."""
    now, baseline = _now(), versions.empty()
    if dry:
        asked = plan(store, now, baseline or full)
        return {"would_poll_programs": len(asked["programs"]), "first": asked["first"], "search": asked["conditions"] or "every row"}
    record = poll(store, now, baseline or full)
    did = tables(store, record, versions, baseline)
    did["full"] = record["full"] == record["poll"]
    did["pages_new"] = sum(1 for k in record["site"] if k["new"])
    did["pages_failed"], did["pages_unasked"] = len(record["failed"]), len(record["unasked"])
    if record["failed"]:
        names = [f"{p['kind'].rpartition('/')[2]}/{p['program']}.{p['suffix']} ({p['error']})" for p in record["failed"]]
        more = [f"{len(names) - NAMED} more in poll/{record['poll']}.json"] if len(names) > NAMED else []
        did["failed"] = names[:NAMED] + more
    did["search_rows"] = sum(p["rows"] for p in record["mast"])
    return did
