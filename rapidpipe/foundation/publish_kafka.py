"""Official packet sets onto a Kafka topic, each image once: the packet job's last act, and ``rapidpipe publish``.

The publisher that writes rows is :mod:`rapidpipe.foundation.publish`; this
module is the transport, and :func:`deliver` is its one send boundary. Every
path that sends goes through it: a packet job that its publisher has just
loaded and bound sends its own set there as its last act (``job run``, ``job
local``); ``rapidpipe publish --run <id>`` is the sweep (:func:`publish`) and
``rapidpipe publish --dataset <name> --topic <topic>`` the copy
(:func:`copy`). The boundary asks four things in turn, and a set that fails
one is not sent.

**Where the set's run sends** (:func:`route`), decided from the set's own run
whatever topic the caller brought. A run whose dataset is marked injected
(``datasets.injected``) sends nowhere, by any path, a person's copy
included; the dataset's row alone decides it, and the intake keeps that mark
true of the files the dataset holds. A run whose ``[kafka] send`` is false
sends nowhere, by any path. The run of a version label
(``processing_versions``, :mod:`rapidpipe.vpo.products`) sends to the topic
on its label's row and nowhere while that is null, as for a candidate under
test and a first label; a person's copy of it goes to the topic the person
names. A run with no label, a scratch run or a hand run of the loop, sends to
the topic its ``[kafka]`` table names. Such a set is reported ``silent``.

**The quality gate** (:func:`rapidpipe.foundation.gate.decide`, the run's
``[gate]`` table): a held set is not sent by any path, stays official,
unstamped and unrecorded, and is sent by a later sweep whose answer is send.

**Whether the image was sent to that topic already.** An image's alerts go
to a given topic once, whichever version of the processing makes them, and
the table ``alert_sends`` is the record that keeps it: one row per image and
topic. The image is its L2 file set (:data:`FILE_SET`),
the one name that is the same in every run, dataset and version. Every
version label shares one record of an image (``dataset`` ``''``); a run with
no label is a test in a dataset of its own and its images are that dataset's
alone, so two scratch runs of the same simulated files each send theirs. A
reprocess under a new label therefore sends nothing for an image its topic
has (``already_sent``, naming the set that was sent), sends a later arrival
once, and, given a new topic, sends every image it has once there.

**Whether another sender has it** (:func:`claim`). A sender inserts the
image's row before it sends anything and completes it on the brokers'
acknowledgements (:func:`complete`: ``sent_at``, the partition and the first
and last offsets, in one transaction with the stamp). The row's primary key
lets one of two senders at the same moment insert; the other is told
``claimed`` and sends nothing. A send and its record cannot be one act
without the brokers' transactions, which the pipeline does not use, so
"once" is exact in two senses and nearly so in a third: a completed send is
never repeated; two senders never both send; and a send cut off between its
claim and its completion is finished by the next sender to reach the image,
once the claim is known dead: the sender's process gave it up
(:func:`give_up`, a failed flush or acknowledgement), or a packet job's own
container made it and Batch shows that job ended (:func:`container_ended`),
or it is older than :data:`SETTLE_S`, the longest a send takes. The
finisher sends the set that claimed, not its own, so if the first sender
died after the brokers had its messages, the one case a message repeats,
the repeat carries the same ``rapid-set`` and ``rapid-sid`` and a consumer
drops it by that identity. Nothing here tries to be exactly-once beyond
that.

What the record does not know: it is the pipeline database's and is emptied
with it, so after a fresh start nothing remembers what an existing topic was
sent (a first label names no topic for that reason, and a person names it
when sending is meant to start); and a topic deleted and made again under
the same name is still recorded as sent. A person who means to fill such a
topic again deletes its rows from ``alert_sends`` (``DELETE FROM alert_sends
WHERE topic = ...``) or names a new topic.

The stamp (``jobs.kafka_published_at`` with ``kafka_partition``,
``kafka_first_offset``, ``kafka_last_offset``, which
``scripts/consume_packets.py`` seeks to) is written when a set is sent by
its own job or by a sweep, to its run's own topic, and records the latest
such send; a copy writes none; a set whose image another set carried
(``already_sent``) is never stamped. The record holds the coordinates for
each topic.

The sweep sends every official packet set of the run (an open ``packets``
binding) whose image the record does not hold as sent to the run's topic:
the re-publication verb, and the recovery sweep for a container that died
before its acknowledgements, so the set is sent without rerunning its
science. It leaves a set alone while its job's container may still send it:
the job records its end when it publishes, before its send, so that end
starts a window of :data:`SETTLE_S`;
but what the sweep waits for is a fact, the container having ended, and
Batch states it: a set whose Batch job has ended (:func:`container_ended`;
the record is committed before the process exits, so an unsent set of an
ended container is one nobody will send) is the sweep's at once. The clock
stands only where Batch cannot answer: a job run here with no Batch job,
or a describe call that failed. A set still its container's is reported as ``waiting``, unless the
gate holds it, which is known at once and reported as ``held``: the window
is for a send, and a held set has none coming. The loop
does not sweep: a pass that sends sets one at a time holds submission
behind them (58 sets took 43 minutes, measured 2026-12-03), so the sweep
is run beside the loop, as its own process.

The copy sends every official packet set of the dataset, whichever run made
it, to the named topic through the same boundary, so the gate holds there
what it holds here, the copy is recorded as any send, and a second copy
sends nothing. A copy of a run that sends nowhere is refused.

Each packet of a set is read from the outbox (the container the
set's index file names, through :func:`rapidpipe.foundation.prefix.get`;
a download is removed from the cache once read, and a set sent again is
downloaded again) and sent as one message:

- key the packet set's job id, as decimal ASCII, so a set's messages
  share one partition and keep their order there, and a run's sets
  spread over the topic's partitions (keyed by dataset, a run would fill
  one partition and load one leader);
- headers ``rapid-set`` (the packet set's job id) and ``rapid-sid`` (the
  packet's ``sid``), the foundation's packet identity, as decimal ASCII;
- value the alert in the Confluent wire format, as Rubin's alerts are
  sent: five bytes, a zero and the schema version's id as a big-endian
  integer (``00.09`` is 9), then the packet's Avro record without its
  schema, the bytes its block of the outbox container inflates to.
  ``rapid_alert_packet.deserialize_alert`` reads it, finding the schema by
  the id among the files that package ships; there is no registry
  service. The schema is left out because it would be 37,650 bytes of a
  mean 218,120 in every message (measured on the topic 2026-12-04).

The producer compresses its batches with zstd, which the brokers store and
every client undoes unasked: the cutouts are FITS files, whose headers and
padding are most of a record that the pixels' own compression leaves. zstd
is the pipeline's one codec for alerts on Kafka, measured on the pipeline's
own packet sets (2026-12-11) against the two alternatives: a zstd
batch is 0.370 of its alerts' size, gzip 0.396 (kafka-python's gzip is level
9 and has no setting) and lz4 0.417, and six senders reach 442 MB/s of alerts
against 135 and 408. A batch names its own codec,
so a reader needs no setting, only a client that has
zstd (Kafka 2.1 or later; kafka-python needs the ``zstandard`` package).
The client also checksums every batch, in pure Python at 14 MiB/s a sender
unless the ``crc32c`` package is installed; both packages are in the rapid
environment.

A set's messages are produced, the producer flushed, every acknowledgement
read, and only then is the send recorded and the set stamped. Concurrent
sets interleave in a partition, so the range's length is
not the set's count. No message waits in the producer behind another set:
thousands of packets queued before one flush can outwait the client's
delivery timeout, and kafka-python 3.0.11's expiry path then kills its
sender thread and leaves ``flush()`` waiting for ever (seen 2026-10-23). A
failed acknowledgement leaves the set
unrecorded and unstamped, its claim given up; a flush that does not finish
in :data:`ACK_TIMEOUT_S` stops a ``publish`` pass there; either way
``publish`` then raises, so the verb exits non-zero and the next pass sends
those sets again.

Settings: the ``[kafka]`` table of a settings file (``--settings``, by
default the shipped ``rapidpipe/settings/base.toml``; the run's
own body for a packet job) names the SSM parameters that hold the
bootstrap servers, the topic and the maximum request size, never their
values, and ``send``, false for a run none of whose sets is ever sent. The cluster's auth is IAM (``SASL_SSL``/``OAUTHBEARER`` with
``aws_msk_iam_sasl_signer``) under the caller's AWS credentials and region.

**Making a topic.** The marker's move makes the topic it gives a label where
the cluster lacks it (:func:`make_topic`; :mod:`rapidpipe.vpo.products`,
"The topic"), with the partitions it is told and its cap on each partition's
size (``retention.bytes``); the topic's replication and how long it keeps a
message are the cluster's defaults. Nothing here deletes a topic.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable

import fastavro
import psycopg2.errors
import psycopg2.extras
from rapid_alert_packet import schema_id, wire

from rapidpipe.foundation import gate
from rapidpipe.foundation.prefix import discard, get
from rapidpipe.foundation.published import alert_index
from rapidpipe.products import parameters

logger = logging.getLogger(__name__)

#: Seconds to wait for one set's flush, and then for each of its acknowledgements; the producer's
#: own delivery timeout is the same (:func:`producer`). Half an hour, because packet jobs end in
#: bursts and the brokers then take minutes to drain them: a burst of 300 sets is about 138 GB,
#: and the client's default of 120 s fails such sends (seen 2026-12-03).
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


class ClaimantFailed(PublishError):
    """A cut-off send could not be finished with the set that claimed the image; names the claim's row."""


def _query(conn, sql: str, params=()) -> list[dict]:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params)
        rows = [dict(r) for r in cur.fetchall()]
    conn.commit()
    return rows


#: A packet set's image, as SQL over its job ``j`` and that job's run ``r``: the L2 file set, the
#: stem the intake read whose L2 row the set's own difference was made from (the ``sources`` input
#: of its scope, then that difference's ``l2files`` input); for a set made from an imported epoch,
#: which no intake read, its dataset and scope, which name the image nowhere else.
FILE_SET = """COALESCE(
    (SELECT i.scope ->> 'file' FROM job_inputs s
     JOIN job_inputs l ON l.job = s.source_job AND l.kind = 'input' AND l.product = 'l2files'
     JOIN jobs i ON i.id = l.source_job
     WHERE s.job = j.id AND s.kind = 'input' AND s.product = 'sources' AND s.key -> 'expid' = j.scope -> 'expid'
     AND s.key -> 'sca' = j.scope -> 'sca' AND s.key -> 'fid' = j.scope -> 'fid'
     ORDER BY s.source_job, l.source_job LIMIT 1),
    format('%%s/%%s/%%s/%%s', r.dataset, j.scope ->> 'expid', j.scope ->> 'sca', j.scope ->> 'fid'))"""

_OFFERED = """
    SELECT j.id AS job, j.ended IS NOT NULL AND j.ended > now() - make_interval(secs => %s) AS settling
    FROM jobs j
    JOIN runs r ON r.id = j.run
    JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = j.id
    WHERE j.run = %s AND j.stage = 'packet' AND {unsent}
    ORDER BY j.id"""
_UNSTAMPED = _OFFERED.format(unsent="j.kafka_published_at IS NULL")
_UNSENT = _OFFERED.format(unsent="NOT EXISTS (SELECT 1 FROM alert_sends a WHERE a.dataset = %s AND a.topic = %s"
                                 f" AND a.sent_at IS NOT NULL AND a.file_set = {FILE_SET})")


def _offered(conn, run: int, settle_s: float, where: dict | None) -> list[dict]:
    if where is None:
        return _query(conn, _UNSTAMPED, (settle_s, run))
    return _query(conn, _UNSENT, (settle_s, run, where["dataset"], where["topic"]))


def unpublished_sets(conn, run: int, settle_s: float = SETTLE_S, where: dict | None = None) -> list[int]:
    """The run's official packet sets not yet sent whose job ended more than ``settle_s`` ago.

    Not yet sent is, with ``where`` (:func:`route`'s answer for the run), an image the record does
    not hold as sent to that topic, by this set or any other; without, a set never stamped."""
    return [r["job"] for r in _offered(conn, run, settle_s, where) if not r["settling"]]


def settling_sets(conn, run: int, settle_s: float = SETTLE_S, where: dict | None = None) -> list[int]:
    """The run's official packet sets not yet sent (:func:`unpublished_sets`) whose job ended within ``settle_s``."""
    return [r["job"] for r in _offered(conn, run, settle_s, where) if r["settling"]]


def late_sets(conn, run: int, settle_s: float = SETTLE_S) -> int:
    """How many of the run's official packet sets were stamped more than ``settle_s`` after their job
    ended: sent by a sweep, not by their own job (its send failed, or the gate held the set then).
    A lower bound, since the sweep may take a set as soon as its container has ended: such a set is
    stamped inside the window and is not counted here."""
    return _query(conn, "SELECT count(*) AS n FROM jobs j JOIN official o ON o.closed_at IS NULL"
                        " AND o.product = 'packets' AND o.job = j.id WHERE j.run = %s AND j.stage = 'packet'"
                        " AND j.kafka_published_at > j.ended + make_interval(secs => %s)",
                  (run, settle_s))[0]["n"]


#: Why a claim's own packet set ``c.job`` can no longer be sent, as SQL over the claim ``c``; null when it can.
_CANNOT_SEND = """CASE
    WHEN NOT EXISTS (SELECT 1 FROM official x WHERE x.closed_at IS NULL AND x.product = 'packets' AND x.job = c.job)
        THEN 'packet set ' || c.job || ', which holds the claim, is no longer official' END"""
#: A claim ``c`` that was cut off: not completed, and older than the settle window (a claim given up is dated the epoch).
_CUT_OFF = "c.sent_at IS NULL AND c.claimed_at < now() - make_interval(secs => %s)"
#: The official packet sets of a run whose image its topic was not sent, each with the claim on the image, if any.
_UNSENT_AT = f"""
    SELECT j.id AS job, c.job AS claimant, c.file_set, c.topic, {_CUT_OFF} AS cut_off, {_CANNOT_SEND} AS cannot
    FROM jobs j
    JOIN runs r ON r.id = j.run
    JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = j.id
    LEFT JOIN alert_sends c ON c.dataset = %s AND c.topic = %s AND c.file_set = {FILE_SET}
    WHERE j.run = %s AND j.stage = 'packet' AND c.sent_at IS NULL
    ORDER BY j.id"""
#: The cut-off claims a label's own sets hold, on any topic: what is left of its sends when it names none.
_CUT_OFF_OF = f"""
    SELECT c.job AS claimant, c.file_set, c.topic, true AS cut_off, {_CANNOT_SEND} AS cannot
    FROM alert_sends c WHERE c.label = %s AND {_CUT_OFF} ORDER BY c.topic, c.file_set"""


def unsent(conn, run: int, settle_s: float = SETTLE_S) -> dict[str, Any]:
    """What a person must know of a version label's sends, since no duty sends a set its job did not:
    the label's ``topic`` (``"none"`` where its run's sets go nowhere, :func:`route`) and how many of
    the run's official packet sets are ``unsent``, their image not held by the record as sent there
    (every one of them, where there is no topic). Counted apart, of those: ``cut_off``, a claim on
    the image not completed and older than ``settle_s``, which only a sweep finishes;
    ``never_claimed``, where a topic is named, no sender having reached the image (the gate held
    it, or it was made before the topic was named); and ``cannot_send``, a cut-off claim whose
    own set can no longer be sent, being no longer official, so that
    every later sender fails on it and the image is sent nothing until a person deletes that row
    of ``alert_sends``: ``dead`` names the first five by ``file_set``, ``topic``, the claimant
    ``set`` and ``why``. The rest of ``unsent`` are inside their send's window. With no topic,
    ``cut_off`` and ``cannot_send`` are of the claims the label's own sets hold on any topic.

    Where the database has no ``alert_sends`` table (an image ahead of its migration), ``unsent``
    is words saying so and nothing is raised. What is not seen here: a claimant set that is
    official and whose files are gone from the store; its sender's failure names the row.
    """
    where = route(conn, run, None)
    topic = where["topic"]
    out: dict[str, Any] = {"topic": topic or "none"}
    try:
        if topic:
            rows = _query(conn, _UNSENT_AT, (settle_s, where["dataset"], topic, run))
            out["unsent"] = len({r["job"] for r in rows})
            out["never_claimed"] = sum(r["claimant"] is None for r in rows)
            claims = list({(r["file_set"], r["topic"]): r for r in rows if r["cut_off"]}.values())
        else:
            out["unsent"] = _query(conn, "SELECT count(*) AS n FROM jobs j JOIN official o ON o.closed_at IS NULL"
                                         " AND o.product = 'packets' AND o.job = j.id WHERE j.run = %s"
                                         " AND j.stage = 'packet'", (run,))[0]["n"]
            claims = _query(conn, _CUT_OFF_OF, (where["label"], settle_s)) if where["label"] else []
    except psycopg2.errors.UndefinedTable:
        conn.rollback()
        return {**out, "unsent": "not counted: this database has no alert_sends table (database/2026-12-24-alert-sends.sql)"}
    dead = [{"file_set": r["file_set"], "topic": r["topic"], "set": r["claimant"], "why": r["cannot"]} for r in claims if r["cannot"]]
    out.update(cut_off=len(claims), cannot_send=len(dead))
    if dead:
        out["dead"] = dead[:5]
    return out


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
    fails, none is returned, and that is logged: the sets wait out their window.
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


def route(conn, run: int, topic: str | None, copy: bool = False) -> dict:
    """Where ``run``'s packet sets go, decided from the run alone: ``topic`` (``None`` for nowhere,
    with ``why``), ``label`` (its version label, or ``None``) and ``dataset`` (the record's:
    ``''`` for a label's run, else the run's own).

    ``topic`` is what the caller would send to: the run's ``[kafka]`` table's, or the one a copy
    names (``copy``). A run whose dataset is marked injected goes nowhere, and one whose ``[kafka]
    send`` is false, whoever asks. A version
    label's run goes to the topic on its label's row and nowhere while that is null; a copy of it
    goes where the person named. A run with no label goes to ``topic``.
    """
    row = _query(conn, "SELECT r.dataset, d.injected, r.settings -> 'kafka' -> 'send' AS send, v.label, v.topic FROM runs r"
                       " JOIN datasets d ON d.name = r.dataset LEFT JOIN processing_versions v ON v.run = r.id WHERE r.id = %s", (run,))[0]
    why = None
    if row["injected"] is not None:
        topic, why = None, (f"run {run}'s dataset, {row['dataset']}, is injected (catalogue version {row['injected']}):"
                            " its sets go to no topic")
    elif row["send"] is False:
        topic, why = None, f"run {run}'s [kafka] send is false: its sets go to no topic"
    elif row["label"] is not None and not copy:
        topic = row["topic"]
        why = None if topic else (f"run {run}'s version label, {row['label']}, names no topic"
                                  " (rapidpipe vpo current LABEL --topic gives the current label one)")
    return {"topic": topic, "why": why, "label": row["label"], "dataset": "" if row["label"] is not None else row["dataset"]}


def set_image(conn, job: int) -> dict:
    """Packet set ``job``'s ``run`` and ``file_set`` (:data:`FILE_SET`), the image its alerts are of."""
    return _query(conn, f"SELECT j.run, {FILE_SET} AS file_set FROM jobs j JOIN runs r ON r.id = j.run"
                        " WHERE j.id = %s", (job,))[0]


def claim(conn, job: int, where: dict, file_set: str, sender: str, ended: Any = ()) -> tuple[str, int]:
    """Claim the image ``file_set`` on ``where``'s topic for ``job``, before anything is sent.

    Returns ``("send", job)`` when the image was nobody's and is now this sender's;
    ``("already_sent", other)`` when the record holds it as sent, by the set ``other``;
    ``("claimed", other)`` when another sender's claim stands; and ``("send", other)`` when a
    claim was cut off and is taken over, the set to send being the one that claimed, so a repeat
    carries the identity the first send carried. A claim is cut off when it was given up
    (:func:`give_up`), when it is older than :data:`SETTLE_S`, or when a packet job's own
    container made it and that job is in ``ended``, the jobs Batch shows ended. The primary key
    lets one of two senders insert; the loser reads the winner's row.
    """
    key = (where["dataset"], file_set, where["topic"])
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO alert_sends (dataset, file_set, topic, job, label, sender) VALUES (%s, %s, %s, %s, %s, %s)"
                        " ON CONFLICT DO NOTHING", (*key, job, where["label"], sender))
            if cur.rowcount == 1:
                found = ("send", job)
            else:
                cur.execute("SELECT job, sender, sent_at, claimed_at, claimed_at < now() - make_interval(secs => %s) AS old"
                            " FROM alert_sends WHERE dataset = %s AND file_set = %s AND topic = %s", (SETTLE_S, *key))
                other, by, sent_at, claimed_at, old = cur.fetchone()
                found = ("already_sent" if sent_at is not None else "claimed", other)
                if sent_at is None and (old or (by == "job" and other in ended)):
                    cur.execute("UPDATE alert_sends SET sender = %s, claimed_at = now() WHERE dataset = %s AND file_set = %s"
                                " AND topic = %s AND sent_at IS NULL AND claimed_at = %s", (sender, *key, claimed_at))
                    if cur.rowcount == 1:
                        found = ("send", other)
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    return found


def give_up(conn, where: dict, file_set: str) -> None:
    """Mark a claim whose send failed in a process still alive as cut off, so the next sender to
    reach the image takes it over at once instead of waiting out :data:`SETTLE_S`."""
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute("UPDATE alert_sends SET claimed_at = 'epoch' WHERE dataset = %s AND file_set = %s AND topic = %s"
                    " AND sent_at IS NULL", (where["dataset"], file_set, where["topic"]))
    conn.commit()


def complete(conn, where: dict, file_set: str, job: int, partition: int, first: int, last: int, stamped: bool) -> None:
    """Record that every packet of ``job``'s set was acknowledged on ``where``'s topic: the claim
    completed with the partition and offsets, and, with ``stamped``, the set's job stamped
    (:func:`stamp`), in one transaction."""
    with conn.cursor() as cur:
        cur.execute("UPDATE alert_sends SET sent_at = now(), kafka_partition = %s, kafka_first_offset = %s,"
                    " kafka_last_offset = %s WHERE dataset = %s AND file_set = %s AND topic = %s",
                    (partition, first, last, where["dataset"], file_set, where["topic"]))
    if stamped:
        stamp(conn, job, partition, first, last)
    else:
        conn.commit()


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


def deliver(conn, job: int, producer: Any, topic: str | None, answer: dict | None = None,
            sender: str = "job", ended: Any = ()) -> dict[str, Any]:
    """Send packet set ``job`` to where its run's sets go, unless its run sends nothing, the quality
    gate holds it, or its image was sent to that topic already or is another sender's; then flush,
    read every acknowledgement, complete the record and stamp the set.

    ``topic`` is the caller's: the ``[kafka]`` table's, or the one a copy names; :func:`route`
    decides from the set's own run what becomes of it. ``sender`` says who calls: ``job`` (the
    packet job's own container), ``sweep`` or ``copy``, which stamps nothing. ``answer`` is the
    gate's answer for the set when the caller read it already (:func:`publish`, for a pass's sets
    at once); without one the gate is asked here. ``ended`` is the jobs Batch shows ended
    (:func:`claim`).

    Returns one of: the set's ``packets``, ``bytes``, ``largest`` message, ``topic``,
    ``partition``, ``first`` and ``last`` offsets; ``silent`` with the reason, for a run that
    sends nowhere; ``held`` with the gate's answer; ``already_sent`` with the set that was sent
    (``finished`` beside it when this call finished that set's cut-off send); ``claimed`` with
    the set whose sender still has the image. Only the first has sent ``job``. A flush that does
    not finish raises :class:`FlushStalled`, and a failed acknowledgement its own error, with
    nothing completed or stamped and the claim given up (:func:`give_up`). When the set that
    failed is another's, a cut-off claim's being finished, the error is :class:`ClaimantFailed`,
    which names the claim's row: the claim is never taken from its set (a replacement sent after
    a send that did reach the brokers would repeat the alerts under another identity), so a
    claimant that can no longer be sent blocks its image until a person deletes that row, and
    :func:`unsent` counts it.
    """
    image = set_image(conn, job)
    where = route(conn, image["run"], topic, copy=sender == "copy")
    if where["topic"] is None:
        logger.info("packet set %d: not sent (%s)", job, where["why"])
        return {"job": job, "silent": where["why"]}
    if answer is None:
        answer = gate.decide(conn, job, set_gate(conn, job))
    if not answer["send"]:
        logger.warning("packet set %d: held by the quality gate (%s); not sent", job, answer["reason"])
        return {"job": job, "held": answer}
    found, sending = claim(conn, job, where, image["file_set"], sender, ended)
    if found != "send":
        logger.info("packet set %d: not sent, %s on %s is %s by packet set %d", job, image["file_set"],
                    where["topic"], "sent already" if found == "already_sent" else "claimed", sending)
        return {"job": job, found: sending, "topic": where["topic"]}
    try:
        result = _send(conn, sending, producer, where["topic"])
        complete(conn, where, image["file_set"], sending, result["partition"], result["first"], result["last"],
                 stamped=sender != "copy" and sending == job)
    except BaseException as error:
        give_up(conn, where, image["file_set"])
        if sending == job or not isinstance(error, Exception) or isinstance(error, FlushStalled):
            raise
        raise ClaimantFailed(
            f"packet set {job}: {image['file_set']} on {where['topic']} is claimed by packet set {sending}, whose cut-off"
            f" send could not be finished ({type(error).__name__}: {error}). The set that claimed is the one sent, so if"
            f" it can no longer be sent (its files gone, or it is no longer official) nothing is sent for this image"
            f" until a person deletes the claim: DELETE FROM alert_sends WHERE dataset = '{where['dataset']}' AND"
            f" file_set = '{image['file_set']}' AND topic = '{where['topic']}' AND sent_at IS NULL") from error
    logger.info("packet set %d: %d packets, %d bytes acknowledged on %s in partition %s offsets %s..%s; %s",
                sending, result["packets"], result["bytes"], where["topic"], result["partition"], result["first"],
                result["last"], "a copy, not stamped" if sender == "copy" else "stamped" if sending == job
                else f"a cut-off send finished in place of packet set {job}")
    return result if sending == job else {"job": job, "already_sent": sending, "topic": where["topic"], "finished": result}


def _send(conn, job: int, producer: Any, topic: str) -> dict[str, Any]:
    """Packet set ``job``'s messages produced to ``topic``, flushed and every acknowledgement read."""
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
    return {"job": job, "packets": len(batch), "bytes": sum(sizes), "largest": max(sizes, default=0), "topic": topic,
            "partition": next(iter(partitions), None),
            "first": min((a.offset for a in acks), default=None),
            "last": max((a.offset for a in acks), default=None)}


def publish(connect: Callable[[], Any], run: int, producer: Any, topic: str,
            batch_client: Callable[[], Any] | None = None) -> dict[str, Any]:
    """Send every official packet set of ``run`` whose image the record does not hold as sent to
    the run's topic (:func:`route`: its version label's, or ``topic``, the ``[kafka]`` table's, for
    a run with no label) through :func:`deliver`, one set at a time, except those still their
    container's to send: inside their job's
    :data:`SETTLE_S` and, when ``batch_client`` is given, not shown by Batch to have ended
    (:func:`container_ended`; the client is made only when such a set has a Batch job).

    ``connect()`` is a context manager yielding a connection, opened once for
    the pass; ``producer`` has kafka-python's ``send(topic, key=, value=,
    headers=)`` returning a future and ``flush(timeout=)``. Returns the sets
    stamped, packets, bytes, the largest message, the sets left ``waiting``
    in their settle window (those the gate would send; one it holds is not waiting for
    anything), the sets the quality gate ``held``, inside the window or past it, the run's ``late`` count
    (:func:`late_sets`, this pass's sends included) and the wall time; also the sets whose image
    another set had sent by the time they were reached (``already_sent``) and those another
    sender's claim still holds (``claimed``), and, for a run that sends nowhere, ``silent`` with
    the reason and nothing else done. A set with a failed
    acknowledgement is left unstamped and the next set is tried; a flush
    that times out leaves its set and every later one unstamped; then
    :class:`PublishError` names the sets that failed. The gate is read for the
    pass's sets at once (:func:`rapidpipe.foundation.gate.decide_all`), never kept
    from an earlier pass.
    """
    started = time.monotonic()
    sets, failed, packets, total, largest, already, claimed, over = [], {}, 0, 0, 0, [], [], []
    with connect() as conn:
        where = route(conn, run, topic)
        if where["topic"] is None:
            return {"run": run, "topic": None, "silent": where["why"], "sets": [], "packets": 0, "bytes": 0,
                    "largest_message": 0, "waiting": [], "held": [], "already_sent": [], "claimed": [],
                    "late": late_sets(conn, run), "seconds": round(time.monotonic() - started, 3)}
        topic = where["topic"]
        settling = settling_sets(conn, run, where=where)
        due = unpublished_sets(conn, run, where=where)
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
                sent = deliver(conn, job, producer, topic, answers.get(job), sender="sweep", ended=over)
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
            if "packets" not in sent:
                (already if "already_sent" in sent else claimed).append(job)
                sent = sent.get("finished")
                if sent is None:
                    continue
            else:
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
            "largest_message": largest, "waiting": waiting, "held": sorted(held), "already_sent": already,
            "claimed": claimed, "late": late, "seconds": round(time.monotonic() - started, 3)}


def copy(connect: Callable[[], Any], dataset: str, producer: Any, topic: str) -> dict[str, Any]:
    """Send every official packet set of ``dataset`` (:func:`official_sets`) to ``topic`` through
    :func:`deliver`, one set at a time, stamping none and recording each send.

    ``connect`` and ``producer`` are :func:`publish`'s. Each set's gate is its own run's, asked
    as the set is reached. Returns the sets sent, packets, bytes, the largest message, the sets
    the gate ``held``, those whose image ``topic`` was sent already (``already_sent``) or another
    sender has (``claimed``), and the wall time. The first set that fails stops the copy:
    :class:`PublishError` names it and the sets already sent; so does a set of a run that sends
    nowhere (its dataset injected, or ``[kafka] send`` false).
    """
    started = time.monotonic()
    sets, held, packets, total, largest, already, claimed = [], [], 0, 0, 0, [], []
    with connect() as conn:
        for job in official_sets(conn, dataset):
            try:
                sent = deliver(conn, job, producer, topic, sender="copy")
            except Exception as error:  # noqa: BLE001 - whatever stopped the send, the copy is incomplete
                raise PublishError(f"dataset {dataset}: the copy to {topic} stopped at packet set {job}"
                                   f" ({type(error).__name__}: {error}); sent {sets}") from error
            if "silent" in sent:
                raise PublishError(f"dataset {dataset}: not copied to {topic} or any topic: {sent['silent']}")
            if "held" in sent:
                held.append(job)
                continue
            if "packets" not in sent:
                (already if "already_sent" in sent else claimed).append(job)
                sent = sent.get("finished")
                if sent is None:
                    continue
            else:
                sets.append(job)
            packets += sent["packets"]
            total += sent["bytes"]
            largest = max(largest, sent["largest"])
    return {"dataset": dataset, "topic": topic, "sets": sets, "packets": packets, "bytes": total,
            "largest_message": largest, "held": held, "already_sent": already, "claimed": claimed,
            "seconds": round(time.monotonic() - started, 3)}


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
    duplicate. It needs ``kafka-cluster:WriteDataIdempotently`` in the
    sender's role: without that grant every send fails with
    ``ClusterAuthorizationFailedError`` on ``InitProducerIdRequest``.

    A message is given :data:`ACK_TIMEOUT_S` to be acknowledged, the wait
    :func:`deliver` gives its flush. Messages go in batches of up to
    :data:`BATCH_BYTES` after a :data:`LINGER_MS` wait: the client's
    16 KiB default is smaller than one packet (about 90 kB), which would
    make every packet a request of its own. The batches are zstd-compressed (module docstring).
    """
    from kafka import KafkaProducer
    return KafkaProducer(acks="all", enable_idempotence=True, max_request_size=max_request_bytes,
                         delivery_timeout_ms=ACK_TIMEOUT_S * 1000,
                         batch_size=min(BATCH_BYTES, max_request_bytes), linger_ms=LINGER_MS,
                         compression_type=COMPRESSION,
                         **client_config(bootstrap_servers))


def make_topic(kafka_settings: dict, topic: str, partitions: int, partition_bytes: int, dry: bool, admin: Any = None) -> bool:
    """Whether the cluster lacks ``topic``, which is then made with ``partitions`` partitions, each
    capped at ``partition_bytes`` (module docstring, "Making a topic"); ``dry`` asks the cluster to
    validate the request and makes nothing, so a dry run also shows whether the caller may make it.
    False, and nothing asked, in an environment without a cluster. ``admin`` is a kafka-python admin
    client, made here for the ``[kafka]`` endpoint when none is given, and closed here."""
    if admin is None:
        servers = endpoint(kafka_settings)["bootstrap_servers"]
        if servers == NO_CLUSTER:
            return False
        from kafka.admin import KafkaAdminClient
        admin = KafkaAdminClient(**client_config(servers))
    from kafka.admin import NewTopic
    try:
        if topic in admin.list_topics():
            return False
        admin.create_topics([NewTopic(topic, num_partitions=partitions, topic_configs={"retention.bytes": str(partition_bytes)})],
                            validate_only=dry)
        return True
    finally:
        admin.close()
