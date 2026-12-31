"""A label's image replaced in place, on the operator's declaration that the new one is equivalent.

On the real record, planner and send boundary, with Batch as :mod:`tests.db.test_products_stuck` has
it; a job's container is played from its start, where it records the digest of the image it runs. One
test a contract:

1. a job submitted after the replacement runs on the new image's job definition and records the new
   digest, one submitted before keeps the old, and nothing made before is made again;
2. the label's row differs by the image, the job definition and the ``why``, which gains who, when, the
   declaration and the digest replaced; its run's row differs by nothing; a dry run changes nothing;
3. an image sent to the label's topic before is sent there once in all, a packet set made after included;
4. an image not known to read the kept copies the label notes, or its second root, is refused by name,
   and any other is taken;
5. a copy of the label, and a ``--set`` on it, go by the label's image and not by the one it was made
   with, and an image replaced is still known for what it reads.
"""

from __future__ import annotations

import re

import pytest
from psycopg2.extras import Json

from rapidpipe.foundation import local, publish_kafka
from rapidpipe.vpo import products
from tests.db.test_products_route import FIRST_IMAGE, IMAGE, body, route  # noqa: F401 (route: a fixture)
from tests.db.test_products_stuck import duty, stem  # noqa: F401 (duty: a fixture)
from tests.db.test_send_once import SIDS, Producer, Sets

WHY = "only the upload changed: read in the commits between the two"
OLD, NEW = FIRST_IMAGE[1], IMAGE[1]


@pytest.fixture(autouse=True)
def in_the_new_image(monkeypatch):
    """The command runs in production's image, the new one."""
    monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])


def replace(route, label: str = "v1", image: str = "production", dry: bool = False) -> dict:  # noqa: F811
    return products.replace_image(route.record, route.planner, label, image, WHY, "ben", dry)


def rows(route, label: str) -> tuple[dict, dict]:  # noqa: F811
    """The label's row and its run's, whole."""
    ((version, run),) = route.sql("SELECT to_jsonb(v), to_jsonb(r) FROM processing_versions v JOIN runs r ON r.id = v.run"
                                  " WHERE v.label = %s", (label,))
    return version, run


def jobs(route, label: str) -> list[tuple]:  # noqa: F811
    """The label's jobs but its imports: ``(id, stage, the digest recorded)``."""
    return route.sql("SELECT j.id, j.stage, j.image_digest FROM jobs j JOIN processing_versions v ON v.run = j.run"
                     " WHERE v.label = %s AND j.stage <> 'import' ORDER BY j.id", (label,))


def start(route, monkeypatch, job: int) -> None:  # noqa: F811
    """The job's container starts, on the image of the definition Batch was given for it."""
    (held,) = route.duty.batch.of(job)
    monkeypatch.setenv("RAPID_IMAGE_DIGEST", {FIRST_IMAGE[0]: OLD, IMAGE[0]: NEW}[held["jobDefinition"]])
    ((run,),) = route.sql("SELECT run FROM jobs WHERE id = %s", (job,))
    local._start(route.duty.world.conn, job, run, lambda exc: 70)


@pytest.mark.parametrize("label", ["v1", "v2"])
def test_later_jobs_run_and_record_the_new_image_earlier_ones_keep_theirs_and_nothing_is_made_again(route, monkeypatch, label):  # noqa: F811
    route.arrive(1)
    if label == "v2":
        route.candidate()
        route.approve(1)
    route.one_pass()
    ((before, _, _),) = jobs(route, label)
    other = {"v1": None, "v2": rows(route, "v1")}[label]
    replace(route, label)
    start(route, monkeypatch, before)                                        # in Batch's queue across the replacement
    route.duty.take_in(before)
    route.one_pass()
    made = jobs(route, label)
    assert [(stage, digest) for _, stage, digest in made] == [("intake", OLD), ("reference", None)]
    start(route, monkeypatch, made[1][0])
    assert jobs(route, label) == [(before, "intake", OLD), (made[1][0], "reference", NEW)]
    if other:                                                                # the current label is not the candidate's
        assert rows(route, "v1") == other
        assert {b["jobDefinition"] for j, *_ in jobs(route, "v1") for b in route.duty.batch.of(j)} == {FIRST_IMAGE[0]}


def test_the_row_changes_by_the_image_and_the_declaration_alone_and_the_run_by_nothing(route):  # noqa: F811
    route.sql("UPDATE processing_versions SET topic = 'T'")
    version, run = rows(route, "v1")
    dry = replace(route, dry=True)
    assert rows(route, "v1") == (version, run)
    did = replace(route)
    assert {**did, "dry": True} == dry and did["replaced"] == {"job_definition": FIRST_IMAGE[0], "image_digest": OLD}
    after, run_after = rows(route, "v1")
    assert run_after == run
    assert {k for k in version if after[k] != version[k]} == {"image_digest", "job_definition", "why"}
    assert (after["job_definition"], after["image_digest"]) == IMAGE[:2]
    was, said = after["why"].rsplit("\n", 1)
    assert was == version["why"]
    assert WHY in said and re.search(r" by ben at \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ: ", said) and f"in place of {OLD} (" in said


def test_an_image_sent_before_the_replacement_is_sent_to_the_topic_once_in_all(route, monkeypatch):  # noqa: F811
    monkeypatch.setattr(publish_kafka, "set_index", lambda conn, job: [])
    monkeypatch.setattr(publish_kafka, "messages", lambda index: [(sid, b"an alert") for sid in SIDS])
    sets, producer, run = Sets(route.duty.connect), Producer(), route.duty.run_id
    route.sql("UPDATE processing_versions SET topic = 'T'")
    route.sql("UPDATE runs SET settings = settings || '{\"kafka\": {}}'")
    before = sets.packet_set(run, "x")
    assert sets.last_act(before, producer, monkeypatch)["packets"] == len(SIDS)
    replace(route)
    assert sets.last_act(before, producer, monkeypatch)["already_sent"] == before       # the same set, decided again
    after = sets.packet_set(run, "x")                                                   # and one made on the new image
    assert sets.last_act(after, producer, monkeypatch) == {"job": after, "already_sent": before, "topic": "T"}
    assert sets.sweep(run, producer)["sets"] == [] and producer.sets("T") == [before]
    new = sets.packet_set(run, "y", expid=2)                                            # an image never sent still goes, once
    assert sets.last_act(new, producer, monkeypatch)["topic"] == "T" and sets.sweep(run, producer)["sets"] == []
    assert producer.sets("T") == [before, new] and len(producer.sent) == 2 * len(SIDS)


@pytest.mark.parametrize("note, store, unread", [
    ("either", "flight-expiring", ["the kept copies"]),
    ("named", "flight-expiring", ["the kept copies"]),
    (None, "flight-kept", ["the second root"]),
    ("either", "flight-kept", ["the kept copies", "the second root"]),
    (None, "flight-expiring", [])])
def test_an_image_not_known_to_read_what_the_row_shows_is_refused_by_name_and_any_other_is_taken(
        route, monkeypatch, note, store, unread):  # noqa: F811
    route.sql("UPDATE processing_versions SET store = %s, calibration = calibration || %s",
              (store, Json({"kept_copy": note} if note else {})))
    monkeypatch.setenv("RAPID_SOURCE_REVISION", "other-code")                 # the image named is not the command's own
    was = rows(route, "v1")
    if unread:
        with pytest.raises(ValueError) as refused:
            replace(route)
        assert [what for what in ("the kept copies", "the second root") if what in str(refused.value)] == unread
        assert rows(route, "v1") == was
        monkeypatch.setenv("RAPID_SOURCE_REVISION", IMAGE[2])                 # run in that image, it is known to read both
    replace(route)
    assert rows(route, "v1")[0]["image_digest"] == NEW
    assert rows(route, "v1")[0]["calibration"] == was[0]["calibration"]


def test_a_label_already_on_the_image_a_closed_one_and_an_unknown_one_are_refused(route):  # noqa: F811
    route.candidate()
    route.retire()
    replace(route)
    was = rows(route, "v1"), rows(route, "v2")
    for label in ("v1", "v2", "v9"):
        with pytest.raises(ValueError):
            replace(route, label)
    assert (rows(route, "v1"), rows(route, "v2")) == was


def test_a_copy_goes_by_the_labels_image_and_an_image_replaced_is_known_for_what_it_reads(route, monkeypatch):  # noqa: F811
    named = "reference.selection.max_frames=40"
    route.sql("UPDATE processing_versions SET store = 'flight-expiring', calibration = calibration || '{\"kept_copy\": \"either\"}'")
    replace(route)
    route.candidate("same", sets=[named])                                     # the command runs in the label's image
    assert body(route, "same")[2] == IMAGE[2] and rows(route, "same")[0]["image_digest"] == NEW
    route.retire("same")
    monkeypatch.setenv("RAPID_SOURCE_REVISION", FIRST_IMAGE[2])               # in the one replaced, which the run still names
    with pytest.raises(ValueError, match="--set"):
        route.candidate("other", sets=[named])

    monkeypatch.setenv("RAPID_SOURCE_REVISION", "later-code")
    route.candidate("back", image=OLD)
    assert rows(route, "back")[0]["calibration"]["kept_copy"] == "either"
    replace(route, "v1", image=OLD)
    assert rows(route, "v1")[0]["image_digest"] == OLD
