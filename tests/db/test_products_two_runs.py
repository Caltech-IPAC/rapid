"""A label made with a catalogue version has an injected side, a second run on its one row, and each label verb takes the
two as one label; a dataset's mark says what is injected; and a label that names no version is what it was.

The commands, the record and its Batch are :mod:`tests.db.test_products_route`'s. What a pass would have
recorded and submitted on an injected side is written by :class:`Side`, the submission by the planner itself; the passes
that work one are :mod:`tests.db.test_products_injected_lane`'s.
"""

from __future__ import annotations

import datetime

import psycopg2
import pytest

from rapidpipe.foundation import Refused, create_dataset, create_job, create_run, layers, list_datasets, publish_kafka
from rapidpipe.vpo import products
from tests.db import test_products_stuck as stuck
from tests.db.test_products_route import IMAGE, route  # noqa: F401 (route: a fixture)
from tests.db.test_products_stuck import duty, stem  # noqa: F401 (duty: a fixture)

BROKEN = "IncompleteReadError: a broken read"
SETTINGS = {**stuck.BOUNDS, "candidate": stuck.BOUNDS}


class Side:
    """The injected side of a label, with the images ``numbers`` taken there, each with its intake submitted."""

    def __init__(self, route, label: str, *numbers: int):  # noqa: F811
        self.route, self.label = route, label
        self.version = products.injected_side(next(v for v in (route.record.current(), route.record.candidate()) if v["label"] == label))
        now = datetime.datetime.now(datetime.timezone.utc)
        route.record.admit(label, [{"file_set": stem(n), "delivered": "2026-12-14"} for n in numbers], now)
        route.sql("UPDATE admissions SET injected_admitted_at = %s, injected_state = 'admitted', injected_changed_at = %s"
                  " WHERE label = %s", (now, now, label))
        self.planner = route.planner
        self.planner.setup(self.version, [], False)
        route.duty.batch.at = now
        self.planner.submit(self.version, [stem(n) for n in numbers], 100, 100, False)
        self.jobs = [j for j, in route.sql("SELECT id FROM jobs WHERE run = %s AND stage = 'intake' ORDER BY id", (self.version["run"],))]

    def states(self) -> dict[str, tuple]:
        return {f: (s, r, i, w) for f, s, r, i, w in self.route.sql(
            "SELECT file_set, state, reason, injected_state, injected_reason FROM admissions WHERE label = %s", (self.label,))}


def marks(route) -> dict:  # noqa: F811
    return {d["name"]: d["injected"] for d in list_datasets(route.duty.world.conn)}


def rows(route, table: str, label: str) -> list[dict]:  # noqa: F811
    return [r for r, in route.sql(f"SELECT to_jsonb(t) FROM {table} t WHERE label = %s", (label,))]


# --- how it is made ----------------------------------------------------------------------------------

def test_a_label_that_names_a_version_has_a_second_run_like_its_own_on_a_marked_dataset_of_its_own(route):  # noqa: F811
    said = route.candidate("v2", store="flight-expiring", injected="2")
    version = route.record.candidate()
    side = products.injected_side(version)
    assert said["injected_run"] == version["injected_run"] == side["run"] != version["run"]
    assert (version["dataset"], side["dataset"]) == ("v2", "v2+injected")
    assert marks(route)["v2+injected"] == "2" and marks(route)["v2"] is None
    ((one, other),) = route.sql("SELECT to_jsonb(a) - '{id,who,why,created,survey,dataset}'::text[], to_jsonb(b) -"
                                " '{id,who,why,created,survey,dataset}'::text[] FROM runs a, runs b WHERE a.id = %s AND b.id = %s",
                                (version["run"], side["run"]))
    (differs,) = layers.differences(one["settings"], other["settings"])         # the one setting, and its layer on the record
    assert one["settings"] and differs.startswith("kafka.send: ") and differs.endswith(" -> false")
    assert other["layers"]["layers"] == [*(one["layers"] or {}).get("layers", []), other["layers"]["layers"][-1]]
    assert other["layers"]["layers"][-1]["sets"] == [products.UNSENT]
    assert all(one[k] == other[k] for k in {*one, *other} - {"settings", "layers"})
    assert side["settings"] == other["settings"]
    assert all(side[k] == version[k] for k in ("label", "job_definition", "image_digest", "calibration"))


def test_no_label_and_no_other_dataset_can_have_an_injected_sides_name_and_no_candidate_a_marked_datasets(route):  # noqa: F811
    with pytest.raises(ValueError, match="cannot be a label"):
        route.candidate("v2+injected")
    conn = route.duty.world.conn
    with pytest.raises(Refused, match="injected side"):
        create_dataset(conn, "v2+injected", "by hand", injected="2")
    create_dataset(conn, "by-hand", "injected copies", injected="1")
    assert marks(route)["by-hand"] == "1"
    with pytest.raises(ValueError, match="by-hand is there already, of catalogue version 1"):
        route.candidate("by-hand")
    assert route.record.candidate() is None


def test_a_command_cut_off_between_the_two_runs_is_completed_by_the_same_command(route, monkeypatch):  # noqa: F811
    with monkeypatch.context() as cut:
        cut.setattr(route.planner, "make_side", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            route.candidate("v2", injected="2")
    with monkeypatch.context() as cut:
        cut.setattr(route.record, "make_candidate", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            route.candidate("v2", injected="2")
    assert route.record.candidate() is None
    route.candidate("v2", injected="2")
    assert route.sql("SELECT dataset, count(*) FROM runs WHERE dataset LIKE 'v2%%' GROUP BY 1 ORDER BY 1") == [("v2", 1), ("v2+injected", 1)]


@pytest.mark.parametrize("store, roots", [
    ("flight-kept", ("s3://other-kept/v2", "s3://other-expiring/v2")), ("flight-expiring", ("s3://other-expiring/v2", None))])
def test_its_store_follows_the_labels(route, store, roots):  # noqa: F811
    route.candidate("v2", store=store, injected="2")
    assert route.planner.roots(products.injected_side(route.record.candidate())) == roots


@pytest.mark.parametrize("store", ["other-kept", "other-expiring"])
def test_a_label_in_an_other_store_that_names_a_version_is_refused_and_nothing_is_made(route, store):  # noqa: F811
    before = route.sql("SELECT count(*) FROM runs")
    with pytest.raises(ValueError, match="is in flight-kept or flight-expiring"):
        route.candidate("v2", store=store, injected="2")
    assert route.record.candidate() is None and route.sql("SELECT count(*) FROM runs") == before
    route.candidate("v2", store=store)


def test_a_label_that_names_no_version_has_no_second_run_and_its_verbs_and_pass_name_none(route):  # noqa: F811
    route.arrive(1)
    said = [route.candidate("v2"), route.approve(1), route.one_pass()]
    assert products.injected_side(route.record.candidate()) is None and "v2+injected" not in marks(route)
    route.end_jobs()
    said += [route.move("v2"), route.candidate("v3"), route.retire("v3")]
    assert "injected" not in repr(said)
    ((row,),) = route.sql("SELECT to_jsonb(p) FROM processing_versions p WHERE label = 'v2'")
    assert row["injected"] is None and row["injected_run"] is None
    assert all(v is None for r in rows(route, "admissions", "v2") for k, v in r.items() if k.startswith("injected_"))


def test_the_record_still_holds_one_current_label_and_one_candidate_and_no_second_run_without_a_version(route):  # noqa: F811
    route.candidate("v2", injected="2")
    with pytest.raises(ValueError, match="only one candidate"):
        route.candidate("v3", injected="2")
    for wrong in ("injected = NULL", "injected_run = run"):
        with pytest.raises(psycopg2.errors.CheckViolation):
            route.sql(f"UPDATE processing_versions SET {wrong} WHERE label = 'v2'")
        route.duty.world.conn.rollback()


# --- its topic, its jobs and the verbs ---------------------------------------------------------------

def test_the_topic_is_the_delivered_runs_alone(route):  # noqa: F811
    route.candidate("v2", injected="2")
    moved = route.move("v2")
    version, conn = route.record.current(), route.duty.world.conn
    assert moved["topic"] and publish_kafka.route(conn, version["run"], None)["topic"] == moved["topic"]
    assert products.injected_side(version)["topic"] is None
    for asked in (None, "the-settings-topic"):
        for copy in (False, True):
            where = publish_kafka.route(conn, version["injected_run"], asked, copy)
            assert where["topic"] is None and "v2+injected, is injected (catalogue version 2)" in where["why"]


def test_a_sender_that_does_not_read_the_mark_sends_nothing_of_the_injected_side(route):  # noqa: F811
    """An image built before the refusal decides from the run alone, its label (none, for a second run) and its
    ``[kafka] send``. The mark taken off the dataset stands in for such a reader."""
    route.candidate("v2", injected="2")
    run = route.record.candidate()["injected_run"]
    route.sql("UPDATE datasets SET injected = NULL WHERE name = 'v2+injected'")
    for copy in (False, True):
        where = publish_kafka.route(route.duty.world.conn, run, "the-settings-topic", copy)
        assert where["topic"] is None and f"run {run}'s [kafka] send is false" in where["why"]


def test_a_dataset_marked_by_hand_is_sent_nowhere_and_one_not_marked_as_before(route):  # noqa: F811
    conn = route.duty.world.conn
    for name, mark, topic in (("hand-injected", "1", None), ("hand-delivered", None, "T")):
        create_dataset(conn, name, "by hand", injected=mark)
        run = create_run(conn, "t", "t", "r", {"kafka": {"send": True}}, "s", name)
        assert publish_kafka.route(conn, run, "T")["topic"] == topic


def test_jobs_of_either_run_are_submitted_on_the_labels_job_definition_an_image_replaced_for_both(route, monkeypatch):  # noqa: F811
    monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])
    route.arrive(1)
    route.arrive(2)
    route.candidate("v2", injected="2")
    route.approve(1)
    route.one_pass()
    side = Side(route, "v2", 2)
    own = [j for j, _ in route.intakes("v2")]
    assert len(own) == len(side.jobs) == 1

    def definitions(job):
        return [b["jobDefinition"] for b in route.duty.batch.of(job)]
    assert definitions(own[0]) == definitions(side.jobs[0]) == ["d:1"]
    said = products.replace_image(route.record, route.planner, "v2", "production", "the same", "ben", False)
    assert (said["run"], said["injected_run"]) == (route.record.candidate()["run"], side.version["run"])
    route.duty.end(side.jobs[0], BROKEN)
    products.retry_run(route.record, route.planner, SETTINGS, side.version["run"], None, False)
    assert definitions(side.jobs[0]) == ["d:1", IMAGE[0]]


def test_retry_takes_the_run_of_either_side_and_the_two_share_the_labels_ceiling(route):  # noqa: F811
    route.arrive(1)
    route.arrive(2)
    route.candidate("v2", injected="2")
    side = Side(route, "v2", 1, 2)
    route.duty.end(side.jobs[0], BROKEN)
    run = side.version["run"]

    def retry(ceiling: int) -> dict:
        return products.retry_run(route.record, route.planner, {**SETTINGS, "candidate": {**stuck.BOUNDS, "max_outstanding": ceiling}},
                                  run, None, False)
    create_job(route.duty.world.conn, route.record.candidate()["run"], "psf", {})        # one of the delivered side's, in work
    assert retry(2)["retried"] == [] and [j["job"] for j in retry(3)["retried"]] == [side.jobs[0]]
    with pytest.raises(ValueError, match=str(run)):                              # the runs it works are named, this one among them
        products.retry_run(route.record, route.planner, SETTINGS, 10**6, None, False)


@pytest.mark.parametrize("verb", ["retire", "current"])
def test_a_label_is_closed_only_when_neither_side_has_a_job_and_what_both_did_is_recorded(route, verb):  # noqa: F811
    route.arrive(1)
    route.candidate("v2", injected="2")
    if verb == "current":
        route.move("v2")
        route.candidate("v3")
        assert route.record.candidate()["injected_run"]                          # carried, as the version is
    side = Side(route, "v2", 1)

    def close(**more):
        return route.retire("v2", **more) if verb == "retire" else route.move("v3", **more)
    before = side.states()
    assert close(dry=True)["jobs_of_retired"] == 1
    with pytest.raises(ValueError, match="v2 has 1 jobs launched or running"):
        close()
    assert side.states() == before and route.labels()["v2"] != "retired"
    route.duty.end(side.jobs[0], "ToolFailed: a test")
    said = close()
    assert route.labels()["v2"] == "retired" and said["injected_run"]
    ((state, reason, injected, why),) = side.states().values()
    assert (state, reason) == ("admitted", "not yet taken in")
    assert injected == "failed" and "ToolFailed: a test" in why
    if verb == "current":
        assert said["unfinished"]["backlog"] == said["unfinished"]["injected"]["backlog"] == 1


def test_an_approval_is_the_labels_and_a_pass_names_the_second_run_beside_the_first(route):  # noqa: F811
    route.arrive(1)
    route.candidate("v2", injected="2")
    version = route.record.candidate()
    both = {"run": version["run"], "injected_run": version["injected_run"]}
    assert both.items() <= route.approve(1).items()
    did = route.one_pass()
    assert both.items() <= did["candidate"].items() and "injected_run" not in did
    assert route.sql("SELECT count(*) FROM jobs WHERE run = %s AND stage = 'intake'", (version["injected_run"],)) == [(0,)]
