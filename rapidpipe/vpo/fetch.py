"""The fetch duty: RAPID's own copy of delivered L2, the SOC's ASDF file unchanged for each delivered version.

What it keeps
-------------
For every L2 version the catalogue duty has recorded and a selection takes, the file the archive
serves, byte for byte: nothing is converted, masked or recompressed, so the copy's MD5 is the
archive's own ``content-md5``. Conversion to FITS and masking happen in each processing version's
intake job, so a better conversion is an ordinary reprocess. The SOC replaces files in place: what
is not kept cannot be fetched again. The duty decides nothing about processing.

Some versions are kept instead as RAPID's own unmasked FITS conversion, gzipped (``.fits.gz``),
which the duty does not write. A version kept so is kept, and is not fetched
again as ASDF. A later delivery of its file set is another version, kept as ASDF beside it.

The source and what ties a download to a version
------------------------------------------------
The archive's door is MAST's ``retrieve_product?product_name=<file set>_cal.asdf``. It answers
307 with the open bucket's object for a file in the public release, or a presigned URL on the
archive's private L2 bucket for a newer file. The presigned URL names the host with ``:443``.
Python's urllib sends that port in ``Host``, and the private bucket answers 403. So the duty
follows the redirect itself and removes the default port. Each object carries, in its own
metadata, ``file_creation_timestamp`` (the stamp), ``content-md5`` (hex MD5 of the bytes), its
size and its entity tag. The file carries its own ``meta.file_date``.

A download is the version's when all three hold:

1. the MD5 of the bytes equals the object's ``content-md5`` (else the download failed);
2. the file's ``meta.filename`` is ``<file set>_cal.asdf``;
3. ``0 <= catalogue filedate - file's own file_date <= TIE_SECONDS`` (60 s).

The catalogue's ``filedate`` is the date of whichever file of the set the search row stands for
(``fileType``). On a row for the L4 segmentation map it runs 0.94 to 2.63 s after the L2's own
date (360 of 360 rows measured, all of one program). On a row for the L2 itself it is equal (28 of
28). The object's stamp is 0.46 to 1.06 s after the file's own date (all 388). A few rows run later:
of some 24,000 files taken by 2026-12-31, two were 10.0 and 30.4 s behind their row, each the only
row of its file set, so the limit is 60 s.

When the check fails:

- **The file is newer than the row** (its own date is later than the row's ``filedate``). The
  archive has replaced the row's delivery, and the archive serves only the newest file under a
  name. So the row is recorded ``missing`` at source with the newer file's identity, and it is
  never filled with the later bytes. Those bytes are kept under whichever row they tie to. If no
  catalogue row of the file set ties to them, they are kept under their own date with
  ``confirmed`` false: the catalogue's key could not be confirmed.
- **The file is older than the row by more than** ``TIE_SECONDS``. The archive serves an older
  delivery than the catalogue lists. If those bytes are already kept for the file set (equal
  ``content-md5``), the row is recorded as that copy and nothing is written. Otherwise the row
  stays outstanding with the reason, and a later pass tries it again.

The key layout of a kept copy
-----------------------------
``<store bucket>/l2/<file set>/<the file's own file_date, digits only>.asdf``, for example
``l2/r0104306003001005001_0001_wfi08_f158/20261215T055156091.asdf``. The bucket is the duty
store's own (``RAPIDPIPE_VPO_ROOT``, ``s3://<kept bucket>/soc/``), and ``l2/`` sits beside
``soc/``, so the deployment supplies nothing new. Keys are named by the file's own date, so two
catalogue rows of one delivery share one object, and a redelivery gets a new key. Every write is
put-once (``If-None-Match: *``). Each object's S3 metadata carries its record's identity:
``sha256`` and ``bytes`` (of the stored bytes), and the source's ``content-md5``, stamp and
``file_date``. The kept copies' root is the duty store's parent, so
a store under a scratch prefix keeps its copies under that prefix too.

The record
----------
The table ``fetches`` in the pipeline database (the one :func:`rapidpipe.db.connection.connect`
reaches).
It is one row for each catalogue version a selection has taken that a pass has tried, and a row
is written, and committed, as its version ends. Nothing else is built on it: RAPID's kept copy is
temporary, and the table goes with the duty. Its columns, under the names the duty uses (the
table's key is ``file_set``, ``filedate``, ``product_level``):

- the catalogue's version key: ``fileSetName``, ``filedate``, ``productLevel``;
- ``selections``: the names that took it;
- ``state``: ``kept``, ``missing`` or ``failed``;
- ``reason``: for ``missing`` and ``failed``, the check that failed or what went wrong at the last try;
- ``attempts``, ``first_tried``, ``last_tried``;
- for a kept copy: ``key``, ``bytes``, ``sha256`` (of the stored bytes), ``confirmed``;
- from the source: ``source_bucket``, ``source_key``, ``source_bytes``, ``source_etag``,
  ``source_md5``, ``source_stamp``, ``source_file_date``;
- ``fetched_at``, ``kept_at``, ``download_s``, ``upload_s``.

For an ASDF copy ``bytes`` equals ``source_bytes`` and the stored bytes' MD5 is ``source_md5``.

The selections
--------------
The environment's own, read once at a pass's start: the entries of its scope record that mark
``process``, where that record has ever had an entry, and else its settings file's
(:func:`rapidpipe.vpo.scope.chosen`; an environment that names none keeps nothing). The pass line's
``scope`` says which, ``record`` or ``file``. In the file, one table for each named selection under
``[selections]``:

- ``on``: true or false;
- a column of the catalogue's record (``catalogue_l2``: ``program``, ``pass``, ``optical_element``,
  ``detector``, ``exposure_type``, ``calibration_software_version``, ``crds_context``) with a list
  of accepted values (any of);
- ``exposure_start_after`` and ``exposure_start_before`` (UTC, exclusive), and
  ``exposure_start_at_or_before`` (inclusive).

Every selection takes only rows with L2 (``l2``). A version is taken when any selection that is
on matches it, and it is taken once. A selection with no conditions takes every L2 version, so
taking everything is a change of that file, not of code. Two examples::

    [selections.science]       # the ice characterization pointing at NGC 6811, F158, since the pause
    on = true
    program = [1043]
    optical_element = ["F158"]
    exposure_start_after = "2026-11-28T18:55:00"
    exposure_start_before = "2026-12-23T00:00:00"

    [selections.live]          # the survey's first deep-tier XMM-LSS passes, F087 and F146
    on = true
    program = [1400]
    pass = [61, 62]
    optical_element = ["F087", "F146"]
    exposure_start_after = "2026-12-23T16:47:00"
    exposure_start_before = "2026-12-25T06:22:00"

``pass`` 61 and 62 are site segments ``1400.1.61.1`` (2026-12-23 16:47:37 to 12-24 11:21:18) and
``1400.1.62.1`` (12-24 11:48:18 to 12-25 06:21:59), both XMM-LSS and both F087 and F146 in the
APT version of 2026-12-20. Pass numbers change between APT versions, so the time bounds stay as
well.

A pass, in order
----------------
1. Read the catalogue's record (``catalogue_l2``) and this duty's. With the duty paused,
   nothing (the VPO's machinery).
2. The outstanding versions: those the selections take, less those recorded ``kept`` or
   ``missing``. A ``failed`` version is outstanding, and no number of failures retires it, but it
   is tried again no sooner than ``RETRY_AFTER`` (an hour) after its last try, however often the
   duty passes: a bad file is asked of the archive 24 times a day, not 288.
3. Reconcile: list ``l2/<file set>/`` for each outstanding file set. A kept object with no record
   is checked: its length and the SHA-256 of its bytes against its own metadata's ``bytes`` and
   ``sha256``, and its metadata's source ``file_date`` against the catalogue row by the tie above. If it passes, it is recorded ``kept``; if not, it
   is reported as a conflict in the pass line and left as it is, and its file set is not tried
   in that pass. Nothing is rewritten.
4. Work off the rest, oldest ``first_seen`` first, ``WORKERS`` (12) at once. Each version goes
   through: the redirect, the download with its MD5, the tie, SHA-256, a put-once write, and its
   record row. A failure is recorded with its reason and holds no other version. A refusal or a
   throttle from the archive (403 or 429 on the door, 503 SlowDown) stops the pass and is
   reported, not retried within it.
5. Stop taking new versions after ``MAX_VERSIONS`` (4,000) or once ``STOP_AFTER`` (2,700 s, three
   quarters of an hour) has passed, and let those in hand finish. A pass that outlasts the duty's
   interval, as one with many files does (749 s the longest, 2026-12-25 to 29), is followed by
   the next at once: what arrived meanwhile waits for the overrun and nothing is lost. "Where it
   runs" has the timing these are set from.
6. Return the line's ``did``: ``scope`` (``record`` or ``file``: where the pass read its selections),
   ``kept``, ``missing``, ``failing`` (the versions
   now failing or in conflict, by reason, :mod:`rapidpipe.vpo.failing`; each one's full reason is its row's),
   ``conflicts``, ``taken`` (this pass), ``backlog`` and ``oldest_hours``. A second
   pass with nothing changed reads, finds nothing outstanding, writes nothing and returns zeros.

The backlog figure
------------------
``backlog`` is the number of versions the selections take that are neither kept nor ``missing``
at source. ``failed`` versions count. ``oldest_hours`` is the age, at the pass, of the oldest of
them, counted from its ``first_seen`` in the catalogue. Rows of the catalogue's first poll
carry no ``first_seen``, and for them the first poll's time is used (the oldest of the ``poll/``
keys). An empty backlog has no age. ``vpo status`` shows both
figures from the last pass's line.

Where it runs, and why
----------------------
In the duty's own pass on the admin host, inside the pipeline image as every duty runs. The rule:
the pass must keep at least 800 versions an hour, which is twice the live set's estimated 400 an
hour (45,000 detector images in 112 hours). On an m8a.4xlarge (16 vCPU, 61 GiB),
50 versions, 42 from the private bucket and 8 from the open one, 12 at once, took 32.3 s
(measured 2026-12-24), which is 5,579 an hour. A version's download took 4.2 s from the private
bucket and 2.6 s from the open one, and its
upload 2.0 s. The pass's peak was 4.5 GiB of memory over the idle host, 411 MiB in the largest
process, and 2.4 GiB of local disk. So 12 workers give seven times the rule's rate.
4,000 versions take about 2,580 s at that rate, inside
``STOP_AFTER``, which stops a slower pass.
"""

from __future__ import annotations

import datetime
import hashlib
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import FIRST_COMPLETED, Executor, ProcessPoolExecutor, wait
from pathlib import Path
from typing import Any, Iterable

from rapidpipe.vpo import failing, settings
from rapidpipe.vpo.store import Store

DOOR = "https://mast.stsci.edu/search/roman/api/v0.1/retrieve_product?product_name={}"
AGENT = {"User-Agent": "rapid-vpo-fetch"}
TIE_SECONDS = 60.0
WORKERS = 12
MAX_VERSIONS = 4000
STOP_AFTER = 2700.0
#: Seconds from a version's failed try to its next.
RETRY_AFTER = 3600
#: The archive's answers that stop a pass: a refusal or a throttle, reported and not retried within it.
REFUSED = (403, 429, 503)
#: The kinds of kept copy: the SOC's ASDF, which the duty writes, and RAPID's FITS conversion of it, which some versions are kept as.
KINDS = (".asdf", ".fits.gz")
VERSION = ["fileSetName", "filedate", "productLevel"]
RECORD = VERSION + [
    "selections", "state", "reason", "attempts", "first_tried", "last_tried",
    "key", "bytes", "sha256", "confirmed",
    "source_bucket", "source_key", "source_bytes", "source_etag", "source_md5", "source_stamp", "source_file_date",
    "fetched_at", "kept_at", "download_s", "upload_s",
]


class Refused(Exception):
    """The archive refused or throttled a request: the pass stops taking versions."""


class Absent(RuntimeError):
    """The archive holds no file of the name asked for."""


class _Conflict(Exception):
    """A kept object under a version's key holds other bytes: reported, never rewritten."""


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _stamp() -> str:
    return _utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def load_selections(name: str | None = None) -> dict[str, dict]:
    """The selections of the environment's settings file, or of the one named: none where it has no file."""
    return settings.load(name)["selections"]


def select(E: Any, selections: dict[str, dict]) -> Any:
    """The L2 versions that the selections that are on take, each once, ``selections`` naming them."""
    import pandas as pd

    names = pd.Series("", index=E.index)
    for name, conditions in selections.items():
        if not conditions.get("on", False):
            continue
        match = E["l2"].astype(bool)
        for column, value in conditions.items():
            if column == "on":
                continue
            if column == "exposure_start_after":
                match &= E["exposure_start_time"] > pd.Timestamp(value)
            elif column == "exposure_start_before":
                match &= E["exposure_start_time"] < pd.Timestamp(value)
            elif column == "exposure_start_at_or_before":
                match &= E["exposure_start_time"] <= pd.Timestamp(value)
            elif column not in E:
                raise ValueError(f"selection {name}: {column} is not a column of the catalogue's record")
            else:
                match &= E[column].isin(value)
        names[match] = (names[match] + "," + name).str.lstrip(",")
    return E[names != ""].assign(selections=names[names != ""])


def _key(name: str, filedate: Any, level: Any) -> tuple[str, str, str]:
    import pandas as pd

    return name, pd.Timestamp(filedate).isoformat(), str(level)


_TABLE = ["file_set", "filedate", "product_level"] + RECORD[3:]


class Record:
    """The table ``fetches`` on one connection: read whole, by version; each write commits."""

    def __init__(self, conn: Any):
        self.conn = conn

    def read(self) -> dict[tuple, dict]:
        with self.conn.cursor() as cur:
            cur.execute(f"SELECT {', '.join(_TABLE)} FROM fetches")
            rows = [dict(zip(RECORD, r)) for r in cur.fetchall()]
        self.conn.commit()                 # no transaction is left open across the downloads
        return {_key(r["fileSetName"], r["filedate"], r["productLevel"]): r for r in rows}

    def write(self, rows: list[dict]) -> None:
        """Insert each row, or replace the one of its version."""
        from psycopg2.extras import execute_values

        if not rows:
            return
        with self.conn.cursor() as cur:
            execute_values(cur, f"INSERT INTO fetches ({', '.join(_TABLE)}) VALUES %s"
                                " ON CONFLICT (file_set, filedate, product_level) DO UPDATE SET "
                                + ", ".join(f"{c} = EXCLUDED.{c}" for c in _TABLE[3:]),
                           [tuple(r.get(c) for c in RECORD) for r in rows], page_size=1000)
        self.conn.commit()


def first_poll(store: Store) -> datetime.datetime | None:
    """When the catalogue first polled: the age of a baseline row, which has no ``first_seen``."""
    keys = store.keys("poll/")
    return datetime.datetime.strptime(keys[0][5:21], "%Y%m%dT%H%M%SZ") if keys else None


def outstanding(S: Any, record: dict[tuple, dict]) -> Any:
    """The selected versions neither kept nor recorded missing at source, oldest first."""
    done = {k for k, r in record.items() if r["state"] in ("kept", "missing")}
    keys = [_key(*v) for v in S[VERSION].itertuples(index=False)]
    return S.loc[[k not in done for k in keys]]            # .loc: with nothing selected, a bare [] is a list of no columns


def ready(O: Any, record: dict[tuple, dict], now: datetime.datetime) -> Any:
    """Those of the outstanding versions to try now: all but one that failed within :data:`RETRY_AFTER`."""
    import pandas as pd

    def resting(row: dict) -> bool:
        return row.get("state") == "failed" and pd.Timestamp(now, tz="UTC") - pd.to_datetime(row["last_tried"], utc=True) \
            < pd.Timedelta(seconds=RETRY_AFTER)
    return O.loc[[not resting(record.get(_key(*v)) or {}) for v in O[VERSION].itertuples(index=False)]]


def figure(O: Any, record: dict[tuple, dict], now: datetime.datetime, first: datetime.datetime | None,
           held: Iterable[str] = ()) -> dict:
    """The backlog figure: how many outstanding, what those failing fail on, the oldest's age in hours.
    ``held`` are the file sets the pass left for a kept object in conflict (:func:`reconcile`)."""
    if O.empty:
        return {"backlog": 0, "failing": {}, "oldest_hours": None}
    reasons = []
    for v in O[VERSION].itertuples(index=False):
        row = record.get(_key(*v)) or {}
        if row.get("state") == "failed":
            reasons.append(row.get("reason"))
        elif v.fileSetName in held:
            reasons.append("conflict: a kept object with no record does not check against its own metadata")
    seen = O["first_seen"].fillna(first or now).min()
    return {"backlog": len(O), "failing": failing.summary(reasons), "oldest_hours": round((now - seen).total_seconds() / 3600, 1)}


def _parent(root: str) -> str:
    """The kept copies' root: the duty store's parent, so ``l2/`` sits beside ``soc/``."""
    if root.startswith("s3://"):
        bucket, _, prefix = root[5:].partition("/")
        parent = prefix.rstrip("/").rpartition("/")[0]
        return f"s3://{bucket}/{parent}/" if parent else f"s3://{bucket}/"
    return str(Path(root).resolve().parent)


def work(store: Store, dry: bool) -> dict:
    """One pass of the duty (the VPO's ``work``), on the pipeline database: see the module's text."""
    from rapidpipe.db.connection import connect
    from rapidpipe.vpo import catalogue, scope

    with connect(application_name="rapidpipe-vpo-fetch") as conn:
        source, selections, _ = scope.chosen(scope.Record(conn))
        E = catalogue.Versions(conn).read()
        return {**run(store, Store(_parent(store.root)), selections, dry, E=E, saved=Record(conn)), "scope": source}


def run(store: Store, kept: Store, selections: dict[str, dict], dry: bool, now: datetime.datetime | None = None,
        *, E: Any, saved: Any) -> dict:
    """One pass over ``E``, the catalogue's L2 versions (:meth:`rapidpipe.vpo.catalogue.Versions.read`),
    against ``saved`` (a :class:`Record`, or a test's stand-in with ``read`` and ``write``)."""
    import pandas as pd

    started = time.monotonic()
    if E.empty:
        raise RuntimeError("no catalogue yet: its record lists no L2 version")
    S, record = select(E, selections), saved.read()
    now, first = now or _utcnow(), first_poll(store)
    O = outstanding(S, record)
    if dry:
        return {"selected": len(S), "by_selection": {n: int(S["selections"].str.split(",").map(lambda s, n=n: n in s).sum())
                                                     for n, c in selections.items() if c.get("on", False)},
                "switched_off": sorted(n for n, c in selections.items() if not c.get("on", False)),
                "would_take": min(len(ready(O, record, now)), MAX_VERSIONS), **figure(O, record, now, first)}
    did: dict[str, Any] = {"taken": 0, "kept": 0, "missing": 0, "conflicts": 0}
    before = dict(record)
    reconcile(kept, O, record, did)
    saved.write([r for k, r in record.items() if before.get(k) is not r])
    O = ready(outstanding(S, record), record, now).assign(_seen=lambda f: f["first_seen"].fillna(first or now)).sort_values(["_seen", "fileSetName"])
    dates = E[E["l2"].astype(bool)].groupby("fileSetName")["filedate"].agg(lambda s: [pd.Timestamp(d).isoformat() for d in s])
    kept_by_set: dict[str, list[dict]] = {}
    for r in record.values():
        if r["state"] == "kept" and r.get("source_md5"):
            kept_by_set.setdefault(r["fileSetName"], []).append(r)
    tasks = []
    held = {k.split("/")[1] for k in did.get("conflict_keys", [])}  # reported; a download would meet the same object
    for row in O[~O["fileSetName"].isin(held)].itertuples(index=False):
        mine = kept_by_set.get(row.fileSetName, [])
        tasks.append({"name": row.fileSetName, "filedate": pd.Timestamp(row.filedate).isoformat(), "level": str(row.productLevel),
                      "selections": row.selections, "others": dates.get(row.fileSetName, []),
                      "kept": {r["source_md5"]: {k: r[k] for k in ("key", "bytes", "sha256")} for r in mine},
                      "root": kept.root})
    refused = None
    with _pool(WORKERS) as pool:
        flying: dict = {}
        while (tasks and refused is None) or flying:
            while tasks and refused is None and len(flying) < WORKERS and did["taken"] < MAX_VERSIONS \
                    and time.monotonic() - started < STOP_AFTER:
                task = tasks.pop(0)
                flying[pool.submit(keep_version, task)] = task
                did["taken"] += 1
            if not flying:
                break
            finished, _ = wait(flying, return_when=FIRST_COMPLETED)
            for future in finished:
                task = flying.pop(future)
                try:
                    result = future.result()
                except Refused as exc:
                    refused = str(exc)
                    result = {"state": "failed", "reason": f"refused: {exc}"}
                except Exception as exc:  # a worker that died; the version stays outstanding
                    result = {"state": "failed", "reason": f"{type(exc).__name__}: {exc}"[:300]}
                saved.write(_apply(record, task, result, did))
    did.update(figure(outstanding(S, record), record, now, first, held))
    if refused:
        raise Refused(f"{refused}; the pass stopped after {did['taken']} versions, backlog {did['backlog']}")
    return did


def _pool(workers: int) -> Executor:
    return ProcessPoolExecutor(workers)


def _apply(record: dict[tuple, dict], task: dict, result: dict, did: dict) -> list[dict]:
    """``result`` as ``task``'s version's row of ``record``; the rows written, one or two."""
    key = (task["name"], task["filedate"], task["level"])
    before = record.get(key) or {}
    also = result.pop("also", None)
    record[key] = {**{c: None for c in RECORD}, **{c: before.get(c) for c in RECORD if c in before},
                   "reason": None, **result,
                   "fileSetName": task["name"], "filedate": task["filedate"], "productLevel": task["level"],
                   "selections": task["selections"], "attempts": int(before.get("attempts") or 0) + 1,
                   "first_tried": before.get("first_tried") or result.get("last_tried") or _stamp(),
                   "last_tried": result.get("last_tried") or _stamp()}
    if result["state"] == "kept":
        did["kept"] += 1
    elif result["state"] == "missing":
        did["missing"] += 1
    if (result.get("reason") or "").startswith("conflict"):
        did["conflicts"] += 1
    if also:  # bytes no catalogue row ties to, kept under their own date
        record[_key(task["name"], also["source_file_date"], "")] = {
            **{c: None for c in RECORD}, **also, "fileSetName": task["name"], "filedate": also["source_file_date"],
            "productLevel": "", "selections": task["selections"], "state": "kept", "attempts": 1,
            "first_tried": record[key]["last_tried"], "last_tried": record[key]["last_tried"]}
        return [record[key], record[_key(task["name"], also["source_file_date"], "")]]
    return [record[key]]


def reconcile(kept: Store, O: Any, record: dict[tuple, dict], did: dict) -> int:
    """Kept objects of outstanding file sets with no record: checked against their own metadata and
    recorded in ``record``, or reported as conflicts and left. Nothing is rewritten. How many recorded."""
    import pandas as pd

    sets = set(O["fileSetName"])
    known = {r["key"] for r in record.values() if r.get("key")}
    recorded = 0
    for key in kept.keys("l2/"):
        name = key.split("/")[1] if key.count("/") == 2 else None
        if name not in sets or key in known or not key.endswith(KINDS):
            continue
        head, body = kept.head(key), kept.get(key) or b""
        meta = (head or {}).get("metadata") or {}
        whole = bool(meta.get("sha256")) and hashlib.sha256(body).hexdigest() == meta["sha256"] \
            and len(body) == int(meta.get("bytes") or -1)
        rows = []
        if whole and meta.get("source-file-date"):
            own = pd.Timestamp(meta["source-file-date"])
            rows = [r for r in O.itertuples(index=False) if r.fileSetName == name
                    and 0 <= (pd.Timestamp(r.filedate) - own).total_seconds() <= TIE_SECONDS]
        if not rows:
            did["conflicts"] += 1
            did.setdefault("conflict_keys", []).append(key)
            continue
        for r in rows:
            record[_key(r.fileSetName, r.filedate, r.productLevel)] = {
                **{c: None for c in RECORD}, "fileSetName": r.fileSetName, "filedate": pd.Timestamp(r.filedate).isoformat(),
                "productLevel": str(r.productLevel), "selections": r.selections, "state": "kept",
                "reason": "found kept with no record; checked against its own metadata", "attempts": 0,
                "key": key, "bytes": len(body), "sha256": meta["sha256"], "confirmed": True,
                "source_md5": meta.get("source-md5"), "source_stamp": meta.get("source-stamp"),
                "source_file_date": meta["source-file-date"],
                "first_tried": _stamp(), "last_tried": _stamp()}
            did["kept"] += 1
            recorded += 1
    return recorded


class _NoFollow(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _life(url: str) -> str:
    """How old the signed link ``url`` is now, of the lifetime it was given: both as the link itself says."""
    said = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    try:
        made, lifetime = datetime.datetime.strptime(said["X-Amz-Date"], "%Y%m%dT%H%M%SZ"), int(said["X-Amz-Expires"])
    except (KeyError, ValueError):
        return "its link names no lifetime"
    return f"its link {(_utcnow() - made).total_seconds():.0f} s old of {lifetime} s"


def download(name: str, path: Path, product: str = "_cal.asdf") -> dict:
    """The file set ``name``'s file ``product``, the L2 file by default, from the archive's door to ``path``:
    the source object's identity and whether the bytes' MD5 equals its ``content-md5``. A refusal or
    throttle raises :class:`Refused`, a file the archive does not hold :class:`Absent`."""
    try:
        urllib.request.build_opener(_NoFollow).open(urllib.request.Request(DOOR.format(name + product), headers=AGENT), timeout=60)
        raise RuntimeError("the archive's door answered without a redirect")
    except urllib.error.HTTPError as exc:
        if exc.code in REFUSED:
            raise Refused(f"the archive's door answered {exc.code} for {name}") from None
        if exc.code == 404:
            raise Absent(f"the archive's door answered 404 for {name}{product}") from None
        if exc.code not in (301, 302, 303, 307, 308):
            raise RuntimeError(f"the archive's door answered {exc.code} for {name}") from None
        url = exc.headers["Location"]
    url = re.sub(r"(\.amazonaws\.com):443/", r"\1/", url)  # urllib would send the port in Host, which the private bucket refuses
    md5, size = hashlib.md5(), 0
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=300) as reply, open(path, "wb") as out:
            headers = {k.lower(): v for k, v in reply.headers.items()}
            for chunk in iter(lambda: reply.read(8 << 20), b""):
                md5.update(chunk)
                out.write(chunk)
                size += len(chunk)
    except urllib.error.HTTPError as exc:
        if exc.code in REFUSED:
            raise Refused(f"the archive's bucket answered {exc.code} for {name}, {_life(url)}") from None
        raise
    where = urllib.parse.urlsplit(url)
    source_md5 = headers.get("x-amz-meta-content-md5", "").upper()
    return {"source_bucket": where.hostname.split(".")[0], "source_key": urllib.parse.unquote(where.path.lstrip("/")),
            "source_bytes": size, "source_etag": headers.get("etag"), "source_md5": source_md5,
            "source_stamp": headers.get("x-amz-meta-file_creation_timestamp"),
            "md5_ok": bool(source_md5) and md5.hexdigest().upper() == source_md5}


def identify(path: Path) -> tuple[str, str]:
    """What the L2 file says of itself: its ``meta.filename`` and ``meta.file_date`` (ISO, UTC), read
    from the raw tree, since roman_datamodels sets ``meta.filename`` to the local file's name on open."""
    import asdf
    from astropy.time import Time

    with asdf.open(str(path), lazy_load=True, memmap=True) as af:
        meta = af["roman"]["meta"]
        return str(meta["filename"]), str(Time(meta["file_date"]).isot)


def keep_version(task: dict) -> dict:
    """One version, in a worker: download, the tie, and when it ties, a put-once copy.
    Returns its record's fields; a refusal raises :class:`Refused`; any other failure is a reason."""
    import pandas as pd

    work_dir = Path(tempfile.mkdtemp(prefix="vpo-fetch-"))
    result: dict[str, Any] = {"fetched_at": _stamp()}
    try:
        began = time.monotonic()
        source = download(task["name"], work_dir / f"{task['name']}_cal.asdf")
        result["download_s"] = round(time.monotonic() - began, 2)
        md5_ok = source.pop("md5_ok")
        result.update(source)
        if not md5_ok:
            return {**result, "state": "failed", "reason": "the download's MD5 differs from the object's content-md5"}
        filename, own = identify(work_dir / f"{task['name']}_cal.asdf")
        result["source_file_date"] = own
        if filename != f"{task['name']}_cal.asdf":
            return {**result, "state": "failed", "reason": f"the file calls itself {filename}"}
        lag = (pd.Timestamp(task["filedate"]) - pd.Timestamp(own)).total_seconds()
        same = task["kept"].get(result["source_md5"])  # these bytes' own copy, of either kind
        if lag < 0:  # replaced at source: never filled with the later bytes
            result.update(state="missing", reason=f"replaced at source by the file of {own}")
            if not same and not any(0 <= (pd.Timestamp(d) - pd.Timestamp(own)).total_seconds() <= TIE_SECONDS for d in task["others"]):
                result["also"] = {**source, "source_file_date": own, **_keep(task, work_dir, result, confirmed=False)}
            return result
        if same:
            older = {"reason": "the archive serves an older delivery whose bytes are kept"} if lag > TIE_SECONDS else {}
            return {**result, **same, **older, "confirmed": True, "state": "kept"}
        if lag > TIE_SECONDS:
            return {**result, "state": "failed", "reason": f"the archive is behind the catalogue: it serves the file of {own}"}
        return {**result, **_keep(task, work_dir, result, confirmed=True), "state": "kept"}
    except Refused:
        raise
    except _Conflict as exc:
        return {**result, "state": "failed", "reason": str(exc)}
    except Exception as exc:
        return {**result, "state": "failed", "reason": (f"{type(exc).__name__}: {exc}".splitlines() or [""])[0][:300]}
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _keep(task: dict, work_dir: Path, source: dict, confirmed: bool) -> dict:
    """Write the downloaded bytes put-once under the file's own date; an object already there with the
    same source bytes is taken as this copy, one with other bytes is a conflict and is left."""
    kept = Store(task["root"])
    own = source["source_file_date"]
    key = f"l2/{task['name']}/{own.replace('-', '').replace(':', '').replace('.', '')}.asdf"
    there = kept.head(key)
    if there is None:
        body = (work_dir / f"{task['name']}_cal.asdf").read_bytes()
        sha = hashlib.sha256(body).hexdigest()
        metadata = {"sha256": sha, "bytes": str(len(body)), "source-md5": source["source_md5"],
                    "source-stamp": source.get("source_stamp") or "", "source-file-date": own}
        began = time.monotonic()
        if kept.put_new(key, body, metadata):
            return {"key": key, "bytes": len(body), "sha256": sha, "confirmed": confirmed, "kept_at": _stamp(),
                    "upload_s": round(time.monotonic() - began, 2)}
        there = kept.head(key)
    meta = there["metadata"]
    if meta.get("source-md5", "").upper() != source["source_md5"].upper():
        raise _Conflict(f"conflict: {key} holds other bytes (source MD5 {meta.get('source-md5')})")
    return {"key": key, "bytes": there["bytes"], "sha256": meta.get("sha256"), "confirmed": confirmed}
