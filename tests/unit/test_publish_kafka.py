"""Official packet sets onto the Kafka topic, stamped with their acknowledgements' offsets.

Contracts: only the run's sets with a null stamp are sent; every packet of
every set is sent, keyed by its set's job id, its set and sid in its
headers, the wire header of its schema version and its record as the
value, then flushed and
stamped with the partition and the first and last acknowledged offsets
before the next set is sent; one connection serves the pass; a failed
acknowledgement leaves its set's stamp null, the other sets stamped, and
``publish`` exits non-zero, its error naming every failed set with its
error's class; a flush that times out stops the pass, leaving
that set and the later ones unstamped; a packet job that publishes and
binds sends its own set, a failure to send it leaves the job exit 0 and the
set unstamped, and a job that did not bind sends nothing; a set the
quality gate holds is neither sent nor stamped, by the sweep or by its own
packet job, and the others are; a sweep's pass asks the gate once for all its sets; the producer waits for every replica and
is idempotent; an Avro packet file downloaded from ``s3://`` is removed
from the download cache once read, and a ``file://`` URL's own Avro packet
file is kept.
"""

from __future__ import annotations

import contextlib
import io
import types

import fastavro
import kafka
import pytest

import rapid_alert_packet

from rapidpipe.cli import main as cli
from rapidpipe.exitcodes import ExitCode
from rapidpipe.foundation import prefix, publish_kafka

from tests.support.fakekafka import Admin

from .fakes3 import FakeS3

SCHEMA = fastavro.parse_schema({"type": "record", "name": "P", "fields": [
    {"name": "sid", "type": "long"}]})


def _outbox(tmp_path, job: int, sids: list[int]) -> list[dict]:
    """A one-record-per-block container under ``tmp_path`` and its index rows."""
    path = tmp_path / f"{job}.avro"
    with path.open("wb") as stream:
        writer = fastavro.write.Writer(stream, SCHEMA, codec="deflate")  # the outbox's codec
        for sid in sids:
            writer.write({"sid": sid})
            writer.flush()
    with path.open("rb") as stream:
        blocks = list(fastavro.block_reader(stream))
    return [{"sid": sid, "filename": path.as_uri(), "byte_offset": b.offset, "byte_length": b.size,
             "schema_version": "00.09"} for sid, b in zip(sids, blocks)]


class Future:
    def __init__(self, offset, error=None):
        self.offset, self.error = offset, error

    def get(self, timeout):
        if self.error:
            raise self.error
        return types.SimpleNamespace(partition=2, offset=self.offset)


class Producer:
    def __init__(self, events: list, fail_on: bytes | None = None, stall_on: bytes | None = None):
        self.sent, self.fail_on, self.stall_on, self.events = [], fail_on, stall_on, events

    def send(self, topic, key, value, headers):
        packet = b"%s:%s" % (dict(headers)["rapid-set"], dict(headers)["rapid-sid"])
        self.sent.append((topic, key, value, packet))
        self.events.append(("send", packet))
        return Future(100 + len(self.sent), RuntimeError("broker said no") if packet == self.fail_on else None)

    def flush(self, timeout):
        self.events.append(("flush", None))
        if self.stall_on is not None and self.sent[-1][3] == self.stall_on:
            raise TimeoutError(f"flush not finished in {timeout} s")

    def close(self, timeout=None):
        self.events.append(("close", None))


@pytest.fixture()
def outbox(tmp_path, monkeypatch):
    """Run 3's unstamped sets are 7 and 9; sends, flushes and stamps land in one event list."""
    index = {7: _outbox(tmp_path, 7, [70, 71, 72]), 9: _outbox(tmp_path, 9, [90])}
    events = []
    monkeypatch.setattr(publish_kafka, "unpublished_sets",
                        lambda conn, run, where=None: [7, 9] if run == 3 else [])
    monkeypatch.setattr(publish_kafka, "settling_sets", lambda conn, run, where=None: [11] if run == 3 else [])
    # The record of sends is the database tests' (tests/db/test_send_once.py): here every image is
    # nobody's, its run sends to the caller's topic, and a completed send is the stamp it writes.
    monkeypatch.setattr(publish_kafka, "route", lambda conn, run, topic, copy=False: {
        "topic": topic, "why": None, "label": None, "dataset": "D"})
    monkeypatch.setattr(publish_kafka, "set_image", lambda conn, job: {"run": 3, "file_set": f"stem-{job}"})
    monkeypatch.setattr(publish_kafka, "claim", lambda conn, job, where, file_set, sender, ended=(): ("send", job))
    monkeypatch.setattr(publish_kafka, "give_up", lambda conn, where, file_set: None)
    monkeypatch.setattr(publish_kafka, "complete", lambda conn, where, file_set, job, *coordinates, stamped: (
        events.append(("stamp", job, *coordinates)) if stamped else None))
    monkeypatch.setattr(publish_kafka, "late_sets", lambda conn, run: 2 if run == 3 else 0)
    monkeypatch.setattr(publish_kafka, "set_index", lambda conn, job: index[job])
    monkeypatch.setattr(publish_kafka, "set_gate", lambda conn, job: None)
    monkeypatch.setattr(publish_kafka.gate, "decide", lambda conn, job, settings: _answer(job))
    monkeypatch.setattr(publish_kafka.gate, "decide_all", lambda conn, jobs, settings: {
        job: _answer(job) for job in jobs})
    monkeypatch.setattr(publish_kafka, "stamp", lambda conn, job, *coordinates: events.append(("stamp", job, *coordinates)))
    return events


#: The packet sets the faked quality gate holds.
HELD: set[int] = set()


def _answer(job: int) -> dict:
    return {"send": job not in HELD, "reason": "n_sources_snr_gt20 off-scale"}


@pytest.fixture()
def held():
    HELD.clear()
    yield HELD
    HELD.clear()


def _connect():
    return contextlib.nullcontext()


class Connects:
    """A ``connect`` that counts the connections opened."""

    def __init__(self):
        self.opened = 0

    def __call__(self):
        self.opened += 1
        return contextlib.nullcontext()


def test_each_set_is_sent_flushed_and_stamped_before_the_next_on_one_connection(outbox):
    producer, connect = Producer(outbox), Connects()
    result = publish_kafka.publish(connect, 3, producer, "topic")
    assert outbox == [("send", b"7:70"), ("send", b"7:71"), ("send", b"7:72"), ("flush", None),
                      ("stamp", 7, 2, 101, 103), ("send", b"9:90"), ("flush", None), ("stamp", 9, 2, 104, 104)]
    assert connect.opened == 1
    assert (result["sets"], result["packets"], result["waiting"], result["late"]) == ([7, 9], 4, [11], 2)
    assert all(key == packet.split(b":")[0] for _, key, _, packet in producer.sent)     # keyed by its set
    assert publish_kafka.publish(_connect, 4, producer, "topic")["packets"] == 0


def test_a_failed_acknowledgement_leaves_its_set_unstamped_and_the_others_stamped(outbox):
    with pytest.raises(publish_kafka.PublishError, match=r"\[7\]"):
        publish_kafka.publish(_connect, 3, Producer(outbox, fail_on=b"7:71"), "topic")
    assert [e[:2] for e in outbox if e[0] == "stamp"] == [("stamp", 9)]


def test_a_flush_that_times_out_stops_the_pass_with_that_set_and_the_later_ones_unstamped(outbox):
    with pytest.raises(publish_kafka.PublishError, match=r"\[7\]"):
        publish_kafka.publish(_connect, 3, Producer(outbox, stall_on=b"7:72"), "topic")
    assert not [e for e in outbox if e[0] == "stamp"]
    assert ("send", b"9:90") not in outbox


def test_each_message_is_the_wire_header_of_its_schema_version_and_its_packets_record(outbox):
    producer = Producer(outbox)
    publish_kafka.publish(_connect, 3, producer, "topic")
    registry = rapid_alert_packet.SchemaRegistry()
    registry.register_schema(rapid_alert_packet.Schema(SCHEMA, "00.09"))
    for _, _, value, packet in producer.sent:
        assert value[:5] == b"\x00\x00\x00\x00\x09"
        assert packet.decode().endswith(f":{rapid_alert_packet.deserialize_alert(value, registry)['sid']}")


def test_a_downloaded_packet_file_is_removed_once_read_and_a_file_url_packet_file_is_kept(tmp_path, monkeypatch):
    fake = FakeS3(page_size=2)
    monkeypatch.setattr("rapidpipe.products.storage.s3_client", lambda: fake)
    monkeypatch.setattr(prefix, "_cache", tmp_path / "cache")
    local = _outbox(tmp_path, 7, [70, 71])
    fake.seed("bucket", "run/1/packet/7/1/packets/7.avro", (tmp_path / "7.avro").read_bytes())
    staged = [{**row, "filename": "s3://bucket/run/1/packet/7/1/packets/7.avro"} for row in local]
    assert publish_kafka.messages(staged) == publish_kafka.messages(local)
    assert not (tmp_path / "cache" / "bucket" / "run/1/packet/7/1/packets/7.avro").exists()
    assert (tmp_path / "7.avro").is_file()


def test_a_producer_error_leaves_the_stamp_null_and_the_verb_exits_non_zero(outbox, tmp_path, monkeypatch):
    producer = Producer(outbox, fail_on=b"7:71")
    settings = tmp_path / "s.toml"
    settings.write_text('[kafka]\nbootstrap_servers_parameter = "a"\ntopic_parameter = "b"\n'
                        'max_request_bytes_parameter = "c"\n')
    monkeypatch.setattr(cli, "connect", lambda **_: contextlib.nullcontext())
    monkeypatch.setattr(publish_kafka, "endpoint", lambda settings: {
        "bootstrap_servers": ["b:9098"], "topic": "topic", "max_request_bytes": 1 << 20})
    monkeypatch.setattr(publish_kafka, "producer", lambda servers, size: producer)
    code = cli.main(["publish", "--run", "3", "--settings", str(settings)])
    assert code != ExitCode.SUCCESS
    assert not [e for e in outbox if e[:2] == ("stamp", 7)]


@pytest.fixture()
def packet_job(outbox, monkeypatch):
    """``job run --job 7``: a packet job whose stage and publication are faked."""
    monkeypatch.setenv("RAPIDPIPE_OUTPUTS_ROOT", "file:///nowhere")
    monkeypatch.setattr(cli, "connect", lambda **_: contextlib.nullcontext())
    monkeypatch.setattr(cli.foundation, "job_show", lambda conn, job: {"stage": "packet", "run": 3})
    monkeypatch.setattr(cli.foundation, "run_show", lambda conn, run: {"settings": {"kafka": {}}})
    monkeypatch.setattr(cli, "_stage_run", lambda stage: None)
    monkeypatch.setattr(publish_kafka, "endpoint", lambda settings: {
        "bootstrap_servers": ["b:9098"], "topic": "topic", "max_request_bytes": 1 << 20})
    published = {"job": 7, "attempt": 1, "published": True, "group": 5, "refusal": None, "live": True}
    monkeypatch.setattr(cli.foundation, "run_job", lambda *a, **kw: dict(published))
    return published


def test_a_packet_job_that_binds_sends_its_own_set_and_stamps_it(packet_job, outbox, monkeypatch):
    producer = Producer(outbox)
    monkeypatch.setattr(publish_kafka, "producer", lambda servers, size: producer)
    assert cli.main(["job", "run", "--job", "7"]) == ExitCode.SUCCESS
    assert outbox[-2:] == [("stamp", 7, 2, 101, 103), ("close", None)]
    assert [e for e in outbox if e[0] == "send"] == [("send", b"7:70"), ("send", b"7:71"), ("send", b"7:72")]


def test_a_packet_job_whose_send_fails_exits_0_with_its_set_unstamped(packet_job, outbox, monkeypatch):
    monkeypatch.setattr(publish_kafka, "producer", lambda servers, size: Producer(outbox, fail_on=b"7:71"))
    assert cli.main(["job", "run", "--job", "7"]) == ExitCode.SUCCESS
    assert not [e for e in outbox if e[0] == "stamp"]


def test_a_packet_job_that_did_not_bind_sends_nothing(packet_job, outbox, monkeypatch):
    packet_job["group"] = None
    monkeypatch.setattr(publish_kafka, "producer", lambda servers, size: Producer(outbox))
    assert cli.main(["job", "run", "--job", "7"]) == ExitCode.SUCCESS
    assert outbox == []


def test_the_producer_waits_for_every_replica_and_is_idempotent(monkeypatch):
    built = {}
    monkeypatch.setattr(kafka, "KafkaProducer", lambda **config: built.update(config))
    monkeypatch.setattr(publish_kafka, "client_config", lambda servers: {})
    publish_kafka.producer(["b:9098"], 1 << 20)
    assert built["acks"] == "all" and built["enable_idempotence"] is True
    # a message is given as long to be acknowledged as deliver waits for it; a batch holds more than one packet
    assert built["delivery_timeout_ms"] == publish_kafka.ACK_TIMEOUT_S * 1000
    assert 193_000 < built["batch_size"] <= 1 << 20


def test_this_environment_has_the_codec_the_producer_names(monkeypatch):
    """kafka-python refuses a codec whose package is absent only when a producer is made, which is a packet job's send."""
    import kafka.codec
    built = {}
    monkeypatch.setattr(kafka, "KafkaProducer", lambda **config: built.update(config))
    monkeypatch.setattr(publish_kafka, "client_config", lambda servers: {})
    publish_kafka.producer(["b:9098"], 1 << 20)
    assert built["compression_type"] == publish_kafka.COMPRESSION
    assert getattr(kafka.codec, f"has_{publish_kafka.COMPRESSION}")()


def test_a_held_set_is_neither_sent_nor_stamped_by_the_sweep_and_the_others_are(outbox, held):
    held.add(7)
    producer = Producer(outbox)
    result = publish_kafka.publish(_connect, 3, producer, "topic")
    assert (result["sets"], result["held"]) == ([9], [7])
    assert [e[:2] for e in outbox if e[0] in ("send", "stamp")] == [("send", b"9:90"), ("stamp", 9)]


def test_a_sweeps_pass_asks_the_gate_once_for_all_its_sets(outbox, held, monkeypatch):
    asked = []
    monkeypatch.setattr(publish_kafka.gate, "decide", lambda *a: asked.append("one") or {})
    monkeypatch.setattr(publish_kafka.gate, "decide_all",
                        lambda conn, jobs, settings: asked.append(list(jobs)) or {j: _answer(j) for j in jobs})
    held.add(9)
    result = publish_kafka.publish(_connect, 3, Producer(outbox), "topic")
    assert asked == [[11, 7, 9]] and (result["sets"], result["held"]) == ([7], [9])     # 11 is inside its window


def test_a_held_set_is_not_sent_by_its_own_packet_job(packet_job, outbox, held, monkeypatch):
    held.add(7)
    monkeypatch.setattr(publish_kafka, "producer", lambda servers, size: Producer(outbox))
    assert cli.main(["job", "run", "--job", "7"]) == ExitCode.SUCCESS
    assert not [e for e in outbox if e[0] in ("send", "stamp")]


class FailingProducer(Producer):
    """A producer whose acknowledgement of every packet in ``failing`` raises."""

    def __init__(self, events, failing):
        super().__init__(events)
        self.failing = failing

    def send(self, topic, key, value, headers):
        future = super().send(topic, key, value, headers)
        if self.sent[-1][3] in self.failing:
            future.error = ConnectionResetError("broker went away")
        return future


def test_a_pass_with_two_failed_sets_names_each_with_its_error_class(outbox):
    with pytest.raises(publish_kafka.PublishError) as raised:
        publish_kafka.publish(_connect, 3, FailingProducer(outbox, {b"7:70", b"9:90"}), "topic")
    message = str(raised.value)
    assert "7: ConnectionResetError" in message and "9: ConnectionResetError" in message


@pytest.fixture()
def dataset_sets(outbox, monkeypatch):
    """Dataset ``D``'s official sets are 7 and 9, of whichever run and stamped or not."""
    monkeypatch.setattr(publish_kafka, "official_sets", lambda conn, dataset: [7, 9] if dataset == "D" else [])
    return outbox


def test_a_copy_sends_every_official_set_of_the_dataset_to_the_named_topic_and_stamps_none(dataset_sets):
    producer = Producer(dataset_sets)
    result = publish_kafka.copy(_connect, "D", producer, "elsewhere")
    assert [e for e in dataset_sets if e[0] != "flush"] == [
        ("send", b"7:70"), ("send", b"7:71"), ("send", b"7:72"), ("send", b"9:90")]
    assert {topic for topic, *_ in producer.sent} == {"elsewhere"}
    assert (result["dataset"], result["topic"], result["sets"], result["packets"]) == ("D", "elsewhere", [7, 9], 4)


def test_a_copy_does_not_send_a_set_the_gate_holds(dataset_sets, held):
    held.add(7)
    result = publish_kafka.copy(_connect, "D", Producer(dataset_sets), "elsewhere")
    assert (result["sets"], result["held"]) == ([9], [7])
    assert [e for e in dataset_sets if e[0] == "send"] == [("send", b"9:90")]


def test_a_copy_stops_at_its_first_failed_set_and_names_it_and_the_sets_sent(dataset_sets):
    with pytest.raises(publish_kafka.PublishError, match=r"stopped at packet set 9 .*sent \[7\]"):
        publish_kafka.copy(_connect, "D", Producer(dataset_sets, fail_on=b"9:90"), "elsewhere")


def _verb(monkeypatch, tmp_path, producer, *argv: str) -> int:
    settings = tmp_path / "s.toml"
    settings.write_text('[kafka]\nbootstrap_servers_parameter = "a"\ntopic_parameter = "b"\n'
                        'max_request_bytes_parameter = "c"\n')
    monkeypatch.setattr(cli, "connect", lambda **_: contextlib.nullcontext())
    monkeypatch.setattr(publish_kafka, "endpoint", lambda settings: {
        "bootstrap_servers": ["b:9098"], "topic": "topic", "max_request_bytes": 1 << 20})
    monkeypatch.setattr(publish_kafka, "producer", lambda servers, size: producer)
    return cli.main(["publish", *argv, "--settings", str(settings)])


def test_the_verb_copies_a_dataset_to_the_topic_it_is_given_not_the_settings_one(dataset_sets, tmp_path, monkeypatch):
    producer = Producer(dataset_sets)
    assert _verb(monkeypatch, tmp_path, producer, "--dataset", "D", "--topic", "elsewhere") == ExitCode.SUCCESS
    assert {topic for topic, *_ in producer.sent} == {"elsewhere"}
    assert not [e for e in dataset_sets if e[0] == "stamp"]


@pytest.mark.parametrize("argv", [("--dataset", "D"), ("--run", "3", "--topic", "elsewhere")])
def test_the_verb_refuses_a_dataset_without_a_topic_and_a_topic_with_a_run(dataset_sets, tmp_path, monkeypatch, argv):
    producer = Producer(dataset_sets)
    assert _verb(monkeypatch, tmp_path, producer, *argv) == ExitCode.USAGE
    assert not producer.sent


def test_a_set_the_gate_holds_inside_its_send_window_is_reported_held_at_once_and_is_not_waiting(outbox, held):
    held.add(11)        # run 3's set 11 is inside its job's send window (the outbox fixture)
    result = publish_kafka.publish(_connect, 3, Producer(outbox), "topic")
    assert (result["waiting"], result["held"], result["sets"]) == ([], [11], [7, 9])
    assert not [e for e in outbox if e[0] == "send" and e[1].startswith(b"11:")]


def test_a_set_the_gate_would_send_is_still_left_to_its_job_inside_the_send_window(outbox, held):
    result = publish_kafka.publish(_connect, 3, Producer(outbox), "topic")
    assert (result["waiting"], result["held"]) == ([11], [])
    assert not [e for e in outbox if e[0] == "send" and e[1].startswith(b"11:")]


class Batch:
    """Batch's ``describe_jobs`` over a ``{batch job id: status}`` map; an id it lacks is one Batch no longer lists."""

    def __init__(self, statuses: dict, fail: bool = False):
        self.statuses, self.fail, self.asked = statuses, fail, []

    def describe_jobs(self, jobs):
        self.asked.append(list(jobs))
        if self.fail:
            raise RuntimeError("throttled")
        return {"jobs": [{"jobId": b, "status": self.statuses[b]} for b in jobs if b in self.statuses]}


@pytest.fixture()
def window(outbox, tmp_path, monkeypatch):
    """Run 3's set 11, inside its send window in the ``outbox`` fixture, given one packet and a Batch job.

    Returns a function that sets which of the run's jobs have a ``batch_job_id``.
    """
    index, rows = publish_kafka.set_index, _outbox(tmp_path, 11, [110])
    monkeypatch.setattr(publish_kafka, "set_index", lambda conn, job: rows if job == 11 else index(conn, job))

    def batch_ids(ids: dict, submitted: tuple = ()) -> None:
        monkeypatch.setattr(publish_kafka, "_query", lambda conn, sql, params=(): [
            {"id": job, "batch_job_id": ids[job], "submitted": list(submitted)} for job in params[0] if ids.get(job)])
    batch_ids({11: "b-11"})
    return batch_ids


def _sweep(outbox, batch):
    return publish_kafka.publish(_connect, 3, Producer(outbox), "topic", batch_client=lambda: batch)


@pytest.mark.parametrize("status, sent", [("SUCCEEDED", True), ("FAILED", True), ("RUNNING", False), ("STARTING", False)])
def test_a_set_inside_its_window_is_the_sweeps_once_batch_shows_its_container_ended(outbox, window, status, sent):
    result = _sweep(outbox, Batch({"b-11": status}))
    assert (11 in result["sets"], 11 in result["waiting"]) == (sent, not sent)
    assert (("send", b"11:110") in outbox) == sent


def test_a_set_whose_batch_job_is_no_longer_listed_is_the_sweeps(outbox, window):
    result = _sweep(outbox, Batch({}))
    assert 11 in result["sets"] and result["waiting"] == []


def test_a_set_with_no_batch_job_keeps_its_window_and_no_client_is_made(outbox, window):
    window({})                                         # run here: no Batch job to ask about

    def never():
        raise AssertionError("a Batch client was made with nothing to ask it")
    assert publish_kafka.publish(_connect, 3, Producer(outbox), "topic", batch_client=never)["waiting"] == [11]


def test_a_set_batch_could_not_answer_for_keeps_its_window(outbox, window):
    failing = Batch({"b-11": "SUCCEEDED"}, fail=True)
    assert _sweep(outbox, failing)["waiting"] == [11] and failing.asked == [["b-11"]]

    def no_client():
        raise RuntimeError("no region")
    assert publish_kafka.publish(_connect, 3, Producer(outbox), "topic", batch_client=no_client)["waiting"] == [11]


def test_a_held_set_whose_container_ended_is_held_not_sent(outbox, window, held):
    held.add(11)
    result = _sweep(outbox, Batch({"b-11": "SUCCEEDED"}))
    assert (result["held"], result["waiting"]) == ([11], []) and ("send", b"11:110") not in outbox


def test_a_set_with_an_earlier_submission_still_running_is_left_to_it(outbox, window):
    window({11: "b-11"}, submitted=("b-straggler", "b-11"))      # hedged: the straggler was terminated, not yet gone
    assert _sweep(outbox, Batch({"b-11": "SUCCEEDED", "b-straggler": "RUNNING"}))["waiting"] == [11]
    assert 11 in _sweep(outbox, Batch({"b-11": "SUCCEEDED", "b-straggler": "FAILED"}))["sets"]


def test_an_environment_without_a_cluster_sends_nothing_and_makes_no_producer(monkeypatch):
    """Its bootstrap servers are "none": a packet job ends at once, and ``publish`` is a usage error."""
    def refuse(*args):
        raise AssertionError("a producer was made")

    monkeypatch.setattr(publish_kafka, "producer", refuse)
    for name, value in zip(publish_kafka.ENVIRONMENT.values(), ("none", "alerts", "4194304")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(cli.foundation, "job_show", lambda conn, job: {"run": 1})
    monkeypatch.setattr(cli.foundation, "run_show", lambda conn, run: {"settings": {"kafka": {}}})
    monkeypatch.setattr(publish_kafka, "route", lambda conn, run, topic: {"topic": topic, "why": None})
    assert cli._send_own_set(lambda: contextlib.nullcontext(None), 7) == {"no_cluster": True}
    with pytest.raises(cli.CommandExit) as stopped:
        cli._publish(types.SimpleNamespace(settings=cli._SHIPPED_SETTINGS, dataset=None, topic=None, run=1))
    assert stopped.value.code == int(ExitCode.USAGE)


def test_a_topic_the_cluster_lacks_is_made_once_with_the_partitions_and_cap_it_is_told():
    admin = Admin("rapid.internal.test")
    assert publish_kafka.make_topic({}, "rapid.internal.v2", 36, 8 << 30, False, admin) is True
    assert admin.asked == [("rapid.internal.v2", 36, -1, {"retention.bytes": str(8 << 30)}, False)]   # -1: the cluster's replication
    assert publish_kafka.make_topic({}, "rapid.internal.v2", 36, 8 << 30, False, admin) is False and len(admin.asked) == 1
    assert admin.closed == 2


def test_a_dry_run_has_the_cluster_validate_the_topic_and_makes_none():
    admin = Admin()
    assert publish_kafka.make_topic({}, "rapid.internal.v2", 36, 8 << 30, True, admin) is True
    assert admin.topics == set() and [asked[-1] for asked in admin.asked] == [True]


def test_no_topic_is_made_in_an_environment_without_a_cluster(monkeypatch):
    monkeypatch.setattr(publish_kafka, "client_config", lambda servers: pytest.fail("a client was made"))
    for name, value in zip(publish_kafka.ENVIRONMENT.values(), ("none", "alerts", "4194304")):
        monkeypatch.setenv(name, value)
    assert publish_kafka.make_topic({}, "dev.internal.v2", 36, 8 << 30, False) is False
