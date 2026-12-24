"""An environment's own settings file (``rapidpipe.vpo.settings``): what a duty takes from it, and nothing without one."""

from __future__ import annotations

import datetime

import pandas as pd
import pytest

from rapidpipe.vpo import arrivals, fetch, products, settings
from rapidpipe.vpo.store import Store
from tests.support.vpo import Fetched, Versions, lists
from tests.unit.test_vpo_arrivals import Memory
from tests.unit.test_vpo_products import FakePlanner, FakeRecord, arrival

NOW = datetime.datetime(2026, 12, 24, 12, 0, 0)
BASE = ["not-sky-imaging", "first-version", "kept", "process"]


@pytest.fixture
def files(tmp_path, monkeypatch):
    """The named files a test writes, in place of the shipped ones."""
    monkeypatch.delenv("RAPIDPIPE_VPO_SETTINGS", raising=False)
    monkeypatch.setenv("RAPID_PARAMETER_PATH", "/somewhere/pipeline")
    monkeypatch.setattr(settings, "FILES", tmp_path)
    return tmp_path


def names(rules: tuple) -> list[str]:
    return [r["name"] for r in rules[1]]


def test_an_environment_with_no_file_keeps_nothing_processes_nothing_and_makes_no_label(files):
    store, kept = Store(str(files / "soc")), Store(str(files))
    store.put("poll/20261220T040337Z.json", b"{}")
    lists(store, [{"fileSetName": "a", "filedate": pd.Timestamp("2026-12-24T01:00:00"), "productLevel": "2", "program": 1043,
                   "pass": 1, "optical_element": "F158", "detector": "WFI08", "exposure_type": "WFI_IMAGE",
                   "exposure_start_time": pd.Timestamp("2026-12-23T18:00:00"), "first_seen": pd.NaT, "l2": True}])
    saved = store.saved = Fetched()
    did = fetch.run(store, kept, fetch.load_selections(), False, NOW, E=Versions(store).read(), saved=saved)
    assert (did["taken"], did["backlog"]) == (0, 0) and saved.read() == {}
    record = Memory(store)
    arrivals.run(store, record, arrivals.load_rules(), False, NOW)
    assert record.row("a")[["mark", "rule"]].values.tolist() == [["hold", "kept"]] and names(arrivals.load_rules()) == BASE
    marked, planner = FakeRecord([arrival("b")]), FakePlanner()                # even with one marked process
    did = products.run(marked, planner, products.load_settings(), dry=False)
    assert did["label"] is None and "no first label" in did["no_label"]
    assert marked.made == 0 and marked.admitted == {} and planner.jobs == set()


def test_a_files_one_selection_and_rule_are_all_that_is_added_to_the_base(files):
    (files / "mine.toml").write_text('[selections.one]\non = true\nprogram = [7]\n')
    assert list(fetch.load_selections("mine")) == ["one"] and names(arrivals.load_rules(name="mine")) == BASE
    with (files / "mine.toml").open("a") as out:
        out.write('[[rules]]\nname = "own"\ndate = "2026-12-24"\nmark = "hold"\nprogram = [8]\n')
    assert names(arrivals.load_rules(name="mine")) == [BASE[0], "own", *BASE[1:]]


def test_the_file_is_the_one_named_else_the_environments_and_a_name_with_no_file_is_refused(files, monkeypatch):
    for name in ("somewhere", "mine"):
        (files / f"{name}.toml").write_text(f'[first_label]\nlabel = "{name}-1"\n')
    assert products.load_settings()["label"] == "somewhere-1"
    monkeypatch.setenv("RAPIDPIPE_VPO_SETTINGS", "mine")
    assert products.load_settings()["label"] == "mine-1"
    monkeypatch.setenv("RAPIDPIPE_VPO_SETTINGS", "mistyped")
    with pytest.raises(ValueError, match="mistyped"):
        fetch.load_selections()


def test_an_own_rule_that_would_process_a_later_or_unkept_version_is_refused(files):
    (files / "mine.toml").write_text('[[rules]]\nname = "own"\ndate = "2026-12-24"\nmark = "process"\nprogram = [8]\n')
    with pytest.raises(ValueError, match="later_version = false"):
        arrivals.load_rules(name="mine")


@pytest.mark.parametrize("path", sorted(settings.FILES.glob("*.toml")), ids=lambda p: p.stem)
def test_each_shipped_file_loads_in_every_duty(path):
    products.check_place((body := products.load_settings(path.stem))["label"], body["store"])
    assert all(body[key] for key in ("why", "dataset", "survey"))
    assert fetch.load_selections(path.stem) and set(BASE) < set(names(arrivals.load_rules(name=path.stem)))
