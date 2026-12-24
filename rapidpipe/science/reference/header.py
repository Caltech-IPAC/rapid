# ported-from: pipeline/referenceImageSubs.py, modules/utils/rapid_pipeline_subs.py @ 2851627b
"""The reference image's header stamp.

`dev`: ``addKeywordsToReferenceImageHeader`` (``pipeline/referenceImageSubs.py``),
called on the mosaic and again on its uncertainty image: ``BUNIT``,
``FIELD``, ``FID``, ``FILTER``, ``COV5PERC``, ``NFRAMES``, ``JDSTART``,
``JDEND``, ``MAGZP``, ``TOTEXPTM``, ``INFOBITS`` (its comment listing the
set bits, dev 2851627b), ``STATUS`` and the ``BITnn`` definitions in use
(dev cb53d2c7), one ``INFILnnn`` per input file, then the HDU rewritten as a float32 ``PrimaryHDU`` with astropy's
``CHECKSUM``/``DATASUM``.

The WCS awaicgen wrote is kept as is (the header is rewritten, never
re-derived): no PV or SIP is added.

Departures (reference page): ``FID`` is not stamped (a database id; the
``refimages`` row carries ``fid``); the foundation's identifiers are added
-- ``RPRUN``, ``RPJOB``, ``RPATTMPT`` and ``RPSTAGE`` (``reference``);
and ``ZPSOURCE`` after ``MAGZP``, which zero point scaled the inputs
(``header``, each frame's ``ZPTMAG``, or ``nominal``, the per-filter table
under commissioning's ``use_nominal_zptmag``, 8a4a172d).
A reference selected by coverage also carries ``COVFRAC``, ``COVDEPTH``
and ``COVTARG`` after the ``BITnn`` cards. No ``GAIN`` or ``RDNOISE`` card
is kept (:mod:`rapidpipe.science.effective_gain`).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from astropy.io import fits

from rapidpipe.science.effective_gain import remove_gain_keywords
from rapidpipe.science.reference.infobits import format_infobits_comment

STAGE_NAME = "reference"


@dataclass(frozen=True)
class StampValues:
    """Everything the stamp records."""

    field: int
    exposure_filter: str
    cov5percent: float
    nframes: int
    refimage_input_filenames: tuple[str, ...]
    jdstart: float
    jdend: float
    zprefimg: float
    total_refimage_exptime: float
    run: int
    job: int
    attempt: int
    infobits: int
    status: int
    infobit_cards: tuple[tuple[str, int, str], ...]
    zptmag_source: str = "header"
    coverage_fraction: float | None = None
    coverage_depth: float | None = None
    coverage_target: float | None = None


def infile_keyword(i: int) -> str:
    """`dev`'s ``INFILnnn`` name for the ``i``-th input (1-based)."""
    zero_padding = ""
    if i < 10:
        zero_padding = "00"
    elif i < 100:
        zero_padding = "0"
    return "INFIL" + zero_padding + str(i)


def stamp_cards(values: StampValues) -> list[tuple[str, Any, str | None]]:
    """The ``(keyword, value, comment)`` cards in `dev`'s order, then the foundation's."""
    cards: list[tuple[str, Any, str | None]] = [
        ("BUNIT", "DN/s", None),
        ("FIELD", values.field, "Roman sky-tile number"),
        ("FILTER", values.exposure_filter, None),
        ("COV5PERC", values.cov5percent, None),
        ("NFRAMES", values.nframes, "Total number of images coadded"),
        ("JDSTART", values.jdstart, "Obs. JD of earliest image used [days]"),
        ("JDEND", values.jdend, "Obs. JD of latest image used [days]"),
        ("MAGZP", values.zprefimg, "Zero point of reference image [mag]"),
        ("ZPSOURCE", values.zptmag_source, "Inputs scaled by: header ZPTMAG or nominal"),
        ("TOTEXPTM", values.total_refimage_exptime, "Total input-image exposure time [s]"),
        ("INFOBITS", int(values.infobits), format_infobits_comment(values.infobits)),
        ("STATUS", int(values.status), "Overall quality: 1 = usable, 0 = bad"),
    ]
    cards += [(keyword, bit, comment) for keyword, bit, comment in values.infobit_cards]
    if values.coverage_fraction is not None:      # a reference selected by coverage
        cards += [("COVFRAC", values.coverage_fraction, "Fraction of pixels with coverage >= COVDEPTH"),
                  ("COVDEPTH", values.coverage_depth, "Min. coverage depth for COVFRAC [frames]"),
                  ("COVTARG", values.coverage_target, "Required COVFRAC for input selection")]
    for i, fn in enumerate(values.refimage_input_filenames, start=1):
        cards.append((infile_keyword(i), fn, None))
    cards += [
        ("RPRUN", values.run, "RAPID run id"),
        ("RPJOB", values.job, "RAPID job id"),
        ("RPATTMPT", values.attempt, "RAPID job attempt"),
        ("RPSTAGE", STAGE_NAME, "RAPID stage that wrote this file"),
    ]
    return cards


def add_keywords_to_reference_image_header(reference_image_filename: str | Path,
                                           values: StampValues) -> None:
    """`dev` ``addKeywordsToReferenceImageHeader``, in place, with the stamp above."""
    hdu_index = 0
    hdul = fits.open(reference_image_filename)
    hdr = hdul[hdu_index].header
    data = hdul[hdu_index].data
    np_data = np.array(data)
    hdul.close()

    for keyword, value, comment in stamp_cards(values):
        hdr[keyword] = value if comment is None else (value, comment)
    remove_gain_keywords(hdr)

    new_hdu = fits.PrimaryHDU(header=hdr, data=np_data.astype(np.float32))
    new_hdu.writeto(reference_image_filename, overwrite=True, checksum=True)
