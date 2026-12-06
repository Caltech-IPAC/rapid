"""The quality gate's read against the schema.

Contract: ``decide`` judges a packet set on the ``diffimages.infobitssci`` of
the difference of its own exposure and SCA, the ``sources`` input keyed by
its scope, however many other source sets it names (a packet job records the
source sets of the objects it associated with as ``sources`` inputs too: run
247's 132913 was held on another exposure's coverage); a set naming one
source set is judged on it; a run's first difference is judged, with no
other published, and another difference's bits never move the answer
(decision-gate-xsources-fraction, decision-infobitssci-gate).
"""

from __future__ import annotations

from psycopg2.extras import Json

from rapidpipe.foundation import gate
from tests.db.foundation_helpers import register_datasets


def _job(cur, run: int, stage: str, scope: dict) -> int:
    cur.execute("INSERT INTO jobs (run, stage, scope, state, published_attempt, manifest)"
                " VALUES (%s, %s, %s, 'published', 1, '{}') RETURNING id", (run, stage, Json(scope)))
    return cur.fetchone()[0]


def _difference(cur, run: int, scope: dict, infobitssci: int) -> int:
    """A difference job with its one ``diffimages`` row."""
    job = _job(cur, run, "difference", scope)
    corners = {f"{a}{n}": 0.0 for n in range(5) for a in ("ra", "dec")}
    cur.execute("INSERT INTO diffimages (job, dataset, expid, sca, fid, field, " + ", ".join(corners)
                + ", infobitssci, infobitsref, filename) VALUES (%s, 'D', %s, %s, %s, 1, "
                + ", ".join(["%s"] * len(corners)) + ", %s, 0, 'f')",
                (job, scope["expid"], scope["sca"], scope["fid"], *corners.values(), infobitssci))
    return job


def _sources(cur, packet: int, difference: int, scope: dict) -> None:
    cur.execute("INSERT INTO job_inputs (job, kind, product, key, source_job)"
                " VALUES (%s, 'input', 'sources', %s, %s)", (packet, Json({**scope, "dataset": "D"}), difference))


def _run(cur) -> int:
    register_datasets(cur, "D")
    cur.execute("INSERT INTO runs (who, why, revision, settings, survey, dataset)"
                " VALUES ('t', 't', 'r', '{}', 'S', 'D') RETURNING id")
    return cur.fetchone()[0]


def test_a_set_is_judged_on_its_own_difference_whichever_source_set_it_names_first(connect):
    conn = connect()
    own, other = {"expid": 2020101, "sca": 4, "fid": 2}, {"expid": 2020103, "sca": 4, "fid": 2}
    with conn.cursor() as cur:
        run = _run(cur)
        mine = _difference(cur, run, own, 1 << 6)                    # not fatal
        theirs = _difference(cur, run, other, 1 << 13)               # usable fraction
        two, one = _job(cur, run, "packet", own), _job(cur, run, "packet", other)
        _sources(cur, two, theirs, other)
        _sources(cur, two, mine, own)
        _sources(cur, one, theirs, other)
    conn.commit()
    answer = gate.decide(conn, two)
    assert answer["difference_job"] == mine and answer["send"]
    answer = gate.decide(conn, one)
    assert answer["difference_job"] == theirs and answer["bits"] == [13]


def test_a_runs_first_difference_is_judged_on_its_own_bits_and_a_neighbours_move_nothing(connect):
    conn = connect()
    scope = {"expid": 2020101, "sca": 4, "fid": 2}
    with conn.cursor() as cur:
        run = _run(cur)
        bright = _difference(cur, run, scope, 1 << 15)
        packet = _job(cur, run, "packet", scope)
        _sources(cur, packet, bright, scope)
    conn.commit()
    answer = gate.decide(conn, packet, {"fatal_infobitssci_bit_mask": 253952})
    assert not answer["send"] and answer["bits"] == [15]
    with conn.cursor() as cur:
        _difference(cur, run, {**scope, "expid": 2020102}, 1 << 16)
    conn.commit()
    assert gate.decide(conn, packet)["bits"] == [15]
    assert gate.decide(conn, packet, {"fatal_infobitssci_bit_mask": 1 << 16})["send"]
