"""The intake stage reading a kept copy (``[intake] reader = "kept-fits"``) on a small synthetic file.

Contracts: a kept copy (the ``fetch`` duty's unmasked conversion) run
through the stage with a DQ mask and a ghost box makes the products its
ASDF makes, every plane and card equal but the write-time checksums and
every row value equal but the output's URL and the gzip's checksum; the
stage reads the kept copy its scope names, else the newest of the file set; a file without
photometry takes the run's nominal zeropoint, as from its ASDF; and what
a kept copy cannot redo (a re-derived gWCS, another SIP degree, a mask
already applied) is refused. ``jump_grow`` is one contract for both readers.
"""

from __future__ import annotations

import gzip
import json
import shutil
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pytest
from astropy.io import fits

from rapidpipe.science.intake import ConversionError, asdf_to_fits, kept_to_fits
from tests.unit.test_intake import FLAGGED, SETTINGS, STEM, run_intake, write_asdf

#: A ghost box on the synthetic file's SCA, over its guide window rows.
GHOST = [{"sca": 8, "columns": [3, 6], "rows": [0, 1]}]
CONVERSION = {"sip_degree": 5, "sip_max_pix_error": 0.1, "nominal_zptmag": {"F146": 27.5},
              "swname": "rapidpipe vpo fetch", "swvers": "test", "created": "2026-12-20T00:00:00Z"}


def keep(asdf: Path, root: Path, date: str) -> Path:
    """The fetch duty's kept copy of ``asdf`` under ``root``: unmasked, gzipped, keyed by a file date."""
    path = root / STEM / f"{date}.fits.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    plain = root / "plain.fits"
    asdf_to_fits(str(asdf), str(plain), **CONVERSION, dq_mask_bits=0)
    with open(plain, "rb") as source, gzip.GzipFile(path, "wb", compresslevel=1, mtime=0) as out:
        shutil.copyfileobj(source, out)
    plain.unlink()
    return path


@pytest.fixture()
def sources(tmp_path: Path) -> tuple[Path, Path]:
    """The ASDF source root (with the PSF) and a kept root holding its copy."""
    asdf_root, kept_root = tmp_path / "asdf", tmp_path / "kept"
    write_asdf(asdf_root / f"{STEM}_cal.asdf")
    yy, xx = np.mgrid[:9, :9]
    psf = np.exp(-((xx - 4) ** 2 + (yy - 4) ** 2) / 4.0).astype(np.float32)
    fits.PrimaryHDU(psf / psf.sum()).writeto(asdf_root / "psf.fits")
    keep(asdf_root / f"{STEM}_cal.asdf", kept_root, "20270701T160000000")
    shutil.copy(asdf_root / "psf.fits", kept_root / "psf.fits")
    return asdf_root, kept_root


def run(tmp_path: Path, root: Path, reader: str, monkeypatch, gw_ghost=GHOST, **kwargs) -> Path:
    monkeypatch.setitem(SETTINGS, "intake", {**SETTINGS["intake"], "reader": reader})
    return run_intake(tmp_path / reader, root, dq_mask_bits=1 | 2 | 1024 | 33554432, gw_ghost=gw_ghost, **kwargs)


def test_a_kept_copy_makes_the_products_its_asdf_makes(tmp_path, sources, monkeypatch):
    asdf_out, kept_out = (run(tmp_path, root, reader, monkeypatch)
                          for root, reader in zip(sources, ("soc-l2", "kept-fits")))
    name = f"{STEM}_cal.fits.gz"
    with fits.open(asdf_out / name) as a, fits.open(kept_out / name) as k:
        assert [h.name for h in a] == [h.name for h in k]
        assert a["SCI"].header["NDQMASK"] > 0 and a["SCI"].header["NGWGHOST"] > 0  # both masks applied
        for x, y in zip(a, k):
            written = ("CHECKSUM", "DATASUM", "CREATED")  # the time each was written
            assert [(c.keyword, c.value, c.comment) for c in x.header.cards if c.keyword not in written] \
                == [(c.keyword, c.value, c.comment) for c in y.header.cards if c.keyword not in written]
            if x.data is not None:
                assert bytes(x.data) == bytes(y.data), x.name
    for table in ("exposures", "l2files"):
        volatile = ("filename", "checksum")  # the output's URL, the gzip's write time
        rows = [[{k: v for k, v in r.items() if k not in volatile} for r in pq.read_table(p / f"{table}.parquet")
                 .to_pylist()] for p in (asdf_out, kept_out)]
        assert rows[0] == rows[1], table
    dq = [json.loads((p / "manifest.json").read_text())["dq"] for p in (asdf_out, kept_out)]
    assert dq[0] == dq[1]


@pytest.mark.parametrize("reader", ["soc-l2", "kept-fits"])
def test_jump_grow_masks_the_jumps_and_their_neighbours_besides_the_bits_and_zero_changes_nothing(
        tmp_path, sources, monkeypatch, reader):
    root = dict(zip(("soc-l2", "kept-fits"), sources))[reader]
    without, off, on = (run(tmp_path / name, root, reader, monkeypatch, gw_ghost=(), jump_grow=grow)
                        for name, grow in (("without", None), ("off", 0), ("on", 1)))
    planes = []
    for out in (without, off, on):
        with fits.open(out / f"{STEM}_cal.fits.gz") as hdul:
            planes.append({h.name: (h.header.copy(), np.array(h.data)) for h in hdul if h.is_image and h.data is not None})
    written = ("CHECKSUM", "DATASUM", "CREATED")
    for name, (header, data) in planes[0].items():
        assert planes[1][name][1].tobytes() == data.tobytes(), name
        cards = [[tuple(c) for c in h.cards if c.keyword not in written] for h in (header, planes[1][name][0])]
        assert cards[0] == cards[1], name
    flags = planes[0]["DQ"][1]
    (y, x), = np.argwhere(flags & 4)
    square = np.zeros(flags.shape, bool)
    square[y - 1:y + 2, x - 1:x + 2] = True
    for name in ("SCI", "ERR", "VAR_POISSON"):
        plain, grown = np.isnan(planes[0][name][1]), np.isnan(planes[2][name][1])
        assert not (plain & square).any() and (grown == (plain | square)).all(), name
        assert planes[2][name][0]["NDQMASK"] == planes[0][name][0]["NDQMASK"] + 9, name
    assert (planes[2]["DQ"][1] == flags).all()
    dq = [json.loads((p / "manifest.json").read_text())["dq"] for p in (without, off, on)]
    assert dq[0] == dq[1] and dq[2] == {**dq[0], "jump_grow": 1, "masked": dq[0]["masked"] + 9,
                                        "nan_output": dq[0]["nan_output"] + 9}


def test_the_stage_reads_the_newest_kept_version(tmp_path, sources, monkeypatch):
    asdf_root, kept_root = sources
    keep(asdf_root / f"{STEM}_cal.asdf", kept_root, "20270801T000000000")
    manifest = json.loads((run(tmp_path, kept_root, "kept-fits", monkeypatch) / "manifest.json").read_text())
    assert manifest["source"].endswith(f"{STEM}/20270801T000000000.fits.gz")


def test_the_stage_reads_the_kept_copy_its_scope_names_and_not_a_newer_one(tmp_path, sources, monkeypatch):
    asdf_root, kept_root = sources
    keep(asdf_root / f"{STEM}_cal.asdf", kept_root, "20270801T000000000")
    named = (kept_root / STEM / "20270701T160000000.fits.gz").as_uri()
    out = run(tmp_path, kept_root, "kept-fits", monkeypatch, scope={"source": named})
    assert json.loads((out / "manifest.json").read_text())["source"] == named


def test_a_file_without_photometry_takes_the_runs_nominal_zeropoint(tmp_path):
    from roman_datamodels import datamodels

    asdf = tmp_path / f"{STEM}_cal.asdf"
    write_asdf(asdf)
    model = datamodels.open(asdf)
    model.meta.photometry.conversion_megajanskys = -999999.0  # the data model's unset float
    model.save(tmp_path / "uncalibrated.asdf")
    kept = keep(tmp_path / "uncalibrated.asdf", tmp_path / "kept", "20270701T160000000")  # nominal 27.5
    run_table = {**CONVERSION, "nominal_zptmag": {"F146": 26.25}}
    asdf_to_fits(str(tmp_path / "uncalibrated.asdf"), str(tmp_path / "a.fits"), **run_table)
    kept_to_fits(kept, tmp_path / "k.fits", **run_table)
    assert fits.getval(tmp_path / "k.fits", "ZPTMAG", 1) == fits.getval(tmp_path / "a.fits", "ZPTMAG", 1) == 26.25


def test_what_a_kept_copy_cannot_redo_is_refused(tmp_path, sources):
    asdf_root, kept_root = sources
    (kept,) = (kept_root / STEM).glob("*.fits.gz")
    with pytest.raises(ConversionError, match="rederive_wcs"):
        kept_to_fits(kept, tmp_path / "a.fits", distortion=Path("roman_wfi_distortion_0003.asdf"), **CONVERSION)
    with pytest.raises(ConversionError, match="degree"):
        kept_to_fits(kept, tmp_path / "b.fits", **{**CONVERSION, "sip_degree": 4})
    masked = tmp_path / "masked.fits"
    asdf_to_fits(str(asdf_root / f"{STEM}_cal.asdf"), str(masked), **CONVERSION, dq_mask_bits=FLAGGED[0][2])
    with pytest.raises(ConversionError, match="masked already"):
        kept_to_fits(masked, tmp_path / "c.fits", **CONVERSION)
