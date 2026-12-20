"""scripts/injection_catalogue.py: step events drawn on the sky a set of scored frames covers.

Contracts, on a synthetic footprint of two detectors that do not overlap: the
catalogue is the same for a seed and differs for another; every event is a step
(no reference magnitude, a science magnitude in the range) that the injector's
own reader accepts; each event lies the margin inside every frame it would be
placed on, and ``scored_files`` names exactly those frames, on its own detector
only; a blank event is clear of every catalogued source and a hosted one within
its offset of an extended host in the host range; events keep their separation;
a scored frame no event falls on fails the summary.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
from astropy.wcs import WCS

_SPEC = importlib.util.spec_from_file_location(
    "injection_catalogue", Path(__file__).resolve().parents[2] / "scripts" / "injection_catalogue.py")
ic = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ic)

SHAPE = (600, 600)
#: Two detectors 0.1 degree apart in declination, two dithered exposures each.
CENTRES = {1: (150.0, 2.0), 2: (150.0, 2.1)}


def stem(exposure: int, det: int) -> str:
    return f"r0104306004001005001_{exposure:04d}_wfi{det:02d}_f158"


def frame(det: int, exposure: int, shift: float = 0.0) -> dict:
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = CENTRES[det]
    w.wcs.crpix = [300.5 + shift, 300.5]
    w.wcs.cdelt = [-0.11 / 3600, 0.11 / 3600]
    return {"stem": stem(exposure, det), "shape": SHAPE,
            "to_sky": lambda x, y: w.all_pix2world(x, y, 0),
            "to_pixel": lambda ra, dec: w.all_world2pix(ra, dec, 0)}


FRAMES = [frame(d, e, shift=3.0 * (e - 1)) for d in CENTRES for e in (1, 2)]


def catalog(det: int) -> pd.DataFrame:
    rng = np.random.default_rng(det)
    ra0, dec0 = CENTRES[det]
    n = 120
    return pd.DataFrame({"ra": ra0 + rng.uniform(-0.009, 0.009, n) / np.cos(np.radians(dec0)),
                         "dec": dec0 + rng.uniform(-0.009, 0.009, n),
                         "is_extended": np.arange(n) % 3 == 0,
                         "kron_abmag": rng.uniform(17, 25, n),
                         "fluxfrac_radius_50": rng.uniform(0.1, 0.6, n)})


CATALOGS = {stem(1, d): catalog(d) for d in CENTRES}
WANTED = {"blank": 8, "hosted": 6}
OPTS = {"margin": 40.0, "min_sep": 3.0, "bright_mag": 18.0, "bright_clear": 6.0}


def run(seed: int = 7, frames=FRAMES) -> list[dict]:
    return ic.generate(frames, CATALOGS.__getitem__, WANTED, seed, **OPTS)


def test_the_same_seed_draws_the_same_catalogue_and_another_seed_another():
    assert run(7) == run(7)
    assert [(r["ra"], r["dec"]) for r in run(7)] != [(r["ra"], r["dec"]) for r in run(8)]


def test_every_event_is_a_step_the_injector_reads(tmp_path):
    rows = run()
    assert rows and all(r["mag_ref"] is None and 21 <= r["mag_sci"] <= 27 for r in rows)
    path = tmp_path / "cat.parquet"
    ic.write_catalogue(rows, path)
    read, extras, _ = ic.inject_dataset.read_catalog(path)
    assert len(read) == len(rows) and "scored_files" in extras and "source_type" in extras


def test_events_sit_the_margin_inside_every_frame_they_fall_on_and_only_on_their_detector():
    for r in run():
        listed = set(r["scored_files"].split(","))
        assert all(f"wfi{r['detector']:02d}" in s for s in listed)
        for f in FRAMES:
            x, y, on = ic.inject_dataset.place(f, [r["ra"]], [r["dec"]])
            if f["stem"] in listed:
                assert on[0] and OPTS["margin"] <= x[0] <= SHAPE[1] - 1 - OPTS["margin"]
                assert OPTS["margin"] <= y[0] <= SHAPE[0] - 1 - OPTS["margin"]
            else:
                assert not on[0]


def test_blank_events_are_clear_and_hosted_events_sit_on_a_host_in_range():
    for r in run():
        det = CATALOGS[stem(1, r["detector"])]
        sep = ic.tangent(det["ra"], det["dec"], r["ra"], r["dec"])
        dist = np.hypot(sep[:, 0], sep[:, 1])
        if r["source_type"] == "blank":
            assert dist.min() >= 2.0
            bright = det["kron_abmag"].to_numpy() < OPTS["bright_mag"]
            assert not bright.any() or dist[bright].min() >= OPTS["bright_clear"]
        else:
            h = det[(det["ra"] == r["host_ra"]) & (det["dec"] == r["host_dec"])].iloc[0]
            assert h["is_extended"] and 19 <= h["kron_abmag"] <= 24
            assert r["host_offset_arcsec"] <= 2.0 * h["fluxfrac_radius_50"] + 1e-9
            hsep = ic.tangent([h["ra"]], [h["dec"]], r["ra"], r["dec"])[0]
            assert abs(np.hypot(*hsep) - r["host_offset_arcsec"]) < 1e-3


def test_events_keep_their_separation():
    rows = run()
    for det, centre in CENTRES.items():
        mine = [r for r in rows if r["detector"] == det]
        p = ic.tangent([r["ra"] for r in mine], [r["dec"] for r in mine], *centre)
        d = np.hypot(*(p[:, None, :] - p[None, :, :]).transpose(2, 0, 1))
        assert d[np.triu_indices(len(mine), 1)].min() >= OPTS["min_sep"]


def test_a_scored_frame_no_event_falls_on_fails_the_summary():
    rows = run()
    text, status = ic.summary(rows, [f["stem"] for f in FRAMES], WANTED)
    assert status == 0 and "FAIL" not in text
    elsewhere = stem(9, 1)
    text, status = ic.summary(rows, [f["stem"] for f in FRAMES] + [elsewhere], WANTED)
    assert status == 1 and elsewhere in text.split("FAIL")[1]
