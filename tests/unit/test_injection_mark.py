"""The mark of injected sources, carried from an L2 copy's ASDF tree through each stage's FITS images.

Contracts: a marked input gives ``INJECTED``, the catalogue's version, in every HDU of every FITS file the
intake, reference and difference stages publish, with true checksums and the pixels an unmarked input gives; an
unmarked input gives no ``INJECTED`` anywhere; a reference is marked when any coadded frame is and not for one it
left out; a difference is marked by either of its inputs; and a cutout is the same bytes from a marked image as
from an unmarked one, since a packet carries no mark of its own.
"""

from __future__ import annotations

import gzip
import shutil
import warnings
from pathlib import Path

import asdf
import numpy as np
import pytest
from astropy.io import fits

from rapidpipe.science.alerts.cutouts import extract_stamp
from rapidpipe.science.injection import mark
from tests.support.fakedifftools import write_epoch
from tests.unit import test_reference_stage
from tests.unit.test_difference_stage import fakes as difference_fakes, refpsf, run_difference  # noqa: F401
from tests.unit.test_intake import STEM, run_intake, source  # noqa: F401
from tests.unit.test_reference_stage import fakes as reference_fakes, frames, run_reference  # noqa: F401

VERSION = "1"


def marks(directory: Path) -> dict[str, set]:
    """Each FITS file under ``directory`` by name: the ``INJECTED`` values of its HDUs, its checksums verified."""
    found = {}
    for path in sorted(directory.rglob("*.fits*")):
        with warnings.catch_warnings():
            warnings.filterwarnings("error", message="(Checksum|Datasum) verification failed")
            with fits.open(path, checksum=True) as hdul:
                found[path.name] = {hdu.header.get("INJECTED") for hdu in hdul}
    return found


def marked_fits(path: Path) -> None:
    """Mark a FITS input, gzipped or not, in place."""
    plain = path.with_suffix("") if path.suffix == ".gz" else path
    if path.suffix == ".gz":
        plain.write_bytes(gzip.decompress(path.read_bytes()))
    mark.write([plain], VERSION)
    if path.suffix == ".gz":
        path.write_bytes(gzip.compress(plain.read_bytes()))
        plain.unlink()


def marked_source(source: Path, copy: Path) -> Path:  # noqa: F811
    """``source`` again at ``copy``, its L2 file an injected copy of :data:`VERSION`."""
    shutil.copytree(source, copy)
    with asdf.open(source / f"{STEM}_cal.asdf", memmap=False, lazy_load=False) as af:
        af.tree["rapid"] = {"injected": VERSION}
        af.write_to(copy / f"{STEM}_cal.asdf")
    return copy


def test_intake_carries_the_asdf_tree_s_mark_into_every_hdu_and_changes_no_pixel(tmp_path, source):  # noqa: F811
    delivered = run_intake(tmp_path / "delivered", source)
    injected = run_intake(tmp_path / "injected", marked_source(source, tmp_path / "copy"), injected=VERSION)
    assert marks(delivered) == {f"{STEM}_cal.fits.gz": {None}}
    assert marks(injected) == {f"{STEM}_cal.fits.gz": {VERSION}}
    with fits.open(delivered / f"{STEM}_cal.fits.gz") as a, fits.open(injected / f"{STEM}_cal.fits.gz") as b:
        for name in ("SCI", "ERR", "DQ"):
            np.testing.assert_array_equal(a[name].data, b[name].data)


@pytest.mark.parametrize("marked, max_frames, expected", [
    ((), 3, None), ((1,), 3, VERSION), ((2,), 2, None)], ids=["none", "one coadded", "one left out"])
def test_a_reference_carries_the_mark_of_the_frames_it_coadds(
        tmp_path, frames, reference_fakes, marked, max_frames, expected):  # noqa: F811
    for index in marked:
        marked_fits(frames[index])
    prefix = run_reference(tmp_path, frames,
                           body=test_reference_stage.settings(selection={"max_frames": max_frames}))
    found = marks(prefix)
    assert {"awaicgen_output_mosaic_image.fits", "awaicgen_output_mosaic_cov_map.fits",
            "awaicgen_output_mosaic_uncert_image.fits"} <= set(found)
    assert set().union(*found.values()) == {expected}


@pytest.mark.parametrize("marked", [(), ("science",), ("reference",)], ids=["none", "science", "reference"])
def test_every_fits_file_a_difference_publishes_carries_the_mark_of_either_input(
        tmp_path, difference_fakes, marked):  # noqa: F811
    files = write_epoch(tmp_path / "inputs")
    for name in marked:
        marked_fits(files[name])
    found = marks(run_difference(tmp_path, files))
    assert {"sfftdiffimage_masked.fits", "bkg_subbed_science_image.fits",
            "awaicgen_output_mosaic_image_resampled_gainmatched.fits.gz"} <= set(found)
    assert set().union(*found.values()) == {VERSION if marked else None}


def test_a_cutout_is_the_same_bytes_from_a_marked_image():
    image = np.random.default_rng(0).normal(0.0, 1.0, (200, 200)).astype(np.float32)
    header = fits.Header({"BUNIT": "DN/s", "CRPIX1": 100.0, "CRPIX2": 100.0})
    unmarked = extract_stamp(image, 100.0, 100.0, header=header)
    header[mark.KEYWORD] = VERSION
    assert extract_stamp(image, 100.0, 100.0, header=header) == unmarked
