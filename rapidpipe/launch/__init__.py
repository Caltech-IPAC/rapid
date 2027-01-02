"""Running one job on AWS Batch.

The launcher submits a job under a run and does nothing else. The job row and its recorded inputs are written first by
``rapidpipe.foundation.create_job``; :func:`submit` starts one Batch job
whose command is ``job run --job <id>`` after the image's ``rapidpipe``
entrypoint, and records the Batch job id on the job row
(``jobs.batch_job_id``) when given the connection, the in-container counterpart of ``rapidpipe job local``: it
runs the stage's ``run(job)`` and publishes (``rapidpipe.foundation.run_job``).
A retry is a resubmission of the same job: ``job run`` stops on a
published job and otherwise takes the next attempt. Nothing retries here.

Deployment configuration comes from the environment and the caller, never
a committed value: ``RAPIDPIPE_BATCH_JOB_QUEUE``, the job definition (name,
``name:revision`` or ARN) as an argument, ``RAPIDPIPE_OUTPUTS_ROOT`` (an
``s3://`` URL, passed into the container), ``RAPIDPIPE_EXPIRING_ROOT`` beside it when set
(:mod:`rapidpipe.products.stores`), ``RAPID_DB_SECRET_ID`` passed in
when set (the job definition's ``RAPID_PARAMETER_PATH`` names the
database otherwise, ``rapidpipe.db.connection``), the launcher's own
database server and database name (:func:`job_environment`), and optionally
``RAPIDPIPE_BATCH_JOB_NAME_PREFIX`` (default ``rapid``). ``boto3`` is
imported only by :func:`batch_client`, the one indirection a test replaces.

This subpackage may import ``rapidpipe.stages`` and the layers below it,
and is never imported by a stage module.
"""

from __future__ import annotations

import datetime
import os
import threading
from typing import Any

from rapidpipe.db.connection import parameter_tree_environment
from rapidpipe.foundation import attempts, publish_kafka
from rapidpipe.foundation.bookkeeping import admit
from rapidpipe.foundation.local import failure_reason
from rapidpipe.foundation.loop import RERUN_SUFFIX
from rapidpipe.products import stores

__all__ = ["LaunchError", "batch_client", "find", "job_environment", "memory_mib", "spot", "submit", "vcpus"]


class LaunchError(Exception):
    """A job that could not be started: a missing or unusable setting."""


#: Batch takes 50 submissions a second from an account (its quota, not adjustable, read 2027-01-02), which a pass
#: submitting several at a time can reach. Adaptive retries slow the client to what Batch takes, where the
#: default gives up after four and the submission's job is failed. The pool is the connections kept open.
BATCH_CLIENT = {"retries": {"mode": "adaptive", "max_attempts": 10}, "max_pool_connections": 32}


def batch_client() -> Any:
    import boto3
    from botocore.config import Config

    return boto3.client("batch", config=Config(**BATCH_CLIENT))


def _name(stage: str, job_id: int) -> str:
    """The Batch job name of a job's submission, before any suffix."""
    return f"{os.environ.get('RAPIDPIPE_BATCH_JOB_NAME_PREFIX') or 'rapid'}-{stage}-{job_id}"


def find(job_id: int, stage: str, launched: datetime.datetime, *, queues: list[str], database: str | None,
         client: Any) -> tuple[dict | None, bool]:
    """The Batch job that is job ``job_id``'s, for a row that carries no ``batch_job_id``: ``(job, sure)``.

    Read from what :func:`submit` gives every submission: the name (a rerun's too), the command (``job run --job
    <id>``) and the database in its environment (``PGDATABASE``), since two databases of one server
    number their jobs alike. A Batch job of that name on ``queues`` made before ``launched`` (the row's,
    less a minute for the two clocks) or given another ``database`` is not the row's. ``job`` is
    Batch's description of the newest that is, ``None`` when there is none. ``sure`` is false when
    one of that name and time does not say its database, or ``database`` is ``None``: it cannot be told whose
    it is. Batch keeps an ended job at least 7 days, so no answer is an answer only within them.
    """
    since = (launched - datetime.timedelta(minutes=1)).timestamp() * 1000
    ids = [j["jobId"] for queue in queues for suffix in ("", RERUN_SUFFIX)
           for page in client.get_paginator("list_jobs").paginate(
               jobQueue=queue, filters=[{"name": "JOB_NAME", "values": [_name(stage, job_id) + suffix]}])
           for j in page["jobSummaryList"] if j["createdAt"] >= since]
    ours, sure = [], True
    for i in range(0, len(ids), 100):
        for described in client.describe_jobs(jobs=ids[i:i + 100])["jobs"]:
            container = described.get("container", {})
            named = {e["name"]: e.get("value") for e in container.get("environment", [])}.get("PGDATABASE")
            if container.get("command") != ["job", "run", "--job", str(job_id)]:
                continue
            if named is None or database is None:
                sure = False
            elif named == database:
                ours.append(described)
    return max(ours, key=lambda d: d["createdAt"], default=None), sure


def submit(job_id: int, stage: str, *, job_definition: str, conn: Any = None, client: Any = None,
           memory_mib: int | None = None, vcpus: int | None = None, name_suffix: str = "",
           environment_extra: dict[str, str] | None = None, queue: str | None = None,
           one_attempt: bool = False, outputs_root: str | None = None,
           expiring_root: str | None = None) -> str:
    """Submit job ``job_id`` (of ``stage``) to Batch as ``job run --job <id>``; return the Batch job id.

    ``queue`` is the job queue, ``RAPIDPIPE_BATCH_JOB_QUEUE`` without one. With
    ``one_attempt`` (a Spot submission, :func:`spot`) the submission overrides the job
    definition's retry strategy to one attempt, so nothing retries on Spot; the loop's
    reconcile sends the next attempt to the prompt queue.
    With ``conn``, the id is recorded as the row's ``batch_job_id`` and its submission
    in ``jobs.attempts`` (``rapidpipe.foundation.attempts``), and committed; a
    resubmission replaces the id, so the row names its latest Batch job, and a
    ``failed`` row becomes ``launched`` again, so a loop started at once counts it
    pending, not failed, before its container starts. With
    ``memory_mib`` (the run's ``[batch.memory_mib]`` value for the stage, :func:`memory_mib`),
    the job asks for that memory instead of the job definition's, and with ``vcpus`` (its
    ``[batch.vcpus]`` value, :func:`vcpus`) for that many vCPUs. ``name_suffix`` ends
    the Batch job's name (the loop's rerun marks its one automatic rerun so).
    ``environment_extra`` (:func:`job_environment`) is added to the job's environment.
    ``outputs_root`` is the job's ``RAPIDPIPE_OUTPUTS_ROOT``. Without one it is this process's, and
    so is its ``RAPIDPIPE_EXPIRING_ROOT``, when set. A caller that names a root names its expiring one
    too, ``expiring_root``, or has none: the environment's is another root's.
    When the queue or the outputs root is missing, or the Batch request itself
    raises, the row (with ``conn``) is marked ``failed`` with the error as its
    ``refusal`` and the error propagates; a failure recording the id after an
    accepted request is not caught here.
    With ``conn``, a job of a stopped run is refused the same way, nothing sent
    (:func:`rapidpipe.foundation.bookkeeping.admit`): its share lock on the run's
    row is held from before the request until the id is recorded, so a stop of the
    run waits for a submission in flight and then finds its Batch job on the row.
    """
    def failed(exc: Exception) -> None:     # never left ``launched`` with nothing on Batch
        if conn is not None:
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute("UPDATE jobs SET state = 'failed', ended = now(), refusal = %s"
                            " WHERE id = %s AND state <> 'published'", (failure_reason(exc), job_id))
            conn.commit()

    queue = queue or os.environ.get("RAPIDPIPE_BATCH_JOB_QUEUE")
    root = outputs_root or os.environ.get("RAPIDPIPE_OUTPUTS_ROOT", "")
    refusal = None
    if not queue:
        refusal = LaunchError("RAPIDPIPE_BATCH_JOB_QUEUE is not set: export the Batch job queue to submit"
                              " to, or run the jobs here with the loop's --local")
    elif not root.startswith("s3://"):
        refusal = LaunchError(f"RAPIDPIPE_OUTPUTS_ROOT {root!r} is not an s3:// URL a Batch job can write:"
                              " export the s3:// outputs root, or run the jobs here with the loop's --local")
    expiring = None
    if refusal is None:
        try:
            expiring = stores.expiring_root(
                os.environ if outputs_root is None else {stores.EXPIRING_ROOT: expiring_root or ""}, root)
        except ValueError as exc:
            refusal = LaunchError(str(exc))
    if refusal is not None:
        failed(refusal)
        raise refusal
    values = {**(environment_extra or {}), "RAPIDPIPE_OUTPUTS_ROOT": root}
    if expiring:
        values[stores.EXPIRING_ROOT] = expiring
    if os.environ.get("RAPID_DB_SECRET_ID"):
        values["RAPID_DB_SECRET_ID"] = os.environ["RAPID_DB_SECRET_ID"]
    environment = [{"name": k, "value": v} for k, v in values.items()]
    overrides = {"command": ["job", "run", "--job", str(job_id)], "environment": environment}
    resources = [{"type": kind, "value": str(int(value))}
                 for kind, value in (("MEMORY", memory_mib), ("VCPU", vcpus)) if value is not None]
    if resources:
        overrides["resourceRequirements"] = resources
    request = {"jobName": _name(stage, job_id) + name_suffix, "jobQueue": queue,
               "jobDefinition": job_definition, "containerOverrides": overrides}
    if one_attempt:
        request["retryStrategy"] = {"attempts": 1}
    try:
        if conn is not None:
            with conn.cursor() as cur:
                cur.execute("SELECT run FROM jobs WHERE id = %s", (job_id,))
                admit(cur, cur.fetchone()[0])
        response = (client or batch_client()).submit_job(**request)
    except Exception as exc:
        failed(exc)
        raise
    if conn is not None:
        with conn.cursor() as cur:
            cur.execute("UPDATE jobs SET batch_job_id = %s, state = CASE WHEN state = 'failed'"
                        " THEN 'launched' ELSE state END WHERE id = %s", (response["jobId"], job_id))
            attempts.record(cur, job_id, response["jobId"], {
                "queue": queue, "submitted": attempts.now(), "why": "rerun" if name_suffix else "first"})
        conn.commit()
    return response["jobId"]


_environments: dict[tuple, dict[str, str]] = {}
_reading = threading.Lock()         # submissions made at a time read the environment once between them


def job_environment(settings: dict, ssm: Any = None) -> dict[str, str]:
    """What a job would read from SSM, read here once per process and passed in its environment.

    The database endpoint and secret name of ``RAPID_PARAMETER_PATH``'s tree
    (``rapidpipe.db.connection.parameter_tree_environment``) unless this
    process has its own ``PGHOST``, and the run's ``[kafka]`` endpoint
    (``rapidpipe.foundation.publish_kafka.environment``) when the settings
    have the table. A job given both reads no SSM parameter. ``ssm`` is a
    test's SSM client. A run whose ``[kafka] send`` is false sends no packet
    set (``rapidpipe.foundation.publish_kafka.route``) and its jobs are given
    no endpoint.

    A process with its own ``PGHOST`` passes its ``PGHOST``, ``PGPORT`` and
    ``PGDATABASE``, the server and the database it is itself connected to
    and so the ones holding the job's row, and leaves the secret to the job
    definition: an environment may have several database servers and a
    server several databases, and the definition names one of each. Either
    way a job works on its launcher's server, in its launcher's database.
    A ``PGHOST`` only this machine can reach (a loopback address, which is a
    tunnel's end or a local container, or a socket's directory) is not
    passed: the job keeps the definition's server and takes the database
    alone.
    """
    path = os.environ.get("RAPID_PARAMETER_PATH")
    kafka = settings.get("kafka")
    host = os.environ.get("PGHOST")
    tree = None if host else path
    local = bool(host) and (host in ("localhost", "::1") or host.startswith(("127.", "/")))
    own = {name: os.environ[name] for name in (("PGDATABASE",) if local else ("PGHOST", "PGPORT", "PGDATABASE"))
           if host and os.environ.get(name)}
    # path: the [kafka] names are under its environment
    key = (tree, tuple(sorted(own.items())), path, tuple(sorted((kafka or {}).items())))
    with _reading:
        if key not in _environments:
            found = parameter_tree_environment(tree, ssm_client=ssm) if tree else {}
            found.update(own)
            if kafka and kafka.get("send", True):       # a run that sends nothing is given no endpoint
                found.update(publish_kafka.environment(kafka, ssm))
            _environments[key] = found
        return _environments[key]


def spot(settings: dict) -> dict | None:
    """The run's ``[batch.spot]`` table (``queue``, ``backlog``, ``hedge_factor``); ``None`` when it names
    no Spot queue, and then every submission goes to the prompt queue."""
    table = settings.get("batch", {}).get("spot") or {}
    return table if table.get("queue") else None


def memory_mib(settings: dict, stage: str) -> int | None:
    """The run's ``[batch.memory_mib]`` value for ``stage``; ``None`` (the job definition's) without one."""
    return settings.get("batch", {}).get("memory_mib", {}).get(stage)


def vcpus(settings: dict, stage: str) -> int | None:
    """The run's ``[batch.vcpus]`` value for ``stage``; ``None`` (the job definition's) without one."""
    return settings.get("batch", {}).get("vcpus", {}).get(stage)
