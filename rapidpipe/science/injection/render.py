"""Render a catalogue's sources into a copy of one L2 file, with the truth of every opportunity on it.

``render`` reads one SOC L2 file and writes a copy with each source of a catalogue
(``rapidpipe.science.injection.catalogue``) added at its ``flux`` at the exposure's start. The sources go in
through romanisim's injection into an L2 image: Poisson counts spread along the exposure's own reads and the
ramp fitted again, so that ``data``, ``err`` and ``var_poisson`` change together. No other array changes, nor
any value of the file's ``meta``.

- **The PSF** is the ePSF reference the file names, at each source's own position on the detector. It is
  normalised to unit sum, as the science PSF the pipeline fits with is, so the flux added is the flux asked for.
  Its interpixel capacitance is left in: a real star in an L2 image has it, and nothing after this adds it.
- **The brightness** is set by the file's own photometry; the gain of the ``photom`` reference it names sets the
  noise alone.
- **The noise** is seeded from the catalogue version and the file set, so the same inputs give the same pixels.
- **The mark** is the catalogue version, in a top-level entry of the copy's ASDF tree beside the SOC's ``roman``:
  ``rapid: {injected: "<version>"}``. Every copy has it, one that no source falls on included.

The truth has a row for every catalogue source whose position is on the image, present or absent then. A source
up to ``catalogue.EDGE`` pixels outside is rendered, since its light reaches the image, and has no row.

romanisim is imported when a file is rendered: no stage needs it.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np

from rapidpipe.science.alerts.calibration import NJY_ZERO_POINT
from rapidpipe.science.injection import catalogue

#: The arrays of an L2 file an injected source changes.
CHANGED = ("data", "err", "var_poisson")
#: The truth's columns, in order. ``x`` and ``y`` are zero-based pixels, ``dnps`` the flux in DN/s, ``psf`` the
#: ePSF reference's name. ``dataset`` is null: a copy is read by any dataset.
TRUTH_COLUMNS = ("src_id", "ra", "dec", "x", "y", "mag_ab", "dnps", "zp", "exposure", "sca", "fid", "mjd",
                 "dataset", "psf", "kind", "placement", "catalogue_version", "flux_njy", "rendered")
#: A photometric reference's flux of zero magnitude, in Jy, as the pipeline's zero points take it.
AB_JY = 3631.0


def reference_name(meta: Any, kind: str) -> str:
    """The CRDS name the file gives its reference of ``kind``."""
    return str(meta["ref_file"][kind]).removeprefix("crds://")


def noise_seed(version: str, file_set: str) -> int:
    """The seed of a file's noise: 1 to 2**31 - 1, since galsim takes 0 as a request for a random one."""
    digest = hashlib.sha256(f"{version}/{file_set}".encode()).digest()
    return 1 + int.from_bytes(digest[:8], "big") % (2**31 - 1)


def frame_of(roman: Any) -> dict:
    """The frame ``catalogue.place`` works on, with the start, zero point and keys the truth records."""
    from romanisim.models.wcs import GWCS

    meta = roman["meta"]
    wcs, photometry = meta["wcs"], meta["photometry"]
    inverse = GWCS(wcs)
    jansky = float(photometry["conversion_megajanskys"]) * 1e6 * float(photometry["pixel_area"])
    return {"shape": tuple(roman["data"].shape), "mjd": float(meta["exposure"]["start_time"].mjd),
            "zp": float(-2.5 * np.log10(jansky / AB_JY)),
            "sca": int(str(meta["instrument"]["detector"])[-2:]),
            "filter": str(meta["instrument"]["optical_element"]),
            "wcs": inverse,
            "to_sky": lambda x, y: wcs(x, y, with_bounding_box=False),
            "to_pixel": lambda ra, dec: inverse.toImage(ra, dec, units="deg")}


class ReferenceEPSF:
    """The ePSF reference as romanisim draws a source with it: a profile at any position of the detector."""

    #: romanisim's faster path for thousands of sources interpolates between the corners; this never takes it.
    psfinterpolators = None

    def __init__(self, path: Path, wcs: Any):
        import roman_datamodels as rdm
        from romanisim.psf import get_gridded_psf_model

        untouched = np.zeros((3, 3))
        untouched[1, 1] = 1.0                   # the kernel romanisim would divide out: none
        with rdm.open(path) as reference:
            self.grid = get_gridded_psf_model(reference, ipc_kernel=untouched)
        self.wcs = wcs
        #: Read by romanisim, which otherwise convolves with the pixel a second time.
        self.pixel_convolved = self.grid.meta["pixel_convolved"]

    def at_position(self, x: float, y: float) -> Any:
        from romanisim.models.parameters import pixel_scale
        from romanisim.psf import psf_from_grid, psf_stamp_wcs, psfstamp_to_galsimimage

        oversample = self.grid.meta["epsf_oversample"]
        scale = {"oversample": oversample} if self.pixel_convolved else {"samplescale": pixel_scale / oversample}
        stamp = psf_from_grid(self.grid, x, y)
        return psfstamp_to_galsimimage(stamp / stamp.sum(), psf_stamp_wcs(wcs=self.wcs, pix=(x, y), **scale))


def median_gain(path: Path) -> float:
    """The gain in e-/DN the photometric reference was made with."""
    import roman_datamodels as rdm

    with rdm.open(path) as reference:
        return float(reference.meta["instrument"]["median_gain"])


def inject(roman: Any, frame: dict, x: Any, y: Any, njy: Any, psf: Any, gain: float, seed: int) -> None:
    """Add sources of flux ``njy`` at the zero-based pixels ``x``, ``y`` to the open file, in place."""
    import roman_datamodels.datamodels as rdm
    from astropy.table import Table
    from romanisim.image import inject_sources_into_l2

    n = len(njy)
    # romanisim takes a flux in units of a zeroth-magnitude source, and wants sky positions it does not use here.
    sources = Table({"ra": np.zeros(n), "dec": np.zeros(n), "type": np.full(n, "PSF"),
                     frame["filter"]: np.asarray(njy) * 10 ** (-0.4 * NJY_ZERO_POINT)})
    out = inject_sources_into_l2(rdm.ImageModel(roman), sources, x=np.asarray(x), y=np.asarray(y), psf=psf,
                                 gain=gain, seed=seed)
    for name in CHANGED:
        roman[name] = np.asarray(out[name])


def truth_rows(rows: list[dict], x: Any, y: Any, njy: Any, drawn: Any, frame: dict, psf: str,
               version: str) -> list[dict]:
    """The truth of the sources ``rows`` whose pixels ``x``, ``y`` are on the image, one dictionary each."""
    ny, nx = frame["shape"]
    covered = (x >= -0.5) & (x < nx - 0.5) & (y >= -0.5) & (y < ny - 0.5)
    return [{"src_id": rows[i]["src_id"], "ra": rows[i]["ra"], "dec": rows[i]["dec"],
             "x": float(x[i]), "y": float(y[i]),
             "mag_ab": float(NJY_ZERO_POINT - 2.5 * np.log10(njy[i])) if njy[i] > 0 else None,
             "dnps": float(njy[i] * 10 ** (0.4 * (frame["zp"] - NJY_ZERO_POINT))),
             "zp": frame["zp"], "exposure": frame["exposure"], "sca": frame["sca"], "fid": frame["fid"],
             "mjd": frame["mjd"], "dataset": None, "psf": psf, "kind": rows[i]["kind"],
             "placement": rows[i]["placement"], "catalogue_version": version, "flux_njy": float(njy[i]),
             "rendered": bool(drawn[i])}
            for i in np.flatnonzero(covered)]


def render(source: Path, out: Path, file_set: str, exposure: str, fid: int, rows: list[dict], version: str,
           reference: Any, make_psf: Any = ReferenceEPSF) -> list[dict]:
    """Write ``source`` with the catalogue ``rows`` added as ``out``, and return its truth.

    Parameters
    ----------
    source, out : pathlib.Path
        The L2 file and the copy.
    file_set, exposure : str
        The file set's name, which seeds the noise, and its exposure's.
    fid : int
        The filter's id, for the truth.
    rows : list of dict
        The catalogue's rows, of any fields: those off the image are left out here.
    version : str
        The catalogue's version: the mark.
    reference : callable
        ``reference(kind, name)`` gives a local path of the file's own ``epsf`` or ``photom`` reference.
    make_psf : callable
        ``make_psf(path, wcs)`` gives the PSF romanisim draws with (a test's stand-in).
    """
    import asdf

    # asdf and not the data model writes the copy: the model's save rewrites meta.file_date and meta.filename.
    with asdf.open(source, memmap=False) as af:
        roman = af.tree["roman"]
        frame = {**frame_of(roman), "exposure": exposure, "fid": fid}
        epsf = reference_name(roman["meta"], "epsf")
        x, y, on = catalogue.place(frame, [r["ra"] for r in rows], [r["dec"] for r in rows])
        rows, x, y = [r for r, keep in zip(rows, on) if keep], x[on], y[on]
        njy = np.array([catalogue.flux(r, frame["mjd"]) for r in rows], dtype=float)
        drawn = np.zeros(len(rows), dtype=bool)
        if (njy > 0).any():
            gain = median_gain(reference("photom", reference_name(roman["meta"], "photom")))
            # A burst long past has a flux that is not zero and gives no electron: under one expected, none is drawn.
            electrons = njy * 10 ** (0.4 * (frame["zp"] - NJY_ZERO_POINT)) * gain \
                * float(roman["meta"]["exposure"]["effective_exposure_time"])
            drawn = electrons >= 1
        if drawn.any():
            psf = make_psf(reference("epsf", epsf), frame["wcs"])
            inject(roman, frame, x[drawn], y[drawn], njy[drawn], psf, gain, noise_seed(version, file_set))
        af.tree["rapid"] = {"injected": version}
        af.write_to(out)
    return truth_rows(rows, x, y, njy, drawn, frame, epsf, version)


def injected(tree: Any) -> str | None:
    """The catalogue version an L2 file's ASDF tree is marked with; None for a file as delivered."""
    return tree.get("rapid", {}).get("injected")


def write_truth(truth: list[dict], version: str, path: Path) -> None:
    """A copy's truth as Parquet, the version in the file's metadata too, since a truth may have no rows."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    types = {**dict.fromkeys(("src_id", "sca", "fid"), pa.int64()), "rendered": pa.bool_(),
             **dict.fromkeys(("exposure", "dataset", "psf", "kind", "placement", "catalogue_version"), pa.string())}
    schema = pa.schema([(c, types.get(c, pa.float64())) for c in TRUTH_COLUMNS],
                       metadata={"catalogue_version": version})
    pq.write_table(pa.Table.from_pylist(truth, schema=schema), path)


def truth_version(body: bytes) -> str:
    """The catalogue version a truth file's bytes were written for."""
    import io

    import pyarrow.parquet as pq

    return pq.read_schema(io.BytesIO(body)).metadata[b"catalogue_version"].decode()
