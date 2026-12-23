"""The fetch duty (``rapidpipe.vpo.fetch``) on a faked archive, converter and store."""

from __future__ import annotations

import datetime
import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import pytest

from rapidpipe import vpo
from rapidpipe.cli import main as cli
from rapidpipe.exitcodes import ExitCode
from rapidpipe.vpo import fetch
from rapidpipe.vpo.store import Store

NOW = datetime.datetime(2026, 12, 20, 12, 0, 0)
SCIENCE = {"science": {"on": True, "program": [1043], "optical_element": ["F158"], "exposure_start_after": "2026-11-28T18:55:00"}}


def _row(name, filedate, start="2026-12-14T10:00:00", program=1043, element="F158", passno=6, level="1, 2, 4", first_seen=None):
    return {"fileSetName": name, "filedate": pd.Timestamp(filedate), "productLevel": level, "program": program,
            "pass": passno, "optical_element": element, "exposure_start_time": pd.Timestamp(start),
            "first_seen": pd.Timestamp(first_seen) if first_seen else pd.NaT, "l2": "2" in level}


def _catalogue(store, rows):
    buffer = io.BytesIO()
    pd.DataFrame(rows).to_parquet(buffer, index=False)
    store.put("tables/exposures.parquet", buffer.getvalue())


class Archive:
    """What the archive serves under each file set: the file's own date, or a failure or a refusal."""

    def __init__(self):
        self.serves: dict[str, str] = {}
        self.failing: set[str] = set()
        self.refusing = False
        self.downloads: list[str] = []

    def download(self, name, path):
        if self.refusing:
            raise fetch.Refused(f"the archive's door answered 429 for {name}")
        if name in self.failing:
            raise RuntimeError("HTTP Error 404: Not Found")
        self.downloads.append(name)
        body = f"{name}|{self.serves[name]}".encode()
        Path(path).write_bytes(body)
        md5 = hashlib.md5(body).hexdigest().upper()
        return {"source_bucket": "archive", "source_key": f"l2/{name}_cal.asdf", "source_bytes": len(body),
                "source_etag": md5, "source_md5": md5, "source_stamp": self.serves[name], "md5_ok": True}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A duty store under ``soc/`` with its kept copies beside it, and a faked archive and converter."""
    archive = Archive()
    monkeypatch.setattr(fetch, "download", archive.download)
    monkeypatch.setattr(fetch, "identify", lambda p: tuple(
        (lambda n, d: (f"{n}_cal.asdf", d))(*Path(p).read_text().split("|"))))
    monkeypatch.setattr(fetch, "convert", lambda src, out: Path(out).write_bytes(b"FITS " + Path(src).read_bytes()))
    monkeypatch.setattr(fetch, "_pool", lambda workers: ThreadPoolExecutor(workers))
    monkeypatch.setattr(fetch, "_utcnow", lambda: NOW)
    monkeypatch.setattr(fetch, "load_selections", lambda: SCIENCE)
    store = Store(str(tmp_path / "soc"))
    return store, Store(str(tmp_path)), archive


def _pass(world):
    store, kept, _ = world
    return fetch.run(store, kept, SCIENCE, dry=False)


def _objects(kept):
    return {k: kept.get(k) for k in kept.keys("l2/")}


def test_a_second_pass_with_nothing_changed_does_nothing(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091", "b": "2026-12-15T05:52:10.000"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558"), _row("b", "2026-12-15T05:52:11.000")])
    assert _pass(world)["kept"] == 2
    record, objects, downloads = store.get("tables/fetch.parquet"), _objects(kept), len(archive.downloads)
    did = _pass(world)
    assert (did["taken"], did["kept"], did["backlog"]) == (0, 0, 0)
    assert store.get("tables/fetch.parquet") == record and _objects(kept) == objects and len(archive.downloads) == downloads


def test_a_new_version_of_a_kept_file_set_is_kept_beside_the_first_and_overwrites_nothing(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558")])
    _pass(world)
    first = _objects(kept)
    archive.serves = {"a": "2026-12-21T02:00:00.000"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558"), _row("a", "2026-12-21T02:00:01.000", first_seen="2026-12-21T03:00:00")])
    assert _pass(world)["kept"] == 1
    now = _objects(kept)
    assert len(now) == 2 and all(now[k] == v for k, v in first.items())


def test_a_version_replaced_at_source_is_recorded_missing_and_never_filled_with_the_later_bytes(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-21T02:00:00.000"}  # the archive serves only the newer delivery
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558"), _row("a", "2026-12-21T02:00:01.000")])
    did = _pass(world)
    assert (did["kept"], did["missing"], did["backlog"]) == (1, 1, 0)
    record = pd.read_parquet(io.BytesIO(store.get("tables/fetch.parquet")))
    old = record[record["filedate"] == pd.Timestamp("2026-12-15T05:51:57.558")].iloc[0]
    assert old["state"] == "missing" and pd.isna(old["key"])
    assert list(kept.keys("l2/")) == ["l2/a/20261221T020000000.fits.gz"]


def test_a_paused_duty_does_no_work(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558")])
    vpo.pause(store, "fetch", "ben", "testing")
    assert vpo.run_pass(store, vpo.DUTIES["fetch"])["state"] == "paused"
    assert archive.downloads == [] and kept.keys("l2/") == [] and store.get("tables/fetch.parquet") is None


def test_a_selection_takes_what_it_says_and_nothing_else():
    rows = pd.DataFrame([
        _row("xmm", "2026-12-23T20:00:00", start="2026-12-23T19:00:00", program=1400, passno=61, element="F146"),
        _row("other-field", "2026-12-23T20:00:00", start="2026-12-23T19:00:00", program=1400, passno=142, element="F146"),
        _row("other-element", "2026-12-23T20:00:00", start="2026-12-23T19:00:00", program=1400, passno=61, element="F158"),
        _row("other-program", "2026-12-23T20:00:00", start="2026-12-23T19:00:00", program=1401, passno=61, element="F146"),
        _row("before-the-pause-ended", "2026-12-01T00:00:00", start="2026-11-28T18:54:59"),
        _row("after-the-pause-ended", "2026-12-01T00:00:00", start="2026-11-28T18:55:01"),
        _row("no-l2", "2026-12-01T00:00:00", start="2026-12-01T00:00:00", level="1"),
    ])
    live = {"on": True, "program": [1400], "pass": [61, 62], "optical_element": ["F087", "F146"],
            "exposure_start_after": "2026-12-23T16:47:00", "exposure_start_before": "2026-12-25T06:22:00"}
    taken = fetch.select(rows, {**SCIENCE, "live": live, "off": {"on": False}})
    assert sorted(taken["fileSetName"]) == ["after-the-pause-ended", "xmm"]
    both = fetch.select(rows, {**SCIENCE, "f158": {"on": True, "optical_element": ["F158"], "program": [1043]}})
    assert dict(zip(both["fileSetName"], both["selections"])) == {"before-the-pause-ended": "f158", "after-the-pause-ended": "science,f158"}
    everything = fetch.select(rows, {"all": {"on": True}})
    assert len(everything) == len(rows) - 1 and "no-l2" not in set(everything["fileSetName"])


def test_a_failed_version_holds_no_other_and_a_later_pass_takes_it_once_its_source_answers(world):
    store, kept, archive = world
    archive.serves = {n: f"2026-12-15T05:5{i}:00.000" for i, n in enumerate("abc")}
    _catalogue(store, [_row(n, f"2026-12-15T05:5{i}:01.000") for i, n in enumerate("abc")])
    archive.failing = {"b"}
    did = _pass(world)
    assert (did["kept"], did["failed"], did["backlog"]) == (2, 1, 1)
    archive.failing = set()
    did = _pass(world)
    assert (did["kept"], did["failed"], did["backlog"]) == (1, 0, 0)
    assert len(kept.keys("l2/")) == 3


def test_a_refusal_stops_the_pass_and_leaves_the_versions_outstanding(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558")])
    archive.refusing = True
    with pytest.raises(fetch.Refused):
        _pass(world)
    archive.refusing = False
    assert _pass(world)["kept"] == 1


def test_a_kept_object_with_no_record_is_recorded_and_not_rewritten_and_a_bad_one_is_a_conflict(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091", "b": "2026-12-15T05:52:10.000"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558"), _row("b", "2026-12-15T05:52:11.000")])
    body = b"a copy kept by a pass that ended before its record"
    meta = {"sha256": hashlib.sha256(body).hexdigest(), "bytes": str(len(body)), "source-md5": "X",
            "source-file-date": "2026-12-15T05:51:56.091"}
    kept.put_new("l2/a/20261215T055156091.fits.gz", body, meta)
    kept.put_new("l2/b/20261215T055210000.fits.gz", b"damaged", {**meta, "source-file-date": "2026-12-15T05:52:10.000"})
    did = _pass(world)
    assert did["conflicts"] == 1 and did["conflict_keys"] == ["l2/b/20261215T055210000.fits.gz"]
    assert "a" not in archive.downloads and kept.get("l2/a/20261215T055156091.fits.gz") == body
    assert kept.get("l2/b/20261215T055210000.fits.gz") == b"damaged"
    assert did["backlog"] == 1  # b stays outstanding: its key holds other bytes, left as they are


def test_the_backlog_counts_selected_versions_not_kept_and_its_age_moves_to_the_younger(world, tmp_path, capsys):
    store, kept, archive = world
    archive.serves = {"old": "2026-12-19T00:00:00.000", "young": "2026-12-20T06:00:00.000"}
    _catalogue(store, [_row("old", "2026-12-19T00:00:01.000", first_seen="2026-12-19T12:00:00"),
                       _row("young", "2026-12-20T06:00:01.000", first_seen="2026-12-20T09:00:00")])
    archive.failing = {"old", "young"}
    did = vpo.run_pass(store, vpo.DUTIES["fetch"])["did"]
    assert (did["backlog"], did["oldest_hours"]) == (2, 24.0)
    archive.failing = {"young"}
    did = vpo.run_pass(store, vpo.DUTIES["fetch"])["did"]
    assert (did["backlog"], did["oldest_hours"]) == (1, 3.0)
    assert cli.main(["vpo", "status", "--root", store.root]) == ExitCode.SUCCESS
    status = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("fetch"))
    assert "1 (3.0h)" in status  # the backlog column: the count and the oldest's age


def test_a_baseline_row_ages_from_the_catalogues_first_poll(world):
    store, kept, archive = world
    archive.failing = {"a"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558")])
    store.put_new("poll/20261220T040000Z.json", json.dumps({}).encode())
    assert _pass(world)["oldest_hours"] == 8.0


def test_a_file_is_known_by_the_name_and_date_it_records_not_its_local_name(tmp_path):
    import asdf
    from astropy.time import Time

    path = tmp_path / "local-name.asdf"
    asdf.AsdfFile({"roman": {"meta": {"filename": "r0001_cal.asdf", "file_date": Time("2026-12-15T05:51:56.091")}}}).write_to(path)
    assert fetch.identify(path) == ("r0001_cal.asdf", "2026-12-15T05:51:56.091")


def test_the_shipped_science_selection_ends_with_its_last_visit_and_still_takes_a_later_delivery_inside_it():
    science = {"science": fetch.load_selections()["science"]}
    E = pd.DataFrame([_row("last-visit", "2026-12-23T01:00:00", start="2026-12-22T23:01:00"),
                      _row("at-the-end", "2026-12-23T02:00:00", start="2026-12-23T00:00:00"),
                      _row("after", "2026-12-30T02:00:00", start="2026-12-29T22:59:00"),
                      _row("inside", "2026-12-15T00:00:00"), _row("inside", "2027-01-20T00:00:00")])
    taken = fetch.select(E, science)
    assert sorted(zip(taken.fileSetName, taken.filedate.dt.strftime("%Y-%m-%d"))) == [
        ("inside", "2026-12-15"), ("inside", "2027-01-20"), ("last-visit", "2026-12-23")]
