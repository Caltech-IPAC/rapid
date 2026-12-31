"""rapidpipe.science.injection.render and ``rapidpipe inject``: a catalogue's sources in a copy of an L2 file.

Contracts: a source is where the file's WCS puts its position, with the flux its light curve and the file's zero
point give; a steady source adds the same at two epochs; an absent source adds nothing and has its truth row; a
source off the image has none; nothing but the three rendered arrays and the mark differs from the original; the
same inputs give equal pixels; the command writes a copy once, holds one version, and names a missing reference.

The images are small, of flat sky, and the PSF is a Gaussian in place of the reference's.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import asdf
import numpy as np
import pyarrow.parquet as pq
import pytest
from astropy.time import Time

from rapidpipe.cli import inject
from rapidpipe.exitcodes import CommandExit, ExitCode
from rapidpipe.science.injection import catalogue, mark, render

N = 200
FILE_SET = "r0104305005001005001_0001_wfi08_f158"
START = Time("2026-12-01T00:00:00")
SKY = 0.3
ZP = -2.5 * np.log10(0.5 * 1e6 * 2.7e-13 / 3631)


def tan_gwcs():
    from astropy import coordinates, units as u
    from astropy.modeling import models
    from gwcs import coordinate_frames as cf, wcs

    transform = (models.Shift(-(N - 1) / 2) & models.Shift(-(N - 1) / 2)
                 | models.Scale(0.11 / 3600) & models.Scale(0.11 / 3600)
                 | models.Pix2Sky_TAN() | models.RotateNative2Celestial(9.67, -45.2, 180))
    made = wcs.WCS(forward_transform=transform,
                   input_frame=cf.Frame2D(name="detector", axes_order=(0, 1), unit=(u.pix, u.pix)),
                   output_frame=cf.CelestialFrame(reference_frame=coordinates.ICRS(), name="world",
                                                  unit=(u.deg, u.deg)))
    made.bounding_box = ((-0.5, N - 0.5), (-0.5, N - 0.5))
    return made


def write_l2(path: Path, start: Time = START) -> Path:
    from roman_datamodels import datamodels

    model = datamodels.ImageModel.create_fake_data(shape=(N, N))
    model.data = np.full((N, N), SKY, np.float32)
    model.err = np.full((N, N), 0.08, np.float16)
    model.var_poisson = np.full((N, N), 0.0028, np.float16)
    model.dq = np.zeros((N, N), np.uint32)
    meta = model.meta
    meta.wcs = tan_gwcs()
    meta.instrument.detector, meta.instrument.optical_element = "WFI08", "F158"
    meta.exposure.start_time = start
    meta.exposure.read_pattern = [[1], [2, 3], [4, 5, 6, 7, 8, 9], [17, 18, 19, 20], [21]]
    meta.exposure.effective_exposure_time = 66.4
    meta.photometry.conversion_megajanskys, meta.photometry.pixel_area = 0.5, 2.7e-13
    meta.ref_file.epsf, meta.ref_file.photom = "crds://an_epsf.asdf", "crds://a_photom.asdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    model.save(path)
    return path


class GaussianPSF:
    pixel_convolved = True
    psfinterpolators = None

    def __init__(self, path, wcs):
        pass

    def at_position(self, x, y):
        import galsim

        return galsim.Gaussian(sigma=0.11)


@pytest.fixture(autouse=True)
def gain(monkeypatch):
    monkeypatch.setattr(render, "median_gain", lambda path: 1.8)


def source(src_id: int, x: float, y: float, kind: str = "steady", mag: float = 19.0, **curve) -> dict:
    ra, dec = tan_gwcs()(x, y, with_bounding_box=False)
    return {**dict.fromkeys(catalogue.COLUMNS), "src_id": src_id, "field": 1, "ra": float(ra), "dec": float(dec),
            "kind": kind, "placement": "blank", "mag": mag, **curve}


def make(tmp_path: Path, rows: list[dict], start: Time = START, name: str = "copy") -> tuple:
    """The original's tree, the copy's, and the truth by ``src_id``."""
    original = write_l2(tmp_path / f"{name}-original.asdf", start)
    copy = tmp_path / f"{name}.asdf"
    truth = render.render(original, copy, FILE_SET, FILE_SET[:25], 2, rows, "1", lambda kind, named: Path(named),
                          GaussianPSF)
    trees = [asdf.open(p, memmap=False, lazy_load=False).tree for p in (original, copy)]
    return *trees, {row["src_id"]: row for row in truth}


def added(original, copy) -> np.ndarray:
    return np.asarray(copy["roman"]["data"], float) - np.asarray(original["roman"]["data"], float)


def test_a_source_is_where_the_files_wcs_puts_its_position(tmp_path):
    original, copy, truth = make(tmp_path, [source(1, 60.3, 140.8)])
    light = added(original, copy)
    y, x = np.mgrid[:N, :N]
    centre = (light * x).sum() / light.sum(), (light * y).sum() / light.sum()
    assert np.allclose(centre, (60.3, 140.8), atol=0.05)
    assert np.allclose((truth[1]["x"], truth[1]["y"]), (60.3, 140.8), atol=1e-3)


def test_the_flux_added_is_what_the_light_curve_and_the_zero_point_give(tmp_path):
    row = source(1, 100, 100, "periodic", 19.0, amplitude=0.5, period=3.0, phase=0.1)
    original, copy, truth = make(tmp_path, [row])
    dnps = catalogue.flux(row, START.mjd) * 10 ** (0.4 * (ZP - 31.4))
    noise = 1 / np.sqrt(dnps * 1.8 * 66.4)
    assert truth[1]["dnps"] == pytest.approx(dnps)
    assert added(original, copy).sum() == pytest.approx(dnps, rel=5 * noise)


def test_a_steady_source_adds_the_same_at_two_epochs(tmp_path):
    fluxes, truths = [], []
    for name, start in (("one", START), ("two", Time("2026-12-21T00:00:00"))):
        original, copy, truth = make(tmp_path, [source(1, 100, 100)], start, name)
        fluxes.append(added(original, copy).sum())
        truths.append(truth[1]["dnps"])
    assert truths[0] == truths[1]
    assert fluxes[0] == pytest.approx(fluxes[1], rel=5 * np.sqrt(2 / (truths[0] * 1.8 * 66.4)))


def test_an_absent_source_adds_nothing_and_has_its_truth_row(tmp_path):
    original, copy, truth = make(tmp_path, [source(1, 100, 100, "new", t0=START.mjd + 1)])
    assert not added(original, copy).any()
    assert (truth[1]["flux_njy"], truth[1]["dnps"], truth[1]["mag_ab"], truth[1]["rendered"]) == (0, 0, None, False)
    assert mark.read([tmp_path / "copy.asdf"]) == "1"      # a copy nothing was added to is marked all the same


def test_a_source_off_the_image_has_no_truth_row(tmp_path):
    _, _, truth = make(tmp_path, [source(1, 100, 100), source(2, N + 3, 100), source(3, 5000, 100)])
    assert set(truth) == {1}


def test_only_the_rendered_arrays_and_the_mark_differ(tmp_path):
    original, copy, _ = make(tmp_path, [source(1, 100, 100)])
    assert mark.read([tmp_path / "copy-original.asdf"]) is None and mark.read([tmp_path / "copy.asdf"]) == "1"
    a, b = original["roman"], copy["roman"]
    changed = {k for k in a if k != "meta" and not np.array_equal(a[k], b[k])}
    assert changed == set(render.CHANGED)
    for name in ("filename", "file_date", "ref_file", "exposure", "photometry"):
        assert str(a["meta"][name]) == str(b["meta"][name])


def test_the_same_inputs_give_equal_pixels_and_another_file_set_other_noise(tmp_path):
    rows = [source(1, 100, 100)]
    _, one, _ = make(tmp_path, rows, name="one")
    _, two, _ = make(tmp_path, rows, name="two")
    for name in render.CHANGED:
        assert np.array_equal(one["roman"][name], two["roman"][name])
    assert render.noise_seed("1", FILE_SET) != render.noise_seed("1", FILE_SET.replace("wfi08", "wfi09"))
    assert render.noise_seed("1", FILE_SET) != render.noise_seed("2", FILE_SET)


@pytest.fixture
def places(tmp_path):
    """The command's arguments, over a source, a catalogue and a calibration root of files."""
    write_l2(tmp_path / "in" / "l2" / FILE_SET / "20261206T042331015.asdf")
    for version in ("1", "2"):
        catalogue.write_catalogue([source(1, 100, 100)], version, tmp_path / f"catalogue-{version}.parquet")
    for name in ("epsf/an_epsf.asdf", "photom/a_photom.asdf"):
        (tmp_path / "cal" / name).parent.mkdir(parents=True)
        (tmp_path / "cal" / name).touch()

    def arguments(version: str = "1") -> argparse.Namespace:
        return argparse.Namespace(
            source=str(tmp_path / "in" / "l2" / FILE_SET / "20261206T042331015.asdf"), version=version,
            catalogue=[str(tmp_path / f"catalogue-{version}.parquet")], calibration=str(tmp_path / "cal"),
            destination=str(tmp_path / "out"))
    return arguments


def files(root: Path) -> dict[str, tuple]:
    return {str(p.relative_to(root)): (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob("*") if p.is_file()}


def test_a_second_render_writes_nothing(tmp_path, places):
    assert inject.command(places(), GaussianPSF) == ExitCode.SUCCESS
    first = files(tmp_path / "out")
    assert set(first) == {f"l2/{FILE_SET}/20261206T042331015.asdf",
                          f"catalog/truth/{FILE_SET}/20261206T042331015.parquet"}
    assert inject.command(places(), GaussianPSF) == ExitCode.SUCCESS
    assert files(tmp_path / "out") == first


def test_a_catalogue_in_several_files_is_rendered_whole_and_one_of_another_version_is_refused(tmp_path, places):
    more = tmp_path / "more.parquet"
    given = places()
    given.catalogue.append(str(more))
    catalogue.write_catalogue([source(2, 50, 50)], "2", more)
    with pytest.raises(CommandExit, match="more.parquet is version 2, not 1"):
        inject.command(given, GaussianPSF)
    catalogue.write_catalogue([source(2, 50, 50)], "1", more)
    inject.command(given, GaussianPSF)
    (path,) = (tmp_path / "out" / "catalog").rglob("*.parquet")
    assert [(r["src_id"], r["rendered"]) for r in pq.read_table(path).to_pylist()] == [(1, True), (2, True)]


def test_the_frame_to_draw_on_is_read_from_the_tree_alone_and_places_a_source_where_the_render_does(tmp_path):
    from rapidpipe.science.injection import frame

    path = write_l2(tmp_path / FILE_SET / "20261206T042331015.asdf")
    tree = frame.tree_bytes(str(path))
    assert len(tree) < path.stat().st_size
    drawn_on = frame.frame_of(str(path), tree)
    with asdf.open(path) as af:
        rendered = render.frame_of(af.tree["roman"])
    assert (drawn_on["stem"], drawn_on["shape"], drawn_on["mjd"]) == (FILE_SET, rendered["shape"], rendered["mjd"])
    ra, dec = tan_gwcs()(60.3, 140.8, with_bounding_box=False)
    assert np.allclose(drawn_on["to_pixel"](ra, dec), rendered["to_pixel"](ra, dec), atol=1e-6)


def test_the_truth_file_has_its_columns_and_version(tmp_path, places):
    inject.command(places(), GaussianPSF)
    (path,) = (tmp_path / "out" / "catalog").rglob("*.parquet")
    table = pq.read_table(path)
    assert tuple(table.column_names) == render.TRUTH_COLUMNS
    assert render.truth_version(path.read_bytes()) == "1"
    (row,) = table.to_pylist()
    assert (row["exposure"], row["sca"], row["fid"], row["psf"]) == (FILE_SET[:25], 8, 2, "an_epsf.asdf")


def test_a_destination_holds_one_version(tmp_path, places):
    inject.command(places("1"), GaussianPSF)
    first = files(tmp_path / "out")
    with pytest.raises(CommandExit, match="at catalogue version 1, not 2"):
        inject.command(places("2"), GaussianPSF)
    assert files(tmp_path / "out") == first


def test_a_reference_the_calibration_root_lacks_is_named(tmp_path, places):
    (tmp_path / "cal" / "epsf" / "an_epsf.asdf").unlink()
    with pytest.raises(CommandExit, match="an_epsf.asdf") as stopped:
        inject.command(places(), GaussianPSF)
    assert stopped.value.code == ExitCode.INPUT_REJECTED
    assert not (tmp_path / "out").exists()


def test_a_store_the_calibration_duty_fills_holds_both_references_a_render_reads(tmp_path, places, monkeypatch):
    """The names are the file's own; the duty copies both, and the command is given its store and nothing else."""
    from rapidpipe.science import crds, references

    named = {**dict.fromkeys(references.KINDS, []), "epsf": [{"name": "an_epsf.asdf"}],
             "photom": [{"name": "a_photom.asdf"}]}
    monkeypatch.setattr(crds, "listing", lambda server, context: {
        "context": "a.pmap", "kinds": {kind: {"rmap": f"{kind}.rmap", "entries": e} for kind, e in named.items()}})
    monkeypatch.setattr(crds, "call", lambda server, method, params: {n: {"size": 1, "sha1sum": ""} for n in params[1]})

    def download(server, name, directory, size, sha1sum):
        (directory / name).write_bytes(name.encode())
        return directory / name
    monkeypatch.setattr(crds, "download", download)
    crds.sync(str(tmp_path / "store"))

    read = []
    monkeypatch.setattr(render, "median_gain", lambda path: read.append(path.read_bytes()) or 1.8)

    class PSF(GaussianPSF):
        def __init__(self, path, wcs):
            read.append(path.read_bytes())
    arguments = places()
    arguments.calibration = str(tmp_path / "store")
    assert inject.command(arguments, PSF) == ExitCode.SUCCESS
    assert read == [b"a_photom.asdf", b"an_epsf.asdf"]
