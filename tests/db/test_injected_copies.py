"""An injected copy of every arrival admitted at a label that names a catalogue version: the option, and the duty
``injected-copies`` on the real record.

The label is made by the command and the duty's passes run on the real tables, with the real draw on made-up frames.
Batch is :mod:`tests.db.test_products_stuck`'s, given the real submissions; a render's container is played by the
test, which writes the copy and its truth where the command says. The stores are directories.
"""

from __future__ import annotations

import datetime
from pathlib import Path

import numpy as np
import pytest

from rapidpipe.science.injection import catalogue
from rapidpipe.vpo import fetch, injected_copies as copies, products
from rapidpipe.vpo.store import Store
from tests.db.test_products_route import route  # noqa: F401 (a fixture)
from tests.db.test_products_stuck import SEEN, duty, stem  # noqa: F401 (duty: a fixture)
from tests.unit.test_injection_catalogue import frame, sources  # noqa: F401 (sources: a fixture)

HOUR = datetime.timedelta(hours=1, seconds=5)
#: By arrival number: three frames that overlap in part, and one on the first's own sky.
FRAMES = {1: {}, 2: {"shift": 0.05, "turn": 30.0, "mjd": 61300.0}, 3: {"shift": -0.06, "turn": 70.0}, 4: {}}


class Supply(copies.Supply):
    """The real supply over directories, made-up frames and an archive that has what the test gives it."""

    def __init__(self, batch, root: Path, table):
        super().__init__(batch)
        self.at, self.table = root, table
        self.absent, self.silent, self.unread, self.asked = set(), False, set(), []

    def root(self, version):
        return str(self.at / "injected" / version)

    def frame(self, url):
        name = Path(url).parent.name
        if name in self.unread:
            raise ValueError("no end of the ASDF tree")
        return frame(stem=name, **FRAMES[int(name[17:20])])

    def source_catalogue(self, file_set):
        self.asked.append(file_set)
        if self.silent:
            raise TimeoutError("timed out")
        if file_set in self.absent:
            raise fetch.Absent("404")
        return self.table


class Keeper:
    """The duty and its label on the test database."""

    def __init__(self, route, supply):  # noqa: F811
        self.route, self.sql, self.supply = route, route.sql, supply
        self.record, self.batch = copies.Record(route.duty.connect()), route.duty.batch

    def label(self, name: str = "v2", injected: str | None = "2") -> None:
        self.route.candidate(name, store="flight-expiring", injected=injected)

    def admit(self, *numbers: int, label: str = "v2", hours: int = 0, seen: int = 0) -> None:
        for n in numbers:
            url = f"s3://kept/l2/{stem(n)}/20261214T00000000{n}.asdf"
            self.sql("INSERT INTO arrivals (file_set, delivered, catalogue_rows, first_seen, baseline, kept_url, mark, rule, rule_date,"
                     " marked_at) VALUES (%s, '2026-12-14', 1, %s, false, %s, 'process', 'r', '2026-12-20', now()) ON CONFLICT DO NOTHING",
                     (stem(n), SEEN + datetime.timedelta(hours=seen), url))
            self.sql("INSERT INTO admissions (label, file_set, delivered, admitted_at, state, changed_at) VALUES"
                     " (%s, %s, '2026-12-14', now() - %s * interval '1 hour', 'admitted', now())", (label, stem(n), hours))

    def one_pass(self, after: datetime.timedelta = datetime.timedelta(0), **how) -> dict:
        return copies.run(self.record, self.supply, how.pop("dry", False),
                          datetime.datetime.now(datetime.timezone.utc) + after, **how)

    def renders(self) -> dict[str, list[dict]]:
        """The renders Batch was given, by file set: each command's options, ``--catalogue`` a list."""
        out: dict[str, list[dict]] = {}
        for batch_id, job in self.batch.jobs.items():
            verb, *words = job["container"]["command"]
            assert verb == "inject"
            said: dict = {"id": batch_id, "job": job, "--catalogue": []}
            for option, value in zip(words[::2], words[1::2]):
                said["--catalogue"].append(value) if option == "--catalogue" else said.update({option: value})
            out.setdefault(Path(said["--source"]).parent.name, []).append(said)
        return out

    def end(self, n: int, exit_code: int = 0) -> None:
        """The arrival's last render ends, having written its truth and copy if it is well."""
        render = self.renders()[stem(n)][-1]
        if exit_code == 0:
            store, date = Store(render["--destination"]), Path(render["--source"]).stem
            store.put_new(f"catalog/truth/{stem(n)}/{date}.parquet", b"truth")
            store.put_new(f"l2/{stem(n)}/{date}.asdf", b"copy")
        render["job"].update(status="FAILED" if exit_code else "SUCCEEDED", statusReason="Essential container in task exited")
        render["job"]["container"]["exitCode"] = exit_code

    def rows(self) -> dict[int, dict]:
        return {int(f[17:20]): row for f, row in self.sql("SELECT file_set, to_jsonb(c) FROM injected_copies c ORDER BY version")}

    def files(self) -> dict[str, tuple]:
        root = self.supply.at
        return {str(p.relative_to(root)): (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}


@pytest.fixture()
def keeper(route, tmp_path, sources, monkeypatch):  # noqa: F811
    monkeypatch.setenv("RAPID_PARAMETER_PATH", "/rapid/pipeline")
    monkeypatch.setenv("RAPIDPIPE_REFERENCES_BUCKET", "catalogs")
    try:
        yield Keeper(route, Supply(route.duty.batch, tmp_path / "other-kept", sources))
    finally:
        route.sql("DELETE FROM admissions")


# --- the label names it ------------------------------------------------------------------------------

def test_the_version_is_on_the_labels_row_carried_by_a_copy_taken_off_by_none_and_absent_without_the_option(route):  # noqa: F811
    def named(label):
        return route.sql("SELECT injected FROM processing_versions WHERE label = %s", (label,))[0][0]
    said = route.candidate("plain")
    assert named("plain") is None and "injected" not in said and said["differs"] == []
    route.retire("plain")
    assert route.candidate("v2", injected="2")["differs"] == ["injected none -> 2"] and named("v2") == "2"
    assert "injected none -> 2" in route.sql("SELECT why FROM processing_versions WHERE label = 'v2'")[0][0]
    route.move("v2")
    route.candidate("v3")
    assert named("v3") == "2"
    route.retire("v3")
    route.candidate("v4", injected="none")
    assert named("v4") is None


def test_a_version_not_drawn_is_refused_naming_those_that_are_and_nothing_is_made(route):  # noqa: F811
    runs = route.sql("SELECT count(*) FROM runs")
    for version in ("1", "nine", ""):
        with pytest.raises(ValueError, match="takes 2 or none"):
            route.candidate("v2", injected=version)
    assert route.labels() == {"v1": "current"} and route.sql("SELECT count(*) FROM runs") == runs


def test_no_label_may_be_named_injected(route):  # noqa: F811
    with pytest.raises(ValueError, match="cannot be a label"):
        route.candidate("injected")


def test_with_no_open_label_that_names_a_version_a_pass_does_nothing_and_says_so(keeper):
    keeper.label(injected=None)
    keeper.admit(1)
    said = keeper.one_pass()
    assert said["nothing_done"] and (said["backlog"], said["oldest_hours"], said["failing"]) == (0, None, {})
    keeper.route.retire("v2")
    keeper.label("v3")
    keeper.admit(1, label="v3")
    keeper.route.retire("v3")
    assert keeper.one_pass()["nothing_done"] and not keeper.batch.jobs and not keeper.rows()


# --- a pass ------------------------------------------------------------------------------------------

def test_an_arrival_gets_its_copy_and_the_record_names_it_and_its_truth(keeper):
    keeper.label()
    keeper.admit(1, 2, hours=5)
    keeper.sql("UPDATE arrivals SET kept_url = NULL WHERE file_set = %s", (stem(2),))      # no kept copy: not owed
    said = keeper.one_pass()
    assert (said["submitted"], said["drawn"], said["backlog"], said["rendering"], said["oldest_hours"]) == (1, 1, 1, 1, 5.0)
    ((render,),) = keeper.renders().values()
    root = keeper.supply.root("2")
    assert (render["--source"], render["--version"], render["--destination"], render["--calibration"]) == (
        f"s3://kept/l2/{stem(1)}/20261214T000000001.asdf", "2", root, "s3://catalogs/crds")
    assert render["job"]["jobDefinition"] == "rapid-pipeline-production"            # no label's
    keeper.end(1)
    said = keeper.one_pass()
    assert (said["made"], said["submitted"], said["backlog"], said["oldest_hours"]) == (1, 0, 0, None)
    row = keeper.rows()[1]
    assert row["state"] == "made" and row["made_at"]
    assert Path(row["copy_url"]).read_bytes() == b"copy" and Path(row["truth_url"]).read_bytes() == b"truth"


def test_every_render_is_given_every_source_that_reaches_its_frame_and_each_part_of_the_sky_is_drawn_once(keeper):
    keeper.label()
    keeper.admit(1, 2, 3, 4)
    said = keeper.one_pass()
    drawn = {}
    for path in (keeper.supply.at / "injected/2/catalog/sources").rglob("*.parquet"):
        rows, version = catalogue.read_catalogue(path)
        assert version == "2"
        drawn[str(path)] = rows
    assert len(drawn) == 4 and [len(v) for k, v in drawn.items() if stem(4) in k] == [0]   # its sky was closed: a file of none
    assert keeper.supply.asked == [stem(1), stem(2), stem(3)]
    everything = [s for rows in drawn.values() for s in rows]
    assert said["sources"] == len(everything) == len({s["src_id"] for s in everything}) > 100
    for n in FRAMES:
        (render,) = keeper.renders()[stem(n)]
        given = {s["src_id"] for path in render["--catalogue"] for s in drawn[path]}
        on = catalogue.place(keeper.supply.frame(render["--source"]), [s["ra"] for s in everything], [s["dec"] for s in everything])[2]
        assert {s["src_id"] for s, here in zip(everything, on) if here} <= given
    assert np.all([len(keeper.renders()[stem(n)]) == 1 for n in FRAMES])


def test_arrivals_are_taken_in_order_of_first_sight_and_a_bound_is_of_renders_so_one_that_waits_does_not_hold_the_rest(keeper):
    keeper.label()
    keeper.admit(2, seen=0)
    keeper.admit(3, seen=1)
    keeper.admit(1, seen=2)
    keeper.supply.absent = {stem(2)}
    said = keeper.one_pass(renders=1)
    assert list(keeper.renders()) == [stem(3)]
    assert (said["submitted"], said["waiting"], said["backlog"]) == (1, 1, 3)
    said = keeper.one_pass(renders=1)                                        # the one that waits is not asked for again yet
    assert list(keeper.renders()) == [stem(3), stem(1)] and keeper.supply.asked.count(stem(2)) == 1
    row = keeper.rows()[2]
    assert row["state"] == "waiting" and row["outline"] is None              # it closed no sky
    keeper.supply.absent = set()
    said = keeper.one_pass(HOUR, renders=1)
    assert list(keeper.renders())[-1] == stem(2) and said["waiting"] == 0


def test_an_archive_that_does_not_answer_fails_its_frames_for_an_hour_and_holds_none_that_needs_nothing_of_it(keeper):
    keeper.label()
    keeper.admit(1)
    keeper.one_pass()
    keeper.supply.silent, keeper.supply.asked = True, []
    keeper.admit(2, 3, 4)
    said = keeper.one_pass()
    assert keeper.supply.asked == [stem(2)] * 2 + [stem(3)] * 2 and set(keeper.renders()) == {stem(1), stem(4)}
    assert (said["waiting"], said["failing"]["count"], said["requests_failed"]["count"], said["backlog"]) == (0, 2, 4, 4)
    row = keeper.rows()[2]
    assert (row["state"], row["reason"], row["outline"]) == ("failed", "no source catalogue: timed out", None)   # it closed no sky
    keeper.supply.silent = False
    assert keeper.one_pass()["submitted"] == 0
    said = keeper.one_pass(HOUR)
    assert (said["submitted"], said["failing"]) == (2, {}) and "requests_failed" not in said


def test_a_second_pass_with_nothing_changed_submits_and_draws_nothing_a_render_in_flight_or_made(keeper):
    keeper.label()
    keeper.admit(1, 2)
    keeper.one_pass()
    keeper.end(1)
    keeper.one_pass()
    rows, files, jobs = keeper.rows(), keeper.files(), len(keeper.batch.jobs)
    said = keeper.one_pass()
    assert (said["made"], said["drawn"], said["submitted"]) == (0, 0, 0)
    assert (keeper.rows(), keeper.files(), len(keeper.batch.jobs)) == (rows, files, jobs)
    dry = keeper.one_pass(HOUR, dry=True)
    assert dry["would_submit"] == 0 and dry["backlog"] == 1 and keeper.rows() == rows


def test_two_labels_of_one_version_share_one_copy_and_its_record_is_never_replaced(keeper):
    keeper.label("v2")
    keeper.admit(1, label="v2")
    keeper.one_pass()
    keeper.route.move("v2")
    keeper.label("v3")
    keeper.admit(1, label="v3")
    keeper.one_pass()
    keeper.end(1)
    assert keeper.one_pass()["made"] == 1 and len(keeper.batch.jobs) == 1
    was = keeper.rows()
    keeper.record.write({"version": "2", "file_set": stem(1), "delivered": datetime.datetime(2026, 12, 14)}, state="failed", reason="x")
    assert keeper.rows() == was and keeper.one_pass()["backlog"] == 0


# --- what goes wrong ---------------------------------------------------------------------------------

def test_a_failed_render_is_shown_with_its_reason_and_submitted_again_an_hour_later_on_the_same_sources(keeper):
    keeper.label()
    keeper.admit(1)
    keeper.one_pass()
    keeper.end(1, exit_code=65)
    said = keeper.one_pass()
    assert (said["submitted"], said["failing"]["count"], said["backlog"]) == (0, 1, 1)
    assert "exit 65 (INPUT_REJECTED)" in said["failing"]["reasons"][0]["reason"]
    files = keeper.files()
    assert keeper.one_pass(HOUR)["submitted"] == 1 and keeper.files() == files
    first, second = keeper.renders()[stem(1)]
    assert first["--catalogue"] == second["--catalogue"] and keeper.rows()[1]["renders"] == 2
    keeper.end(1)
    said = keeper.one_pass()
    assert (said["made"], said["failing"]) == (1, {})


def test_a_frame_that_cannot_be_read_fails_alone_and_a_refusal_of_batch_ends_the_submissions(keeper, monkeypatch):
    keeper.label()
    keeper.admit(1, 2, 3)
    keeper.supply.unread = {stem(1)}
    real = keeper.batch.submit_job

    def refuse(**request):
        raise RuntimeError("TooManyRequests")
    monkeypatch.setattr(keeper.batch, "submit_job", refuse)
    said = keeper.one_pass()
    assert (said["submitted"], said["drawn"], said["failing"]["count"]) == (0, 1, 2)
    monkeypatch.setattr(keeper.batch, "submit_job", real)
    assert keeper.one_pass()["submitted"] == 1 and list(keeper.renders()) == [stem(3)]
    keeper.supply.unread = set()
    assert keeper.one_pass(HOUR)["submitted"] == 2


@pytest.mark.parametrize("written", [True, False])
def test_a_pass_cut_off_while_it_writes_the_sources_loses_and_doubles_none(keeper, monkeypatch, written):
    keeper.label()
    keeper.admit(1, seen=1)
    real = Store.put_new

    def cut(self, key, body, metadata=None):
        if written:
            real(self, key, body, metadata)
        raise KeyboardInterrupt
    monkeypatch.setattr(Store, "put_new", cut)
    with pytest.raises(KeyboardInterrupt):
        keeper.one_pass()
    monkeypatch.setattr(Store, "put_new", real)
    keeper.admit(4, 2, seen=0)                                               # taken before it, on the same sky
    files = keeper.files()
    keeper.one_pass()
    assert files.items() <= keeper.files().items()
    drawn = {str(p): catalogue.read_catalogue(p)[0] for p in keeper.supply.at.rglob("*.parquet")}
    everything = [s for rows in drawn.values() for s in rows]
    assert len(everything) == len({s["src_id"] for s in everything}) > 0
    for n in (1, 2, 4):
        (render,) = keeper.renders()[stem(n)]
        given = {s["src_id"] for path in render["--catalogue"] for s in drawn[path]}
        on = catalogue.place(keeper.supply.frame(render["--source"]), [s["ra"] for s in everything], [s["dec"] for s in everything])[2]
        assert {s["src_id"] for s, here in zip(everything, on) if here} <= given


def test_one_pass_runs_at_a_time_and_the_other_says_what_is_outstanding(keeper, monkeypatch):
    import contextlib

    @contextlib.contextmanager
    def connect(application_name):
        with contextlib.closing(keeper.route.duty.connect()) as conn:
            yield conn
    monkeypatch.setattr("rapidpipe.db.connection.connect", connect)
    monkeypatch.setattr(copies, "Supply", lambda: keeper.supply)
    keeper.label()
    keeper.admit(1)
    with products.only_pass(lambda: connect("a"), copies.WHO) as held:
        said = copies.work(Store("/nonexistent"), dry=False)
        assert held and said["nothing_done"] and said["backlog"] == 1 and not keeper.batch.jobs
    assert copies.work(Store("/nonexistent"), dry=False)["submitted"] == 1


def test_an_arrival_one_label_of_the_version_owes_is_owed_though_another_gives_it_no_injected_side(route, keeper):  # noqa: F811
    keeper.label("v2")
    route.move("v2")
    keeper.label("v3")
    keeper.sql("UPDATE runs r SET settings = jsonb_set(settings, '{reference,generations}', %s) FROM processing_versions v"
               " WHERE v.label = 'v3' AND r.id = v.run", ('{"rule": "doubling", "injected_at_second_pass": true}',))
    keeper.admit(1, label="v2")
    keeper.admit(1, 2, label="v3")
    assert [r["file_set"] for r in keeper.record.owed()] == [stem(1)]
    did = keeper.one_pass(dry=True)
    assert did[products.NO_SIDE] == did["backlog"] == did["would_submit"] == 1
