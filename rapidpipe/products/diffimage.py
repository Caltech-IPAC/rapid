"""`dev`'s difference-image bits, as code.

- :data:`INFOBITSSCI_BITS`, the bits of `diffimages.infobitssci` (rapid_docs
  decision-infobitssci-gate): bits 0 to 5 one per differencer and sign, set
  when no SExtractor catalog was made (`catalog_outcome_bit`), and bits 6 to
  21 the difference's quality checks, each against a ``[gate]`` threshold
  (18 to 21, the resampled reference's PSF: decision-infobitssci-refpsf-bits);
  the gate's reasons name them from it. :func:`infobitssci_cards` reads
  ``cdf/infobitssci.txt``, the same bits in ``cdf/infobitsref.txt``'s
  layout, as the difference image's ``BITnnVAL`` cards.
- :data:`SOURCE_FLAG_BRIGHT_FOOTPRINT` and
  :data:`INFORMATIONAL_SOURCE_FLAGS`: the ``sources.flags`` bit RAPID sets
  and the bits that do not reject a source.

This module imports nothing from `rapidpipe` outside `rapidpipe.products`,
matching the products page's own dependency rule.
"""

from __future__ import annotations

import re
from pathlib import Path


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

#: The file in ``[difference.paths] cfg_path`` defining the difference image's ``BITnnVAL`` cards.
DEFINITIONS_FILE = "infobitssci.txt"
_DEFINITION_LINE = re.compile(r"BIT(?P<bit>\d\d)\s+=\s+(?P<value>\d+)\s+/\s+(?P<comment>.*)")
#: A ``[gate]`` key in a definition: lower case with an underscore (the conditions are upper case).
_GATE_KEY = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")

#: Every ``infobitssci`` bit: its number to the ``BITnnVAL`` card's comment and
#: the ``[gate]`` threshold key whose value fills its ``{}`` (None for none);
#: ``cdf/infobitssci.txt``, which the difference stage reads for its header, lists
#: them, each key in place of its threshold and 2**bit its value (tests/unit/test_gate.py
#: holds the two together).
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


def infobitssci_cards(definitions_path: str | Path, thresholds: dict) -> list[tuple[str, int, str]]:
    """The difference image's ``BITnnVAL`` cards from ``cdf/infobitssci.txt``, each key its threshold.

    A line's value must be its bit's mask value, ``2**nn``, and every
    lower-case name with an underscore in its definition a key of
    ``thresholds``; RESERVED lines make no card.

    Parameters
    ----------
    definitions_path : str or pathlib.Path
        ``cdf/infobitssci.txt`` (:data:`DEFINITIONS_FILE` in ``[difference.paths] cfg_path``).
    thresholds : dict
        The run's ``[gate]`` table, holding every key the file names.

    Returns
    -------
    list of tuple
        ``(keyword, value, comment)`` per bit, in the file's order: ``BIT06VAL``, 64,
        ``SCIIMG GMEDIAN > 1 DN/S``.

    Raises
    ------
    ValueError
        A line that is not ``BITnn = 2**nn / definition``, or names a key ``thresholds`` lacks.
    """
    cards = []
    for line in Path(definitions_path).read_text().splitlines():
        if "RESERVED" in line or not line.strip():
            continue
        match = _DEFINITION_LINE.fullmatch(line.strip())
        if match is None or int(match["value"]) != 1 << int(match["bit"]):
            raise ValueError(f"{definitions_path}: not BITnn = 2**nn / definition: {line!r}")
        comment = _GATE_KEY.sub(lambda m: _threshold(m[0], thresholds, definitions_path), match["comment"])
        cards.append((f"BIT{match['bit']}VAL", int(match["value"]), comment))
    return cards


def _threshold(key: str, thresholds: dict, definitions_path: str | Path) -> str:
    """A ``[gate]`` key's value as a card comment writes it, ``1`` or ``0.25``."""
    if key not in thresholds:
        raise ValueError(f"{definitions_path}: {key!r} is not a [gate] key")
    return f"{thresholds[key]:g}"
