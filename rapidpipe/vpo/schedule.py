"""The schedule duty: what the SOC's program-information site says is planned and done, kept as served.

For each program it reads, with no login, the program page, the segment table (HTML, which alone
carries every segment's status, and XML) and the program's APT file, and stores them unparsed. The
stored pages and files are the record; nothing is made from them here. This module is the pipeline's
only caller of ``www.stsci.edu/roman-program-info``, and importing it contacts nothing. Layout under
the store::

    site/program/<program>/<sha>.html      a program page
    site/segments/<program>/<sha>.html     its segment table, .xml beside it
    apt/<program>/<sha>.apt                its APT file (plain XML)
    schedule/<pass>.json                   what one pass read: every key, its hash, whether new

``<sha>`` is the first 16 hex digits of the content's SHA-256 (of a site page without the time the
site stamps on it), so a page or APT file is written once for each distinct content. ``<pass>`` is
the UTC time the pass began. Nothing here is overwritten.

A page the site does not serve does not stop the pass. Each page is asked for once a pass, the next
pass being the retry, and no page is asked for once :data:`SITE_LIMIT` seconds have gone. The pass's
record lists the pages that ``failed`` and those ``unasked``, apart, and in the place of each stands
the last pass's entry for it, if there was one, with ``carried``: the pass that last fetched it.

A pass asks for the programs the last one listed, and any that MAST's rows name in the newest poll of
the ``catalogue`` duty and it did not. It lists every program it was to ask for but those the site
said it does not have, the ones it did not finish asking for first, so the next pass begins with
them. The first pass against a store with neither looks for every program id in :data:`FIRST_RANGE`.
Until 2026-12-29 the ``catalogue`` duty read the site, and its polls held what ``schedule/`` holds
now: the first pass here goes on from the newest of those. That duty also made
``tables/programs.parquet`` and ``tables/segments.parquet`` from the pages, which nothing read.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from rapidpipe.vpo import catalogue, failing
from rapidpipe.vpo.store import Store

SITE = "https://www.stsci.edu/roman-program-info"
THREADS = 4
#: Seconds a pass may go on asking the site for pages: six times what a pass takes with the site
#: well (100 s, 2026-12-22), a sixth of the duty's hour.
SITE_LIMIT = 600
#: Seconds one site page may take to answer. A program's four pages fit in the limit at this, so the
#: programs a pass begins with are always finished and none is left out for good.
SITE_TIMEOUT = 120
FIRST_RANGE = range(1000, 2101)
ABSENT = b"isn&#x27;t available via this interface"
#: The time the site made the page, the one thing that differs between two fetches of unchanged
#: content (seen 2026-12-20); left out of the hash, kept in the stored bytes.
REPORT_TIME = re.compile(rb"<h5>[^<]* 20\d\d</h5>|<reportTime>[^<]*</reportTime>")


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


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
            status, body = catalogue.fetch(f"{SITE}/{path}", timeout=SITE_TIMEOUT, tries=1)
        except catalogue.Unserved as e:
            got["failed"].append({**page, "error": str(e).rpartition(": ")[2]})
            continue
        if status == 200 and body and ABSENT not in body:
            got["kept"].append(_keep(store, kind, program, suffix, body))
        elif kind == "site/program":
            return None
    return got


def _carried(last: dict | None, pages: list[dict]) -> list[dict]:
    """The last pass's entries for ``pages``, which this one did not get, marked with the pass that did."""
    had = {(k["kind"], k["program"], k["key"].rpartition(".")[2]): k for k in (last or {"site": []})["site"]}
    entries = [had.get((p["kind"], p["program"], p["suffix"])) for p in pages]
    return [{**k, "new": False, "carried": k.get("carried") or last["poll"]} for k in entries if k]


def newest(store: Store) -> dict | None:
    """The last pass's record, or before the first, the newest poll of the catalogue's that read the site."""
    keys = store.keys("schedule/")
    if keys:
        return json.loads(store.get(keys[-1]))
    polls = (json.loads(store.get(key)) for key in reversed(store.keys("poll/")))
    return next((p for p in polls if p.get("site")), None)


def plan(store: Store, last: dict | None) -> list[int]:
    """The programs the next pass asks for."""
    known = last["programs"] if last else list(FIRST_RANGE)
    named = {p for part in (catalogue.newest_poll(store) or {}).get("mast", []) for p in part.get("programs", [])}
    return known + sorted(named - set(known))


def _failed_pages(pages: list[dict]) -> list[str]:
    """A reason for each failed page: its error, its kind and every program whose page of that kind
    failed so. The pass's record names each page."""
    alike: dict[tuple, set[int]] = {}
    for p in pages:
        alike.setdefault((p["error"], p["kind"]), set()).add(p["program"])
    return [f"{p['error']}: {p['kind'].rpartition('/')[2]} of programs {', '.join(map(str, sorted(alike[p['error'], p['kind']])))}"
            for p in pages]


def work(store: Store, dry: bool) -> dict:
    """One pass of the duty (the VPO's ``work``). ``dry`` says what would be asked and fetches nothing."""
    now, last = _now(), newest(store)
    programs = plan(store, last)
    if dry:
        return {"would_ask_programs": len(programs), "first": last is None}
    name, until = now.strftime("%Y%m%dT%H%M%SZ"), time.monotonic() + SITE_LIMIT
    with ThreadPoolExecutor(THREADS) as pool:
        got = [g for g in pool.map(lambda n: site_program(store, n, until), programs) if g]
    failed, unasked = ([page for g in got for page in g[why]] for why in ("failed", "unasked"))
    got.sort(key=lambda g: not g["unasked"])  # stable: those not finished keep their order, before the rest
    site = [k for g in got for k in g["kept"]] + _carried(last, failed + unasked)
    record = {"poll": name, "began": now.isoformat(timespec="seconds"), "ended": _now().isoformat(timespec="seconds"),
              "programs": [g["program"] for g in got], "failed": failed, "unasked": unasked, "site": site}
    store.put_new(f"schedule/{name}.json", json.dumps(record, indent=1).encode())
    held = [k["kind"] for k in site if k["key"].endswith(".html")]
    return {"programs": held.count("site/program"), "segment_tables": held.count("site/segments"),
            "pages_new": sum(1 for k in site if k["new"]), "pages_failed": len(failed), "pages_unasked": len(unasked),
            "failing": failing.summary(_failed_pages(failed))}
