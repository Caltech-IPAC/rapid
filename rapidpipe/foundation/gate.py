"""The quality gate: a difference's ``infobitssci`` graded, and whether its packet set goes to the topic.

As rapid_docs decision-infobitssci-gate has it, the difference job grades its
difference with :func:`grade` into ``diffimages.infobitssci`` before it writes that row, and
an epoch whose ``infobitssci & [gate] fatal_infobitssci_bit_mask`` is nonzero
is held, not sent, and reported each pass as ``held`` fields are. The gate
itself sits at the send boundary (the packet job's own send, the sweep and
the copy, ``rapidpipe.foundation.publish_kafka``); this module only
answers. Given a packet set (its job), :func:`decide` reads ``infobitssci``
from the ``diffimages`` row of the difference job of the set's own exposure
and SCA. The bits :func:`grade` sets are those of
:data:`rapidpipe.products.diffimage.INFOBITSSCI_BITS` from 6 on (0 to 5 are
the catalogs' outcomes, which the difference job sets itself); the shipped
mask, 253952, is bits 13 to 17:

- 13: ``usable_fraction`` below ``usable_fraction_min`` (lost sky: a
  reference that covers part of the SCA, non-finite difference pixels). Where
  the job recorded ``reference_covered_fraction``, the share of the frame its
  reference covers (``[difference] reference_covered_fraction_min``), below
  ``usable_fraction_min`` times that share: sky the reference never covered is
  not counted as lost;
- 14: ``registration_px``, ``hypot(registration_dx_px,
  registration_dy_px)``, above ``registration_max_px`` (a WCS offset, such as
  the 1 px of the HLWAS simulation that its overlay's ``crpix_shift`` removes);
- 15: ``n_xsources_snr_gt20``, the kept positive xsources above PSF-fit S/N
  20, above ``snr_gt20_fraction_max`` times ``n_xsources_read_positive``, the
  positive SExtractor catalog's rows before the edge cut and the prefilter,
  when that catalog read at least ``snr_gt20_min_read`` rows (a smaller
  catalog makes the ratio noise);
- 16, 17: ``core_fraction`` or ``ring_fraction`` beyond
  ``core_fraction_max_abs`` or ``ring_fraction_max_abs`` in absolute value.

Bits 18 to 21 grade the resampled reference's PSF and are outside the
shipped mask (decision-infobitssci-refpsf-bits): ``refpsf_stars``
below ``refpsf_stars_min``; ``ref_sci_added_variance_px2``,
``ref_sigma_px**2 - sci_star_sigma_px**2``, below
``ref_sci_added_variance_min_px2`` or above ``ref_sci_added_variance_max_px2``;
``psf_centroid_offset_radial_px`` above ``psf_centroid_offset_radial_px_max``.

Every bound is the difference's own, read against no other job, so a run's
first epoch is judged as its last is (decision-gate-xsources-fraction). A
number the difference job could not compute sets no bit. Nothing is deleted
or unbound: a held set stays official and unsent; there is no release verb.

:func:`judge` is the rule on one ``infobitssci``; :func:`decide_all` reads it
for many sets at once (the sweep's pass), :func:`decide` for one (the packet
job's own send).
"""

from __future__ import annotations

from typing import Any

from rapidpipe.foundation.official import NotFound
from rapidpipe.products.diffimage import INFOBITSSCI_BITS

#: The ``[gate]`` table's defaults, for a run whose body lacks a key.
DEFAULTS = {"fatal_infobitssci_bit_mask": 253952,
            "sciimage_gmedian_max": 1.0, "sciimage_gdatascale_max": 0.1, "sciimage_percentpixsat_max": 10.0,
            "sciimage_fwhm_max": 5.0, "maglim_min": 22.0, "sfft_n_pos_sxcat_sources_min": 1000,
            "usable_fraction_min": 0.9, "registration_max_px": 0.25,
            "snr_gt20_fraction_max": 0.32, "snr_gt20_min_read": 100,
            "core_fraction_max_abs": 0.025, "ring_fraction_max_abs": 0.015,
            "refpsf_stars_min": 20, "ref_sci_added_variance_min_px2": 0.15,
            "ref_sci_added_variance_max_px2": 0.50,
            "psf_centroid_offset_radial_px_max": 0.05}


def thresholds(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """The run's ``[gate]`` table with :data:`DEFAULTS` filling what it lacks.

    Parameters
    ----------
    settings : dict, optional
        The run's ``[gate]`` table; a key it holds that the gate does not read
        is kept and ignored.

    Returns
    -------
    dict
        Every :data:`DEFAULTS` key, the run's value where it has one.
    """
    return {**DEFAULTS, **(settings or {})}


def grade(measured: dict[str, Any], settings: dict[str, Any] | None = None) -> int:
    """The ``infobitssci`` bits 6 to 21 of one difference, each set when its condition holds.

    Parameters
    ----------
    measured : dict
        The difference's numbers: ``sciimage_gmedian``, ``sciimage_gdatascale``
        [DN/s], ``sciimage_percentpixsat`` [per cent], ``sciimage_fwhm``
        [arcsec], ``sciimage_maglim`` [mag], ``sfft_n_pos_sxcat_sources``,
        ``refpsf_failed`` (bool), ``usable_fraction``, ``reference_covered_fraction``
        (recorded under a floor on it alone), ``registration_px``
        [pixels], ``n_xsources_read_positive``, ``n_xsources_snr_gt20``,
        ``core_fraction``, ``ring_fraction``, ``refpsf_stars``,
        ``ref_sci_added_variance_px2`` [pixels^2] and ``psf_centroid_offset_radial_px``
        [pixels].
        A number absent or None sets no bit.
    settings : dict, optional
        The run's ``[gate]`` table (:func:`thresholds`).

    Returns
    -------
    int
        The bits set, as a mask; bits 0 to 5 are never set here.
    """
    t = thresholds(settings)
    m = {k: v for k, v in measured.items() if v is not None}

    def above(name, key):
        return name in m and m[name] > float(t[key])

    def below(name, key):
        return name in m and m[name] < float(t[key])

    read, count = m.get("n_xsources_read_positive"), m.get("n_xsources_snr_gt20")
    conditions = {
        6: above("sciimage_gmedian", "sciimage_gmedian_max"),
        7: above("sciimage_gdatascale", "sciimage_gdatascale_max"),
        8: above("sciimage_percentpixsat", "sciimage_percentpixsat_max"),
        9: above("sciimage_fwhm", "sciimage_fwhm_max"),
        10: below("sciimage_maglim", "maglim_min"),
        11: below("sfft_n_pos_sxcat_sources", "sfft_n_pos_sxcat_sources_min"),
        12: bool(m.get("refpsf_failed")),
        13: ("usable_fraction" in m and m["usable_fraction"]
             < float(t["usable_fraction_min"]) * m.get("reference_covered_fraction", 1.0)),
        14: above("registration_px", "registration_max_px"),
        15: (read is not None and count is not None and read >= float(t["snr_gt20_min_read"])
             and count > float(t["snr_gt20_fraction_max"]) * read),
        16: "core_fraction" in m and abs(m["core_fraction"]) > float(t["core_fraction_max_abs"]),
        17: "ring_fraction" in m and abs(m["ring_fraction"]) > float(t["ring_fraction_max_abs"]),
        18: below("refpsf_stars", "refpsf_stars_min"),
        19: below("ref_sci_added_variance_px2", "ref_sci_added_variance_min_px2"),
        20: above("ref_sci_added_variance_px2", "ref_sci_added_variance_max_px2"),
        21: above("psf_centroid_offset_radial_px", "psf_centroid_offset_radial_px_max"),
    }
    return sum(1 << bit for bit, holds in conditions.items() if holds)


def judge(infobitssci: int | None, settings: dict[str, Any] | None = None) -> dict:
    """Judge one difference's ``infobitssci`` against ``[gate] fatal_infobitssci_bit_mask``.

    Parameters
    ----------
    infobitssci : int or None
        The difference's ``diffimages.infobitssci``; None (no row) holds nothing.
    settings : dict, optional
        The run's ``[gate]`` table (:func:`thresholds`).

    Returns
    -------
    dict
        ``{"send", "metric", "value", "bound", "reason", "bits"}``: a send has
        ``metric``, ``value``, ``bound`` and ``reason`` None and ``bits`` empty; a
        hold has ``metric`` ``"infobitssci"``, ``value`` the bits, ``bound`` the
        mask, ``bits`` the fatal bits set and ``reason`` naming each.
    """
    t = thresholds(settings)
    mask = int(t["fatal_infobitssci_bit_mask"])
    fatal = 0 if infobitssci is None else int(infobitssci) & mask
    if not fatal:
        return {"send": True, "metric": None, "value": None, "bound": None, "reason": None, "bits": []}
    bits = [bit for bit in range(fatal.bit_length()) if fatal >> bit & 1]
    named = []
    for bit in bits:
        text, key = INFOBITSSCI_BITS.get(bit, (f"BIT {bit}", None))
        named.append(f"bit {bit} ({text.format(f'{t[key]:g}') if key else text})")
    return {"send": False, "metric": "infobitssci", "value": int(infobitssci), "bound": mask, "bits": bits,
            "reason": f"infobitssci {int(infobitssci)} & fatal_infobitssci_bit_mask {mask}: {', '.join(named)}"}


def decide(conn, packet_job: int, settings: dict[str, Any] | None = None) -> dict:
    """:func:`decide_all` for the one packet set ``packet_job``.

    ``NotFound`` when it names no ``sources`` input of its own exposure and SCA.
    """
    answers = decide_all(conn, [packet_job], settings)
    if packet_job not in answers:
        raise NotFound(f"packet set {packet_job} names no sources input of its own exposure and SCA")
    return answers[packet_job]


def decide_all(conn, packet_jobs: list[int], settings: dict[str, Any] | None = None) -> dict[int, dict]:
    """:func:`judge` for each packet set of ``packet_jobs``, read from ``diffimages`` in one transaction.

    The difference judged is the set's own: of the ``sources`` inputs it names (its
    own, and the source sets of the objects it associated with), the one keyed by its
    scope's ``expid``, ``sca`` and ``fid``. Two reads serve any number of sets, and
    neither reads another difference job, so nothing is kept between calls.

    Parameters
    ----------
    conn : connection
        A psycopg2 connection; the transaction is committed before returning.
    packet_jobs : list of int
        The packet sets' jobs.
    settings : dict, optional
        The sets' run's ``[gate]`` table (its defaults when absent).

    Returns
    -------
    dict
        Packet job to :func:`judge`'s answer plus ``difference_job``; a set naming no
        ``sources`` input of its own exposure and SCA has no answer.
    """
    if not packet_jobs:
        return {}
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT ON (i.job) i.job, i.source_job FROM job_inputs i JOIN jobs p ON p.id = i.job"
                    " WHERE i.job = ANY(%s) AND i.kind = 'input' AND i.product = 'sources'"
                    " AND i.key -> 'expid' = p.scope -> 'expid' AND i.key -> 'sca' = p.scope -> 'sca'"
                    " AND i.key -> 'fid' = p.scope -> 'fid' ORDER BY i.job, i.source_job", (list(packet_jobs),))
        difference = dict(cur.fetchall())
        infobits: dict[int, int] = {}
        if difference:
            cur.execute("SELECT job, infobitssci FROM diffimages WHERE job = ANY(%s)",
                        (sorted(set(difference.values())),))
            infobits = dict(cur.fetchall())
    conn.commit()
    return {job: {**judge(infobits.get(d), settings), "difference_job": d} for job, d in difference.items()}
