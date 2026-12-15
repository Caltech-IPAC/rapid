"""`dev`'s difference-image bits, as code.

- :data:`INFOBITSSCI_BITS`, the bits of `diffimages.infobitssci` (rapid_docs
  decision-infobitssci-gate): bits 0 to 5 one per differencer and sign, set
  when no SExtractor catalog was made (`catalog_outcome_bit`), and bits 6 to
  21 the difference's quality checks, each against a ``[gate]`` threshold
  (18 to 21, the resampled reference's PSF: decision-infobitssci-refpsf-bits);
  :func:`infobitssci_cards` writes them as the difference image's
  ``BITnnVAL`` cards.
- :data:`SOURCE_FLAG_BRIGHT_FOOTPRINT` and
  :data:`INFORMATIONAL_SOURCE_FLAGS`: the ``sources.flags`` bit RAPID sets
  and the bits that do not reject a source.

This module imports nothing from `rapidpipe` outside `rapidpipe.products`,
matching the products page's own dependency rule.
"""

from __future__ import annotations


class DifferenceImageRegistrationError(ValueError):
    """No catalog-outcome bit for a (differencer, sign)."""


#: The catalog-outcome bits: one bit per differencer and sign, set when no
#: SExtractor catalog was made for that difference image and sign. `dev`'s
#: six bits by position, which flag its Photutils catalogs instead
#: (decision-infobitssci-gate).
CATALOG_OUTCOME_BITS: dict[tuple[str, str], int] = {
    ("zogy", "positive"): 0,
    ("zogy", "negative"): 1,
    ("sfft", "positive"): 2,
    ("sfft", "negative"): 3,
    ("naive", "positive"): 4,
    ("naive", "negative"): 5,
}

#: Every ``infobitssci`` bit: its number to the ``BITnnVAL`` card's comment and
#: the ``[gate]`` threshold key whose value fills its ``{}`` (None for none);
#: ``cdf/infobitssci.txt`` lists them in ``cdf/infobitsref.txt``'s layout, each key
#: in place of its threshold and 2**bit its value (tests/unit/test_gate.py holds the two together).
INFOBITSSCI_BITS: dict[int, tuple[str, str | None]] = {
    0: ("ZOGY POS SXCATALOG NOT MADE", None),
    1: ("ZOGY NEG SXCATALOG NOT MADE", None),
    2: ("SFFT POS SXCATALOG NOT MADE", None),
    3: ("SFFT NEG SXCATALOG NOT MADE", None),
    4: ("NAIVE POS SXCATALOG NOT MADE", None),
    5: ("NAIVE NEG SXCATALOG NOT MADE", None),
    6: ("SCIIMG GMEDIAN > {} DN/S", "sciimage_gmedian_max"),
    7: ("SCIIMG GDATASCALE > {} DN/S", "sciimage_gdatascale_max"),
    8: ("SCIIMG PERCENT SATURATED PIXELS > {}%", "sciimage_percentpixsat_max"),
    9: ("SCIIMG IMAGE FWHM is > {} arcsec", "sciimage_fwhm_max"),
    10: ("SCIIMG MAGLIM is < {} mag", "maglim_min"),
    11: ("SFFTDIFFIMG NUMBER POS SXCAT SOURCES < {}", "sfft_n_pos_sxcat_sources_min"),
    12: ("RESAMP REFIMG PSF CANNOT BE COMPUTED", None),
    13: ("SFFTDIFFIMG USABLE FRACTION < {}", "usable_fraction_min"),
    14: ("SFFTDIFFIMG REGISTRATION OFFSET > {} pix", "registration_max_px"),
    15: ("FRAC_POS_XSOURCES_SNR_GT20 > {}", "snr_gt20_fraction_max"),
    16: ("|CORE_FRACTION| > {}", "core_fraction_max_abs"),
    17: ("|RING_FRACTION| > {}", "ring_fraction_max_abs"),
    18: ("RESAMP REFIMG PSF NSTARS < {}", "refpsf_stars_min"),
    19: ("RESAMP REFIMG PSF ADDED VARIANCE < {} pix^2", "ref_sci_added_variance_min_px2"),
    20: ("RESAMP REFIMG PSF ADDED VARIANCE > {} pix^2", "ref_sci_added_variance_max_px2"),
    21: ("RADIAL OFFSET REF-VS-SCI PSFS > {}", "psf_centroid_offset_radial_px_max"),
}


#: ``sources.flags`` bit RAPID sets beside photutils' fit-condition bits
#: (photutils 3.0 uses bits up to ``1 << 11``; ``sources.flags`` is a
#: smallint, so ``1 << 14`` is the highest free bit): the source lies in a
#: bright reference source's footprint
#: (:mod:`rapidpipe.science.difference.metrics`). Informational.
SOURCE_FLAG_BRIGHT_FOOTPRINT = 1 << 14
#: The ``sources.flags`` bits that do not reject a source: a source with no
#: other bit set is associated and alerted as ``flags = 0`` ones are, its
#: flag carried into the packet's ``psfFitFlags``. Every eligibility
#: predicate reads this one mask (``flags & ~INFORMATIONAL_SOURCE_FLAGS = 0``).
INFORMATIONAL_SOURCE_FLAGS = SOURCE_FLAG_BRIGHT_FOOTPRINT


def catalog_outcome_bit(differencer: str, sign: str) -> int:
    """The mask value (``2**bit``) for no SExtractor catalog on (differencer, sign)."""
    try:
        return 1 << CATALOG_OUTCOME_BITS[(differencer, sign)]
    except KeyError as exc:
        raise DifferenceImageRegistrationError(
            f"no catalog-outcome bit for differencer {differencer!r}, "
            f"sign {sign!r}") from exc


def infobitssci_cards(thresholds: dict) -> list[tuple[str, int, str]]:
    """The difference image's ``BITnnVAL`` cards, each bit's value with its condition and threshold.

    Parameters
    ----------
    thresholds : dict
        The run's ``[gate]`` table, holding every key :data:`INFOBITSSCI_BITS` names.

    Returns
    -------
    list of tuple
        ``(keyword, value, comment)`` per bit, in bit order: ``BIT06VAL``, 64,
        ``SCIIMG GMEDIAN > 1 DN/S``.
    """
    return [(f"BIT{bit:02d}VAL", 1 << bit, text.format(f"{thresholds[key]:g}") if key else text)
            for bit, (text, key) in INFOBITSSCI_BITS.items()]
