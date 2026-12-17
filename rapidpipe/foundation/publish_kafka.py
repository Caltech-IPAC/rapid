"""Official packet sets onto the Kafka topic: the packet job's last act, and ``rapidpipe publish``.

The publisher that writes rows is :mod:`rapidpipe.foundation.publish`; this
module is the transport, and :func:`deliver` is its one send boundary,
where the quality gate (:func:`rapidpipe.foundation.gate.decide`, the run's
``[gate]`` table) answers first: a held set is not sent by either path,
stays official and unstamped, and is sent by a later sweep whose answer is
send. A
packet job that its publisher has just loaded and bound sends its own set
there as its last act (``job run``, ``job local``); ``rapidpipe publish
--run <id>`` calls it for every
official packet set of the run (an open ``packets`` binding) whose
``jobs.kafka_published_at`` is null: the re-publication verb, and the
recovery sweep for a container that died between its database publish and
its acknowledgements, so the set is sent without rerunning its science.
The sweep leaves a set alone while its job's container may still send it,
so the two paths do not both send one set. The job records its end when it
publishes, before its send, so that end starts a window of :data:`SETTLE_S`;
but what the sweep waits for is a fact, the container having ended, and
Batch states it: a set whose Batch job has ended (:func:`container_ended`;
the stamp is committed before the process exits, so an unstamped set of an
ended container is one nobody will send) is the sweep's at once. The clock
stands only where Batch cannot answer: a job run here with no Batch job,
or a describe call that failed. A set still its container's is reported as ``waiting``, unless the
gate holds it, which is known at once and reported as ``held``: the window
is for a send, and a held set has none coming. The loop
does not sweep: a pass that sent sets one at a time held submission
behind them (run 292, 2026-12-03: 58 sets in 43 minutes), so the sweep
is run beside the loop, as its own process.

``rapidpipe publish --dataset <name> --topic <topic>`` is the copy
(:func:`copy`): every official packet set of the dataset, whichever run
made it and whether or not it was ever sent, goes to the named topic
through the same send boundary, so the gate holds there what it holds
here. A copy never reads or writes the stamp, which records the set's
send to its run's own topic and nothing else; nothing records a copy, so
a second copy sends every set again and a consumer keys on the identity.

Each packet of a set is read from the outbox (the container the
set's index file names, through :func:`rapidpipe.foundation.prefix.get`;
a download is removed from the cache once read, and a set sent again is
downloaded again) and sent as one message:

- key the packet set's job id, as decimal ASCII, so a set's messages
  share one partition and keep their order there, and a run's sets
  spread over the topic's partitions (keyed by dataset until 2026-12-03,
  a run then filled one partition and loaded one leader);
- headers ``rapid-set`` (the packet set's job id) and ``rapid-sid`` (the
  packet's ``sid``), the foundation's packet identity, as decimal ASCII;
- value the alert in the Confluent wire format, as Rubin's alerts are
  sent: five bytes, a zero and the schema version's id as a big-endian
  integer (``00.09`` is 9), then the packet's Avro record without its
  schema, the bytes its block of the outbox container inflates to.
  ``rapid_alert_packet.deserialize_alert`` reads it, finding the schema by
  the id among the files that package ships; there is no registry
  service. Until 2026-12 the value was the container's header, the whole
  schema again in every message (37,650 of a mean 218,120 bytes, measured
  on the topic 2026-12-04), followed by the packet's block; such a value
  begins ``Obj\x01`` and is an Avro container on its own.

The producer compresses its batches with zstd, which the brokers store and
every client undoes unasked: the cutouts are FITS files, whose headers and
padding are most of a record that the pixels' own compression leaves. zstd
is the pipeline's one codec for alerts on Kafka (Ben, 2026-12-11), measured
that day on Rally packet sets against the two alternatives: a zstd batch is
0.370 of its alerts' size, gzip 0.396 (kafka-python's gzip is level 9 and
has no setting) and lz4 0.417, and six senders reach 442 MB/s of alerts
against 135 and 408. It was gzip until then. A batch names its own codec,
so a topic holds both and a reader needs no setting, only a client that has
zstd (Kafka 2.1 or later; kafka-python needs the ``zstandard`` package).
The client also checksums every batch, in pure Python at 14 MiB/s unless
the ``crc32c`` package is installed, which bound the Rally send of
2026-12-10 to 14 MB/s a sender; both packages are in the rapid environment.

A set's messages are produced, the producer flushed, every acknowledgement
read, and only then is the set stamped: ``kafka_published_at`` with the
partition and the first and last offsets its acknowledgements gave
(``kafka_partition``, ``kafka_first_offset``, ``kafka_last_offset`` on the
set's job row), which ``scripts/consume_packets.py`` seeks to. Concurrent
sets interleave in a partition, so the range's length is
not the set's count. No message waits in the producer behind another set
(2026-10-23: five loops' passes of thousands of packets each, queued
before one flush, outwaited the client's delivery timeout, and
kafka-python 3.0.11's expiry path then killed its sender thread and left
``flush()`` waiting for ever). A failed acknowledgement leaves the set's
stamp null; a flush that does not finish in :data:`ACK_TIMEOUT_S` stops a
``publish`` pass there; either way ``publish`` then raises, so the verb
exits non-zero and the next pass sends the unstamped sets again. A crash
between the acknowledgements and the stamp likewise replays the set, and
the stamp records the replay's offsets; that is allowed (an internal
topic, and consumers key on the identity), and nothing here tries to be
exactly-once.

Settings: the ``[kafka]`` table of a settings file (``--settings``, by
default the shipped ``rapidpipe/settings/foundation-thin.toml``; the run's
own body for a packet job) names the SSM parameters that hold the
bootstrap servers, the topic and the maximum request size, never their
values. The cluster's auth is IAM (``SASL_SSL``/``OAUTHBEARER`` with
``aws_msk_iam_sasl_signer``) under the caller's AWS credentials and region.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable

import fastavro
import psycopg2.extras
from rapid_alert_packet import schema_id, wire

from rapidpipe.foundation import gate
from rapidpipe.foundation.prefix import discard, get
from rapidpipe.foundation.published import alert_index
from rapidpipe.products import parameters

logger = logging.getLogger(__name__)

#: Seconds to wait for one set's flush, and then for each of its acknowledgements; the producer's
#: own delivery timeout is the same (:func:`producer`). Half an hour, because packet jobs end in
#: bursts and the brokers then take minutes to drain them: 120 s, the client's default, failed
#: the sends of run 292 (2026-12-03), and a burst of 300 sets is about 138 GB.
ACK_TIMEOUT_S = 1800
#: Seconds after a packet job ended during which the sweep leaves its set to the job's own send:
#: the endpoint read and the connection, one flush and its acknowledgements, with a margin.
SETTLE_S = 2 * ACK_TIMEOUT_S + 60
#: The producer's batch size in bytes, about 45 packets, and how long it waits to fill one.
BATCH_BYTES = 4 * 1024 * 1024
LINGER_MS = 20
#: The codec of the producer's batches (module docstring).
COMPRESSION = "zstd"


class PublishError(RuntimeError):
    """A pass left one or more sets unstamped after a failed acknowledgement."""


class FlushStalled(RuntimeError):
    """The producer's flush did not finish: it is no longer draining."""


def _query(conn, sql: str, params=()) -> list[dict]:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params)
        rows = [dict(r) for r in cur.fetchall()]
    conn.commit()
    return rows


_UNSTAMPED = """
    SELECT j.id AS job, j.ended IS NOT NULL AND j.ended > now() - make_interval(secs => %s) AS settling
    FROM jobs j
    JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = j.id
    WHERE j.run = %s AND j.stage = 'packet' AND j.kafka_published_at IS NULL
    ORDER BY j.id"""


def unpublished_sets(conn, run: int, settle_s: float = SETTLE_S) -> list[int]:
    """The run's official packet sets not yet stamped whose job ended more than ``settle_s`` ago."""
    return [r["job"] for r in _query(conn, _UNSTAMPED, (settle_s, run)) if not r["settling"]]


def settling_sets(conn, run: int, settle_s: float = SETTLE_S) -> list[int]:
    """The run's official packet sets not yet stamped whose job ended within ``settle_s``."""
    return [r["job"] for r in _query(conn, _UNSTAMPED, (settle_s, run)) if r["settling"]]


def late_sets(conn, run: int, settle_s: float = SETTLE_S) -> int:
    """How many of the run's official packet sets were stamped more than ``settle_s`` after their job
    ended: sent by a sweep, not by their own job (its send failed, or the gate held the set then).
    A lower bound since the sweep takes a set as soon as its container has ended: such a set is
    stamped inside the window and is not counted here."""
    return _query(conn, "SELECT count(*) AS n FROM jobs j JOIN official o ON o.closed_at IS NULL"
                        " AND o.product = 'packets' AND o.job = j.id WHERE j.run = %s AND j.stage = 'packet'"
                        " AND j.kafka_published_at > j.ended + make_interval(secs => %s)",
                  (run, settle_s))[0]["n"]


def official_sets(conn, dataset: str) -> list[int]:
    """Every official packet set of ``dataset`` (an open ``packets`` binding whose key names it),
    stamped or not, of whichever run."""
    return [r["job"] for r in _query(conn, "SELECT DISTINCT o.job FROM official o WHERE o.closed_at IS NULL"
                                           " AND o.product = 'packets' AND o.key ->> 'dataset' = %s"
                                           " ORDER BY o.job", (dataset,))]


#: Batch's states for a job whose container has ended.
BATCH_ENDED = ("SUCCEEDED", "FAILED")


def container_ended(conn, batch_client: Callable[[], Any], jobs: list[int]) -> list[int]:
    """Those of ``jobs`` every one of whose Batch jobs has ended, or is one Batch no longer lists.

    A job's Batch jobs are its ``batch_job_id`` and every submission ``jobs.attempts`` records
    (a hedged straggler is terminated and its job submitted again, and the terminated container
    may outlive the call that ended it). ``batch_client()`` makes a client with boto3 Batch's
    ``describe_jobs(jobs=[...])``, asked 100 ids at a time; it is called only when one of
    ``jobs`` has a ``batch_job_id``. A job without one (run here, not on Batch) is never
    returned: only the clock speaks for it. When the client cannot be made or a describe call
    fails, none is returned, and that is logged: the sets wait out their window as before.
    """
    rows = _query(conn, "SELECT id, batch_job_id, ARRAY(SELECT jsonb_object_keys(attempts)) AS submitted"
                        " FROM jobs WHERE id = ANY(%s) AND batch_job_id IS NOT NULL", (list(jobs),))
    of = {r["id"]: {r["batch_job_id"], *r["submitted"]} for r in rows}
    batch_ids = sorted(set().union(*of.values())) if of else []
    running: set[str] = set()
    try:
        client = batch_client() if batch_ids else None
        for i in range(0, len(batch_ids), 100):
            running.update(b["jobId"] for b in client.describe_jobs(jobs=batch_ids[i:i + 100])["jobs"]
                           if b["status"] not in BATCH_ENDED)
    except Exception as error:  # noqa: BLE001 - whatever Batch said, the clock still stands for these sets
        logger.warning("Batch did not answer for %d jobs (%s: %s); their sets keep their send window",
                       len(of), type(error).__name__, error)
        return []
    return sorted(job for job, ids in of.items() if not ids & running)


def set_index(conn, job: int) -> list[dict]:
    """One packet set's alerts by ``sid``, from its index file (:func:`rapidpipe.foundation.published.alert_index`):
    ``sid``, ``filename``, ``byte_offset``, ``byte_length``, ``schema_version``."""
    return alert_index(lambda sql, params: _query(conn, sql, params), job,
                       ("sid", "filename", "byte_offset", "byte_length", "schema_version"))


def set_gate(conn, job: int) -> dict | None:
    """The ``[gate]`` table of ``job``'s run, or ``None``."""
    return _query(conn, "SELECT r.settings -> 'gate' AS gate FROM jobs j"
                        " JOIN runs r ON r.id = j.run WHERE j.id = %s", (job,))[0]["gate"]


def stamp(conn, job: int, partition: int, first: int, last: int) -> None:
    """Record that every packet of ``job``'s set was acknowledged, in ``partition`` from ``first`` to ``last``."""
    with conn.cursor() as cur:
        cur.execute("UPDATE jobs SET kafka_published_at = now(), kafka_partition = %s,"
                    " kafka_first_offset = %s, kafka_last_offset = %s WHERE id = %s",
                    (partition, first, last, job))
    conn.commit()


def headers(job: int, sid: int) -> list[tuple[str, bytes]]:
    """A packet message's identity headers."""
    return [("rapid-set", str(job).encode()), ("rapid-sid", str(sid).encode())]


def identity(message_headers) -> tuple[int, int] | None:
    """``(set, sid)`` from a message's headers, or ``None`` when it carries no identity."""
    found = dict(message_headers or ())
    try:
        return int(found["rapid-set"]), int(found["rapid-sid"])
    except (KeyError, ValueError):
        return None


def messages(index: list[dict]) -> list[tuple[int, bytes]]:
    """``(sid, value)`` for every packet of a set, in the index's order.

    A value is the wire header of the row's ``schema_version`` and the record its block holds.

    An Avro packet file downloaded into the cache is removed once read, so a long-lived sweep's disk does not grow.
    """
    containers: dict[str, dict[int, bytes]] = {}
    out = []
    for row in index:
        if row["filename"] not in containers:
            path = get(row["filename"])
            with path.open("rb") as stream:     # each block's record, inflated, by the block's offset
                containers[row["filename"]] = {block.offset: block.bytes_.getvalue()
                                               for block in fastavro.block_reader(stream)}
            discard(path)
        out.append((row["sid"], wire.header(schema_id(row["schema_version"]))
                    + containers[row["filename"]][row["byte_offset"]]))
    return out


def deliver(conn, job: int, producer: Any, topic: str, answer: dict | None = None,
            stamped: bool = True) -> dict[str, Any]:
    """Unless the quality gate holds it, send packet set ``job``, flush, read every
    acknowledgement and stamp the set; a copy (``stamped`` false) leaves the stamp as it is.

    ``answer`` is the gate's answer for the set when the caller read it already
    (:func:`publish`, for a pass's sets at once); without one the gate is asked here.
    Returns the set's ``packets``, ``bytes``, ``largest`` message,
    ``partition``, ``first`` and ``last`` offsets; for a held set, nothing
    sent, ``held`` with the gate's answer. A flush that does not
    finish raises :class:`FlushStalled`, and a failed acknowledgement its
    own error, with nothing stamped.
    """
    if answer is None:
        answer = gate.decide(conn, job, set_gate(conn, job))
    if not answer["send"]:
        logger.warning("packet set %d: held by the quality gate (%s); not sent", job, answer["reason"])
        return {"job": job, "held": answer}
    key = str(job).encode()
    batch = messages(set_index(conn, job))
    futures = [producer.send(topic, key=key, value=value, headers=headers(job, sid))
               for sid, value in batch]
    try:
        producer.flush(timeout=ACK_TIMEOUT_S)
    except Exception as error:  # noqa: BLE001 - whatever the client raised, it is not draining
        raise FlushStalled(f"packet set {job}: the flush did not finish ({error})") from error
    acks = [future.get(timeout=ACK_TIMEOUT_S) for future in futures]
    partitions = {ack.partition for ack in acks}
    if len(partitions) > 1:
        raise RuntimeError(f"packet set {job}: acknowledged in partitions {sorted(partitions)}, not one")
    sizes = [len(value) for _, value in batch]
    result = {"job": job, "packets": len(batch), "bytes": sum(sizes), "largest": max(sizes, default=0),
              "partition": next(iter(partitions), None),
              "first": min((a.offset for a in acks), default=None),
              "last": max((a.offset for a in acks), default=None)}
    if stamped:
        stamp(conn, job, result["partition"], result["first"], result["last"])
    logger.info("packet set %d: %d packets, %d bytes acknowledged on %s in partition %s offsets %s..%s; %s",
                job, result["packets"], result["bytes"], topic, result["partition"], result["first"],
                result["last"], "stamped" if stamped else "a copy, not stamped")
    return result


def publish(connect: Callable[[], Any], run: int, producer: Any, topic: str,
            batch_client: Callable[[], Any] | None = None) -> dict[str, Any]:
    """Send every unstamped official packet set of ``run`` to ``topic`` through :func:`deliver`,
    one set at a time, except those still their container's to send: inside their job's
    :data:`SETTLE_S` and, when ``batch_client`` is given, not shown by Batch to have ended
    (:func:`container_ended`; the client is made only when such a set has a Batch job).

    ``connect()`` is a context manager yielding a connection, opened once for
    the pass; ``producer`` has kafka-python's ``send(topic, key=, value=,
    headers=)`` returning a future and ``flush(timeout=)``. Returns the sets
    stamped, packets, bytes, the largest message, the sets left ``waiting``
    in their settle window (those the gate would send; one it holds is not waiting for
    anything), the sets the quality gate ``held``, inside the window or past it, the run's ``late`` count
    (:func:`late_sets`, this pass's sends included) and the wall time. A set with a failed
    acknowledgement is left unstamped and the next set is tried; a flush
    that times out leaves its set and every later one unstamped; then
    :class:`PublishError` names the sets that failed. The gate is read for the
    pass's sets at once (:func:`rapidpipe.foundation.gate.decide_all`), never kept
    from an earlier pass.
    """
    started = time.monotonic()
    sets, failed, packets, total, largest = [], {}, 0, 0, 0
    with connect() as conn:
        settling = settling_sets(conn, run)
        due = unpublished_sets(conn, run)
        if settling and batch_client is not None:
            over = container_ended(conn, batch_client, settling)
            settling = [job for job in settling if job not in over]
            due = sorted(due + over)
        unstamped = settling + due
        answers = gate.decide_all(conn, unstamped, set_gate(conn, unstamped[0])) if unstamped else {}
        waiting = [job for job in settling if answers[job]["send"]]
        held = [job for job in settling if not answers[job]["send"]]
        for job in due:
            try:
                sent = deliver(conn, job, producer, topic, answers.get(job))
            except FlushStalled as error:
                failed[job] = error
                logger.error("%s; the pass stops here", error)
                break
            except Exception as error:  # noqa: BLE001 - any failed acknowledgement leaves the set unstamped
                failed[job] = error
                logger.exception("packet set %d: an acknowledgement failed (%s: %s); left unstamped",
                                 job, type(error).__name__, error)
                continue
            if "held" in sent:
                held.append(job)
                continue
            sets.append(job)
            packets += sent["packets"]
            total += sent["bytes"]
            largest = max(largest, sent["largest"])
        late = late_sets(conn, run)
    if failed:
        named = "; ".join(f"{job}: {type(error).__name__}: {error}" for job, error in sorted(failed.items()))
        raise PublishError(f"run {run}: packet sets {sorted(failed)} left unstamped after a failed"
                           f" acknowledgement ({named}); stamped {sets}")
    return {"run": run, "topic": topic, "sets": sets, "packets": packets, "bytes": total,
            "largest_message": largest, "waiting": waiting, "held": sorted(held), "late": late,
            "seconds": round(time.monotonic() - started, 3)}


def copy(connect: Callable[[], Any], dataset: str, producer: Any, topic: str) -> dict[str, Any]:
    """Send every official packet set of ``dataset`` (:func:`official_sets`) to ``topic`` through
    :func:`deliver`, one set at a time, stamping none.

    ``connect`` and ``producer`` are :func:`publish`'s. Each set's gate is its own run's, asked
    as the set is reached. Returns the sets sent, packets, bytes, the largest message, the sets
    the gate ``held`` and the wall time. The first set that fails stops the copy:
    :class:`PublishError` names it and the sets already sent.
    """
    started = time.monotonic()
    sets, held, packets, total, largest = [], [], 0, 0, 0
    with connect() as conn:
        for job in official_sets(conn, dataset):
            try:
                sent = deliver(conn, job, producer, topic, stamped=False)
            except Exception as error:  # noqa: BLE001 - whatever stopped the send, the copy is incomplete
                raise PublishError(f"dataset {dataset}: the copy to {topic} stopped at packet set {job}"
                                   f" ({type(error).__name__}: {error}); sent {sets}") from error
            if "held" in sent:
                held.append(job)
                continue
            sets.append(job)
            packets += sent["packets"]
            total += sent["bytes"]
            largest = max(largest, sent["largest"])
    return {"dataset": dataset, "topic": topic, "sets": sets, "packets": packets, "bytes": total,
            "largest_message": largest, "held": held, "seconds": round(time.monotonic() - started, 3)}


#: The job environment that stands for the ``[kafka]`` table's three SSM parameters, as a
#: launcher passes them (:func:`environment`) so a Batch job never reads SSM.
ENVIRONMENT = {"bootstrap_servers_parameter": "RAPIDPIPE_KAFKA_BOOTSTRAP_SERVERS",
               "topic_parameter": "RAPIDPIPE_KAFKA_TOPIC",
               "max_request_bytes_parameter": "RAPIDPIPE_KAFKA_MAX_REQUEST_BYTES"}


#: What an environment without a Kafka cluster holds as its bootstrap servers.
NO_CLUSTER = ["none"]


def environment(kafka_settings: dict, ssm: Any = None) -> dict[str, str]:
    """The ``[kafka]`` parameters' values as the environment :func:`endpoint` reads first."""
    found = endpoint(kafka_settings, ssm)
    return {ENVIRONMENT["bootstrap_servers_parameter"]: ",".join(found["bootstrap_servers"]),
            ENVIRONMENT["topic_parameter"]: found["topic"],
            ENVIRONMENT["max_request_bytes_parameter"]: str(found["max_request_bytes"])}


def endpoint(kafka_settings: dict, ssm: Any = None) -> dict[str, Any]:
    """The bootstrap servers, topic and maximum request bytes the ``[kafka]`` table's parameters hold.

    From the environment :data:`ENVIRONMENT` names when all three are set (a job its launcher
    passed them to), else from SSM, under this process's environment
    (:func:`rapidpipe.products.parameters.full_name`).
    """
    if all(os.environ.get(name) for name in ENVIRONMENT.values()):
        return {"bootstrap_servers": os.environ[ENVIRONMENT["bootstrap_servers_parameter"]].split(","),
                "topic": os.environ[ENVIRONMENT["topic_parameter"]],
                "max_request_bytes": int(os.environ[ENVIRONMENT["max_request_bytes_parameter"]])}
    if ssm is None:
        import boto3
        ssm = boto3.client("ssm")

    def value(name: str) -> str:
        return ssm.get_parameter(Name=parameters.full_name(kafka_settings[name]))["Parameter"]["Value"]

    return {"bootstrap_servers": value("bootstrap_servers_parameter").split(","),
            "topic": value("topic_parameter"),
            "max_request_bytes": int(value("max_request_bytes_parameter"))}


def client_config(bootstrap_servers: list[str]) -> dict[str, Any]:
    """kafka-python keyword arguments for the cluster's IAM auth, in this process's AWS region."""
    import boto3
    from aws_msk_iam_sasl_signer import MSKAuthTokenProvider
    from kafka.net.sasl.oauth import AbstractTokenProvider

    region = boto3.session.Session().region_name

    class _Token(AbstractTokenProvider):
        def token(self):
            return MSKAuthTokenProvider.generate_auth_token(region)[0]

    return {"bootstrap_servers": bootstrap_servers, "security_protocol": "SASL_SSL",
            "sasl_mechanism": "OAUTHBEARER", "sasl_oauth_token_provider": _Token()}


def producer(bootstrap_servers: list[str], max_request_bytes: int):
    """A kafka-python producer that waits for every in-sync replica, idempotent.

    Idempotence (kafka-python 3.0's default, named here so the contract does
    not rest on a library default) lets the broker drop a retried batch's
    duplicate. It was off from 2026-10-24 (PR 371) because the Batch job
    role lacked ``kafka-cluster:WriteDataIdempotently`` (run 57:
    ``ClusterAuthorizationFailedError`` on ``InitProducerIdRequest`` in every
    packet job); it came back once that grant was live (rapid_systems PR 425,
    2026-10-24 14:14 UTC).

    A message is given :data:`ACK_TIMEOUT_S` to be acknowledged, the wait
    :func:`deliver` gives its flush. Messages go in batches of up to
    :data:`BATCH_BYTES` after a :data:`LINGER_MS` wait: the client's
    16 KiB default is smaller than one packet (about 90 kB), so every
    packet was a request of its own. The batches are zstd-compressed (module docstring).
    """
    from kafka import KafkaProducer
    return KafkaProducer(acks="all", enable_idempotence=True, max_request_size=max_request_bytes,
                         delivery_timeout_ms=ACK_TIMEOUT_S * 1000,
                         batch_size=min(BATCH_BYTES, max_request_bytes), linger_ms=LINGER_MS,
                         compression_type=COMPRESSION,
                         **client_config(bootstrap_servers))
