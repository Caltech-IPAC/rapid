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
    tables/<poll>/programs.parquet         one row a program
    tables/<poll>/segments.parquet         one row a segment of the site's tables
    tables/<poll>/exposures.parquet        one row for each version seen of an exposure and detector

``<sha>`` is the first 16 hex digits of the content's SHA-256 (of a site page without the time the
site stamps on it), so a page or APT file is written
once for each distinct content and a poll that finds nothing changed writes only its record and
its search pages. ``<poll>`` is the UTC time the poll began. Nothing is ever overwritten or
deleted.

    soc_catalogue.py poll --root s3://<bucket>/soc/ --programs @ids.txt --mast all
    soc_catalogue.py poll --root /tmp/soc/ --programs 1400 --mast '[{"program": "1400"}]'

``tables`` builds the three tables of a poll (the newest by default) from what the poll stored. The
exposures table starts from the previous poll's table and adds every search row not already in it
by file set, ``filedate`` and levels, stamped ``first_seen`` with the poll that found it (empty in
the first table, which is a baseline); ``current`` marks the newest version of each file set, and
``l2_hours`` is the L2 file's date less the end of the exposure. ``--passes`` names a pass table
of the vocabulary (rapid-planning ``vocabulary/passes-<name>.csv``), whose words are joined on.

    soc_catalogue.py tables --root s3://<bucket>/soc/ [--poll <poll>] [--passes passes.csv]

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
import html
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

    def get(self, key: str) -> bytes:
        if self.s3:
            return self.client.get_object(Bucket=self.bucket, Key=self.prefix + key)["Body"].read()
        return (self.dir / key).read_bytes()

    def keys(self, prefix: str) -> list[str]:
        if self.s3:
            pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self.prefix + prefix)
            return sorted(o["Key"][len(self.prefix):] for p in pages for o in p.get("Contents", []))
        return sorted(k for k in (str(f.relative_to(self.dir)) for f in self.dir.rglob("*") if f.is_file()) if k.startswith(prefix))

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


def text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def utc(stamp: str, form: str) -> str | None:
    try:
        return datetime.datetime.strptime(stamp.strip(), form).isoformat()
    except ValueError:
        return None


def site_tables(root: Root, record: dict):
    """The programs and segments of one poll, parsed from the stored pages."""
    import pandas as pd

    programs, segments = [], []
    for entry in record["site"]:
        if not entry["key"].endswith(".html"):
            continue
        page = root.get(entry["key"]).decode(errors="replace")
        program = entry["program"]
        if entry["kind"] == "site/program":
            head = re.search(r"<h1>(.*?)</h1>", page, re.S)
            title = re.search(r"<b>\s*Title\s*:?\s*</b>:?(.*?)(?:<br>|</p>|<b>)", page, re.S)
            status = re.search(r"Program Status:</b>(.*?)</p>", page, re.S)
            kind = text(head.group(1)).split()[0] if head else None
            programs.append({"program": program, "soc_type": kind, "title": text(title.group(1)) if title else None,
                             "status": text(status.group(1)) if status else None, "apt": "/download/roman/apt/" in page})
            continue
        for table, body in re.findall(r'<table[^>]*id="(visits\d)"[^>]*>(.*?)</table>', page, re.S):
            for row in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S):
                cells = [text(c.replace("<br>", " | ")).strip(" |") for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
                if len(cells) < 8:
                    continue
                seg = {"program": program, "segment_id": cells[0], "plan": cells[1], "pass": cells[2], "segment": cells[3], "status": cells[4],
                       "targets": cells[5], "templates": cells[6], "hours": cells[7], "table": table,
                       "start": None, "end": None, "window_start": None, "window_end": None}
                if table == "visits1":
                    seg["start"] = utc(cells[8], "%b %d, %Y %H:%M:%S") if len(cells) > 8 else None
                    seg["end"] = utc(cells[9], "%b %d, %Y %H:%M:%S") if len(cells) > 9 else None
                elif table == "visits2" and len(cells) > 8:
                    days = re.findall(r"[A-Z][a-z]{2} \d+, \d{4}", cells[8])
                    if days:
                        seg["window_start"], seg["window_end"] = utc(days[0], "%b %d, %Y"), utc(days[-1], "%b %d, %Y")
                segments.append(seg)
    P, S = pd.DataFrame(programs).sort_values("program"), pd.DataFrame(segments)
    for column in ("plan", "pass", "segment", "hours"):
        S[column] = pd.to_numeric(S[column], errors="coerce")
    for column in ("start", "end", "window_start", "window_end"):
        S[column] = pd.to_datetime(S[column])
    return P, S


def tables(root: Root, poll: str | None, passes: str | None) -> int:
    import io

    import pandas as pd

    polls = [k[5:-5] for k in root.keys("poll/")]
    poll = poll or polls[-1]
    record = json.loads(root.get(f"poll/{poll}.json"))
    P, S = site_tables(root, record)

    rows = [r for key in root.keys(f"mast/{poll}/") for r in json.loads(gzip.decompress(root.get(key)))["results"]]
    new = pd.DataFrame(rows).drop(columns=["search_key", "includedLevels"], errors="ignore")
    for column in ("filedate", "exposure_start_time", "exposure_end_time", "visit_start_time"):
        new[column] = pd.to_datetime(new[column].str.slice(0, 26), format="ISO8601")
    version = ["fileSetName", "filedate", "productLevel"]
    built = [p for p in polls if p < poll and root.keys(f"tables/{p}/exposures.parquet")]
    if built:
        old = pd.read_parquet(io.BytesIO(root.get(f"tables/{built[-1]}/exposures.parquet")))
        old = old.drop(columns=[c for c in old.columns if c not in new.columns and c != "first_seen"])
        seen = set(map(tuple, old[version].astype(str).itertuples(index=False)))
        new = new[[tuple(v) not in seen for v in new[version].astype(str).itertuples(index=False)]].copy()
        new["first_seen"] = pd.Timestamp(datetime.datetime.strptime(poll, "%Y%m%dT%H%M%SZ"))
        E = pd.concat([old, new], ignore_index=True)
    else:
        E = new.assign(first_seen=pd.NaT)
    E = E.sort_values(["fileSetName", "filedate"]).reset_index(drop=True)
    E["current"] = ~E.duplicated("fileSetName", keep="last")
    E["l2"] = E["productLevel"].fillna("").str.contains("2")
    E["l2_hours"] = ((E["filedate"] - E["exposure_end_time"]).dt.total_seconds() / 3600).where(E["l2"])
    E["segment_id"] = E["program"].astype(str) + "." + E["execution_plan"].astype(str) + "." + E["pass"].astype(str) + "." + E["segment"].astype(str)
    if passes:
        words = pd.read_csv(passes, dtype=str).rename(columns={"apt_label": "pass_label"})
        words[["program", "pass"]] = words[["program", "pass"]].astype(int)
        E = E.merge(words[["program", "pass", "survey", "component", "tier", "field", "epoch", "pass_label"]], on=["program", "pass"], how="left")

    for name, frame in (("programs", P), ("segments", S), ("exposures", E)):
        buffer = io.BytesIO()
        frame.to_parquet(buffer, index=False)
        root.put_new(f"tables/{poll}/{name}.parquet", buffer.getvalue())
    added = len(new) if built else 0
    print(f"tables {poll}: {len(P)} programs, {len(S)} segments, {len(E)} exposure rows ({E.current.sum()} file sets, {int(E.l2.sum())} with L2)"
          + (f", {added} new since {built[-1]}" if built else ", a baseline"))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("command", choices=["poll", "tables"])
    p.add_argument("--poll", help="tables: the poll to build, the newest by default")
    p.add_argument("--passes", help="tables: a vocabulary pass table to join on")
    p.add_argument("--root", required=True)
    p.add_argument("--programs", default="known")
    p.add_argument("--discover", help="A-B: also every program id in the range whose page exists")
    p.add_argument("--mast", default="none")
    a = p.parse_args()

    root = Root(a.root)
    if a.command == "tables":
        return tables(root, a.poll, a.passes)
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
