"""The route of a new version of the processing, on the real record: a candidate
made, given approved arrivals, worked beside the current label, made current or retired.

The duty, its database and its Batch are :mod:`tests.db.test_products_stuck`'s: real passes, the real
planner and snapshot. The candidate's dataset is given its science PSF as the duty's imports would.
"""

from __future__ import annotations

import contextlib
import json

import pytest

from rapidpipe.foundation import generations
from rapidpipe.vpo import products
from rapidpipe.vpo.store import Store
from tests.support.fakekafka import Admin
from tests.db import test_products_stuck as stuck
from tests.db.proof.fixture import CURRENT
from tests.db.test_products_doubling import stem as of_pass
from tests.db.test_products_stuck import BOUNDS, FID, SCA, duty, stem  # noqa: F401 (duty: a fixture)

IMAGE = ("d:2", "sha256:" + "b" * 64, "new-revision")
#: The image the duty's fixture makes the first label on.
FIRST_IMAGE = ("d:1", "sha256:0", "first-revision")
#: The duty's ``[topic]`` settings: a label's own topic, as the shipped file names it.
TOPIC = {"name": "{env}.internal.{label}", "partitions": 36, "partition_bytes": 1 << 30}


class Pipeline(stuck.Pipeline):
    """The stuck tests' planner, giving any dataset its PSF, and one other image to choose."""

    world = None
    finished = frozenset()                # (label, file set): images whose packet set is said to be made

    def states(self, version, stems, held, **how):
        """The real states, but for ``finished``: the fixture plays no reference, difference or packet container."""
        found = super().states(version, stems, held, **how)
        return {s: ("finished", None, stuck.SEEN, None) if (version["label"], s) in self.finished else v for s, v in found.items()}

    def setup(self, version, filters, dry):
        key = {"dataset": version["dataset"], "fid": FID, "sca": SCA, "kind": "science"}
        if not dry and not self.world.rows("SELECT 1 FROM psfs WHERE dataset = %s", (version["dataset"],)):
            self.world.job(version["run"], "import", {"psf": 1}, {"psfs": [{
                "psfid": version["run"], **key, "psf_set": None, "filename": "psf.fits", "checksum": "0" * 32, "status": 1}]},
                expects=[{"product": "psfs", "key": key, "binding": CURRENT}])
        return []

    def _bind(self, settings, body, record, was):
        """What the copied body names stands: the stores are tests/db/test_products_calibration.py's."""
        return body, record

    def _definition(self, settings, digest=None):
        """Each image under its own job definition and revision, as Batch has them; production's is ``IMAGE``."""
        return {None: IMAGE, IMAGE[1]: IMAGE, FIRST_IMAGE[1]: FIRST_IMAGE}[digest]


class Route:
    """The commands and passes on the duty's database."""

    def __init__(self, duty):  # noqa: F811
        self.duty, self.record, self.sql = duty, duty.record, duty.sql

        @contextlib.contextmanager
        def closing():
            """A connection closed with its block, as the duty's are: a pass opens several."""
            with contextlib.closing(duty.connect()) as conn:
                yield conn
        self.planner = Pipeline(closing, Store("/nonexistent"), "test", batch=duty.batch)
        self.planner.world = duty.world

    def one_pass(self, bounds: dict = BOUNDS, dry: bool = False) -> dict:
        return products.run(self.record, self.planner, bounds, dry=dry)

    def candidate(self, label: str = "v2", dry: bool = False, store: str = "flight-kept", **named) -> dict:
        return products.make_candidate(self.record, self.planner, label, store, "a test", "ben", dry, **named)

    def approve(self, *numbers: int, label: str = "v2", dry: bool = False, **by) -> dict:
        return products.approve_arrivals(self.record, label, "a test", "ben", dry,
                                         file_sets=[stem(n) for n in numbers], **by)

    def move(self, label: str = "v2", dry: bool = False) -> dict:
        return products.move_current(self.record, self.planner, {"topic": TOPIC}, label, "a test", "ben", dry, admin=Admin())

    def retire(self, label: str = "v2", dry: bool = False) -> dict:
        return products.retire_candidate(self.record, self.planner, label, "a test", "ben", dry)

    def arrive(self, n: int, delivered: str = "2026-12-14", rule: str = "process", mark: str = "process", program: int = 1) -> None:
        self.sql("INSERT INTO arrivals (file_set, delivered, catalogue_rows, filter, program, first_seen, baseline, kept_url,"
                 " mark, rule, rule_date, marked_at) VALUES (%s, %s, 1, 'F184', %s, %s::timestamptz + (%s::date - '2026-12-14'::date)"
                 " * interval '1 day', false, %s, %s, %s, '2026-12-20', now())",
                 (stem(n), delivered, program, stuck.SEEN, delivered, self.kept(n, delivered), mark, rule))

    def redeliver(self, n: int, delivered: str = "2026-12-18") -> None:
        self.arrive(n, delivered, products.LATER, "hold")

    @staticmethod
    def kept(n: int, delivered: str) -> str:
        return f"s3://kept/l2/{stem(n)}/{delivered.replace('-', '')}.fits.gz"

    def admitted(self, label: str) -> dict[str, str]:
        """The file sets admitted at a label, each with its delivery."""
        return {f: f"{d:%Y-%m-%d}" for f, d in self.sql("SELECT file_set, delivered FROM admissions WHERE label = %s", (label,))}

    def intakes(self, label: str) -> list[tuple]:
        """A label's intake jobs: ``(id, scope)``."""
        return self.sql("SELECT j.id, j.scope FROM jobs j JOIN processing_versions v ON v.run = j.run"
                        " WHERE v.label = %s AND j.stage = 'intake' ORDER BY j.id", (label,))

    def labels(self) -> dict[str, str]:
        return {label: "retired" if retired else "current" if since else "candidate" for label, since, retired in
                self.sql("SELECT label, current_since, retired_at FROM processing_versions")}

    def end_jobs(self) -> None:
        for job, *_ in self.sql("SELECT id FROM jobs WHERE state IN ('launched', 'running')"):
            self.duty.end(job, "ToolFailed: a test")


@pytest.fixture()
def route(duty):  # noqa: F811
    try:
        yield Route(duty)
    finally:
        duty.world.conn.rollback()
        duty.sql("DELETE FROM arrivals")


def body(route, label: str) -> tuple:
    ((settings, layers, revision, why),) = route.sql(
        "SELECT r.settings, r.layers, r.revision, r.why FROM runs r JOIN processing_versions v ON v.run = r.id WHERE v.label = %s", (label,))
    return settings, layers, revision, why


def test_a_candidate_differs_from_the_current_label_by_what_was_named_and_that_is_recorded(route, monkeypatch):
    monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])                    # the command runs in the image it names
    named = "reference.selection.max_frames=40"
    route.candidate("same")
    assert body(route, "same")[:1] == body(route, "v1")[:1] and "differs in: nothing" in body(route, "same")[3]
    current, same = route.record.current(), route.record.candidate()
    assert all(same[k] == current[k] for k in ("job_definition", "image_digest", "calibration"))
    route.retire("same")

    dry = route.candidate("v2", dry=True, image="production", sets=[named])
    assert dry["run"] is None and "v2" not in route.labels()
    made = route.candidate("v2", image="production", sets=[named])
    settings, layers, revision, why = body(route, "v2")
    was = json.loads(json.dumps(stuck.SETTINGS))
    was["reference"]["selection"]["max_frames"] = 40
    assert settings == was and revision == IMAGE[2] and layers["layers"][-1]["sets"] == [named]
    assert (made["job_definition"], made["image_digest"]) == IMAGE[:2]
    assert dry["differs"] == made["differs"] and len(made["differs"]) == 2
    ((recorded,),) = route.sql("SELECT why FROM processing_versions WHERE label = 'v2'")
    assert all(d in why and d in recorded for d in made["differs"])


def test_a_label_whose_layers_record_names_files_no_longer_shipped_is_copied_with_its_record(route, monkeypatch):
    """The names in a run's layers are a record: a candidate is copied from the stored body, and keeps them."""
    monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])                    # the command runs in the image it names
    record = {"settings_hash": "sha256:0", "layers": [
        {"layer": "base", "name": "foundation-thin.toml", "sha256": "0"},
        {"layer": "overlay", "name": "rally-kepler.toml", "sha256": "1"}]}
    route.sql("UPDATE runs SET layers = %s", (json.dumps(record),))
    route.candidate("same")
    assert body(route, "same")[:2] == (body(route, "v1")[0], record)
    route.retire("same")
    named = "reference.selection.max_frames=40"
    route.candidate("v2", image="production", sets=[named])
    settings, layers, *_ = body(route, "v2")
    assert settings["reference"]["selection"]["max_frames"] == 40
    assert layers["layers"][:-1] == record["layers"] and layers["layers"][-1]["sets"] == [named]


def test_a_set_is_refused_naming_its_key_and_the_image_unless_the_candidates_image_ships_the_key(route, monkeypatch):
    new, gone = "intake.jump_grow=1", "difference.a_key_no_base_has=2"
    route.sql("UPDATE runs SET settings = jsonb_set(settings, '{difference,a_key_no_base_has}', '1')")
    assert "jump_grow" not in body(route, "v1")[0].get("intake", {})         # the body predates the key; this code's base has it
    monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])                    # the command runs in the newer image
    for dry in (True, False):
        with pytest.raises(ValueError, match=r"intake\.jump_grow.*sha256:0 \(d:1"):    # v1's image, built from other code
            route.candidate(dry=dry, sets=[new])
        with pytest.raises(ValueError, match=rf"difference\.a_key_no_base_has.*{IMAGE[1][:19]} \(d:2"):
            route.candidate(dry=dry, image="production", sets=[gone])       # in the copied body, in no base
    monkeypatch.delenv("RAPID_SOURCE_REVISION")                              # a command that cannot say what it runs in
    with pytest.raises(ValueError, match=r"intake\.jump_grow"):
        route.candidate(image="production", sets=[new])
    assert route.labels() == {"v1": "current"} and route.sql("SELECT count(*) FROM runs WHERE dataset = 'v2'") == [(0,)]
    monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])
    assert "intake.jump_grow: (absent) -> 1" in route.candidate(image="production", sets=[new])["differs"]
    assert body(route, "v2")[0]["intake"] == {"jump_grow": 1}


def test_a_candidate_has_the_reference_rule_it_is_made_with_on_both_sides_and_once_without_it(route, monkeypatch):
    monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])                    # the command runs in the image it names
    sets = ['reference.generations.rule="doubling"']
    for label, named, rule in (("v2", {"sets": sets}, "doubling"), ("v3", {}, "once")):
        made = route.candidate(label, image="production", injected="2", **named)
        bodies = route.sql("SELECT r.settings FROM processing_versions v JOIN runs r ON r.id IN (v.run, v.injected_run) WHERE v.label = %s",
                           (label,))
        assert [generations.rule_of(b) for b, in bodies] == [rule, rule]
        assert any("reference.generations" in d for d in made["differs"]) == (rule == "doubling")
        assert products.doubling(route.record.candidate()) == (rule == "doubling")
        route.retire(label)


def test_each_labels_jobs_write_under_its_own_name_in_its_own_store_and_its_expiring_twin(route):
    route.arrive(1)
    route.one_pass()
    wrote = {}

    def roots(run: int) -> set[tuple]:
        given = [{e["name"]: e["value"] for e in b["container"]["environment"]}
                 for job, in route.sql("SELECT id FROM jobs WHERE run = %s", (run,)) for b in route.duty.batch.of(job)]
        return {(e["RAPIDPIPE_OUTPUTS_ROOT"], e.get("RAPIDPIPE_EXPIRING_ROOT")) for e in given}
    wrote["v1"] = roots(route.record.current()["run"])
    for store in products.STORES:
        label = f"in-{store}"
        route.candidate(label, store=store)
        route.approve(1, label=label)
        wrote[label] = roots(route.one_pass()["candidate"]["run"])
        route.end_jobs()
        route.retire(label)
    assert wrote == {"v1": {("s3://flight-kept/v1", "s3://flight-expiring/v1")},
                     "in-flight-kept": {("s3://flight-kept/in-flight-kept", "s3://flight-expiring/in-flight-kept")},
                     "in-other-kept": {("s3://other-kept/in-other-kept", "s3://other-expiring/in-other-kept")},
                     "in-flight-expiring": {("s3://flight-expiring/in-flight-expiring", None)},
                     "in-other-expiring": {("s3://other-expiring/in-other-expiring", None)}}
    for label, store in (("v1/under", "flight-kept"), ("l2", "flight-kept"), ("v3", "archive")):
        with pytest.raises(ValueError):                 # under another's root, among the SOC's copies, in no working store
            route.candidate(label, store=store)


def test_a_candidate_whose_command_was_cut_off_is_completed_by_the_same_command_and_by_no_other(route, monkeypatch):
    with monkeypatch.context() as patched:
        patched.setattr(route.record, "make_candidate", lambda *a: (_ for _ in ()).throw(stuck.Killed()))
        with pytest.raises(stuck.Killed):
            route.candidate("v2", image="production")
    assert "v2" not in route.labels()
    with pytest.raises(ValueError, match="other settings"):
        route.candidate("v2")
    route.candidate("v2", image="production")
    assert route.labels()["v2"] == "candidate"
    assert route.sql("SELECT count(*) FROM runs WHERE dataset = 'v2'") == [(1,)]


def test_an_approved_arrival_is_admitted_at_the_candidates_run_and_an_unapproved_one_is_not(route):
    route.arrive(1), route.arrive(2)
    route.candidate()
    did = route.one_pass()
    assert route.admitted("v2") == {} and did["admitted"] == 2 and route.intakes("v2") == []
    assert route.approve(1, dry=True)["approved"] == 1 and route.one_pass()["candidate"].get("admitted") is None
    assert route.approve(1) == {"label": "v2", "run": route.record.candidate()["run"], "dry": False, "approved": 1,
                                "already": 0, "left": {}}
    did = route.one_pass()["candidate"]
    assert list(route.admitted("v2")) == [stem(1)] and did["submitted"]["intake"] == 1 and did["backlog"] == 1
    assert len(route.admitted("v1")) == 2
    again = route.one_pass()
    assert stuck.submitted(again) == again["admitted"] == 0
    assert stuck.submitted(again["candidate"]) == again["candidate"]["admitted"] == 0
    assert route.approve(1)["already"] == 1


def test_a_pass_given_a_part_of_a_candidates_batch_makes_intakes_alone_and_says_no_clock_of_its_own(route, monkeypatch):
    """The batch's last intake ends between the duty's read of those awaited and the planner's: nothing is planned from
    that image alone, and the pass after plans the whole batch from the replay's first step."""
    passes = {p: of_pass(p) for p in (1, 2, 3)}                 # three passes of one tile, a day apart
    for name in passes.values():
        route.sql("INSERT INTO arrivals (file_set, delivered, catalogue_rows, filter, program, first_seen, baseline, kept_url, mark,"
                  " rule, rule_date, marked_at) VALUES (%s, '2026-12-14', 1, 'F184', 1, %s, false, %s, 'process', 'process',"
                  " '2026-12-20', now())", (name, stuck.SEEN, f"s3://kept/{name}.fits.gz"))
    route.candidate()
    run = route.record.candidate()["run"]
    route.sql("UPDATE runs SET settings = jsonb_set(settings, '{reference,generations}', %s) WHERE id = %s",
              (json.dumps({"rule": "doubling", "replay_step_days": 1.0}), run))
    products.approve_arrivals(route.record, "v2", "a test", "ben", False, file_sets=list(passes.values()))
    route.one_pass()
    intakes = {scope["file"]: job for job, scope in route.intakes("v2")}

    def take(p: int) -> None:
        route.duty.take_in(intakes[passes[p]])
        route.sql("UPDATE l2files SET mjdobs = %s WHERE job = %s", (61000 + p, intakes[passes[p]]))

    def planned() -> list[tuple]:
        return route.sql("SELECT stage, (scope->>'clock')::float8 FROM jobs WHERE run = %s AND stage NOT IN ('intake', 'import')", (run,))
    take(1), take(2)
    read = type(route.planner).awaiting_intake

    def read_then_ended(self, version, stems):
        awaited = read(self, version, stems)
        if awaited and version["label"] == "v2":
            take(3)
        return awaited
    monkeypatch.setattr(type(route.planner), "awaiting_intake", read_then_ended)
    did = route.one_pass()["candidate"]
    assert planned() == [] and did["replay"]["clock"] is None and not did["replay"]["present"]
    route.one_pass()
    assert planned() == [("reference", 61002.0)]                # of pass 1, at the end of the first step


def test_approval_is_by_rule_program_and_file_set_together_and_leaves_what_a_rule_holds(route):
    route.arrive(1, program=5), route.arrive(2, program=6)
    route.arrive(3, rule="november-cut", mark="hold", program=5)
    route.candidate()

    def by(**selection):
        return products.approve_arrivals(route.record, "v2", "why", "ben", True, **selection)
    did = by(programs=[5])
    assert did["approved"] == 1 and did["left"] == {"held by november-cut": 1}
    assert by(programs=[5, 6])["approved"] == 2 and by(rules=["process"], programs=[6])["approved"] == 1
    for nothing in ({}, {"programs": [7]}):
        with pytest.raises(ValueError):
            by(**nothing)


def test_approval_is_refused_for_the_current_label_and_for_one_that_is_not_the_candidate(route):
    route.arrive(1)
    for label in ("v1", "v2"):
        with pytest.raises(ValueError):
            route.approve(1, label=label)
    assert route.sql("SELECT approved_for FROM arrivals") == [([],)]


def test_the_approval_cut_after_its_reason_is_written_has_approved_nothing_and_is_completed_by_running_it_again(route, monkeypatch):
    route.arrive(1), route.arrive(2)
    route.candidate()
    with monkeypatch.context() as patched:
        patched.setattr(route.record, "approve", lambda *a: (_ for _ in ()).throw(stuck.Killed()))
        with pytest.raises(stuck.Killed):
            route.approve(1, 2)
    route.one_pass()
    assert route.admitted("v2") == {}
    assert route.approve(1, 2)["approved"] == 2
    route.one_pass()
    assert len(route.admitted("v2")) == 2


def test_an_approval_for_a_later_label_leaves_an_earlier_ones_as_it_was(route):
    route.arrive(1)
    route.candidate("v2"), route.approve(1), route.retire("v2")
    route.candidate("v3"), route.approve(1, label="v3")
    assert route.sql("SELECT approved_for FROM arrivals") == [(["v2", "v3"],)]


def test_a_redelivery_approved_is_admitted_once_at_that_delivery_and_its_intake_reads_its_copy(route, monkeypatch):
    monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])
    route.arrive(1)
    route.one_pass()
    route.redeliver(1)
    assert route.one_pass()["admitted"] == 0
    route.candidate(image="production")
    did = products.approve_arrivals(route.record, "v2", "why", "ben", False,
                                    rules=[products.LATER], file_sets=[stem(1)])
    assert did["approved"] == 1
    with pytest.raises(ValueError, match="another delivery"):               # an overlapping approval, before any pass
        route.approve(1)
    route.one_pass()
    assert route.admitted("v2") == {stem(1): "2026-12-18"} and route.admitted("v1") == {stem(1): "2026-12-14"}
    ((job, scope),) = route.intakes("v2")
    assert scope["source"] == route.kept(1, "2026-12-18")
    with pytest.raises(ValueError, match="another delivery"):               # and one after
        route.approve(1)

    route.end_jobs()
    route.move()                                                            # the first delivery is still marked process
    did = route.one_pass()
    assert did["label"] == "v2" and did["admitted"] == 0 and len(route.intakes("v2")) == 1
    assert route.admitted("v2") == {stem(1): "2026-12-18"}


def test_a_redelivery_approved_and_not_yet_admitted_when_the_marker_moves_is_still_the_one_admitted(route):
    route.arrive(1)
    route.redeliver(1)
    route.candidate()
    products.approve_arrivals(route.record, "v2", "why", "ben", False, rules=[products.LATER])
    route.move()
    route.one_pass()
    assert route.admitted("v2") == {stem(1): "2026-12-18"}


def test_a_chosen_redelivery_is_carried_from_label_to_label_and_each_label_owes_that_delivery_alone(route, monkeypatch):
    monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])                    # each label's image reads the copy its scope names
    first, later, last = "2026-12-14", "2026-12-18", "2026-12-19"
    chosen = {stem(1): later, stem(2): first}
    route.arrive(1), route.arrive(2)
    route.redeliver(1, later), route.redeliver(2, later)                     # file set 2's is approved by nobody

    def owed(label):
        """What the label owes by ``current --dry``, then by the pass after the marker moved, which must agree."""
        dry = route.move(label, dry=True)["unfinished"]
        route.move(label)
        did = route.one_pass()
        assert did["label"] == label and route.admitted(label) == chosen
        assert dry["backlog"] == did["backlog"] == 2 and dry["states"]["not admitted"] == did["admitted"] == 2
        assert did["states"]["not admitted"] == 0
        route.planner.finished = {(label, stem(1)), (label, stem(2))}
        did = route.one_pass()
        assert did["states"]["finished"] == 2 and did["backlog"] == 0 and did["oldest_hours"] is None
        again = route.one_pass()
        assert again["admitted"] == stuck.submitted(again) == 0 and again["backlog"] == 0

    route.candidate(image="production")
    route.approve(1, rules=[products.LATER])
    owed("v2")                                                               # moved before its chosen delivery was admitted

    route.redeliver(1, last)
    route.candidate("other", image="production")                             # a candidate given another choice, and retired
    route.approve(1, label="other", rules=[products.LATER])
    assert route.sql("SELECT delivered::date::text FROM arrivals WHERE 'other' = ANY (approved_for)") == [(last,)]
    route.retire("other")

    route.end_jobs()
    route.candidate("v3", image="production")                                # approved for nothing, and made current
    owed("v3")
    assert sorted(route.sql("SELECT label, file_set, delivered::date::text FROM admissions")) == sorted(
        (label, f, d) for label in ("v2", "v3") for f, d in chosen.items())  # no other delivery, at any label


def test_a_first_delivery_approved_and_since_held_is_carried_to_no_later_label_and_an_approved_later_delivery_still_is(route):
    later = "2026-12-18"
    route.arrive(1, program=5), route.arrive(2, program=5)
    route.arrive(2, later, products.LATER, "hold", program=5)
    route.candidate()
    route.approve(1)                                                         # a first delivery, approved while marked process
    route.approve(2, rules=[products.LATER])                                 # a later delivery, a person's choice
    route.move()
    route.sql("UPDATE arrivals SET mark = 'hold', rule = 'a-hold-written-since', marked_at = now()")   # a hold rule over all three
    route.candidate("v3")
    asked = route.approve(label="v3", dry=True, programs=[5])                # through the current label's choice
    assert asked["approved"] == 1 and asked["left"] == {"held by a-hold-written-since": 2}
    assert route.move("v3", dry=True)["unfinished"]["backlog"] == 1
    route.move("v3")
    assert route.sql("SELECT file_set, delivered::date::text FROM arrivals WHERE 'v3' = ANY (approved_for)") == [(stem(2), later)]
    did = route.one_pass()
    assert did["label"] == "v3" and did["backlog"] == 1 and route.admitted("v3") == {stem(2): later}


def test_a_candidate_approved_with_no_rule_named_is_given_the_current_labels_choice_of_delivery(route, monkeypatch):
    monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])
    later = "2026-12-18"
    route.arrive(1, program=5), route.arrive(1, later, products.LATER, "hold", program=5)
    route.candidate(image="production")
    route.approve(1, rules=[products.LATER])
    route.move()
    route.candidate("v3", image="production")
    kept = route.approve(label="v3", dry=True, rules=["process"])            # the first delivery alone was asked for
    assert kept["approved"] == 0 and kept["left"] == {products.OTHER: 1}
    assert route.approve(label="v3", programs=[5]) == {"label": "v3", "run": route.record.candidate()["run"], "dry": False,
                                                       "approved": 1, "already": 0, "left": {}}
    assert route.sql("SELECT delivered::date::text FROM arrivals WHERE 'v3' = ANY (approved_for)") == [(later,)]
    route.one_pass()
    assert route.admitted("v3") == {stem(1): later}


def test_an_image_of_several_copies_is_held_with_the_reason_where_the_labels_image_cannot_be_told_which(route):
    route.arrive(1), route.arrive(2)
    route.redeliver(1)
    did = route.one_pass()
    ((_, scope),) = route.intakes("v1")
    assert scope["file"] == stem(2) and "source" not in scope and did["states"]["waiting"] == 1
    assert route.duty.states()[stem(1)] == ("waiting", products.SEVERAL)
    assert stuck.submitted(route.one_pass()) == 0
    route.duty.take_in(route.intakes("v1")[0][0])                           # the rest go on without it
    assert route.one_pass()["submitted"]["reference"] == 1


def test_an_intake_is_not_repeated_where_it_could_read_another_copy_than_the_one_chosen(route):
    route.arrive(1)
    route.one_pass()
    ((job, _),) = route.intakes("v1")
    route.duty.end(job, "ResponseStreamingError: Connection broken")
    route.duty.age(job)
    route.redeliver(1)
    assert route.one_pass()["retried"] == []


def test_the_marker_moves_in_one_step_leaving_one_current_label_and_new_arrivals_go_to_it(route):
    route.arrive(1), route.arrive(2)
    route.candidate()
    route.approve(1)
    route.one_pass()
    route.end_jobs()
    dry = route.move(dry=True)
    assert dry["retired"] == "v1" and dry["unfinished"]["backlog"] == 2 and route.labels() == {"v1": "current", "v2": "candidate"}
    route.move()
    assert route.labels() == {"v1": "retired", "v2": "current"}
    assert route.duty.sql("SELECT state FROM admissions WHERE label = 'v1'") == [("failed",), ("failed",)]  # as the jobs ended
    kept = route.sql("SELECT * FROM admissions WHERE label = 'v1' ORDER BY file_set")
    route.arrive(3)
    did = route.one_pass()
    assert did["label"] == "v2" and did["admitted"] == 2 and "candidate" not in did
    assert set(route.admitted("v2")) == {stem(1), stem(2), stem(3)}
    assert route.sql("SELECT * FROM admissions WHERE label = 'v1' ORDER BY file_set") == kept
    assert len(route.intakes("v1")) == 2


def test_a_marker_move_cut_off_has_carried_no_choice_and_moved_no_marker_and_run_again_does_both(route, monkeypatch):
    later = "2026-12-18"
    route.arrive(1), route.redeliver(1, later)
    route.candidate()
    route.approve(1, rules=[products.LATER])                                 # the current label's choice: the later delivery
    route.move()
    route.candidate("v3")
    with monkeypatch.context() as patched:                                   # cut after the carry, before the marker
        patched.setattr(route.record, "_write", lambda *a: (_ for _ in ()).throw(stuck.Killed()))
        with pytest.raises(stuck.Killed):
            route.move("v3")
    route.record.conn.rollback()                                             # the command's connection went with it
    assert route.sql("SELECT count(*) FROM arrivals WHERE 'v3' = ANY (approved_for)") == [(0,)]
    assert route.labels() == {"v1": "retired", "v2": "current", "v3": "candidate"}
    route.move("v3")
    assert route.sql("SELECT delivered::date::text FROM arrivals WHERE 'v3' = ANY (approved_for)") == [(later,)]
    assert route.labels() == {"v1": "retired", "v2": "retired", "v3": "current"}


def test_the_marker_does_not_move_while_the_old_label_has_a_job_or_when_a_label_is_not_as_read(route):
    route.arrive(1)
    route.candidate()
    route.one_pass()
    with pytest.raises(ValueError, match="1 jobs"):
        route.move()
    route.end_jobs()
    ((job, _),) = route.intakes("v1")
    route.duty.batch.of(job)[0]["status"] = "RUNNABLE"                       # Batch is repeating it
    with pytest.raises(ValueError, match="1 jobs"):
        route.move()
    route.duty.batch.of(job)[0]["status"] = "FAILED"
    with pytest.raises(ValueError):
        route.record.move("v1", "nobody", "a test", None)                        # its second statement finds no candidate
    assert route.labels() == {"v1": "current", "v2": "candidate"}


def test_a_retired_candidate_is_worked_no_more_and_its_rows_stay(route):
    route.arrive(1), route.arrive(2)
    route.candidate()
    route.approve(1)
    route.one_pass()
    with pytest.raises(ValueError, match="jobs"):
        route.retire()
    route.end_jobs()
    route.retire()
    assert route.labels() == {"v1": "current", "v2": "retired"}
    kept, jobs = route.sql("SELECT * FROM admissions WHERE label = 'v2'"), len(route.intakes("v2"))
    assert kept[0][4] == "failed"                                            # what its last job did is recorded
    assert "candidate" not in route.one_pass()
    assert route.sql("SELECT * FROM admissions WHERE label = 'v2'") == kept and len(route.intakes("v2")) == jobs == 1


def test_a_candidates_run_may_be_named_to_retry_and_a_stopped_one_holds_up_nothing(route):
    route.arrive(1)
    route.candidate()
    route.approve(1)
    route.one_pass()
    run = route.record.candidate()["run"]
    ((job, _),) = route.intakes("v2")
    route.duty.end(job, "ResponseStreamingError: Connection broken")
    done = products.retry_run(route.record, route.planner, BOUNDS, run, None, dry=True)
    assert [j["job"] for j in done["retried"]] == [job]
    route.sql("UPDATE runs SET stopped = now(), stopped_by = 'test', stopped_why = 'test' WHERE id = %s", (run,))
    route.arrive(2)
    did = route.one_pass()
    assert did["admitted"] == 1 and did["candidate"]["stopped"] and "submitted" not in did["candidate"]


def test_from_an_empty_store_the_first_label_admits_a_candidate_follows_and_an_unchanged_pass_does_nothing(route):
    first, run = "a-first-label", route.record.current()["run"]
    route.sql("DELETE FROM processing_versions")
    route.planner.make = lambda settings, dry: {"label": settings["label"], "run": run, "why": "first", "job_definition": "d:1",
                                           "image_digest": "sha256:0", "calibration": {}, "store": "flight-kept"}
    settings = {**BOUNDS, "label": first}
    assert route.one_pass(settings)["label"] == first and route.labels() == {first: "current"}
    route.arrive(1)
    assert route.one_pass(settings)["admitted"] == 1
    route.candidate("a-second")
    did = route.one_pass(settings)
    assert did["admitted"] == stuck.submitted(did) == 0 and did["candidate"]["run"] and "submitted" not in did["candidate"]
    assert route.sql("SELECT DISTINCT label FROM admissions") == [(first,)]
