"""The two daily duties, ``solar-system`` and ``calibration``: the jobs ingest-ss and sync-crds as duties."""

from __future__ import annotations

import datetime
import json

import pytest

from rapidpipe import vpo
from rapidpipe.cli import main as cli
from rapidpipe.exitcodes import ExitCode
from rapidpipe.vpo import calibration, solar_system
from rapidpipe.vpo.store import Store

ADDRESS = "someone@example.org"


class _Ssm:
    def __init__(self, values):
        self.values, self.asked = values, []

    def get_parameter(self, Name):
        self.asked.append(Name)
        return {"Parameter": {"Value": self.values[Name]}}


@pytest.fixture
def jpl(tmp_path, monkeypatch):
    """The solar-system duty against a local ss root, a parameter store holding the contact, a
    clock the test sets, and a stand-in for the ingest that counts its requests."""
    import boto3

    ss = tmp_path / "ss"
    fake = {"requests": [], "fail": False, "clock": datetime.datetime(2026, 12, 20, 13, 20, 5, tzinfo=datetime.timezone.utc)}
    ssm = _Ssm({"/dev/host/ingest-contact": ADDRESS})
    monkeypatch.setenv("RAPID_PARAMETER_PATH", "/dev/pipeline")
    monkeypatch.setattr(boto3, "client", lambda name, **_: ssm)
    monkeypatch.setattr(solar_system, "destination", lambda: str(ss))
    monkeypatch.setattr(solar_system, "_now", lambda: fake["clock"])
    monkeypatch.setattr(vpo, "_now", lambda: fake["clock"].strftime(vpo.STAMP))

    def ingest(dest, day, contact):
        fake["requests"].append(contact)
        if fake["fail"]:
            raise OSError("HTTP Error 503: Service Unavailable")
        (ss / day).mkdir(parents=True, exist_ok=True)
        (ss / day / "ss.json").write_text(json.dumps({"release": day, "n_objects": 3}))
        return {"release": day, "n_objects": 3, "table_bytes": 10}

    monkeypatch.setattr(solar_system, "ingest", ingest)
    return fake


@pytest.fixture
def crds(tmp_path, monkeypatch):
    """The calibration duty against a context naming three files, of which the store holds ``held``."""
    fake = {"held": 1, "calls": []}

    def sync(dest, dry):
        fake["calls"].append(dry)
        copied = 0 if dry else 3 - fake["held"]
        record = {"context": "roman_0077.pmap", "index_written": False,
                  "kinds": {"epsf": {"named": 3, "present": fake["held"], "copied": copied}}}
        if not dry:
            fake["held"] = 3
        return record

    monkeypatch.setattr(calibration, "sync", sync)
    monkeypatch.setattr(calibration, "destination", lambda: str(tmp_path / "crds"))
    return fake


def test_a_second_solar_system_pass_after_one_that_wrote_the_day_asks_nothing(tmp_path, jpl):
    store = Store(str(tmp_path / "vpo"))
    first = vpo.run_pass(store, vpo.DUTIES["solar-system"])
    second = vpo.run_pass(store, vpo.DUTIES["solar-system"])
    assert first["did"]["asked"] is True and second["did"]["asked"] is False
    assert len(jpl["requests"]) == 1


def test_after_a_failed_request_no_pass_that_day_asks_again_whether_scheduled_or_by_hand(tmp_path, jpl):
    store, duty = Store(str(tmp_path / "vpo")), vpo.DUTIES["solar-system"]
    jpl["fail"] = True
    assert vpo.run_pass(store, duty)["state"] == "failed"
    assert "solar-system" not in vpo.due(store, ["supply"], "2026-12-20T23:59:00Z")["due"]  # the schedule
    jpl["clock"] = jpl["clock"].replace(hour=20)
    by_hand = vpo.run_pass(store, duty)
    assert by_hand["state"] == "ok" and by_hand["did"]["asked"] is False
    assert len(jpl["requests"]) == 1
    jpl["clock"] += datetime.timedelta(days=1)
    jpl["fail"] = False
    assert vpo.run_pass(store, duty)["did"]["asked"] is True and len(jpl["requests"]) == 2


def test_the_request_carries_the_environments_contact_address(tmp_path, jpl):
    vpo.run_pass(Store(str(tmp_path / "vpo")), vpo.DUTIES["solar-system"])
    assert jpl["requests"] == [ADDRESS]


def test_with_no_address_recorded_no_request_is_made_and_the_pass_fails(tmp_path, jpl, monkeypatch):
    import boto3
    monkeypatch.setattr(boto3, "client", lambda name, **_: _Ssm({"/dev/host/ingest-contact": "None"}))
    line = vpo.run_pass(Store(str(tmp_path / "vpo")), vpo.DUTIES["solar-system"])
    assert line["state"] == "failed" and jpl["requests"] == []


def test_the_solar_system_backlog_is_todays_missing_catalogue_aged_from_its_hour(tmp_path, jpl):
    jpl["clock"] = jpl["clock"].replace(hour=15, minute=50)
    did = vpo.run_pass(Store(str(tmp_path / "vpo")), vpo.DUTIES["solar-system"], dry=True)["did"]
    assert (did["backlog"], did["oldest_hours"]) == (1, 2.5)
    jpl["clock"] = jpl["clock"].replace(hour=9)
    assert vpo.run_pass(Store(str(tmp_path / "vpo")), vpo.DUTIES["solar-system"], dry=True)["did"]["backlog"] == 0


def test_a_dry_solar_system_pass_asks_nothing_and_records_no_request(tmp_path, jpl):
    store = Store(str(tmp_path / "vpo"))
    assert vpo.run_pass(store, vpo.DUTIES["solar-system"], dry=True)["did"]["would_ask"] is True
    assert jpl["requests"] == [] and "asked" not in vpo.state(store, "solar-system")


def test_the_calibration_backlog_counts_the_files_the_store_lacks(tmp_path, crds):
    store = Store(str(tmp_path / "vpo"))
    assert vpo.run_pass(store, vpo.DUTIES["calibration"], dry=True)["did"]["backlog"] == 2
    line = vpo.run_pass(store, vpo.DUTIES["calibration"])
    assert (line["did"]["copied"], line["did"]["backlog"]) == (2, 0)
    assert vpo.run_pass(store, vpo.DUTIES["calibration"])["did"]["copied"] == 0  # a second pass copies nothing


@pytest.mark.parametrize("name", ["solar-system", "calibration"])
def test_a_daily_duty_is_due_at_its_hour_and_not_before_and_once_a_day(tmp_path, name, monkeypatch):
    store, duty = Store(str(tmp_path)), vpo.DUTIES[name]
    monkeypatch.setattr(vpo, "DUTIES", {name: vpo.Duty(name, "supply", "", 86400, lambda s, d: {}, "", duty.at)})
    hour = duty.at + ":00"
    assert vpo.due(store, ["supply"], "2026-12-20T00:00:00Z")["due"] == []  # first seen: due at its hour, not now
    before = (datetime.datetime.strptime(f"2026-12-20T{hour}Z", vpo.STAMP) - datetime.timedelta(minutes=1)).strftime(vpo.STAMP)
    assert vpo.due(store, ["supply"], before)["due"] == []
    assert vpo.due(store, ["supply"], f"2026-12-20T{hour}Z")["due"] == [name]
    monkeypatch.setattr(vpo, "_now", lambda: f"2026-12-20T{hour}Z")
    vpo.run_pass(store, vpo.DUTIES[name])
    assert vpo.due(store, ["supply"], "2026-12-21T00:00:00Z")["due"] == []
    assert vpo.due(store, ["supply"], f"2026-12-21T{hour}Z")["due"] == [name]


def test_a_daily_duty_paused_before_its_first_pass_is_due_at_its_next_hour_once_resumed(tmp_path, monkeypatch):
    store = Store(str(tmp_path))
    monkeypatch.setattr(vpo, "DUTIES", {"daily": vpo.Duty("daily", "supply", "", 86400, lambda s, d: {}, "", "14:20")})
    vpo.pause(store, "daily", "ben", "a new store")
    vpo.resume(store, "daily")
    assert vpo.due(store, ["supply"], "2026-12-20T14:19:00Z")["due"] == []
    assert vpo.due(store, ["supply"], "2026-12-20T14:20:00Z")["due"] == ["daily"]
    assert vpo.due(store, ["supply"], "2026-12-23T14:20:00Z")["attention"] == ["daily"]  # and never run, it is told


def _duties(monkeypatch, tmp_path):
    """Both daily duties with their real rows but work that records its calls."""
    calls = []
    rows = {n: vpo.Duty(d.name, d.group, d.keeps, d.every, lambda s, dry, n=n: calls.append((n, dry)) or {"backlog": 0},
                        d.backlog, d.at) for n, d in vpo.DUTIES.items() if n in ("solar-system", "calibration")}
    monkeypatch.setattr(vpo, "DUTIES", rows)
    monkeypatch.setattr("rapidpipe.cli.vpo.DUTIES", rows)
    return calls, ["--root", str(tmp_path)]


@pytest.mark.parametrize("name", ["solar-system", "calibration"])
def test_show_dry_run_pause_and_resume_work_for_each_daily_duty(tmp_path, monkeypatch, capsys, name):
    calls, root = _duties(monkeypatch, tmp_path)
    assert cli.main(["vpo", "show", name, *root]) == ExitCode.SUCCESS
    shown = json.loads(capsys.readouterr().out)
    assert shown["duty"] == name and shown["at"] and shown["backlog"]
    assert cli.main(["vpo", "run", name, "--dry", *root]) == ExitCode.SUCCESS
    assert json.loads(capsys.readouterr().out)["state"] == "dry" and calls == [(name, True)]
    assert cli.main(["vpo", "pause", name, "--why", "testing", *root]) == ExitCode.SUCCESS
    assert cli.main(["vpo", "run", name, *root]) == ExitCode.SUCCESS
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["state"] == "paused" and len(calls) == 1
    assert cli.main(["vpo", "resume", name, *root]) == ExitCode.SUCCESS
    assert cli.main(["vpo", "run", name, *root]) == ExitCode.SUCCESS
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["state"] == "ok" and calls[-1] == (name, False)


def test_status_shows_each_duty_with_its_next_due_time_and_backlog(tmp_path, monkeypatch, capsys):
    calls, root = _duties(monkeypatch, tmp_path)
    cli.main(["vpo", "run", "calibration", *root])
    capsys.readouterr()
    assert cli.main(["vpo", "status", *root]) == ExitCode.SUCCESS
    rows = {line.split()[0]: line for line in capsys.readouterr().out.splitlines()[1:]}
    assert set(rows) == {"solar-system", "calibration"}
    assert f"T{calibration.AT}:00Z" in rows["calibration"]


def test_every_duty_says_what_its_backlog_counts_or_why_it_has_none():
    assert all(d.backlog for d in vpo.DUTIES.values())
