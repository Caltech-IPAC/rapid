"""rapidpipe.science.injection.catalogue: the synthetic sky of a field and the flux of its sources.

Contracts, on one synthetic frame over one real tile: a second draw of a field is the first; a field's sources
sit in it and the margin inside the frame, apart by the separation; a blank source is clear of every catalogued
one and a hosted source within the host rule's offset of a host in range; kinds and placements come in equal
shares; a source has the light-curve values its kind uses and no others; the catalogue file gives back its rows
and version; a field is drawn on its earliest frame; and ``flux`` for each kind before, at and after its event.
"""

from __future__ import annotations

from collections import Counter

import numpy as np
import pandas as pd
import pytest
from astropy.wcs import WCS

from rapidpipe.products.spatial import tessellation_field
from rapidpipe.science.injection import catalogue as c

FIELD = 869811
RA0, DEC0 = c.tess.center_of(FIELD)
NUMBERS = c.load_version("1")
AT = NUMBERS["positions"]


def frame(mjd: float = 61374.0, shift: float = 0.0, stem: str = "a") -> dict:
    """A detector's image centred on the field, or ``shift`` degrees north of it."""
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [RA0, DEC0 + shift]
    w.wcs.crpix = [2044.5, 2044.5]
    w.wcs.cdelt = [-0.11 / 3600, 0.11 / 3600]
    return {"stem": stem, "mjd": mjd, "shape": (4088, 4088), "to_sky": lambda x, y: w.all_pix2world(x, y, 0),
            "to_pixel": lambda ra, dec: w.all_world2pix(ra, dec, 0)}


@pytest.fixture(scope="module")
def sources() -> pd.DataFrame:
    rng = np.random.default_rng(1)
    n = 3000
    return pd.DataFrame({"ra": RA0 + rng.uniform(-0.06, 0.06, n) / np.cos(np.radians(DEC0)),
                         "dec": DEC0 + rng.uniform(-0.06, 0.06, n), "is_extended": np.arange(n) % 2 == 0,
                         "kron_abmag": rng.uniform(15, 26, n), "fluxfrac_radius_50": rng.uniform(0.1, 0.6, n)})


@pytest.fixture(scope="module")
def rows(sources) -> list[dict]:
    return c.draw_field(FIELD, frame(), sources, NUMBERS)


def separation(ra, dec, row) -> np.ndarray:
    return np.hypot(*c.tangent(ra, dec, row["ra"], row["dec"]).T)


def test_a_second_draw_of_a_field_is_the_first(rows, sources):
    assert rows and c.draw_field(FIELD, frame(), sources, NUMBERS) == rows


def test_sources_sit_in_their_field_and_inside_the_frame(rows, sources):
    shifted = c.draw_field(FIELD, frame(shift=0.08), sources, NUMBERS)
    assert 0 < len(shifted) < len(rows)
    for drawn, on in ((rows, frame()), (shifted, frame(shift=0.08))):
        ra, dec = [r["ra"] for r in drawn], [r["dec"] for r in drawn]
        assert {tessellation_field(*p) for p in zip(ra, dec)} == {FIELD}
        assert c.covers(on, ra, dec, AT["margin"]).all()


def test_sources_keep_their_separation(rows):
    ra, dec = np.array([r["ra"] for r in rows]), np.array([r["dec"] for r in rows])
    assert min(np.sort(separation(ra, dec, r))[1] for r in rows) >= AT["min_sep"] - 1e-3


def test_a_blank_source_is_clear_of_every_catalogued_one(rows, sources):
    bright = sources["kron_abmag"].to_numpy() < AT["bright_mag"]
    for r in (r for r in rows if r["placement"] == "blank"):
        dist = separation(sources["ra"], sources["dec"], r)
        assert dist.min() >= AT["blank_clear"] - 1e-3 and dist[bright].min() >= AT["bright_clear"] - 1e-3
        assert all(r[h] is None for h in c.HOST)


def test_a_hosted_source_sits_within_the_offset_of_a_host_in_range(rows, sources):
    for r in (r for r in rows if r["placement"] == "hosted"):
        host = sources[(sources["ra"] == r["host_ra"]) & (sources["dec"] == r["host_dec"])].iloc[0]
        assert host["is_extended"] and AT["host_mag"][0] <= host["kron_abmag"] <= AT["host_mag"][1]
        assert host["fluxfrac_radius_50"] >= AT["host_min_r50"]
        off = separation([host["ra"]], [host["dec"]], r)[0]
        assert off <= AT["host_offset_max"] * host["fluxfrac_radius_50"] + 1e-3
        assert off == pytest.approx(r["host_offset_arcsec"], abs=1e-3)


def test_kinds_and_placements_come_in_equal_shares(rows):
    count = Counter((r["kind"], r["placement"]) for r in rows)
    assert len(count) == 8 and max(count.values()) - min(count.values()) <= 1


def test_a_source_has_the_values_its_kind_uses_in_their_ranges(rows):
    curves = NUMBERS["light_curves"]
    limits = {**{k: curves[k] for k in ("width", "period", "amplitude")}, "phase": (0, 1),
              "t0": [c.mjd_of(t) for t in curves["window"]]}
    for r in rows:
        assert curves["mag"][0] <= r["mag"] <= curves["mag"][1]
        assert {k for k in c.CURVE if r[k] is not None} == set(c.USES[r["kind"]])
        assert all(limits[k][0] <= r[k] <= limits[k][1] for k in c.USES[r["kind"]])


def test_the_file_gives_back_the_rows_and_the_version(rows, tmp_path):
    c.write_catalogue(rows, "1", tmp_path / "catalogue.parquet")
    assert c.read_catalogue(tmp_path / "catalogue.parquet") == (rows, "1")


def test_a_field_is_drawn_on_its_earliest_frame_that_covers_most_of_it():
    away, part, whole, later = (frame(61370.0, 3.0, "a"), frame(61374.0, 0.08, "b"), frame(61374.0, 0.0, "c"),
                                frame(61380.0, 0.0, "d"))
    assert c.earliest_frame(FIELD, [later, part, whole, away], AT["margin"])["stem"] == "c"
    assert c.earliest_frame(FIELD, [away], AT["margin"]) is None


def source(kind: str, **curve) -> dict:
    return {"kind": kind, "mag": 24.0, **dict.fromkeys(c.CURVE), **curve}


F24 = 10 ** (0.4 * (31.4 - 24.0))


def test_a_steady_source_is_equal_at_any_two_times():
    assert c.flux(source("steady"), 61000.0) == c.flux(source("steady"), 62000.0) == pytest.approx(F24)


def test_a_new_source_is_zero_until_it_appears_and_then_its_magnitude():
    got = c.flux(source("new", t0=100.0), np.array([99.999, 100.0, 900.0]))
    assert got == pytest.approx([0.0, F24, F24]) and got[0] == 0.0


def test_a_burst_peaks_at_its_magnitude_and_falls_as_a_gaussian_either_side():
    got = c.flux(source("burst", t0=100.0, width=2.0), np.array([98.0, 100.0, 102.0, 1000.0]))
    assert got == pytest.approx([F24 * np.exp(-0.5), F24, F24 * np.exp(-0.5), 0.0])


def test_a_periodic_source_swings_by_its_amplitude_about_its_magnitude():
    row = source("periodic", amplitude=0.5, period=4.0, phase=0.25)
    got = c.flux(row, np.array([0.0, 1.0, 2.0, 4.0]))
    assert got == pytest.approx([F24 * 10 ** -0.2, F24, F24 * 10 ** 0.2, F24 * 10 ** -0.2])


def test_the_flux_of_a_table_is_that_of_its_rows(rows):
    assert c.flux(pd.DataFrame(rows), 61380.0) == pytest.approx([c.flux(r, 61380.0) for r in rows])
