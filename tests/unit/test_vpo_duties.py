"""The duties of ``rapidpipe.vpo``: one shape for every duty, a pause that is recorded, and the catalogue
and schedule duties."""

from __future__ import annotations

import dataclasses
import datetime
import json

import pytest

from rapidpipe import vpo
from rapidpipe.cli import main as cli
from rapidpipe.exitcodes import ExitCode
from rapidpipe.vpo import catalogue, schedule
from rapidpipe.vpo.store import Store
from tests.support.vpo import Versions, lists


@pytest.fixture(autouse=True)
def catalogue_in_memory(monkeypatch):
    """The catalogue duty's pass on an in-memory record of L2 versions: these tests have no database."""
    def work(store, dry, full=False):
        return catalogue.run(store, Versions(store), dry, full)
    monkeypatch.setattr(catalogue, "work", work)
    monkeypatch.setitem(vpo.DUTIES, "catalogue", dataclasses.replace(vpo.DUTIES["catalogue"], work=work))


def _duty(work):
    return vpo.Duty("thing", "supply", "a thing", 3600, work)


def test_a_pass_runs_the_work_and_records_its_line(tmp_path):
    store = Store(str(tmp_path))
    line = vpo.run_pass(store, _duty(lambda store, dry: {"made": 3}))
    assert line["state"] == "ok" and line["did"] == {"made": 3}
    assert vpo.state(store, "thing")["last"] == line


def test_a_paused_duty_does_no_work_and_says_who_paused_it_and_why(tmp_path):
    store, calls = Store(str(tmp_path)), []
    duty = _duty(lambda store, dry: calls.append(1) or {})
    worked = vpo.run_pass(store, duty)
    calls.clear()
    vpo.pause(store, "thing", "ben", "the SOC is reprocessing")
    line = vpo.run_pass(store, duty)
    assert line["state"] == "paused" and not calls
    assert vpo.state(store, "thing")["last"] == worked  # the last work done stays on show
    assert (line["paused"]["who"], line["paused"]["why"]) == ("ben", "the SOC is reprocessing")
    vpo.resume(store, "thing")
    assert vpo.run_pass(store, duty)["state"] == "ok" and calls


def test_a_failed_pass_reports_its_error_and_keeps_the_pause_record(tmp_path):
    store = Store(str(tmp_path))

    def work(store, dry):
        raise RuntimeError("the search ended early")

    line = vpo.run_pass(store, _duty(work))
    assert line["state"] == "failed" and line["error"] == "the search ended early"
    assert vpo.state(store, "thing")["pause"] is None


def test_a_dry_pass_is_not_recorded(tmp_path):
    store = Store(str(tmp_path))
    line = vpo.run_pass(store, _duty(lambda store, dry: {"would": dry}), dry=True)
    assert line["state"] == "dry" and line["did"] == {"would": True}
    assert vpo.state(store, "thing")["last"] is None


def test_a_dry_pass_that_fails_reports_its_error_and_is_not_recorded(tmp_path):
    store = Store(str(tmp_path))

    def work(store, dry):
        raise RuntimeError("no catalogue yet")

    before = vpo.state(store, "thing")
    line = vpo.run_pass(store, _duty(work), dry=True)
    assert line["state"] == "failed" and line["error"] == "no catalogue yet"
    assert vpo.state(store, "thing") == before


@pytest.fixture
def one_duty(monkeypatch):
    """The duties replaced by one, ``thing``, whose work the test sets through ``result``."""
    result = {"error": None}

    def work(store, dry):
        if result["error"]:
            raise RuntimeError(result["error"])
        return {}

    monkeypatch.setattr(vpo, "DUTIES", {"thing": _duty(work)})
    return result


def test_a_duty_is_due_when_new_and_again_an_interval_after_its_last_pass(tmp_path, one_duty, monkeypatch):
    store = Store(str(tmp_path))
    assert vpo.due(store, ["supply"], "2026-12-20T00:00:00Z")["due"] == ["thing"]
    monkeypatch.setattr(vpo, "_now", lambda: "2026-12-20T00:00:30Z")
    vpo.run_pass(store, vpo.DUTIES["thing"])
    assert vpo.due(store, ["supply"], "2026-12-20T00:59:00Z")["due"] == []
    assert vpo.due(store, ["supply"], "2026-12-20T01:00:30Z")["due"] == ["thing"]


def test_a_duty_asked_about_every_minute_starts_once_an_interval(tmp_path, monkeypatch):
    store, duty = Store(str(tmp_path)), dataclasses.replace(_duty(lambda store, dry: {}), every=300)
    monkeypatch.setattr(vpo, "DUTIES", {"thing": duty})
    first, started = datetime.datetime(2026, 12, 20), []
    for minute in range(21):
        asked = first + datetime.timedelta(minutes=minute)
        if vpo.due(store, ["supply"], asked.strftime(vpo.STAMP))["due"]:
            # the pass starts some seconds after the question it answers
            monkeypatch.setattr(vpo, "_now", lambda: (asked + datetime.timedelta(seconds=4)).strftime(vpo.STAMP))
            vpo.run_pass(store, duty)
            started.append(minute)
    assert started == [0, 5, 10, 15, 20]


def test_a_duty_outside_the_environments_groups_is_never_due(tmp_path, one_duty):
    line = vpo.due(Store(str(tmp_path)), ["plan"], "2026-12-20T00:00:00Z")
    assert line["due"] == [] and not list(tmp_path.iterdir())


def test_a_duty_that_keeps_failing_needs_attention_after_three_intervals_and_not_before(tmp_path, one_duty, monkeypatch):
    store, duty = Store(str(tmp_path)), None
    one_duty["error"] = "the site is down"
    for hour in range(4):
        monkeypatch.setattr(vpo, "_now", lambda hour=hour: f"2026-12-20T0{hour}:00:00Z")
        vpo.run_pass(store, vpo.DUTIES["thing"])
        line = vpo.due(store, ["supply"], f"2026-12-20T0{hour}:01:00Z")
        assert line["attention"] == (["thing"] if hour == 3 else [])
    one_duty["error"] = None
    vpo.run_pass(store, vpo.DUTIES["thing"])
    assert vpo.due(store, ["supply"], "2026-12-20T03:02:00Z")["attention"] == []


def test_a_duty_with_no_working_pass_in_three_intervals_needs_attention_even_if_it_never_ran(tmp_path, one_duty):
    store = Store(str(tmp_path))
    assert vpo.due(store, ["supply"], "2026-12-20T00:00:00Z")["attention"] == []
    assert vpo.due(store, ["supply"], "2026-12-20T02:59:00Z")["attention"] == []
    assert vpo.due(store, ["supply"], "2026-12-20T03:01:00Z")["attention"] == ["thing"]


def test_a_paused_duty_is_neither_due_nor_in_need_of_attention(tmp_path, one_duty):
    store = Store(str(tmp_path))
    vpo.due(store, ["supply"], "2026-12-20T00:00:00Z")
    vpo.pause(store, "thing", "ben", "holiday")
    line = vpo.due(store, ["supply"], "2026-12-21T00:00:00Z")
    assert (line["due"], line["attention"], line["paused"]) == ([], [], ["thing"])


def test_every_duty_names_a_known_group():
    assert all(d.group in vpo.GROUPS for d in vpo.DUTIES.values())


def test_the_command_pauses_a_group_and_a_paused_run_exits_0(tmp_path, capsys):
    root = ["--root", str(tmp_path)]
    assert cli.main(["vpo", "pause", "supply", "--why", "testing", *root]) == ExitCode.SUCCESS
    assert cli.main(["vpo", "run", "catalogue", *root]) == ExitCode.SUCCESS
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["state"] == "paused"
    assert cli.main(["vpo", "status", *root]) == ExitCode.SUCCESS
    assert "paused" in capsys.readouterr().out
    assert cli.main(["vpo", "due", "--groups", "supply", *root]) == ExitCode.SUCCESS
    assert json.loads(capsys.readouterr().out)["paused"] == [d.name for d in vpo.DUTIES.values() if d.group == "supply"]
    assert cli.main(["vpo", "due", "--groups", "intake", *root]) == ExitCode.USAGE


class _Soc:
    """A stand-in for the site and the search: one program, and the search rows it is given. The search
    takes a minute to answer, on the clock ``at`` that every pass reads."""

    def __init__(self, rows):
        self.rows, self.stamp, self.at = rows, 0, datetime.datetime(2026, 12, 20, tzinfo=datetime.timezone.utc)
        self.down, self.asked = (), []  # parts of the site addresses that fail; the site addresses asked for

    def fetch(self, url, data=None, timeout=0, tries=6):
        if not url.startswith(catalogue.SEARCH):
            self.asked.append(url)
            if any(part in url for part in self.down):
                raise catalogue.Unserved(f"gave up on {url}: HTTP 500")
        if url.startswith(catalogue.SEARCH):
            self.at += datetime.timedelta(minutes=1)
            body = json.loads(data)
            detector = [c["detector"] for c in body["conditions"] if "detector" in c]
            rows = [r for r in self.rows if not detector or r["detector"] in detector]
            return 200, json.dumps({"results": rows[body["offset"]:], "totalResults": len(rows)}).encode()
        if "program=1400" not in url and "/apt/1400/" not in url:
            return 200, schedule.ABSENT
        if "/download/" in url:
            return 200, b"<RomanProgram/>"
        self.stamp += 1  # the site stamps each page with the time it made it
        return 200, (f"<h5>Sat Dec 19 23:00:{self.stamp:02d} EST 2026</h5><h1>CCS/HLWA 1400</h1>"
                     '<table id="visits1"><tr><td>1400.1.142.22</td><td>1</td><td>142</td><td>22</td><td>Executed</td>'
                     "<td>T</td><td>WFI_IMAGING</td><td>2.42</td><td>Dec 17, 2026 00:51:09</td><td>Dec 17, 2026 03:12:44</td></tr></table>").encode()


def _row(name, levels, filedate):
    return {"fileSetName": name, "detector": "WFI01", "productLevel": levels, "filedate": filedate, "program": 1400,
            "execution_plan": 1, "pass": 142, "segment": 22, "exposure_start_time": "2026-12-17T00:51:12.8960000",
            "exposure_end_time": "2026-12-17T00:53:03.5820000", "visit_start_time": "2026-12-17T00:24:12.6380000"}


@pytest.fixture
def soc(monkeypatch):
    soc = _Soc([_row("r1_0001_wfi01_f158", "1", "2026-12-17T01:00:00.0000000")])
    monkeypatch.setattr(catalogue, "fetch", soc.fetch)
    monkeypatch.setattr(catalogue, "THREADS", 1)
    monkeypatch.setattr(schedule, "FIRST_RANGE", range(1399, 1402))
    for duty in (catalogue, schedule):
        monkeypatch.setattr(duty, "_now", lambda: soc.at)
    return soc


def test_a_second_pass_of_either_duty_with_nothing_changed_stores_no_new_page_or_version_and_no_table(tmp_path, soc):
    store = Store(str(tmp_path))
    assert catalogue.work(store, dry=False)["file_sets"] == 1
    first = schedule.work(store, dry=False)
    assert (first["programs"], first["segment_tables"], first["pages_new"]) == (1, 1, 4)
    pages, table = [k for k in store.keys("") if k.startswith(("site/", "apt/"))], store.head("tables/exposures.parquet")
    soc.at += datetime.timedelta(minutes=5)
    assert catalogue.work(store, dry=False)["new_versions"] == 0 and schedule.work(store, dry=False)["pages_new"] == 0
    assert [k for k in store.keys("") if k.startswith(("site/", "apt/"))] == pages
    assert store.head("tables/exposures.parquet") == table
    assert store.keys("tables/") == ["tables/exposures.parquet"]                      # the one table


def test_the_catalogue_is_due_every_five_minutes_and_the_schedule_every_hour_and_neither_waits_on_the_other(tmp_path, soc):
    store, start = Store(str(tmp_path)), "2026-12-20T00:00:00Z"
    for name in ("schedule", "catalogue"):
        vpo._record(store, name, seen=start, worked=start, last={"at": start, "state": "ok"})

    def due(at):
        return [name for name in vpo.due(store, ["supply"], f"2026-12-20T{at}Z")["due"] if name in ("schedule", "catalogue")]
    assert [due(at) for at in ("00:04:00", "00:05:00", "00:59:00", "01:00:00")] == [
        [], ["catalogue"], ["catalogue"], ["schedule", "catalogue"]]
    catalogue.work(store, dry=False)
    assert soc.asked == []                                                            # nothing of the site is asked for


def test_the_schedule_asks_for_a_program_mast_names_and_goes_on_from_the_last_poll_that_read_the_site(tmp_path, soc):
    store = Store(str(tmp_path))
    page = {"kind": "site/segments", "program": 1400, "key": "site/segments/1400/aa.html", "bytes": 1, "new": True}
    store.put("poll/20261219T000000Z.json", json.dumps(             # a poll holding the site's pages and MAST's rows together
        {"poll": "20261219T000000Z", "full": "20261219T000000Z", "programs": [1400], "site": [page], "mast": []}).encode())
    soc.rows = [{**soc.rows[0], "program": 1777}]
    catalogue.work(store, dry=False)
    soc.down = ("segments/?program=1400",)
    did = schedule.work(store, dry=False)
    assert {url.partition("program=")[2] for url in soc.asked if "/program/?" in url} == {"1400", "1777"}
    assert (did["segment_tables"], did["pages_failed"]) == (1, 2)   # the page the old poll held stands in for the failed one


def test_a_poll_can_be_read_by_the_image_before_the_split(tmp_path, soc):
    store = Store(str(tmp_path))
    store.put("poll/20261219T000000Z.json", json.dumps(
        {"poll": "20261219T000000Z", "full": "20261219T093000Z", "programs": [1001], "site": [{}], "mast": []}).encode())
    lists(store, [_row("r1_0009_wfi01_f158", "1, 2", "2026-12-17T01:00:00")])     # a record that is no longer empty
    catalogue.work(store, dry=False)
    last = catalogue.newest_poll(store)                             # what an image that keeps both in one poll reads of the last
    assert last["programs"] == [1001, 1400] and last["site"] == [] and last["full"] == "20261219T093000Z"
    assert last["poll"] == "20261220T000000Z" and last["mast"][0]["programs"] == [1400]


def test_a_file_set_that_gains_l2_is_a_new_version_stamped_when_the_search_answered_with_it(tmp_path, soc):
    import pandas as pd

    old_name = "r1_0001_wfi01_f158"

    store = Store(str(tmp_path))
    had = _row("r1_0002_wfi01_f158", "1, 2", "2026-12-17T10:50:00.0000000")
    soc.rows = [*soc.rows, had]
    assert catalogue.work(store, dry=False)["new_l2"] == 1                # the record's baseline: the one with L2
    soc.rows = [_row("r1_0001_wfi01_f158", "1, 2", "2026-12-17T10:49:30.5280000"), had]
    soc.at = datetime.datetime(2026, 12, 20, 1, tzinfo=datetime.timezone.utc)
    did = catalogue.work(store, dry=False)
    assert (did["new_versions"], did["new_l2"], did["file_sets"], did["with_l2"]) == (1, 1, 2, 2)
    table = pd.read_parquet(tmp_path / "tables" / "exposures.parquet")
    old, new = table[~table.current].iloc[0], table[table.current & (table.fileSetName == old_name)].iloc[0]
    answered = pd.Timestamp("2026-12-20T01:01:00")                        # a minute after the pass began
    assert pd.isna(old.first_seen) and new.first_seen == answered
    assert new.l2_hours == pytest.approx(9.94, abs=0.01) and pd.isna(old.l2_hours)
    recorded = Versions(store).read().set_index("fileSetName")["first_seen"]    # what the other duties read
    assert pd.isna(recorded[had["fileSetName"]]) and recorded[old_name] == answered
    assert catalogue.work(store, dry=False)["new_l2"] == 0 and len(Versions(store).read()) == 2


def test_a_window_with_no_rows_is_a_pass_that_adds_nothing(tmp_path, soc):
    store = Store(str(tmp_path))
    soc.rows = [_row("a", "1, 2", "2026-12-17T01:00:00.0000000")]
    catalogue.work(store, dry=False)
    soc.rows, soc.at = [], soc.at + datetime.timedelta(minutes=5)
    did = catalogue.work(store, dry=False)
    assert (did["search_rows"], did["new_versions"], did["new_l2"], did["with_l2"]) == (0, 0, 0, 1)


def test_a_row_that_a_new_one_moves_onto_the_next_page_is_recorded_once(tmp_path, soc, monkeypatch):
    import pandas as pd

    store = Store(str(tmp_path))
    lists(store, [_row("r0", "1, 2", "2026-12-17T01:00:00")])
    catalogue.work(store, dry=False)
    b, c = (_row(n, "1, 2", "2026-12-17T10:50:00.0000000") for n in ("b", "c"))
    pages = iter([[b, c], [c]])                                       # "a" arrived after the first page was served

    def search(url, data=None, timeout=0, tries=6):
        return 200, json.dumps({"results": next(pages), "totalResults": 3}).encode()

    monkeypatch.setattr(catalogue, "fetch", search)
    soc.at += datetime.timedelta(minutes=5)
    assert catalogue.work(store, dry=False)["new_versions"] == 2
    names = pd.read_parquet(tmp_path / "tables" / "exposures.parquet")["fileSetName"]
    assert sorted(names[names.isin(["b", "c"])]) == ["b", "c"]


def test_the_first_pass_at_or_after_the_daily_time_asks_for_every_row_and_one_by_hand_counts(tmp_path, soc, monkeypatch, capsys):
    root, store = str(tmp_path), Store(str(tmp_path))
    monkeypatch.setattr("rapidpipe.cli.vpo._store", lambda args: store)     # one store, on which the stand-in record lives
    soc.rows = [_row("r1_0002_wfi01_f158", "1, 2", "2026-12-17T10:50:00.0000000")]      # so the record is not empty after a pass

    def at(day, hour, *flags):
        monkeypatch.setattr(catalogue, "_now", lambda: datetime.datetime(2026, 12, day, hour, tzinfo=datetime.timezone.utc))
        assert cli.main(["vpo", "run", "catalogue", "--root", root, *flags]) == ExitCode.SUCCESS
        return json.loads(capsys.readouterr().out)["did"]["full"]

    monkeypatch.setattr(catalogue, "FULL_AT", "09:20")
    assert [at(20, 4), at(20, 9), at(20, 10), at(20, 11), at(21, 9), at(21, 10)] == [True, False, True, False, False, True]
    assert [at(22, 9), at(22, 9, "--full"), at(22, 10), at(22, 11, "--full"), at(22, 12)] == [False, True, True, True, False]
    searched = catalogue.newest_poll(store)["mast"][0]["conditions"]
    assert any("exposure_start_time" in c for c in searched)                          # the last pass: the window's
    assert cli.main(["vpo", "run", "fetch", "--full", "--root", root]) == ExitCode.USAGE


def test_a_dry_pass_fetches_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(catalogue, "fetch", lambda *a, **k: pytest.fail("a dry pass fetched"))
    assert catalogue.work(Store(str(tmp_path)), dry=True) == {"search": "every row"}
    assert schedule.work(Store(str(tmp_path)), dry=True) == {"would_ask_programs": len(schedule.FIRST_RANGE), "first": True}
    assert not list(tmp_path.iterdir())


def test_a_search_that_ends_early_fails_the_pass_and_records_no_poll(tmp_path, soc, monkeypatch):
    real = soc.fetch

    def short(url, data=None, timeout=0, tries=6):
        status, body = real(url, data, timeout, tries)
        if url.startswith(catalogue.SEARCH) and b"WFI01" in data:
            reply = json.loads(body)
            reply["totalResults"] += 5
            body = json.dumps(reply).encode()
        return status, body

    monkeypatch.setattr(catalogue, "fetch", short)
    line = vpo.run_pass(Store(str(tmp_path)), vpo.DUTIES["catalogue"])
    assert line["state"] == "failed" and "ended early" in line["error"]
    assert not (tmp_path / "poll").exists()


def test_a_search_that_fails_fails_the_pass_and_records_no_poll(tmp_path, soc, monkeypatch):
    def fetch(url, data=None, timeout=0, tries=6):
        if url.startswith(catalogue.SEARCH):
            raise catalogue.Unserved(f"gave up on {url}: HTTP 500")
        return soc.fetch(url, data, timeout, tries)

    monkeypatch.setattr(catalogue, "fetch", fetch)
    assert vpo.run_pass(Store(str(tmp_path)), vpo.DUTIES["catalogue"])["state"] == "failed"
    assert not (tmp_path / "poll").exists()


def test_a_segment_table_the_site_fails_to_serve_is_carried_and_named(tmp_path, soc, capsys):
    store = Store(str(tmp_path))
    schedule.work(store, dry=False)
    soc.down = ("segments/?program=1400",)
    for _ in range(2):  # carried again by a second failing pass, still under the pass that fetched it
        soc.at += datetime.timedelta(hours=1)
        line = vpo.run_pass(store, vpo.DUTIES["schedule"])
        assert line["state"] == "ok" and (line["did"]["pages_failed"], line["did"]["pages_unasked"]) == (2, 0)
        assert line["did"]["segment_tables"] == 1
        assert {k.get("carried") for k in schedule.newest(store)["site"] if k["kind"] == "site/segments"} == {"20261220T000000Z"}
    assert cli.main(["vpo", "status", "--root", str(tmp_path)]) == ExitCode.SUCCESS
    assert "HTTP 500: segments of programs 1400" in capsys.readouterr().out


def test_a_program_with_no_stored_page_is_asked_for_again_after_all_its_pages_fail(tmp_path, soc):
    store = Store(str(tmp_path))
    soc.down = ("program=1400", "/apt/1400/")
    assert schedule.work(store, dry=False)["programs"] == 0
    soc.down, soc.at = (), soc.at + datetime.timedelta(hours=1)
    assert schedule.work(store, dry=False)["programs"] == 1


def test_a_site_too_slow_for_the_limit_has_its_programs_asked_for_in_turn(tmp_path, soc, monkeypatch):
    store = Store(str(tmp_path))
    first = schedule.work(store, dry=False)
    record = schedule.newest(store)
    record["programs"] = programs = list(range(1400, 1407))
    store.put("schedule/20261220T000000Z.json", json.dumps(record).encode())
    clock = {"t": 0.0}
    monkeypatch.setattr(schedule.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(schedule, "THREADS", 1)

    def slow(url, data=None, timeout=0, tries=6):
        clock["t"] += timeout  # every page takes all the time it may, and fails
        soc.asked.append(url)
        raise catalogue.Unserved(f"gave up on {url}: TimeoutError()")

    monkeypatch.setattr(catalogue, "fetch", slow)
    soc.asked.clear()
    for _ in programs:
        clock["t"], before = 0.0, len(soc.asked)
        soc.at += datetime.timedelta(hours=1)
        did = schedule.work(store, dry=False)
        assert clock["t"] <= schedule.SITE_LIMIT + schedule.SITE_TIMEOUT
        assert did["segment_tables"] == first["segment_tables"]
        assert did["pages_failed"] == len(soc.asked) - before
        assert did["pages_failed"] + did["pages_unasked"] == 4 * len(programs)
    apt = {url for url in soc.asked if "/apt/" in url}  # the last of a program's pages
    assert len(apt) == len(programs)


def test_a_failed_request_is_tried_as_often_as_asked_and_then_raises(monkeypatch):
    tried = []

    def urlopen(request, timeout):
        tried.append(request.full_url)
        raise catalogue.http.client.IncompleteRead(b"")

    monkeypatch.setattr(catalogue.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(catalogue.time, "sleep", lambda s: None)
    for tries in (1, 6):
        tried.clear()
        with pytest.raises(catalogue.Unserved):
            catalogue.fetch("https://example.org/", tries=tries)
        assert len(tried) == tries
