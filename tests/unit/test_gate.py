"""The quality gate's query on synthetic difference-job metrics.

Contracts: a set is held when its difference's ``n_xsources_snr_gt20`` is
above the fraction times ``n_xsources_read_positive`` and that catalog read
at least ``snr_gt20_min_read`` rows, ``core_fraction`` or ``ring_fraction`` is
beyond its absolute bound, ``usable_fraction`` is below its floor or the
registration offset's magnitude above its bound, and sent just inside each;
every bound applies from a run's first epoch, reading no other job
(decision-gate-xsources-fraction); a metric the job could not compute is no
reason to hold, and a retired key in an older run body is ignored; the
defaults are the shipped ``[gate]`` table's; ``decide`` reads the set's
difference job through its ``sources`` input and its metrics alone.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from rapidpipe.foundation import gate

SHIPPED = Path(__file__).resolve().parents[2] / "rapidpipe" / "settings" / "foundation-thin.toml"
HEALTHY = {"n_xsources_read_positive": 400.0, "n_xsources_snr_gt20": 19.0,
           "core_fraction": 0.006, "ring_fraction": -0.002}


@pytest.mark.parametrize("metric, inside, beyond", [
    ("n_xsources_snr_gt20", 128.0, 129.0),       # 0.32 of the 400 rows read
    ("core_fraction", -0.025, -0.0251),
    ("ring_fraction", 0.015, 0.0151),
    ("usable_fraction", 0.9, 0.8999),            # run 72 SCA 9's reference from another SCA: 0.704
])
def test_each_bound_sends_inside_and_holds_beyond(metric, inside, beyond):
    assert gate.judge({**HEALTHY, metric: inside})["send"]
    held = gate.judge({**HEALTHY, metric: beyond})
    assert not held["send"] and held["metric"] == metric and held["value"] == beyond
    assert metric in held["reason"]


def test_the_bright_count_is_judged_against_its_own_catalog_from_the_minimum_read():
    held = gate.judge({**HEALTHY, "n_xsources_read_positive": 100.0, "n_xsources_snr_gt20": 33.0})
    assert not held["send"] and held["bound"] == 32.0 and "100 rows" in held["reason"]
    # Below 100 rows read the ratio is noise and is not judged.
    assert gate.judge({**HEALTHY, "n_xsources_read_positive": 99.0, "n_xsources_snr_gt20": 99.0})["send"]
    # The run's settings move both.
    tight = {"snr_gt20_fraction_max": 0.1, "snr_gt20_min_read": 10}
    assert not gate.judge({**HEALTHY, "n_xsources_read_positive": 20.0, "n_xsources_snr_gt20": 3.0},
                          tight)["send"]


def test_a_registration_offset_beyond_the_bound_holds_by_its_magnitude():
    # Synthetic: no recorded job is misregistered past the bound; HLWAS's 1 px
    # WCS offset was fixed on its overlay before the metric existed.
    assert gate.judge({**HEALTHY, "registration_dx_px": 0.15, "registration_dy_px": -0.2})["send"]
    held = gate.judge({**HEALTHY, "registration_dx_px": 0.18, "registration_dy_px": -0.18})
    assert not held["send"] and held["metric"] == "registration" and held["value"] == pytest.approx(0.2546, abs=1e-4)
    assert "registration" in held["reason"]


def test_lost_sky_and_misregistration_are_named_before_the_count_and_the_residuals():
    held = gate.judge({**HEALTHY, "n_xsources_snr_gt20": 300.0, "core_fraction": 0.5,
                       "registration_dx_px": 1.0, "registration_dy_px": 0.0})
    assert held["metric"] == "registration"
    assert gate.judge({**HEALTHY, "n_xsources_snr_gt20": 300.0, "core_fraction": 0.5})["metric"] == \
        "n_xsources_snr_gt20"


def test_a_metric_the_job_could_not_compute_is_no_reason_to_hold():
    assert gate.judge({})["send"]
    assert gate.judge({"n_xsources_snr_gt20": 500.0})["send"]                  # no rows-read count
    assert gate.judge({"n_xsources_read_positive": 500.0})["send"]
    assert gate.judge({**HEALTHY, "registration_dx_px": 1.0})["send"]


def test_a_retired_key_of_an_older_run_body_is_ignored():
    older = {"snr_gt20_factor": 3.0, "min_epochs": 5, "core_fraction_max_abs": 0.025}
    assert gate.judge(HEALTHY, older)["send"]
    assert not gate.judge({**HEALTHY, "n_xsources_snr_gt20": 201.0}, older)["send"]


def test_a_set_inside_every_bound_sends():
    inside = {**HEALTHY, "usable_fraction": 0.9994, "registration_dx_px": 0.024, "registration_dy_px": -0.121}
    assert gate.judge(inside)["send"]


def test_the_defaults_are_the_shipped_gate_table():
    assert tomllib.loads(SHIPPED.read_text())["gate"] == gate.DEFAULTS


class Cursor:
    """Answers the reads in order: the sets' sources inputs, then their differences' metrics."""

    def __init__(self, answers):
        self.answers, self.sql = list(answers), []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self

    def execute(self, sql, params):
        self.sql.append((sql, params))

    def fetchall(self):
        return self.answers.pop(0)

    def commit(self):
        pass


def test_decide_reads_the_difference_job_the_set_names_and_judges_it_alone():
    conn = Cursor([[(99, 77)], [(77, "n_xsources_read_positive", 120.0), (77, "n_xsources_snr_gt20", 90.0),
                                (77, "core_fraction", 0.001)]])
    answer = gate.decide(conn, 99)
    assert answer["difference_job"] == 77 and not answer["send"] and answer["metric"] == "n_xsources_snr_gt20"
    assert len(conn.sql) == 2 and all("percentile" not in sql for sql, _ in conn.sql)


def test_decide_names_a_set_without_a_sources_input():
    with pytest.raises(LookupError):
        gate.decide(Cursor([[]]), 99)


def test_decide_reads_coverage_and_registration_from_the_difference_job_the_set_names():
    conn = Cursor([[(99, 21837)],
                   [(21837, "usable_fraction", 0.7044),
                    (21837, "registration_dx_px", -0.0721), (21837, "registration_dy_px", 0.1429)]])
    answer = gate.decide(conn, 99)
    assert answer["difference_job"] == 21837 and not answer["send"] and answer["metric"] == "usable_fraction"


def test_decide_all_reads_any_number_of_sets_in_two_statements_and_judges_each_on_its_own():
    conn = Cursor([[(1, 11), (2, 12), (3, 13)],
                   [(11, "n_xsources_read_positive", 150.0), (11, "n_xsources_snr_gt20", 90.0),
                    (12, "n_xsources_read_positive", 150.0), (12, "n_xsources_snr_gt20", 20.0),
                    (13, "usable_fraction", 0.5)]])
    answers = gate.decide_all(conn, [1, 2, 3, 4])
    assert len(conn.sql) == 2
    assert {job: (a["send"], a["difference_job"]) for job, a in answers.items()} == {
        1: (False, 11), 2: (True, 12), 3: (False, 13)}


def test_a_runs_first_set_is_judged():
    conn = Cursor([[(1, 11)], [(11, "usable_fraction", 0.1)]])
    assert not gate.decide_all(conn, [1])[1]["send"]
