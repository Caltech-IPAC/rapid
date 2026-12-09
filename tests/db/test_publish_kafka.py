"""``rapidpipe publish``'s reads and its stamp against the schema.

Contract: the sets offered are the run's packet jobs with an open
``packets`` binding and a null ``kafka_published_at``; a closed binding,
another run, another stage or a stamped job is not offered; a job that
ended inside the settle window is not offered but is settling; ``stamp``
sets the column and the acknowledgement's coordinates, after which the job
is no longer offered; a set stamped past its job's settle window counts as
late, one stamped inside it does not.
"""

from __future__ import annotations

from psycopg2.extras import Json

from rapidpipe.foundation import publish_kafka
from tests.db.foundation_helpers import register_datasets


def _job(cur, run: int, stage: str = "packet") -> int:
    cur.execute("INSERT INTO jobs (run, stage, scope, state, published_attempt)"
                " VALUES (%s, %s, '{}', 'published', 1) RETURNING id", (run, stage))
    return cur.fetchone()[0]


def _bind(cur, job: int, product: str, expid: int, closed: bool = False) -> None:
    cur.execute("INSERT INTO official (product, key, job, opened_group, opened_by, opened_why,"
                " closed_group, closed_by, closed_at, closed_why) VALUES (%s, %s, %s, 1, 't', 't',"
                " %s, %s, CASE WHEN %s THEN now() END, %s)",
                (product, Json({"expid": expid}), job, 2 if closed else None,
                 "t" if closed else None, closed, "t" if closed else None))


def test_only_unstamped_official_packet_sets_of_the_run_are_offered(connect):
    conn = connect()
    with conn.cursor() as cur:
        runs = []
        register_datasets(cur, "D")
        for _ in range(2):
            cur.execute("INSERT INTO runs (who, why, revision, settings, survey, dataset)"
                        " VALUES ('t', 't', 'r', '{}', 'S', 'D') RETURNING id")
            runs.append(cur.fetchone()[0])
        offered, stamped, closed, other_run, settling = (_job(cur, runs[0]) for _ in range(5))
        cur.execute("UPDATE jobs SET run = %s WHERE id = %s", (runs[1], other_run))
        associate = _job(cur, runs[0], "associate")
        _job(cur, runs[0])  # a packet set with no binding
        for expid, job in enumerate((offered, stamped, other_run, settling)):
            _bind(cur, job, "packets", expid)
        _bind(cur, closed, "packets", 9, closed=True)
        _bind(cur, associate, "objects", 0)
        cur.execute("UPDATE jobs SET kafka_published_at = now() WHERE id = %s", (stamped,))
        cur.execute("UPDATE jobs SET ended = now() - make_interval(secs => %s) WHERE id = %s",
                    (2 * publish_kafka.SETTLE_S, offered))      # well past its job's send window
        cur.execute("UPDATE jobs SET ended = now() WHERE id = %s", (settling,))
    conn.commit()
    assert publish_kafka.unpublished_sets(conn, runs[0]) == [offered]
    assert publish_kafka.settling_sets(conn, runs[0]) == [settling]
    assert publish_kafka.late_sets(conn, runs[0]) == 0
    publish_kafka.stamp(conn, offered, 2, 40, 45)
    publish_kafka.stamp(conn, settling, 2, 46, 47)
    assert publish_kafka.unpublished_sets(conn, runs[0]) == []
    assert publish_kafka.late_sets(conn, runs[0]) == 1
    with conn.cursor() as cur:
        cur.execute("SELECT kafka_partition, kafka_first_offset, kafka_last_offset FROM jobs"
                    " WHERE id = %s", (offered,))
        assert cur.fetchone() == (2, 40, 45)


def test_a_datasets_official_sets_are_its_open_packet_bindings_of_any_run_stamped_or_not(connect):
    conn = connect()
    with conn.cursor() as cur:
        register_datasets(cur, "D", "E")
        runs = []
        for dataset in ("D", "D", "E"):
            cur.execute("INSERT INTO runs (who, why, revision, settings, survey, dataset)"
                        " VALUES ('t', 't', 'r', '{}', 'S', %s) RETURNING id", (dataset,))
            runs.append(cur.fetchone()[0])
        first, stamped, closed, difference = (_job(cur, runs[0]) for _ in range(4))
        second_run, other_dataset = _job(cur, runs[1]), _job(cur, runs[2])

        def bind(job, product, dataset, expid, is_closed=False):
            cur.execute("INSERT INTO official (product, key, job, opened_group, opened_by, opened_why,"
                        " closed_group, closed_by, closed_at, closed_why) VALUES (%s, %s, %s, 1, 't', 't',"
                        " %s, %s, CASE WHEN %s THEN now() END, %s)",
                        (product, Json({"dataset": dataset, "expid": expid, "sca": 1, "fid": 1}), job,
                         2 if is_closed else None, "t" if is_closed else None, is_closed,
                         "t" if is_closed else None))
        for expid, job in enumerate((first, stamped, second_run)):
            bind(job, "packets", "D", expid)
        bind(closed, "packets", "D", 8, is_closed=True)
        bind(difference, "diffimages", "D", 0)
        bind(other_dataset, "packets", "E", 0)
        cur.execute("UPDATE jobs SET kafka_published_at = now() WHERE id = %s", (stamped,))
    conn.commit()
    assert publish_kafka.official_sets(conn, "D") == sorted([first, stamped, second_run])
    assert publish_kafka.official_sets(conn, "E") == [other_dataset]


def test_container_ended_names_the_jobs_all_of_whose_batch_jobs_ended_and_none_without_a_batch_job(connect):
    conn = connect()
    with conn.cursor() as cur:
        register_datasets(cur, "D")
        cur.execute("INSERT INTO runs (who, why, revision, settings, survey, dataset)"
                    " VALUES ('t', 't', 'r', '{}', 'S', 'D') RETURNING id")
        run = cur.fetchone()[0]
        ended, running, unlisted, here, hedged = (_job(cur, run) for _ in range(5))
        for job, batch_id in ((ended, "b-ended"), (running, "b-running"), (unlisted, "b-unlisted"), (hedged, "b-second")):
            cur.execute("UPDATE jobs SET batch_job_id = %s, attempts = %s WHERE id = %s",
                        (batch_id, Json({batch_id: {}}), job))
        cur.execute("UPDATE jobs SET attempts = attempts || %s WHERE id = %s", (Json({"b-straggler": {}}), hedged))
    conn.commit()

    class Batch:
        def describe_jobs(self, jobs):
            states = {"b-ended": "SUCCEEDED", "b-running": "RUNNING", "b-second": "SUCCEEDED", "b-straggler": "RUNNING"}
            return {"jobs": [{"jobId": b, "status": states[b]} for b in jobs if b in states]}
    asked = [ended, running, unlisted, here, hedged]
    assert publish_kafka.container_ended(conn, Batch, asked) == sorted([ended, unlisted])
