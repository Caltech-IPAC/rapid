"""The fetch duty (``rapidpipe.vpo.fetch``) on a faked archive, a directory store and in-memory records."""

from __future__ import annotations

import copy
import dataclasses
import datetime
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import pytest

from rapidpipe import vpo
from rapidpipe.cli import main as cli
from rapidpipe.exitcodes import ExitCode
from rapidpipe.vpo import arrivals, fetch
from rapidpipe.vpo.store import Store
from tests.support.vpo import Fetched, Versions, lists

NOW = datetime.datetime(2026, 12, 20, 12, 0, 0)
SCIENCE = {"science": {"on": True, "program": [1043], "optical_element": ["F158"], "exposure_start_after": "2026-11-28T18:55:00"}}


def _row(name, filedate, start="2026-12-14T10:00:00", program=1043, element="F158", passno=6, level="1, 2, 4", first_seen=None):
    return {"fileSetName": name, "filedate": pd.Timestamp(filedate), "productLevel": level, "program": program,
            "pass": passno, "optical_element": element, "exposure_start_time": pd.Timestamp(start),
            "first_seen": pd.Timestamp(first_seen) if first_seen else pd.NaT, "l2": "2" in level}


_catalogue = lists


class Archive:
    """What the archive serves under each file set: the file's own date, or a failure or a refusal."""

    def __init__(self):
        self.serves: dict[str, str] = {}
        self.failing: set[str] = set()
        self.damaged: set[str] = set()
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
                "source_etag": md5, "source_md5": md5, "source_stamp": self.serves[name], "md5_ok": name not in self.damaged}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A duty store under ``soc/`` with its kept copies beside it, and a faked archive."""
    archive = Archive()
    monkeypatch.setattr(fetch, "download", archive.download)
    monkeypatch.setattr(fetch, "identify", lambda p: tuple(
        (lambda n, d: (f"{n}_cal.asdf", d))(*Path(p).read_text().split("|"))))
    monkeypatch.setattr(fetch, "_pool", lambda workers: ThreadPoolExecutor(workers))
    archive.now = NOW
    monkeypatch.setattr(fetch, "_utcnow", lambda: archive.now)
    monkeypatch.setattr(fetch, "load_selections", lambda: SCIENCE)
    store = Store(str(tmp_path / "soc"))
    store.saved = Fetched()
    world = store, Store(str(tmp_path)), archive
    monkeypatch.setitem(vpo.DUTIES, "fetch", dataclasses.replace(vpo.DUTIES["fetch"], work=lambda store, dry: _pass(world, dry)))
    return world


def _pass(world, dry=False):
    store, kept, _ = world
    return fetch.run(store, kept, SCIENCE, dry=dry, E=Versions(store).read(), saved=store.saved)


def after_an_hour(world):
    """The clock an hour on, when a version that failed is tried again."""
    world[2].now += datetime.timedelta(hours=1)


def _objects(kept):
    return {k: kept.get(k) for k in kept.keys("l2/")}


def test_a_second_pass_with_nothing_changed_does_nothing(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091", "b": "2026-12-15T05:52:10.000"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558"), _row("b", "2026-12-15T05:52:11.000")])
    assert _pass(world)["kept"] == 2
    record, writes, objects, downloads = copy.deepcopy(store.saved.rows), store.saved.writes, _objects(kept), len(archive.downloads)
    did = _pass(world)
    assert (did["taken"], did["kept"], did["backlog"]) == (0, 0, 0)
    assert store.saved.rows == record and store.saved.writes == writes       # nothing written
    assert _objects(kept) == objects and len(archive.downloads) == downloads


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
    record = store.saved.frame()
    old = record[record["filedate"] == pd.Timestamp("2026-12-15T05:51:57.558")].iloc[0]
    assert old["state"] == "missing" and pd.isna(old["key"])
    assert list(kept.keys("l2/")) == ["l2/a/20261221T020000000.asdf"]


def test_a_paused_duty_does_no_work(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558")])
    vpo.pause(store, "fetch", "ben", "testing")
    assert vpo.run_pass(store, vpo.DUTIES["fetch"])["state"] == "paused"
    assert archive.downloads == [] and kept.keys("l2/") == [] and store.saved.rows == {}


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
    assert (did["kept"], did["failing"]["count"], did["backlog"]) == (2, 1, 1)
    archive.failing = set()
    after_an_hour(world)
    did = _pass(world)
    assert (did["kept"], did["failing"], did["backlog"]) == (1, {}, 0)
    assert len(kept.keys("l2/")) == 3


def test_a_failed_version_is_not_tried_again_within_the_hour_and_a_new_one_is_kept_meanwhile(world):
    store, kept, archive = world
    rows = [_row("bad", "2026-12-15T05:50:01.000"), _row("new", "2026-12-15T05:51:01.000")]
    _catalogue(store, rows[:1])
    archive.failing, archive.serves = {"bad"}, {"new": "2026-12-15T05:51:00.000"}
    _pass(world)
    tried = _record(store).iloc[0]["attempts"]
    _catalogue(store, rows)
    archive.now += datetime.timedelta(minutes=59)
    assert _pass(world, dry=True)["would_take"] == 1
    did = _pass(world)
    assert (did["taken"], did["kept"], did["backlog"], did["failing"]["count"]) == (1, 1, 1, 1)
    archive.now += datetime.timedelta(minutes=1)
    assert _pass(world)["taken"] == 1
    assert _record(store).set_index("fileSetName").loc["bad", "attempts"] == tried + 1


def test_a_refusal_stops_the_pass_and_leaves_the_versions_outstanding(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558")])
    archive.refusing = True
    with pytest.raises(fetch.Refused):
        _pass(world)
    archive.refusing = False
    after_an_hour(world)
    assert _pass(world)["kept"] == 1


def _record(store):
    return store.saved.frame()


def _keep_as_fits(kept, name, own, source_md5="X"):
    """An older kept copy: RAPID's gzipped FITS, not the ASDF, under the same layout."""
    body = f"FITS {name}|{own}".encode()
    key = f"l2/{name}/{own.replace('-', '').replace(':', '').replace('.', '')}.fits.gz"
    kept.put_new(key, body, {"sha256": hashlib.sha256(body).hexdigest(), "bytes": str(len(body)),
                             "source-md5": source_md5, "source-file-date": own, "converter": "c"})
    return key


def test_the_kept_bytes_are_the_archives_and_the_record_carries_their_md5_and_size(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558")])
    _pass(world)
    row = _record(store).iloc[0]
    body = kept.get(row["key"])
    assert row["key"] == "l2/a/20261215T055156091.asdf"
    assert hashlib.md5(body).hexdigest().upper() == row["source_md5"]
    assert len(body) == row["bytes"] == row["source_bytes"]


def test_a_file_dated_half_a_minute_before_its_row_is_that_rows_delivery(world):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-28T07:55:03.597"}
    _catalogue(store, [_row("a", "2026-12-28T07:55:33.958")])
    assert _pass(world)["kept"] == 1
    assert _record(store).iloc[0]["key"] == "l2/a/20261228T075503597.asdf"


@pytest.mark.parametrize("check, says", [("md5", "MD5"), ("name", "calls itself other_cal.asdf"), ("date", "behind the catalogue")])
def test_a_download_that_fails_a_check_is_not_kept_and_its_version_records_the_check(world, monkeypatch, check, says):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558" if check != "date" else "2026-12-15T06:51:57.558")])
    honest = fetch.identify
    if check == "md5":
        archive.damaged = {"a"}
    if check == "name":
        monkeypatch.setattr(fetch, "identify", lambda p: ("other_cal.asdf", honest(p)[1]))
    assert _pass(world)["backlog"] == 1
    row = _record(store).iloc[0]
    assert (row["fileSetName"], row["state"]) == ("a", "failed") and says in row["reason"]
    assert kept.keys("l2/") == []
    archive.damaged, archive.serves = set(), {"a": "2026-12-15T06:51:56.091" if check == "date" else archive.serves["a"]}
    monkeypatch.setattr(fetch, "identify", honest)
    after_an_hour(world)
    assert _pass(world)["kept"] == 1
    assert _record(store).iloc[0]["reason"] is None             # kept now: the old failure explains nothing


@pytest.mark.parametrize("recorded", [True, False])
def test_a_version_kept_as_fits_is_not_kept_again_as_asdf(world, recorded):
    store, kept, archive = world
    own = "2026-12-15T05:51:56.091"
    archive.serves = {"a": own}
    key = _keep_as_fits(kept, "a", own, hashlib.md5(f"a|{own}".encode()).hexdigest().upper())
    rows = [_row("a", "2026-12-15T05:51:57.558")]
    _catalogue(store, rows)
    _pass(world)                                               # recorded from the object itself, not downloaded
    assert archive.downloads == []
    if recorded:                                               # the catalogue then lists the same delivery a second time
        _catalogue(store, [*rows, _row("a", "2026-12-15T05:51:57.900")])
        _pass(world)
    assert kept.keys("l2/") == [key] and set(_record(store)["key"]) == {key}
    assert _pass(world)["backlog"] == 0


def test_a_store_of_both_kinds_gives_each_arrival_its_own_copy_and_a_second_delivery_is_held(world):
    from tests.unit.test_vpo_arrivals import Memory

    store, kept, archive = world
    first = _keep_as_fits(kept, "a", "2026-12-15T05:51:56.091")
    seen = {"exposure_type": "WFI_IMAGE", "detector": "WFI08"}
    rows = [_row("a", "2026-12-15T05:51:57.558") | seen, _row("b", "2026-12-15T05:52:11.000") | seen]
    _catalogue(store, rows)
    archive.serves = {"b": "2026-12-15T05:52:10.000"}
    _pass(world)
    record = Memory(store)
    arrivals.run(store, record, arrivals.load_rules(), False, NOW)
    archive.serves["a"] = "2026-12-21T02:00:00.000"            # the SOC delivers a again
    _catalogue(store, [*rows, _row("a", "2026-12-21T02:00:01.000", first_seen="2026-12-21T03:00:00") | seen])
    _pass(world)
    arrivals.run(store, record, arrivals.load_rules(), False, NOW)
    marks = {r.kept_url.removeprefix(kept.root + "/"): (r.mark, r.rule) for r in record.frame.itertuples()}
    assert marks == {first: ("process", "process"), "l2/b/20261215T055210000.asdf": ("process", "process"),
                     "l2/a/20261221T020000000.asdf": ("hold", "first-version")}


@pytest.mark.parametrize("kind", [".asdf", ".fits.gz"])
def test_a_kept_object_with_no_record_is_recorded_and_not_rewritten_and_a_bad_one_is_a_conflict(world, kind):
    store, kept, archive = world
    archive.serves = {"a": "2026-12-15T05:51:56.091", "b": "2026-12-15T05:52:10.000"}
    _catalogue(store, [_row("a", "2026-12-15T05:51:57.558"), _row("b", "2026-12-15T05:52:11.000")])
    body = b"a copy kept by a pass that ended before its record"
    meta = {"sha256": hashlib.sha256(body).hexdigest(), "bytes": str(len(body)), "source-md5": "X",
            "source-file-date": "2026-12-15T05:51:56.091"}
    good, bad = f"l2/a/20261215T055156091{kind}", f"l2/b/20261215T055210000{kind}"
    kept.put_new(good, body, meta)
    kept.put_new(bad, b"damaged", {**meta, "source-file-date": "2026-12-15T05:52:10.000"})
    did = _pass(world)
    assert did["conflicts"] == 1 and did["conflict_keys"] == [bad]
    assert "a" not in archive.downloads and kept.get(good) == body
    assert kept.get(bad) == b"damaged"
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
    after_an_hour(world)
    did = vpo.run_pass(store, vpo.DUTIES["fetch"])["did"]
    assert (did["backlog"], did["oldest_hours"]) == (1, 4.0)
    assert cli.main(["vpo", "status", "--root", store.root]) == ExitCode.SUCCESS
    status = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("fetch"))
    assert "1 (4.0h)" in status  # the backlog column: the count and the oldest's age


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


def test_devs_science_selection_ends_with_its_last_visit_and_still_takes_a_later_delivery_inside_it():
    science = {"science": fetch.load_selections("dev")["science"]}
    E = pd.DataFrame([_row("last-visit", "2026-12-23T01:00:00", start="2026-12-22T23:01:00"),
                      _row("at-the-end", "2026-12-23T02:00:00", start="2026-12-23T00:00:00"),
                      _row("after", "2026-12-30T02:00:00", start="2026-12-29T22:59:00"),
                      _row("inside", "2026-12-15T00:00:00"), _row("inside", "2027-01-20T00:00:00")])
    taken = fetch.select(E, science)
    assert sorted(zip(taken.fileSetName, taken.filedate.dt.strftime("%Y-%m-%d"))) == [
        ("inside", "2026-12-15"), ("inside", "2027-01-20"), ("last-visit", "2026-12-23")]


def test_duties_passing_at_the_same_moment_record_each_version_once_and_write_its_copy_once(world, monkeypatch):
    from tests.unit.test_vpo_arrivals import Memory

    store, kept, archive = world
    seen = {"exposure_type": "WFI_IMAGE", "detector": "WFI08"}
    first, second = (_row(n, f"2026-12-15T05:5{i}:01.000") | seen for i, n in enumerate("ab"))
    archive.serves = {n: f"2026-12-15T05:5{i}:00.000" for i, n in enumerate("ab")}
    _catalogue(store, [first])
    record, honest = Memory(store), archive.download

    def meanwhile(name, path):                                 # as a download runs, catalogue and arrivals pass
        Versions(store).add(pd.DataFrame([first, second]))
        arrivals.run(store, record, arrivals.load_rules(), False, archive.now)
        return honest(name, path)

    monkeypatch.setattr(fetch, "download", meanwhile)
    for _ in range(3):
        _pass(world)
        arrivals.run(store, record, arrivals.load_rules(), False, archive.now)
    assert sorted(v[0] for v in store.listed) == ["a", "b"] == sorted(archive.downloads)
    assert len(kept.keys("l2/")) == 2 and sorted(record.frame["file_set"]) == ["a", "b"]
    assert record.frame["kept_url"].notna().all()
