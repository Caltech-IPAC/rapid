"""scripts/attribution_count.py: the labels of a detection and its one primary cause, on synthetic inputs."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
_SPEC = importlib.util.spec_from_file_location("attribution_count", SCRIPTS / "attribution_count.py")
ac = sys.modules["attribution_count"] = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ac)


def test_core_values_take_the_flags_and_saturation_of_the_pixels_within_each_radius():
    dq = np.zeros((20, 20), np.uint32)
    since = np.full((20, 20), np.inf, np.float32)
    dq[10, 12] = ac.JUMP_DET            # 2 px from (10, 10): inside 3 px, outside 1 px
    dq[10, 11] = ac.SATURATED           # 1 px away: inside both
    since[10, 13] = 120.0               # 3 px away: inside 3 px only
    dq[0, 0] = ac.DO_NOT_USE            # far from every position
    v = ac.core_values(dq, since, np.array([10.0, 19.6]), np.array([10.0, 19.6]))
    assert v["dq1"].tolist() == [ac.SATURATED, 0]
    assert v["dq3"].tolist() == [ac.SATURATED | ac.JUMP_DET, 0]   # the off-array pixels add nothing
    assert np.isnan(v["ps1"][0]) and v["ps3"][0] == 120.0 and np.isnan(v["ps3"][1])


def test_labels_apply_the_first_counts_radii():
    d = dict(dq1=[0, 0, 0, 0, 4], ps1=[np.nan] * 4 + [30.0],
             gaia_sep=[0.9, 1.1, 2.9, np.nan, 5.0], bright_sep=[9.0, 9.0, 2.9, 3.1, 9.0],
             known_sep=[np.nan, 0.5, np.nan, 2.0, np.nan])
    lab = ac.labels(d, 1)
    assert lab["star"].tolist() == [True, False, True, False, False]   # any star within 1", a G < 17 within 3"
    assert lab["bright"].tolist() == [False, False, True, False, False]
    assert lab["known"].tolist() == [False, True, False, False, False]
    assert lab["l2"].tolist() == [False] * 4 + [True]
    assert lab["persist"].tolist() == [False] * 4 + [True]


def test_primary_is_the_highest_label_in_precedence_and_exactly_one():
    t, f = True, False
    lab = dict(l2=np.array([t, f, f, f, f]), persist=np.array([t, t, f, f, f]), star=np.array([t, t, t, f, f]),
               known=np.array([t, t, t, t, f]))
    p = ac.primary(lab)
    assert [k for i in range(5) for k in ac.CAUSES if p[k][i]] == ["l2", "persist", "star", "known", "unexplained"]
    assert (sum(p[k].astype(int) for k in ac.CAUSES) == 1).all()


def test_l2_kinds_are_exclusive_in_the_first_counts_order():
    dq = np.array([ac.SATURATED | ac.JUMP_DET, ac.JUMP_DET | ac.DQ_BITS["HOT"], ac.DQ_BITS["HOT"],
                   ac.GW_AFFECTED_DATA, ac.GW_AFFECTED_DATA | ac.DQ_BITS["TELEGRAPH"]])
    k = ac.l2_kinds(dq)
    order = ["SATURATED", "JUMP_DET (not saturated)", "other detector flags (no SAT, no JUMP)",
             "GW_AFFECTED_DATA only"]
    assert [next(n for n in order if k[n][i]) for i in range(5)] == order + [order[2]]
    assert (sum(k[n].astype(int) for n in order) == 1).all()


def test_read_sextractor_reads_columns_by_name_and_vector_element():
    text = ("#   1 NUMBER  Running number\n#   2 XWIN_IMAGE\n#   3 YWIN_IMAGE\n#   4 FLUX_APER  [count]\n"
            "#   7 FLAGS\n#   8 ALPHAWIN_J2000\n#   9 DELTAWIN_J2000\n#  10 FLUXERR_APER\n#  13 MAG_APER\n"
            "#  16 ISO0\n#  17 ELONGATION\n#  18 FWHM_IMAGE\n#  19 CLASS_STAR\n"
            "1 10.5 20.5 1.0 2.0 3.0 0 294.1 46.2 0.1 0.2 0.3 21 22 23 5 1.1 2.5 0.9\n")
    c = ac.read_sextractor(text)
    assert c["flux3"].tolist() == [2.0] and c["fluxerr3"].tolist() == [0.2] and c["mag3"].tolist() == [22.0]
    assert c["xwin"].tolist() == [10.5] and c["ra"].tolist() == [294.1]
