"""Fetch what the SOC publishes about Roman's programs and exposures, and keep every fetched version.

A prototype of the intake's first part: no image data, only the catalogue. It reads three public
sources with no login and writes what they returned, unparsed, under one root (a directory or an
S3 prefix):

- the SOC's program-information site, per program: the program page, the segment table (HTML,
  which alone carries every segment's status, and XML) and the program's APT file;
- MAST's Roman search, one row for each exposure and detector (``dataset_category`` detector).

Layout under the root::

    site/program/<program>/<sha>.html      a program page
    site/segments/<program>/<sha>.html     its segment table, .xml beside it
    apt/<program>/<sha>.apt                its APT file (plain XML)
    mast/<poll>/<part>/page_<offset>.json.gz   raw search pages of one poll
    poll/<poll>.json                       what the poll fetched: every key, its hash, whether new

``<sha>`` is the first 16 hex digits of the content's SHA-256 (of a site page without the time the
site stamps on it), so a page or APT file is written
once for each distinct content and a poll that finds nothing changed writes only its record and
its search pages. ``<poll>`` is the UTC time the poll began. Nothing is ever overwritten or
deleted.

    soc_catalogue.py poll --root s3://<bucket>/soc/ --programs @ids.txt --mast all
    soc_catalogue.py poll --root /tmp/soc/ --programs 1400 --mast '[{"program": "1400"}]'

``--programs`` is a comma list, ``@file`` (one id a line) or ``known`` (the ids of the newest poll
record under the root); ``--discover A-B`` adds every id in the range whose page exists.
``--mast`` is ``all``, ``none``, ``since:<UTC>`` (exposures that started at or after it) or a
JSON list of search conditions; ``dataset_category`` detector is always added.
"""

from __future__ import annotations

import argparse
import datetime
import gzip
import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SITE = "https://www.stsci.edu/roman-program-info"
SEARCH = "https://mast.stsci.edu/search/roman/api/v0.1/search"
AGENT = {"User-Agent": "rapid-soc-catalogue"}
DETECTORS = [f"WFI{n:02d}" for n in range(1, 19)]
PAGE = 5000
THREADS = 4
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
ABSENT = "isn&#x27;t available via this interface"
#: The time the site made the page, the one thing that differs between two fetches of unchanged
#: content (seen 2026-12-20); left out of the hash, kept in the stored bytes.
REPORT_TIME = re.compile(rb"<h5>[^<]* 20\d\d</h5>|<reportTime>[^<]*</reportTime>")


class Root:
    """The directory or S3 prefix everything is written under."""

    def __init__(self, root: str):
        self.s3 = root.startswith("s3://")
        if self.s3:
            import boto3

            self.bucket, _, prefix = root[5:].partition("/")
            self.prefix = prefix.rstrip("/") + "/" if prefix else ""
            self.client = boto3.client("s3")
        else:
            self.dir = Path(root)

    def put_new(self, key: str, body: bytes) -> bool:
        """Write ``body`` at ``key`` unless something is there; True when written."""
        if self.s3:
            try:
                self.client.put_object(Bucket=self.bucket, Key=self.prefix + key, Body=body, IfNoneMatch="*")
            except self.client.exceptions.ClientError as e:
                if e.response["Error"]["Code"] in ("PreconditionFailed", "412"):
                    return False
                raise
            return True
        path = self.dir / key
        if path.exists():
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        return True

    def newest_poll(self) -> dict | None:
        if self.s3:
            pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self.prefix + "poll/")
            keys = sorted(o["Key"] for p in pages for o in p.get("Contents", []))
            if not keys:
                return None
            return json.loads(self.client.get_object(Bucket=self.bucket, Key=keys[-1])["Body"].read())
        files = sorted((self.dir / "poll").glob("*.json")) if (self.dir / "poll").is_dir() else []
        return json.loads(files[-1].read_bytes()) if files else None


def fetch(url: str, data: bytes | None = None, timeout: int = 280) -> tuple[int, bytes]:
    """GET or POST ``url``; (status, body). A 404 is returned, anything else is retried six times."""
    headers = dict(AGENT, **({"Content-Type": "application/json"} if data else {}))
    for attempt in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return 404, b""
            error = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            error = repr(e)
        time.sleep(5 * (attempt + 1))
    raise SystemExit(f"gave up on {url}: {error}")


def keep(root: Root, kind: str, program: int, suffix: str, body: bytes) -> dict:
    sha = hashlib.sha256(REPORT_TIME.sub(b"", body)).hexdigest()[:16]
    key = f"{kind}/{program}/{sha}.{suffix}"
    return {"kind": kind, "program": program, "key": key, "bytes": len(body), "new": root.put_new(key, body)}


def site_program(root: Root, program: int) -> list[dict]:
    """One program's page, segment table and APT file; an empty list when the site has no such program."""
    status, page = fetch(f"{SITE}/program/?program={program}")
    if status != 200 or ABSENT.encode() in page:
        return []
    kept = [keep(root, "site/program", program, "html", page)]
    for suffix, query in (("html", ""), ("xml", "&download=")):
        status, body = fetch(f"{SITE}/segments/?program={program}{query}")
        if status == 200:
            kept.append(keep(root, "site/segments", program, suffix, body))
    status, body = fetch(f"{SITE}/download/roman/apt/{program}/")
    if status == 200 and body:
        kept.append(keep(root, "apt", program, "apt", body))
    return kept


def mast_part(root: Root, poll: str, part: str, conditions: list[dict]) -> dict:
    """Page through one search and write each raw page; the count and the newest ``filedate`` seen."""
    offset, total, newest = 0, None, ""
    while total is None or offset < total:
        body = {"conditions": conditions, "limit": PAGE, "offset": offset, "select_cols": COLUMNS, "sort_by": ["fileSetName"]}
        _, raw = fetch(SEARCH, json.dumps(body).encode())
        reply = json.loads(raw)
        rows = reply.get("results") or []
        total = reply.get("totalResults") or 0
        if not rows:
            break
        root.put_new(f"mast/{poll}/{part}/page_{offset:08d}.json.gz", gzip.compress(raw))
        newest = max([newest] + [r.get("filedate") or "" for r in rows])
        offset += len(rows)
    return {"part": part, "conditions": conditions, "rows": offset, "total": total, "newest_filedate": newest}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("command", choices=["poll"])
    p.add_argument("--root", required=True)
    p.add_argument("--programs", default="known")
    p.add_argument("--discover", help="A-B: also every program id in the range whose page exists")
    p.add_argument("--mast", default="none")
    a = p.parse_args()

    root = Root(a.root)
    began = datetime.datetime.now(datetime.timezone.utc)
    poll = began.strftime("%Y%m%dT%H%M%SZ")
    last = root.newest_poll()

    if a.programs == "known":
        programs = set(last["programs"]) if last else set()
    elif a.programs.startswith("@"):
        programs = {int(x) for x in Path(a.programs[1:]).read_text().split()}
    else:
        programs = {int(x) for x in a.programs.split(",") if x}
    if a.discover:
        low, high = (int(x) for x in a.discover.split("-"))
        programs |= set(range(low, high + 1))

    with ThreadPoolExecutor(THREADS) as pool:
        kept = [k for ks in pool.map(lambda n: site_program(root, n), sorted(programs)) for k in ks]

    if a.mast == "none":
        parts = []
    else:
        if a.mast == "all":
            extra = []
        elif a.mast.startswith("since:"):
            extra = [{"exposure_start_time": ">=" + a.mast[6:]}]
        else:
            extra = json.loads(a.mast)
        base = [{"dataset_category": "detector"}] + extra
        with ThreadPoolExecutor(THREADS) as pool:
            parts = list(pool.map(lambda d: mast_part(root, poll, d.lower(), base + [{"detector": d}]), DETECTORS))

    record = {
        "poll": poll,
        "began": began.isoformat(timespec="seconds"),
        "ended": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "programs": sorted({k["program"] for k in kept}),
        "site": kept,
        "mast": parts,
    }
    root.put_new(f"poll/{poll}.json", json.dumps(record, indent=1).encode())

    new = [k for k in kept if k["new"]]
    print(f"poll {poll}: {len(record['programs'])} programs on the site of {len(programs)} asked; "
          f"{len(kept)} pages and files, {len(new)} new; "
          f"{sum(x['rows'] for x in parts)} search rows in {len(parts)} parts")
    by_kind: dict[str, int] = {}
    for k in new:
        by_kind[k["kind"]] = by_kind.get(k["kind"], 0) + 1
    for kind, n in sorted(by_kind.items()):
        print(f"  new {kind}: {n}")
    for x in parts:
        if x["rows"] != x["total"]:
            print(f"  search part {x['part']}: read {x['rows']} of {x['total']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
