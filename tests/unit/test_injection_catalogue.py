"""rapidpipe.science.injection.catalogue: the synthetic sky drawn part by part, and the flux of its sources.

Contracts, on synthetic frames over real tiles. One frame: a second draw of a field is the first; a field's
sources sit in it and the margin inside the frame, apart by the separation; a blank source is clear of every
catalogued one and a hosted source within the host rule's offset of a host in range; kinds and placements come in
equal shares; a source has the light-curve values its kind uses and no others, its event within the version's
days after the frame's start; the catalogue file gives back its rows and version. Several frames: a frame's
outline holds all its copy could show; a frame draws only on sky no earlier one closed, at the version's density,
whichever order they are given in; no two sources share a place or an id. A version not drawn is refused. And
``flux`` for each kind before, at and after its event.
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
NUMBERS = c.load_version("2")
AT = NUMBERS["positions"]


def frame(mjd: float = 61374.0, shift: float = 0.0, stem: str = "a", turn: float = 0.0, bend: float = 0.0) -> dict:
    """A detector's image centred on the field, or ``shift`` degrees north of it, turned by ``turn`` degrees; its
    columns' ends bent ``bend`` pixels along the rows."""
    w = WCS(naxis=2)
    w.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    w.wcs.crval = [RA0, DEC0 + shift]
    w.wcs.crpix = [2044.5, 2044.5]
    w.wcs.cdelt = [-0.11 / 3600, 0.11 / 3600]
    cos, sin = np.cos(np.radians(turn)), np.sin(np.radians(turn))
    w.wcs.pc = [[cos, -sin], [sin, cos]]

    def bow(y):
        return bend * ((np.asarray(y) - 2043.5) / 2043.5) ** 2

    def to_pixel(ra, dec):
        x, y = w.all_world2pix(ra, dec, 0)
        return x - bow(y), y

    return {"stem": stem, "mjd": mjd, "shape": (4088, 4088), "to_pixel": to_pixel,
            "to_sky": lambda x, y: w.all_pix2world(x + bow(y), y, 0)}


#: Two frames that share about half their sky, the second turned; ``LATE`` started first.
FIRST, LATE = frame(), frame(61300.0, 0.05, "late", turn=30.0)


@pytest.fixture(scope="module")
def sources() -> pd.DataFrame:
    """A source catalogue that surrounds every frame here."""
    rng = np.random.default_rng(1)
    n, half = 14_000, 0.13
    return pd.DataFrame({"ra": RA0 + rng.uniform(-half, half, n) / np.cos(np.radians(DEC0)),
                         "dec": DEC0 + rng.uniform(-half, half, n), "is_extended": np.arange(n) % 2 == 0,
                         "kron_abmag": rng.uniform(15, 26, n), "fluxfrac_radius_50": rng.uniform(0.1, 0.6, n)})


@pytest.fixture(scope="module")
def rows(sources) -> list[dict]:
    return c.draw_field(FIELD, frame(), [], sources, NUMBERS)


def separation(ra, dec, row) -> np.ndarray:
    return np.hypot(*c.tangent(ra, dec, row["ra"], row["dec"]).T)


def test_a_second_draw_of_a_field_is_the_first(rows, sources):
    assert rows and c.draw_field(FIELD, frame(), [], sources, NUMBERS) == rows


def test_sources_sit_in_their_field_and_inside_the_frame(rows, sources):
    shifted = c.draw_field(FIELD, frame(shift=0.08), [], sources, NUMBERS)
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
              "t0": (61374.0, 61374.0 + curves["event_days"])}
    for r in rows:
        assert curves["mag"][0] <= r["mag"] <= curves["mag"][1]
        assert {k for k in c.CURVE if r[k] is not None} == set(c.USES[r["kind"]])
        assert all(limits[k][0] <= r[k] <= limits[k][1] for k in c.USES[r["kind"]])


def test_the_file_gives_back_the_rows_and_the_version(rows, tmp_path):
    c.write_catalogue(rows, "2", tmp_path / "catalogue.parquet")
    assert c.read_catalogue(tmp_path / "catalogue.parquet") == (rows, "2")


def draw(frames: list[dict], sources, backwards: bool = False) -> list[list[dict]]:
    """Each frame's sources, over all its fields, the frames given in the order listed."""
    earlier, out = [], []
    for f in frames:
        fields = sorted(c.fields_of(f, AT["margin"]), reverse=backwards)
        drawn = [r for field in fields for r in c.draw_field(field, f, earlier, sources, NUMBERS)]
        out.append(sorted(drawn, key=lambda r: r["src_id"]))
        earlier.append(c.outline(f))
    return out


@pytest.fixture(scope="module", params=[(FIRST, LATE), (LATE, FIRST)], ids=["in time order", "late start first"])
def pair(request, sources) -> tuple:
    return request.param, draw(list(request.param), sources)


def test_a_frames_outline_holds_all_its_copy_could_show():
    side = np.linspace(-c.EDGE, 4087 + c.EDGE, 60)
    x, y = (v.ravel() for v in np.meshgrid(side, side))
    for f in (FIRST, LATE, frame(bend=6.0), frame(bend=-6.0)):
        assert c.closed([c.outline(f)], *f["to_sky"](x, y)).all()
        assert not c.closed([c.outline(f)], *f["to_sky"](np.array([-80.0, 2000.0]), np.array([2000.0, 4168.0]))).any()
    with pytest.raises(ValueError, match="bends"):
        c.outline(frame(bend=40.0))


def test_a_later_frame_draws_only_on_sky_no_earlier_one_closed(pair):
    (earlier, later), (first, second) = pair
    assert first and second
    ra, dec = [r["ra"] for r in second], [r["dec"] for r in second]
    assert not c.place(earlier, ra, dec)[2].any()       # so none is missing from the earlier frame's copy
    assert c.covers(later, ra, dec, AT["margin"]).all()


def test_the_sources_of_two_frames_keep_their_separation_and_have_ids_of_their_own(pair):
    rows = [r for drawn in pair[1] for r in drawn]
    ra, dec = np.array([r["ra"] for r in rows]), np.array([r["dec"] for r in rows])
    assert min(np.sort(separation(ra, dec, r))[1] for r in rows) >= AT["min_sep"] - 1e-3
    assert len({r["src_id"] for r in rows}) == len(rows)


def test_each_frames_events_follow_its_own_start(pair):
    for f, drawn in zip(*pair):
        t0 = np.array([r["t0"] for r in drawn if r["t0"] is not None])
        assert len(t0) and (t0 >= f["mjd"]).all() and (t0 <= f["mjd"] + 90).all()


def test_the_sky_a_frame_is_first_to_cover_has_the_versions_density(pair):
    (earlier, later), drawn = pair
    for f, before, rows in ((earlier, [], drawn[0]), (later, [c.outline(earlier)], drawn[1])):
        fields = c.fields_of(f, AT["margin"])
        area = sum(c.coverage(field, f, AT["margin"], before) * c._tile_area(field) for field in fields)
        wanted = NUMBERS["per_detector"] * area / NUMBERS["detector_area_deg2"]
        assert abs(len(rows) - wanted) <= len(fields)       # each field's number is rounded, up or down


def test_a_frames_draw_is_repeatable_with_its_fields_in_any_order(pair, sources):
    assert draw(list(pair[0]), sources, backwards=True) == pair[1]


def test_a_frame_on_closed_sky_draws_nothing_and_needs_no_source_catalogue():
    again = frame(61380.0, stem="again")
    for field in c.fields_of(again, AT["margin"]):
        assert c.coverage(field, again, AT["margin"], [c.outline(FIRST)]) == 0


def test_the_fields_a_copy_needs_are_all_those_with_a_position_on_it():
    ra, dec = LATE["to_sky"](*np.random.default_rng(2).uniform(-c.EDGE, 4087 + c.EDGE, (2, 20_000)))
    assert set(c.tess.rtid_of_arrays(ra, dec)) <= set(c.fields_of(LATE, -c.EDGE))


def test_a_version_not_drawn_is_refused_naming_those_that_are():
    assert c.DRAWS == ("2",)
    with pytest.raises(ValueError, match="version 1 is not drawn.* draws 2"):
        c.load_version("1")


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
