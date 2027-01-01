"""scripts/attribution_count.py: the labels of a detection and its one primary cause, on synthetic inputs."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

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
    n = len(ac.CAUSES)
    # position i carries every cause from precedence i down, so its primary is cause i
    lab = {c: np.array([j <= i for j in range(n)]) for i, c in enumerate(ac.CAUSES[:-1])}
    p = ac.primary(lab)
    assert [k for i in range(n) for k in ac.CAUSES if p[k][i]] == list(ac.CAUSES)
    assert list(ac.CAUSES) == ["l2", "hit", "persist", "star", "known", "footprint", "unexplained"]
    assert (sum(p[k].astype(int) for k in ac.CAUSES) == 1).all()


def test_without_the_new_inputs_the_new_labels_are_empty_and_the_primary_is_the_first_counts():
    d = dict(dq1=[0, 4], ps1=[np.nan, np.nan], gaia_sep=[np.nan, np.nan], bright_sep=[np.nan, np.nan],
             known_sep=[np.nan, np.nan])
    lab = ac.labels(d, 1)
    assert not lab["hit"].any() and not lab["footprint"].any() and not lab["chisq"].any()
    p = ac.primary(lab)
    assert p["unexplained"].tolist() == [True, False] and p["l2"].tolist() == [False, True]


def test_hit_label_needs_an_event_of_the_detections_own_sign_within_1p5_px():
    ev = dict(sign=np.array([1, -1, 1]), x=np.array([10, 30, 50]), y=np.array([10, 30, 50]))
    x = np.array([11.0, 30.0, 30.0, 51.2, 51.0])
    y = np.array([11.0, 30.0, 30.0, 50.0, 51.2])
    sign = np.array([1, -1, 1, 1, 1])
    h = ac.hit_labels(ev, x, y, sign)
    # 1.41 px: hit; dip under a negative: hit; dip under a positive: none; 1.2 px: hit; 1.56 px: none
    assert h["hit"].tolist() == [True, True, False, True, False]


def test_footprint_labels_read_each_map_at_the_pixel_holding_the_position():
    maps = {k: np.zeros((8, 8), bool) for k in ac.FOOTPRINT_KINDS}
    maps["halo"][2, 5] = True            # row 2, column 5
    maps["ghost"][2, 5] = True
    f = ac.footprint_labels(maps, np.array([5.4, 4.4, 5.0, 9.0]), np.array([1.6, 2.0, 2.0, 2.0]))
    assert f["halo"].tolist() == [True, False, True, False] and f["ghost"].tolist() == [True, False, True, False]
    assert not f["spike"].any()


def test_chisq_label_is_the_largest_finite_chisq_in_the_core_above_10():
    dq = np.zeros((20, 20), np.uint32)
    since = np.full((20, 20), np.inf, np.float32)
    chisq = np.ones((20, 20), np.float32)
    chisq[10, 12] = 50.0                # 2 px away: in the 3 px core only
    chisq[10, 10] = np.nan              # the centre unmeasured
    v = ac.core_values(dq, since, np.array([10.0]), np.array([10.0]), chisq=chisq)
    assert v["chi1"].tolist() == [1.0] and v["chi3"].tolist() == [50.0]
    d = dict(dq1=[0], ps1=[np.nan], gaia_sep=[np.nan], bright_sep=[np.nan], known_sep=[np.nan], chi1=v["chi1"],
             dq3=[0], ps3=[np.nan], chi3=v["chi3"])
    assert ac.labels(d, 1)["chisq"].tolist() == [False] and ac.labels(d, 3)["chisq"].tolist() == [True]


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


def _parquet(path, **columns):
    pq.write_table(pa.table(columns), path)
    return path.as_uri()


def test_a_file_is_read_in_the_store_its_manifest_names_and_under_the_jobs_prefix_otherwise():
    split = dict(prefix="s3://kept/1/", expiring_prefix="s3://expiring/1/",
                 files=[dict(path="diff/a.txt", store="expiring"), dict(path="diff/a.fits", store="own")])
    assert ac.file_url(split, "diff/a.txt") == "s3://expiring/1/diff/a.txt"
    assert ac.file_url(split, "diff/a.fits") == "s3://kept/1/diff/a.fits"
    assert ac.file_url(dict(prefix="s3://one/1/", expiring_prefix=None, files=None), "diff/a.txt") == "s3://one/1/diff/a.txt"


def test_a_source_is_known_by_its_catalogue_number_and_sign(tmp_path):
    _parquet(tmp_path / "xsources.parquet", num=[7, 7, 9], isdiffpos=[True, False, False], xsid=[70, 71, 90])
    manifest = dict(prefix=tmp_path.as_uri(), outputs=[dict(table="sources", path="sources.parquet"),
                                                       dict(table="xsources", path="xsources.parquet")])
    assert ac.read_xsids(manifest) == {(7, 1): 70, (7, 0): 71, (9, 0): 90}


def test_alerts_are_counted_by_source_over_an_images_packet_sets(tmp_path):
    first = _parquet(tmp_path / "a.parquet", source_job=[5, 5, 6], sid=[70, 71, 70])
    second = _parquet(tmp_path / "b.parquet", source_job=[5], sid=[70])
    assert ac.read_alert_counts([first, second], 5) == {70: 2, 71: 1}   # job 6's source 70 is another source
    assert ac.read_alert_counts([], 5) == {}


def test_an_exposures_saturated_pixels_come_from_the_l2_file_its_intake_read(tmp_path, monkeypatch):
    dq = np.zeros((4, 4), np.uint32)
    dq[1, 2] = ac.SATURATED | ac.JUMP_DET
    files = {"s3://kept/l2/e1/20261206.asdf": dict(dq=dq)}
    monkeypatch.setattr(ac, "fetch_asdf", lambda s3, url, arrays, workdir: files[url])
    exposure = dict(stem="e1", source="s3://kept/l2/e1/20261206.asdf")
    assert ac.sat_pixels(None, exposure, str(tmp_path), str(tmp_path)).tolist() == [6]
