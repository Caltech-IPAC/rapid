"""An image's alerts go to a topic once, and a version label says where.

The send boundary (:func:`rapidpipe.foundation.publish_kafka.deliver`), the sweep and the copy against
the schema, with a producer that records what it is sent; a packet set here is its job rows (the
intake that read the file set, the difference, the packet job and its open binding), and its
messages are stand-ins, since what a message holds is the unit tests'. One test a contract:

1. once per file set and topic, by any path, and one of two senders at the same moment;
2. a reprocess to the same topic sends nothing for an image sent there, a later arrival once, and
   a new topic everything once;
3. a candidate's run and one whose ``[kafka] send`` is false send nothing by themselves, a copy of
   the latter is refused, and a candidate's sets go out by a person's copy;
4. the marker's move gives the label its topic: one of its own, a named one or none, made where
   the cluster lacks it; a first label has none;
5. a copy is recorded as any send;
6. a held set is unsent and unrecorded, and is sent once when the gate's answer changes;
7. a send cut off after its claim is finished once, when its container has ended and not before;
   one cut off after the acknowledgements repeats its messages under the same identity.
8. a pass of the products duty says the current label's topic or ``none`` and how many of its sets are
   unsent, those cut off and those never claimed counted apart, and goes on where the record's table
   is missing;
9. a cut-off claim whose own set is no longer official is counted and named with its reason, is not
   taken over, and its sender's failure names the row a person deletes.
"""

from __future__ import annotations

import contextlib
import threading
import types

import pytest
from kafka.errors import TopicAuthorizationFailedError
from psycopg2.extras import Json

from rapidpipe.cli import main as cli
from rapidpipe.foundation import publish_kafka
from rapidpipe.vpo import products
from tests.db.foundation_helpers import register_datasets
from tests.db.test_products_route import BOUNDS, TOPIC, route  # noqa: F401 (route: a fixture)
from tests.db.test_products_stuck import duty, stem  # noqa: F401 (duty: a fixture)
from tests.support.fakekafka import Admin

SIDS = (1, 2)
FATAL = 1 << 13          # the usable-fraction bit, which the gate holds a set on


class Producer:
    """Records each message's topic and identity; every acknowledgement is partition 0."""

    def __init__(self, flushing=None):
        self.sent, self.flushing = [], flushing

    def send(self, topic, key, value, headers):
        self.sent.append((topic, *publish_kafka.identity(headers)))
        offset = len(self.sent)
        return types.SimpleNamespace(get=lambda timeout: types.SimpleNamespace(partition=0, offset=offset))

    def flush(self, timeout):
        if self.flushing is not None:
            self.flushing()

    def close(self, timeout=None):
        pass

    def sets(self, topic: str) -> list[int]:
        """The packet sets sent to ``topic``, one entry a send of the whole set."""
        return [job for to, job, sid in self.sent if to == topic and sid == SIDS[0]]


class Sets:
    """Runs, version labels and packet sets as rows."""

    def __init__(self, connect):
        self.connect, self.conn = connect, connect()

    def sql(self, text: str, params: tuple = ()) -> list[tuple]:
        with self.conn.cursor() as cur:
            cur.execute(text, params)
            rows = cur.fetchall() if cur.description else []
        self.conn.commit()
        return rows

    def run(self, dataset: str, label: str | None = None, state: str = "current", topic: str | None = None,
            settings: dict | None = None) -> int:
        """A run of ``dataset``; with ``label``, that version label's, ``current``, ``candidate`` or ``retired``."""
        register_datasets(self.conn, dataset)
        ((run,),) = self.sql("INSERT INTO runs (who, why, revision, settings, survey, dataset) VALUES ('t', 't', 'r', %s, %s, %s)"
                             " RETURNING id", (Json(settings or {"kafka": {}}), dataset, dataset))
        if label:
            self.sql("INSERT INTO processing_versions (label, run, made_by, why, current_since, retired_at, topic) VALUES"
                     " (%s, %s, 't', 't', CASE WHEN %s THEN now() END, CASE WHEN %s THEN now() END, %s)",
                     (label, run, state != "candidate", state == "retired", topic))
        return run

    def packet_set(self, run: int, file_set: str, expid: int = 1, ended: str = "2 days", bits: int = 0) -> int:
        """An official packet set of ``file_set`` in ``run``: its intake, difference and packet jobs, the packet
        job ended ``ended`` ago; ``bits`` are its difference's ``infobitssci``."""
        ((dataset,),) = self.sql("SELECT dataset FROM runs WHERE id = %s", (run,))
        scope = {"expid": expid, "sca": 1, "fid": 1}
        key = Json({"dataset": dataset, **scope})

        def job(stage: str, scoped: dict) -> int:
            return self.sql("INSERT INTO jobs (run, stage, scope, state, published_attempt, manifest, ended) VALUES"
                            " (%s, %s, %s, 'published', 1, '{}', now() - %s::interval) RETURNING id",
                            (run, stage, Json(scoped), ended))[0][0]
        intake, difference, packet = job("intake", {"dataset": dataset, "file": file_set, "expid": expid}), job(
            "difference", scope), job("packet", scope)
        for of, product, source in ((difference, "l2files", intake), (packet, "sources", difference)):
            self.sql("INSERT INTO job_inputs (job, kind, product, key, source_job) VALUES (%s, 'input', %s, %s, %s)",
                     (of, product, key, source))
        corners = [f"{a}{n}" for n in range(5) for a in ("ra", "dec")]
        self.sql("INSERT INTO diffimages (job, dataset, expid, sca, fid, field, " + ", ".join(corners) + ", infobitssci,"
                 " infobitsref, filename) VALUES (%s, %s, %s, 1, 1, 1, " + ", ".join(["0"] * len(corners)) + ", %s, 0, 'f')",
                 (difference, dataset, expid, bits))
        self.sql("UPDATE official SET closed_group = 2, closed_by = 't', closed_at = now(), closed_why = 't' WHERE closed_at IS NULL"
                 " AND product = 'packets' AND key = %s", (key,))
        self.sql("INSERT INTO official (product, key, job, opened_group, opened_by, opened_why) VALUES ('packets', %s, %s, 1, 't', 't')",
                 (key, packet))
        return packet

    def record(self) -> list[tuple]:
        """The record of sends: ``(dataset, file set, topic, job, label, sender, sent)``."""
        return self.sql("SELECT dataset, file_set, topic, job, label, sender, sent_at IS NOT NULL FROM alert_sends"
                        " ORDER BY topic, file_set, dataset")

    def stamped(self) -> set[int]:
        return {job for job, in self.sql("SELECT id FROM jobs WHERE kafka_published_at IS NOT NULL")}

    def sweep(self, run: int, producer: Producer, topic: str = "scratch", batch=None) -> dict:
        return publish_kafka.publish(lambda: contextlib.nullcontext(self.conn), run, producer, topic, batch_client=batch)

    def copy(self, dataset: str, producer: Producer, topic: str) -> dict:
        return publish_kafka.copy(lambda: contextlib.nullcontext(self.conn), dataset, producer, topic)

    def last_act(self, job: int, producer: Producer, monkeypatch) -> dict:
        """The packet job's own send (``job run``'s last act), in an environment whose cluster's ``[kafka]`` topic is ``scratch``."""
        for name, value in zip(publish_kafka.ENVIRONMENT.values(), ("b:9098", "scratch", "4194304")):
            monkeypatch.setenv(name, value)
        monkeypatch.setattr(publish_kafka, "producer", lambda servers, size: producer)
        return cli._send_own_set(lambda: contextlib.nullcontext(self.conn), job)


@pytest.fixture()
def sets(connect, monkeypatch):
    monkeypatch.setattr(publish_kafka, "set_index", lambda conn, job: [])
    monkeypatch.setattr(publish_kafka, "messages", lambda index: [(sid, b"an alert") for sid in SIDS])
    made = Sets(connect)
    made.sql("DELETE FROM alert_sends")
    made.sql("DELETE FROM processing_versions")
    try:
        yield made
    finally:
        made.conn.rollback()
        made.sql("DELETE FROM alert_sends")
        made.sql("DELETE FROM processing_versions")


def test_an_image_sent_to_a_topic_is_not_sent_there_again_by_any_path_and_two_senders_at_once_send_it_once(sets, monkeypatch):
    run, producer = sets.run("D"), Producer()
    first = sets.packet_set(run, "x")
    assert sets.last_act(first, producer, monkeypatch)["packets"] == len(SIDS)
    assert producer.sets("scratch") == [first] and sets.stamped() == {first}
    assert sets.record() == [("D", "x", "scratch", first, None, "job", True)]

    again = sets.packet_set(run, "x")                          # the image made again: a second set of the file set
    assert sets.last_act(again, producer, monkeypatch) == {"job": again, "already_sent": first, "topic": "scratch"}
    swept = sets.sweep(run, producer)
    assert swept["sets"] == [] and sets.copy("D", producer, "scratch")["already_sent"] == [again]
    assert producer.sets("scratch") == [first] and sets.stamped() == {first}
    assert sets.record() == [("D", "x", "scratch", first, None, "job", True)]

    a, b = sets.packet_set(run, "y", expid=2), sets.packet_set(run, "y", expid=2)     # two sets of one image, at one moment
    together, flushing, found = threading.Barrier(2), Producer(), {}

    def send(job: int) -> None:
        conn = sets.connect()
        together.wait(timeout=30)
        found[job] = publish_kafka.deliver(conn, job, flushing, "scratch", sender="sweep")
    threads = [threading.Thread(target=send, args=(job,)) for job in (a, b)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert len(flushing.sets("scratch")) == 1
    (sent,) = flushing.sets("scratch")
    assert "packets" in found[sent] and found[a + b - sent] in ({"job": a + b - sent, "claimed": sent, "topic": "scratch"},
                                                              {"job": a + b - sent, "already_sent": sent, "topic": "scratch"})


def test_a_reprocess_sends_nothing_to_a_topic_the_image_was_sent_to_a_later_arrival_once_and_a_new_topic_everything_once(
        sets, monkeypatch):
    producer = Producer()
    old = sets.run("v1", "v1", "current", "T")
    x1 = sets.packet_set(old, "x")
    assert sets.last_act(x1, producer, monkeypatch)["topic"] == "T"            # the label's topic, not the [kafka] table's
    sets.sql("UPDATE processing_versions SET retired_at = now() WHERE label = 'v1'")
    new = sets.run("v2", "v2", "current", "T")
    x2, y2 = sets.packet_set(new, "x"), sets.packet_set(new, "y", expid=2)
    assert sets.last_act(x2, producer, monkeypatch)["already_sent"] == x1
    assert sets.sweep(new, producer)["sets"] == [y2] and sets.sweep(new, producer)["sets"] == []
    assert producer.sets("T") == [x1, y2] and sets.stamped() == {x1, y2}

    sets.sql("UPDATE processing_versions SET topic = 'T2' WHERE label = 'v2'")
    assert sets.sweep(new, producer)["sets"] == [x2, y2] and sets.sweep(new, producer)["sets"] == []
    assert producer.sets("T2") == [x2, y2] and producer.sets("T") == [x1, y2] and producer.sets("scratch") == []
    assert sets.record() == [("", "x", "T", x1, "v1", "job", True), ("", "y", "T", y2, "v2", "sweep", True),
                             ("", "x", "T2", x2, "v2", "sweep", True), ("", "y", "T2", y2, "v2", "sweep", True)]


def test_a_candidate_and_a_run_that_sends_nowhere_send_nothing_by_themselves_and_only_a_candidate_is_copied(sets, monkeypatch):
    producer = Producer()
    sets.run("v1", "v1", "current", "T")
    candidate = sets.run("v2", "v2", "candidate")
    quiet = sets.run("quiet", settings={"kafka": {"send": False}})
    c, l = sets.packet_set(candidate, "x"), sets.packet_set(quiet, "x")
    for job, run in ((c, candidate), (l, quiet)):
        assert "silent" in sets.last_act(job, producer, monkeypatch)
        swept = sets.sweep(run, producer)
        assert swept["silent"] and swept["sets"] == []
    assert producer.sent == [] and sets.record() == [] and sets.stamped() == set()

    with pytest.raises(publish_kafka.PublishError, match="send is false"):
        sets.copy("quiet", producer, "anywhere")
    assert producer.sent == [] and sets.record() == []
    assert sets.copy("v2", producer, "T")["sets"] == [c] and sets.copy("v2", producer, "T")["sets"] == []
    assert producer.sets("T") == [c] and sets.record() == [("", "x", "T", c, "v2", "copy", True)]


def test_the_markers_move_gives_the_label_a_topic_of_its_own_or_the_one_named_or_none_and_makes_it(route):  # noqa: F811
    admin = Admin("T")

    def move(label, dry=False, topic=None):
        return products.move_current(route.record, route.planner, {"topic": TOPIC}, label, "a test", "ben", dry, topic, admin)

    def topics():
        return dict(route.sql("SELECT label, topic FROM processing_versions"))
    route.one_pass()
    assert topics() == {"v1": None}                          # a first label, made by the duty: no topic
    with pytest.raises(ValueError, match="name --topic"):
        move("v1")
    assert move("v1", dry=True, topic="T")["topic"] == "T" and topics() == {"v1": None}
    said = move("v1", topic="T")
    assert said["topic_was"] is None and said["topic_made"] is False and topics() == {"v1": "T"}   # the cluster has T

    route.candidate("v2")
    assert topics()["v2"] is None                            # a candidate: none
    dry = move("v2", dry=True)                               # its own, which the cluster lacks: validated, not made
    assert (dry["topic"], dry["topic_made"]) == ("test.internal.v2", True) and topics()["v2"] is None
    assert "test.internal.v2" not in admin.topics
    said = move("v2")
    assert (said["topic"], said["topic_made"]) == ("test.internal.v2", True) and topics() == {"v1": "T", "v2": "test.internal.v2"}
    assert "test.internal.v2" in admin.topics
    route.candidate("v3")
    said = move("v3", topic="T")                             # another label's topic, named
    assert (said["topic"], said["topic_made"]) == ("T", False) and topics()["v3"] == "T"
    route.candidate("v4")
    made = len(admin.asked)
    assert move("v4", topic="none")["topic"] is None and topics()["v4"] is None and topics()["v3"] == "T"
    assert len(admin.asked) == made                          # no topic: the cluster is asked for none
    assert "its alerts going to no topic" in route.sql("SELECT why FROM processing_versions WHERE label = 'v4'")[0][0]

    route.candidate("v5")
    admin.refusing = TopicAuthorizationFailedError()         # the caller's role may not make a topic
    with pytest.raises(ValueError, match="test.internal.v5 and it could not be made"):
        move("v5")
    assert topics()["v5"] is None and route.labels()["v5"] == "candidate" and "test.internal.v5" not in admin.topics


def test_a_copy_is_recorded_so_a_second_copy_sends_nothing(sets):
    run, producer = sets.run("D"), Producer()
    a, b = sets.packet_set(run, "x"), sets.packet_set(run, "y", expid=2)
    assert sets.copy("D", producer, "T")["sets"] == [a, b]
    again = sets.copy("D", producer, "T")
    assert again["sets"] == [] and again["already_sent"] == [a, b]
    assert producer.sets("T") == [a, b] and sets.stamped() == set()
    assert sets.record() == [("D", "x", "T", a, None, "copy", True), ("D", "y", "T", b, None, "copy", True)]


def test_a_held_set_is_unsent_and_unrecorded_and_is_sent_once_when_the_gates_answer_changes(sets, monkeypatch):
    run, producer = sets.run("D"), Producer()
    job = sets.packet_set(run, "x", bits=FATAL)
    assert "held" in sets.last_act(job, producer, monkeypatch) and sets.sweep(run, producer)["held"] == [job]
    assert producer.sent == [] and sets.record() == [] and sets.stamped() == set()
    sets.sql("UPDATE diffimages SET infobitssci = 0")
    assert sets.sweep(run, producer)["sets"] == [job] and sets.sweep(run, producer)["sets"] == []
    assert producer.sets("scratch") == [job] and sets.stamped() == {job}
    assert sets.record() == [("D", "x", "scratch", job, None, "sweep", True)]      # recorded only once it was sent


class Batch:
    def __init__(self, status: str):
        self.status = status

    def describe_jobs(self, jobs):
        return {"jobs": [{"jobId": b, "status": self.status} for b in jobs]}


def test_a_send_cut_off_after_its_claim_is_finished_once_when_its_container_has_ended_and_not_before(sets):
    run, producer = sets.run("D"), Producer()
    job = sets.packet_set(run, "x", ended="1 second")
    sets.sql("UPDATE jobs SET batch_job_id = 'b-1', attempts = %s WHERE id = %s", (Json({"b-1": {}}), job))
    where = publish_kafka.route(sets.conn, run, "scratch")
    assert publish_kafka.claim(sets.conn, job, where, "x", "job") == ("send", job)       # and the container dies here
    running = sets.sweep(run, producer, batch=lambda: Batch("RUNNING"))
    assert running["sets"] == [] and running["waiting"] == [job] and producer.sent == []
    assert sets.sweep(run, producer, batch=lambda: Batch("FAILED"))["sets"] == [job]
    assert sets.sweep(run, producer, batch=lambda: Batch("FAILED"))["sets"] == []
    assert producer.sets("scratch") == [job] and sets.record() == [("D", "x", "scratch", job, None, "sweep", True)]

    other = sets.packet_set(run, "y", expid=2)                 # a sweep's own claim: another sweep waits out the clock
    assert publish_kafka.claim(sets.conn, other, where, "y", "sweep") == ("send", other)
    assert sets.sweep(run, producer)["claimed"] == [other] and producer.sets("scratch") == [job]
    sets.sql("UPDATE alert_sends SET claimed_at = now() - make_interval(secs => %s) WHERE file_set = 'y'", (publish_kafka.SETTLE_S + 1,))
    assert sets.sweep(run, producer)["sets"] == [other] and producer.sets("scratch") == [job, other]


def test_a_send_cut_off_after_its_acknowledgements_repeats_its_messages_under_the_same_identity(sets, monkeypatch):
    run, producer = sets.run("D"), Producer()
    job = sets.packet_set(run, "x")

    def die(*args, **kwargs):
        raise SystemExit("the container is killed between the acknowledgements and the record")
    with monkeypatch.context() as dying:                       # a dead process completes nothing and gives nothing up
        dying.setattr(publish_kafka, "complete", die)
        dying.setattr(publish_kafka, "give_up", lambda *args: None)
        with pytest.raises(SystemExit):
            publish_kafka.deliver(sets.conn, job, producer, "scratch")
    sets.conn.rollback()
    assert sets.record() == [("D", "x", "scratch", job, None, "job", False)] and sets.stamped() == set()
    sets.sql("UPDATE alert_sends SET claimed_at = now() - make_interval(secs => %s)", (publish_kafka.SETTLE_S + 1,))
    assert sets.sweep(run, producer)["sets"] == [job] and sets.sweep(run, producer)["sets"] == []
    assert producer.sent == [("scratch", job, sid) for sid in SIDS] * 2          # the one repeat, the same set and sids
    assert sets.record() == [("D", "x", "scratch", job, None, "sweep", True)] and sets.stamped() == {job}


def test_a_pass_says_the_current_labels_topic_and_how_many_of_its_sets_are_unsent_cut_off_or_never_claimed(route, monkeypatch):  # noqa: F811
    made, run = Sets(route.duty.connect), route.duty.run_id
    sent, cut, sending, never = (made.packet_set(run, name, expid=n) for n, name in enumerate("abcd", 1))
    assert route.one_pass()["sends"] == {"topic": "none", "unsent": 4, "cut_off": 0, "cannot_send": 0}    # a label that sends nothing

    route.sql("UPDATE processing_versions SET topic = 'T' WHERE label = 'v1'")
    where = publish_kafka.route(made.conn, run, None)
    for job, name in ((sent, "a"), (cut, "b"), (sending, "c")):
        assert publish_kafka.claim(made.conn, job, where, name, "job") == ("send", job)
    publish_kafka.complete(made.conn, where, "a", sent, 0, 0, 1, stamped=True)
    made.sql("UPDATE alert_sends SET claimed_at = now() - make_interval(secs => %s) WHERE file_set = 'b'", (publish_kafka.SETTLE_S + 1,))
    assert route.one_pass()["sends"] == {"topic": "T", "unsent": 3, "never_claimed": 1, "cut_off": 1, "cannot_send": 0}

    for name in ("_UNSENT_AT", "_CUT_OFF_OF"):          # a database the send record's migration has not reached
        monkeypatch.setattr(publish_kafka, name, getattr(publish_kafka, name).replace("alert_sends", "no_such_table"))
    did = route.one_pass()
    assert did["label"] == "v1" and did["sends"]["topic"] == "T" and did["sends"]["unsent"].startswith("not counted")


def test_a_dead_claim_whose_own_set_cannot_be_sent_is_counted_and_named_and_its_senders_failure_names_the_row_to_clear(sets, monkeypatch):
    run, producer = sets.run("v1", label="v1", topic="T"), Producer()
    dead = sets.packet_set(run, "x")
    where = publish_kafka.route(sets.conn, run, None)
    assert publish_kafka.claim(sets.conn, dead, where, "x", "job") == ("send", dead)     # and its container dies here
    sets.sql("UPDATE alert_sends SET claimed_at = now() - make_interval(secs => %s)", (publish_kafka.SETTLE_S + 1,))
    again = sets.packet_set(run, "x")                    # the image made again: the claimant is no longer official

    def gone(conn, job):
        if job == dead:
            raise FileNotFoundError(f"packet set {job}'s index")
        return []
    monkeypatch.setattr(publish_kafka, "set_index", gone)
    with pytest.raises(publish_kafka.PublishError, match="DELETE FROM alert_sends WHERE dataset = '' AND file_set = 'x' AND topic = 'T'"):
        sets.sweep(run, producer)
    assert producer.sent == [] and sets.record() == [("", "x", "T", dead, "v1", "sweep", False)]       # the claim is not taken over
    assert publish_kafka.unsent(sets.conn, run) == {
        "topic": "T", "unsent": 1, "never_claimed": 0, "cut_off": 1, "cannot_send": 1,
        "dead": [{"file_set": "x", "topic": "T", "set": dead, "why": f"packet set {dead}, which holds the claim, is no longer official"}]}

    sets.sql("DELETE FROM alert_sends WHERE dataset = '' AND file_set = 'x' AND topic = 'T' AND sent_at IS NULL")    # the person's act
    assert sets.sweep(run, producer)["sets"] == [again] and producer.sets("T") == [again]
    assert publish_kafka.unsent(sets.conn, run) == {"topic": "T", "unsent": 0, "never_claimed": 0, "cut_off": 0, "cannot_send": 0}
