"""rapidpipe.science.injection.score: every opportunity's expected change and its one outcome, on synthetic rows.

One image, ``SCI``, differenced against a reference of three frames, two of which cover the sources and one
that lies a degree away.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from rapidpipe.science.injection import catalogue as cat
from rapidpipe.science.injection import score

NOW, EARLY, LATE = 100.0, 90.0, 110.0
SCI = ("sci", 8)
NOISE = 20.0
BLANK = dict.fromkeys(("t0", "width", "amplitude", "period", "phase"), np.nan)
FLUX = 10 ** (0.4 * (31.4 - 23.0))          # AB 23, in nJy
#: One source of each kind at AB 23, 36 arcsec apart.
SOURCES = {1: {"kind": "steady"}, 2: {"kind": "new", "t0": 95.0}, 3: {"kind": "burst", "t0": NOW, "width": 2.0},
           4: {"kind": "periodic", "amplitude": 0.5, "period": 40.0, "phase": 0.0}}


def catalogue(sources=SOURCES) -> pd.DataFrame:
    return pd.DataFrame([{"src_id": i, "ra": 10.0 + 0.01 * i, "dec": 0.0, "placement": "blank", "mag": 23.0, **BLANK, **s}
                         for i, s in sources.items()])


def truth(rows: pd.DataFrame, mjd=NOW, image=SCI) -> pd.DataFrame:
    return pd.DataFrame({"src_id": rows["src_id"], "ra": rows["ra"], "dec": rows["dec"], "x": 100.0, "y": 100.0,
                         "exposure": image[0], "sca": image[1], "mjd": mjd, "kind": rows["kind"],
                         "placement": rows["placement"], "catalogue_version": "1"})


def frame(rid: int, name: str, mjd: float, ra: float = 10.0) -> dict:
    corners = [(ra - 0.1, -0.1), (ra + 0.1, -0.1), (ra + 0.1, 0.1), (ra - 0.1, 0.1)]
    return {"rid": rid, "exposure": name, "sca": 8, "mjd": mjd,
            **{f"{c}{i}": v for i, p in enumerate(corners, 1) for c, v in zip(("ra", "dec"), p)}}


def run(frames=(EARLY, LATE), sources=(), alerts=(), **image) -> dict:
    """A run of the image ``SCI`` and its reference: a frame at each time of ``frames``, and one at EARLY that
    covers no source."""
    built = [frame(i, f"ref{i}", t) for i, t in enumerate(frames)] + [frame(99, "aside", EARLY, ra=11.0)]
    columns = ["job", "sid", "expid", "sca", "ra", "dec", "isdiffpos", "fluxfit", "flags", "rb"]
    return {"id": 7, "revision": "abc", "trigger_flags": 0,
            "images": pd.DataFrame([{"exposure": SCI[0], "sca": SCI[1], "expid": 5, "job": 50,
                                     "image_digest": "d", "rfid": 1, "packet_job": 60, "held": False, "noise_njy": NOISE, "zptmag": 31.4, **image}]),
            "members": pd.DataFrame({"rfid": 1, "rid": [f["rid"] for f in built]}), "frames": pd.DataFrame(built),
            "sources": pd.DataFrame([dict(zip(columns, s)) for s in sources],
                                    columns=columns).astype({"job": "int64", "sid": "int64"}),
            "alerts": pd.DataFrame([{"job": 60, "source_job": 50, "sid": s} for s in alerts],
                                   columns=["job", "source_job", "sid"]).astype("int64")}


def source(sid: int, src: int, positive=True, flags=0, rb=0.9, flux=FLUX) -> tuple:
    return 50, sid, 5, 8, 10.0 + 0.01 * src, 0.0, positive, flux, flags, rb


def scored(r: dict, sources=SOURCES, inspect=None, twin=None, mjd=NOW):
    rows = catalogue(sources)
    out, images = score.score(truth(rows, mjd), r, rows, twin, inspect=inspect)
    return out.set_index("src_id"), images


def test_the_expected_change_is_the_flux_now_less_the_mean_over_the_reference_frames_that_cover_it():
    rows, _ = scored(run())
    periodic = [FLUX * 10 ** (-0.2 * np.sin(2 * np.pi * t / 40.0)) for t in (NOW, EARLY, LATE)]
    want = {1: 0.0, 2: FLUX - FLUX / 2, 3: FLUX * (1 - np.exp(-12.5)),
            4: periodic[0] - np.mean(periodic[1:])}
    assert rows["change_njy"].to_dict() == pytest.approx(want, abs=1e-6)
    assert (rows["reference_frames"] == 2).all() and rows["reference_approximate"].all()   # not the frame aside


def test_a_new_source_its_reference_holds_changes_by_less_than_its_flux_and_before_it_appeared_is_negative():
    only = {2: SOURCES[2]}
    after, _ = scored(run(), only)
    before, _ = scored(run(), only, mjd=92.0)
    assert 0 < after.loc[2, "change_njy"] < after.loc[2, "flux_njy"]
    assert before.loc[2, "flux_njy"] == 0 and before.loc[2, "change_njy"] == pytest.approx(-FLUX / 2)


def test_a_change_is_looked_for_on_the_catalog_of_its_sign():
    only = {2: SOURCES[2]}
    wrong, right = source(1, 2, positive=True), source(2, 2, positive=False)
    rows, _ = scored(run(sources=[wrong, right]), only, mjd=92.0)
    assert rows.loc[2, "sid"] == 2 and rows.loc[2, "measured_njy"] == pytest.approx(-FLUX)
    rows, _ = scored(run(sources=[wrong]), only, mjd=92.0)
    assert not rows.loc[2, "detected"]


def test_a_control_is_counted_apart_and_never_as_missed():
    held = {1: SOURCES[1], 2: {"kind": "new", "t0": 50.0}, 3: SOURCES[3]}      # the reference holds 2 at full weight
    rows, images = scored(run(sources=[source(1, 1, positive=False)], alerts=[1]), held)
    assert rows["control"].to_dict() == {1: True, 2: True, 3: False}
    table = score.summary(rows, ("kind",)).set_index(["control", "kind"])
    assert set(table.index) == {(True, "steady"), (True, "new"), (False, "burst")}
    assert table.loc[(True, "steady"), ["opportunities", "detected", "alerted"]].tolist() == [1, 1, 1]
    assert images.loc[0, ["controls", "controls_detected", "controls_alerted"]].tolist() == [2, 1, 1]


def test_each_way_an_opportunity_ends_is_its_own_outcome():
    many = {i: {"kind": "burst", "t0": NOW, "width": 1.0} for i in range(1, 8)}
    found = [source(1, 1), source(2, 2), source(3, 3, flags=2)]

    def inspect(rows):
        assert rows["src_id"].tolist() == [4, 5, 6, 7]
        return (pd.array([True, False, False, None], dtype="boolean"), pd.array([False, True, False, None], dtype="boolean"))

    want = {1: "alerted", 2: "not_trigger", 3: "not_trigger", 4: "filtered", 5: "masked", 6: "not_detected", 7: "unknown"}
    rows, images = scored(run(sources=found, alerts=[1]), many, inspect)
    assert rows["outcome"].to_dict() == want
    assert images.loc[0, [f"outcome_{o}" for o in score.OUTCOMES]].sum() == images.loc[0, "opportunities"] == 7
    rows, _ = scored(run(sources=found, alerts=[1], held=True), many, inspect)
    assert rows.loc[1, "outcome"] == "alerted_held"
    rows, _ = scored(run(sources=found, packet_job=None), many, inspect)      # no packet set: nothing says why
    assert rows["outcome"].loc[[1, 2, 3]].tolist() == ["unknown", "unknown", "not_trigger"]


@pytest.mark.parametrize("known", [True, False], ids=["taken in", "never taken in"])
def test_an_image_without_a_difference_loses_every_opportunity_and_they_still_sum(known):
    r = run(job=None, packet_job=None)
    if not known:
        r["images"] = r["images"].iloc[:0]
    rows, images = scored(r)
    assert (rows["outcome"] == "no_difference").all() and len(rows) == len(SOURCES)
    assert images.loc[0, "outcome_no_difference"] == images.loc[0, "opportunities"] == len(SOURCES)
    table = score.summary(rows)
    assert table["opportunities"].sum() == table[[f"outcome_{o}" for o in score.OUTCOMES]].to_numpy().sum() == len(SOURCES)


def test_an_image_not_searched_ends_so_on_every_source_and_is_in_no_rate():
    """Beside an image searched: the shares, the magnitude half are recovered at and the report are the searched one's."""
    r = run(sources=[source(i, i) for i in SOURCES], alerts=list(SOURCES))
    alone, _ = scored(r)
    other = {**r["images"].iloc[0].to_dict(), "exposure": "early", "expid": 6, "job": None, "packet_job": None, "rfid": None}
    r["images"] = pd.DataFrame([{**r["images"].iloc[0].to_dict(), "not_searched": False}, {**other, "not_searched": True}])
    both = pd.concat([truth(catalogue()), truth(catalogue(), image=("early", 8))], ignore_index=True)
    rows, images = score.score(both, r, catalogue(), run())
    of = rows["exposure"] == "early"
    assert (rows.loc[of, "outcome"] == "not_searched").all() and rows.loc[of, "change_njy"].isna().all()
    assert rows.loc[~of, "outcome"].tolist() == alone["outcome"].tolist()
    per = images.set_index("exposure")
    assert per.loc["early", "outcome_not_searched"] == per.loc["early", "opportunities"] == len(SOURCES)
    assert np.isnan(per.loc["early", "alerts"]) and images["alerts"].mean() == per.loc[SCI[0], "alerts"] == len(SOURCES)
    table, was = (score.summary(t.reset_index(), ("kind",)).set_index(["control", "kind"]) for t in (rows, alone))
    assert table["opportunities"].sum() == table[[f"outcome_{o}" for o in score.OUTCOMES]].to_numpy().sum() == 2 * len(SOURCES)
    assert table["share_alerted"].dropna().to_dict() == was["share_alerted"].to_dict()
    assert score.report(rows, [0.5], 1) == score.report(alone.reset_index(), [0.5], 1)


def test_the_twin_gives_the_false_alerts_the_cuts_and_whether_the_references_match(monkeypatch):
    monkeypatch.setattr(score, "RATES", (1, 2))
    twin = run(sources=[source(i, 20 + i, rb=rb) for i, rb in enumerate((0.2, 0.5, 0.8))], alerts=[0, 1, 2])
    found = [source(1, 3, rb=0.6), source(2, 30, rb=0.95)]
    rows, images = scored(run(sources=found, alerts=[1, 2]), twin=twin)
    (image,) = images.to_dict("records")
    assert (image["alerts"], image["alerts_elsewhere"], image["twin_alerts"], image["paired"]) == (2, 1, 3, True)
    assert (image["cut_1"], image["cut_2"]) == (0.5, 0.2)
    assert (image["alerts_1"], image["twin_alerts_1"], image["recovered_1"]) == (2, 1, 1)
    assert rows.loc[3, ["alerted_1", "alerted_2"]].tolist() == [True, True]
    _, images = scored(run(), twin=run(frames=(EARLY,)))
    assert not images.loc[0, "paired"]


def test_a_truth_without_a_catalogue_takes_a_source_s_brightness_from_its_own_rows():
    """In the reference where the truth has a row for the frame, absent where it has none."""
    rows = catalogue({1: {"kind": "steady"}, 2: {"kind": "steady"}})
    t = pd.concat([truth(rows).assign(mag_ab=23.0), truth(rows.iloc[:1], EARLY, ("ref0", 8)).assign(mag_ab=22.0)])
    t = t.drop(columns=["kind", "placement"])
    out, _ = score.score(t, run())
    out = out[out["exposure"] == SCI[0]].set_index("src_id")
    assert out.loc[1, "change_njy"] == pytest.approx(FLUX - 10 ** (0.4 * 9.4) / 2)
    assert out.loc[2, "change_njy"] == pytest.approx(FLUX) and set(out["kind"]) == {"unstated"}


def test_a_footprint_covers_what_its_corners_enclose_across_zero_right_ascension():
    f = frame(1, "f", NOW, ra=0.0)
    f = {k: v % 360 if k.startswith("ra") else v for k, v in f.items()}
    assert score.inside(f, np.array([359.95, 0.05, 0.15, 180.0]), np.zeros(4)).tolist() == [True, True, False, False]


def test_the_loosest_cut_is_the_lowest_holding_the_alerts_an_image_at_or_under_the_target():
    scores = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, np.nan, 0.6]       # 8 alerts on 2 images
    assert score.loosest_cut(scores, 2, 4.0) == (-np.inf, 4.0)
    assert score.loosest_cut(scores, 2, 2.0) == (0.3, 2.0)   # 0.4, 0.5, 0.6, 0.6 pass
    assert score.loosest_cut(scores, 2, 1.5) == (0.4, 1.5)
    assert score.loosest_cut([0.5, 0.5, np.nan], 1, 0.0) == (0.5, 0.0)      # none reaches it: the lowest rate


def test_a_null_score_passes_only_no_cut():
    s = [0.2, np.nan, 0.9]
    assert score.above(s, -np.inf).tolist() == [True, True, True]
    assert score.above(s, 0.2).tolist() == [False, False, True]


def test_the_catalogue_s_light_curve_is_the_only_one():
    assert score.flux is cat.flux


def lights(rows: pd.DataFrame, mjd: float, image: tuple) -> pd.DataFrame:
    """A frame's truth as the render writes it: each source's own magnitude then, none where it gives no light."""
    njy = cat.flux(rows, mjd)
    with np.errstate(divide="ignore"):
        return truth(rows, mjd, image).assign(mag_ab=np.where(njy > 0, 31.4 - 2.5 * np.log10(njy), np.nan))


@pytest.mark.parametrize("mjd", [NOW, 92.0], ids=["all present", "the new source not yet there"])
def test_an_image_scored_alone_from_the_truths_of_its_frames_ends_as_it_does_in_a_whole_run(mjd):
    rows = catalogue()
    r = run(sources=[source(1, 1), source(2, 2, rb=0.4), source(3, 3)], alerts=[1, 2])
    whole, _ = scored(r, mjd=mjd)
    beside = pd.concat([lights(rows, t, (f"ref{i}", 8)) for i, t in enumerate((EARLY, LATE))])
    alone, of_twin = score.score_image(SCI, lights(rows, mjd, SCI), beside, r)
    alone = alone.set_index("src_id")
    assert alone.index.tolist() == whole.index.tolist() and of_twin["twin_alerts"] is None
    assert alone["change_njy"].to_numpy() == pytest.approx(whole["change_njy"].to_numpy(), abs=1e-6)
    same = ["control", "detected", "alerted", "outcome"]
    assert alone[same].to_dict() == whole[same].to_dict()


def test_an_image_scored_alone_has_its_twins_alerts_and_whether_the_references_are_alike():
    rows = catalogue()
    twin = run(sources=[source(1, 21, rb=0.2), source(2, 22, rb=np.nan), source(3, 23)], alerts=[1, 2])
    _, said = score.score_image(SCI, lights(rows, NOW, SCI), rows.iloc[:0], run(), twin)
    assert said["same_reference"] is True and said["twin_alerts"] == pytest.approx([0.2, np.nan], nan_ok=True)
    assert score.score_image(SCI, lights(rows, NOW, SCI), rows.iloc[:0], run(), run(frames=(EARLY,)))[1]["same_reference"] is False
    lost = run(job=None, packet_job=None, rfid=None)
    assert score.score_image(SCI, lights(rows, NOW, SCI), rows.iloc[:0], lost, twin)[1]["same_reference"] is None


def test_an_image_no_source_falls_on_has_no_opportunity_and_still_its_twins_alerts():
    none = lights(catalogue(), NOW, SCI).iloc[:0]
    rows, said = score.score_image(SCI, none, none, run(), run(sources=[source(1, 21)], alerts=[1]))
    assert len(rows) == 0 and said == {"twin_alerts": [0.9], "same_reference": True}


def opportunities(*rows: tuple) -> pd.DataFrame:
    """``(kind, magnitude of the change, rb or None when lost)``, each measured 5 % bright."""
    change = [10 ** (0.4 * (31.4 - m)) for _, m, _ in rows]
    found = [rb is not None for *_, rb in rows]
    return pd.DataFrame({"kind": [k for k, *_ in rows], "placement": "blank", "change_njy": change, "change_mag": [m for _, m, _ in rows],
                         "control": [k == "steady" for k, *_ in rows], "detected": found, "alerted": found,
                         "outcome": ["alerted" if f else "not_detected" for f in found],
                         "rb": [np.nan if rb is None else rb for *_, rb in rows],
                         "measured_njy": [c * 1.05 if f else np.nan for c, f in zip(change, found)]})


def test_a_report_counts_recovery_at_the_cuts_of_the_twins_alerts_and_the_steady_apart(monkeypatch):
    monkeypatch.setattr(score, "RATES", (1, 2))
    rows = opportunities(("new", 22.1, 0.9), ("new", 22.2, 0.3), ("burst", 23.1, 0.6), ("burst", 23.2, None), ("steady", 22.0, 0.95))
    said = score.report(rows, [0.1, 0.2, 0.4, 0.5, 0.7, None], 2)
    assert said["twin_alerts_an_image"] == 3 and {r: c["twin_alerts_an_image"] for r, c in said["cuts"].items()} == {1: 1, 2: 2}
    assert (said["cuts"][2]["above"], said["cuts"][1]["above"]) == (0.1, 0.4)
    want = {"opportunities": 4, "detected": 3, "alerted": 3, "alerted_2": 3, "alerted_1": 2}
    assert said["recovery"]["all"] == want
    assert {r["kind"]: r["alerted_1"] for r in said["recovery"]["kind"]} == {"new": 1, "burst": 1}
    assert [(r["change_bin"], r["opportunities"], r["detected"]) for r in said["recovery"]["change_bin"]] == [(22.0, 2, 2), (23.0, 2, 1)]
    assert said["steady"]["alerted"] == 1 and said["flux"]["p50"] == pytest.approx(1.05) and said["flux"]["within_10_percent"] == 3


def test_half_is_recovered_where_the_share_falls_through_one_half_between_two_bins_the_faintest_such():
    bright = [("new", 21.1, None), ("new", 21.2, None), ("new", 21.6, 0.9)]             # few, and lost
    fall = [("new", 22.1, 0.9)] * 3 + [("new", 22.2, None)] + [("new", 22.6, 0.9)] + [("new", 22.7, None)] * 3
    assert score.half_recovered(opportunities(*bright, *fall), "detected") == pytest.approx(22.5)
    assert score.half_recovered(opportunities(*fall[:4]), "detected") is None
